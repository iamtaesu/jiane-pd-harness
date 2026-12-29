"""가림 명령 `jiane-pd cover`.

사용자는 완성본을 보고 "5:00-5:30을 가려 줘"라고 말한다. 이 명령이
1. `locate`로 원본 clip·초를 구해 주차 폴더 `가림.txt`에 줄을 더하고(요청한 완성본 시각을 주석으로) 쓴 줄을 보여 준다.
   범위가 그 clip에서 완성본에 쓰인 분량의 80% 이상이면 `--whole-clip`(원본 전체 `0-end`)을 안내한다.
2. 확인 시트: 분석용 사본(`proxy/<clip>.mp4`)에서 그 범위의 프레임 6~9장을 뽑아 가림(상자·스티커·픽셀화·흐림)을
   그려 `_jianepd/cover/preview_<줄 번호>.jpg`로 저장한다(ffmpeg 렌더 없이 OpenCV·PIL로).
3. `--apply`: 지금 `edl.json`에 가림만 다시 적용한다(`stages.edit.reapply_manual_covers`, 편집자를 부르지 않는다).
   edit 단계 기록의 입력 해시를 새 `가림.txt` 기준으로 맞추고 render의 끝남 표시를 지워(`pipeline.after_cover_apply`)
   다음 `start`가 render부터 이어 가게 한다.

따라가는 가림
- `--grid`: 확인 시트에 10칸 눈금과 비율 숫자(0.1~0.9)를 그리고 칸마다 원본 시각을 `@<초>`로 적어, 가릴 대상의
  상자 `x,y,w,h`를 읽어 적을 수 있게 한다.
- `--box "@12.0 0.4,0.5,0.2,0.3"`(여러 번): 범위 줄 아래에 들여쓴 상자 줄을 더한다. 같은 clip·범위 줄이 이미
  `가림.txt`에 있으면(앞서 `--grid`로 더한 줄) 새 줄을 만들지 않고 그 줄 아래에 상자를 더한다. 상자가 있는 줄의
  확인 시트에는 따라간 결과 상자(`track.fill`)를 그린다. 상자는 원본 장면(clip) 하나에만 줄 수 있다.

`edl.json`이 없으면(아직 편집 전) 완성본 시각을 원본으로 바꿀 수 없으므로 그렇게 알리고 `가림.txt`에 원본 기준으로
직접 적도록 안내한다.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import graphics, locate, track
from .stages import edit
from .stages.plan import read_json
from .workspace import Workspace

WHOLE_CLIP_RATIO = 0.8  # 요청 범위가 그 clip에서 쓰인 분량의 이만큼 이상이면 --whole-clip을 안내한다
SHEET_DIR = "cover"
MIN_FRAMES, MAX_FRAMES = 6, 9
SHORT_RANGE_S = 3.0  # 이보다 짧은 범위는 6장, 아니면 9장
CELL_W = 320  # 확인 시트 칸 폭(높이는 사본 비율)
COLS = 3
GRID_CELL_W = 480  # 눈금 시트(`--grid`) 칸 폭: 숫자를 읽기 쉽게 더 크게
GRID_COLOR = (255, 230, 0)
GRID_N = 10
BOX_COLOR = (255, 40, 40)
MERGE_GAP_S = 0.05  # 같은 clip의 이웃 행(겹침에 걸친 두 구간 등)은 이 간격 안이면 한 줄로 합친다


class CoverError(ValueError):
    """가림 요청을 처리할 수 없다(옵션 오류, 편집 전, 원본 구간 없음)."""


@dataclass
class CoverLine:
    clip: str
    start: float
    end: float | None  # None이면 원본 끝(`end`)
    final: tuple[float, float]  # 요청한 완성본 시각(이 clip 부분)
    mode: str | None = None  # 스티커 파일 이름, `pixel`, `blur`, None(기본 bear)
    place: str | None = None
    line_no: int = 0  # `가림.txt`에 쓴 줄 번호(= 가림 track)
    text: str = ""
    preview: Path | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    new_boxes: list[dict[str, float]] = field(default_factory=list)  # 이번에 더할 상자(`--box`)
    boxes: list[dict[str, float]] = field(default_factory=list)  # 쓴 뒤 이 줄의 모든 상자(확인 시트가 따라간다)
    merged_into: bool = False  # 이미 있던 같은 범위 줄 아래에 상자만 더했다

    @property
    def whole(self) -> bool:
        return self.end is None


# ---- 옵션 ----
def resolve_mode(sticker: str | None = None, pixel: bool = False, blur: bool = False) -> str | None:
    """`--sticker`·`--pixel`·`--blur` 중 하나(없으면 None = 기본 bear)."""
    chosen = [x for x in (sticker and "sticker", pixel and "pixel", blur and "blur") if x]
    if len(chosen) > 1:
        raise CoverError("--sticker, --pixel, --blur 중 하나만 고르세요")
    if pixel:
        return "pixel"
    if blur:
        return "blur"
    if sticker:
        known = {Path(n).stem.lower(): n for n in edit.sticker_names()}
        name = Path(sticker).stem.lower()
        if name not in known:
            raise CoverError(f"모르는 스티커: {sticker} (가능: {', '.join(sorted(known)) or '없음'})")
        return known[name]
    return None


def resolve_place(place: str | None) -> str | None:
    if place is None:
        return None
    norm = edit.parse_cover_place(place)
    if norm is None:
        raise CoverError(f"모르는 위치: {place} (가능: {', '.join(edit.COVER_PRESETS)} 또는 x,y,w,h 화면 비율)")
    return norm


def resolve_boxes(texts: Sequence[str] | None) -> list[dict[str, float]]:
    """`--box "@<원본 초> x,y,w,h"`들을 상자로(시각 순)."""
    out = []
    for text in texts or []:
        box = edit.parse_box_line(text)
        if box is None:
            raise CoverError(f"상자를 읽지 못함: {text} (예: --box \"@12.0 0.4,0.5,0.2,0.3\", 원본 초와 화면 비율)")
        out.append(box)
    return sorted(out, key=lambda b: b["t"])


def box_text(box: Mapping[str, float]) -> str:
    """`가림.txt`의 들여쓴 상자 줄."""
    return f"  @{_num(box['t'])} " + ",".join(f"{float(box[k]):g}" for k in ("x", "y", "w", "h"))


# ---- 줄 만들기 ----
def _num(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") or "0"


def _floor2(x: float) -> float:
    return math.floor(round(x * 100, 6)) / 100


def _ceil2(x: float) -> float:
    return math.ceil(round(x * 100, 6)) / 100


def _used(edl_raw: Mapping[str, Any], clip: str) -> list[tuple[float, float]]:
    """그 clip에서 완성본에 쓰인 원본 범위(합친 것)."""
    spans = sorted((float(s["src_in"]), float(s["src_out"])) for s in edl_raw.get("segments", []) if s.get("clip") == clip)
    out: list[tuple[float, float]] = []
    for a, b in spans:
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def used_ratio(edl_raw: Mapping[str, Any], clip: str, start: float, end: float) -> float:
    """원본 `start~end`가 그 clip에서 쓰인 분량의 몇 비율인지."""
    used = _used(edl_raw, clip)
    total = sum(b - a for a, b in used)
    if total <= 0:
        return 0.0
    return sum(max(0.0, min(b, end) - max(a, start)) for a, b in used) / total


def plan_lines(ws: Workspace, t0: float, t1: float | None, *, mode: str | None = None, place: str | None = None,
               whole_clip: bool = False, settings: Mapping[str, Any] | None = None) -> tuple[list[CoverLine], list[str]]:
    """완성본 시각(범위)을 `가림.txt` 줄로 바꾼다(아직 쓰지 않는다). 돌려주는 값: (줄, 안내)."""
    if not ws.edl.is_file():
        raise CoverError("edl.json이 없어(아직 편집 전) 완성본 시각을 원본으로 바꿀 수 없습니다. "
                         f"가림.txt({ws.input_dir / edit.COVER_FILE})에 원본 기준으로 직접 적으면 편집할 때 적용됩니다")
    rows = [r for r in locate.to_source(ws, t0, t1, settings=settings) if r.get("clip")]
    if not rows:
        raise CoverError("그 시각에는 원본 장면이 없습니다(인트로·아웃트로이거나 완성본 길이 밖)")
    merged: list[CoverLine] = []
    for r in rows:
        a, b = float(r["src_start"]), float(r["src_end"])
        fa, fb = float(r["final_start"]), float(r["final_end"])
        prev = next((m for m in merged if m.clip == r["clip"] and m.end is not None
                     and a <= m.end + MERGE_GAP_S and b >= m.start - MERGE_GAP_S), None)
        if prev is not None:
            prev.start, prev.end = min(prev.start, a), max(prev.end or b, b)
            prev.final = (min(prev.final[0], fa), max(prev.final[1], fb))
            continue
        merged.append(CoverLine(r["clip"], a, b, (fa, fb), mode, place))

    edl_raw = read_json(ws.edl)
    notes: list[str] = []
    out: list[CoverLine] = []
    for ln in merged:
        if whole_clip:
            same = next((o for o in out if o.clip == ln.clip), None)
            if same is not None:
                same.final = (min(same.final[0], ln.final[0]), max(same.final[1], ln.final[1]))
                continue
            ln.start, ln.end = 0.0, None
            out.append(ln)
            continue
        ln.start, ln.end = _floor2(ln.start), _ceil2(float(ln.end or ln.start))
        if ln.end <= ln.start:  # 한 시각만 준 경우: 그 순간이 보이게 0.5초를 앞뒤로
            ln.start, ln.end = max(0.0, _floor2(ln.start - 0.25)), _ceil2(ln.end + 0.25)
        ratio = used_ratio(edl_raw, ln.clip, ln.start, ln.end)
        ln.extra["used_ratio"] = round(ratio, 3)
        if ratio >= WHOLE_CLIP_RATIO:
            notes.append(f"{ln.clip}: 요청 범위가 이 장면(clip)에서 완성본에 쓰인 분량의 {ratio:.0%}입니다. "
                         "장면 전체를 가리려면 --whole-clip")
        out.append(ln)
    for ln in out:
        ln.text = line_text(ln)
    return out, notes


def line_text(ln: CoverLine) -> str:
    rng = "0-end" if ln.whole else f"{_num(ln.start)}-{_num(float(ln.end or 0))}"
    parts = [ln.clip, rng, *(x for x in (ln.mode, ln.place) if x)]
    fa, fb = ln.final
    when = locate.fmt_time(fa) if abs(fb - fa) < 1e-6 else f"{locate.fmt_time(fa)}-{locate.fmt_time(fb)}"
    return " ".join(parts) + f"  # 완성본 {when}" + (" (장면 전체)" if ln.whole else "")


def _range_key(text: str) -> tuple[str, ...] | None:
    """범위 줄의 (clip, 범위) 열쇠. 범위 줄이 아니면 None."""
    if text[:1].isspace():
        return None
    parts = text.split("#", 1)[0].split()
    return tuple(parts[:2]) if len(parts) >= 2 else None


def _box_rows(rows: Sequence[str], i: int) -> list[str]:
    """`rows[i]`(범위 줄) 바로 아래의 상자 줄들."""
    out = []
    for raw in rows[i + 1:]:
        if raw[:1].isspace() and raw.split("#", 1)[0].strip().startswith("@"):
            out.append(raw)
        elif raw.split("#", 1)[0].strip() or not raw.strip():
            break
    return out


def append_lines(ws: Workspace, lines: Sequence[CoverLine]) -> Path:
    """`가림.txt`에 줄을 더하고 각 줄의 줄 번호(`line_no`)를 채운다. 상자(`new_boxes`)가 있는 줄은 그 아래에 상자
    줄을 쓰고, 같은 clip·범위 줄이 이미 있으면 새 줄 대신 그 줄 아래에 상자만 더한다(`merged_into`). 쓴 뒤 줄마다
    모든 상자를 `boxes`에 채운다."""
    path = ws.input_dir / edit.COVER_FILE
    old = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    rows = old.splitlines()
    at: list[int] = []  # 줄마다 범위 줄의 자리(0부터)
    for ln in lines:
        key = _range_key(ln.text)
        hit = None
        if ln.new_boxes and key is not None:
            hit = next((i for i in range(len(rows) - 1, -1, -1) if _range_key(rows[i]) == key), None)
        if hit is None:
            at.append(len(rows))
            rows += [ln.text, *(box_text(b) for b in ln.new_boxes)]
            continue
        pos = hit + 1 + len(_box_rows(rows, hit))
        rows[pos:pos] = [box_text(b) for b in ln.new_boxes]
        at = [i + len(ln.new_boxes) if i >= pos else i for i in at]  # 끼워 넣은 만큼 뒤 줄이 밀린다
        at.append(hit)
        ln.merged_into = True
    for ln, i in zip(lines, at):
        ln.line_no = i + 1
        ln.boxes = sorted((b for b in (edit.parse_box_line(r) for r in _box_rows(rows, i)) if b is not None),
                          key=lambda b: b["t"])
    path.write_text("".join(r + "\n" for r in rows), encoding="utf-8")
    return path


# ---- 확인 시트 ----
def sheet_path(ws: Workspace, line_no: int) -> Path:
    return ws.root / SHEET_DIR / f"preview_{line_no}.jpg"


def frame_times(start: float, end: float) -> list[float]:
    """범위 안에 고르게 6~9장(짧으면 6장)."""
    n = MIN_FRAMES if end - start < SHORT_RANGE_S else MAX_FRAMES
    return [round(start + (end - start) * (i + 0.5) / n, 3) for i in range(n)]


def read_frames(video: Path, times: Sequence[float]) -> list[Image.Image | None]:
    """사본에서 시각마다 한 장(못 읽으면 None)."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    out: list[Image.Image | None] = []
    try:
        for t in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(t)) * 1000.0)
            ok, frame = cap.read()
            out.append(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)) if ok and frame is not None else None)
    finally:
        cap.release()
    return out


def draw_cover(img: Image.Image, box: Mapping[str, float], mode: str | None, *, fill: bool = True) -> Image.Image:
    """프레임에 가림을 그린다: 스티커·픽셀화·흐림을 상자에 얹고 빨간 테두리를 두른다. `fill`이 거짓이면 테두리만
    (눈금 시트에서 가릴 대상이 보여야 상자를 읽을 수 있다)."""
    img = img.convert("RGB")
    W, H = img.size
    x0, y0 = round(box["x"] * W), round(box["y"] * H)
    x1, y1 = min(W, x0 + max(2, round(box["w"] * W))), min(H, y0 + max(2, round(box["h"] * H)))
    x0, y0 = max(0, x0), max(0, y0)
    if fill and x1 > x0 and y1 > y0:
        region = img.crop((x0, y0, x1, y1))
        if mode == "pixel":
            block = max(2, round(H * 0.02))
            small = region.resize((max(1, region.width // block), max(1, region.height // block)), Image.Resampling.BOX)
            img.paste(small.resize(region.size, Image.Resampling.NEAREST), (x0, y0))
        elif mode == "blur":
            img.paste(region.filter(ImageFilter.GaussianBlur(radius=max(2, H * 0.03))), (x0, y0))
        else:
            sticker = edit.STICKERS_DIR / (mode or edit.DEFAULT_COVER_STICKER)
            if sticker.is_file():
                with Image.open(sticker) as st:
                    st = st.convert("RGBA")
                    st.thumbnail(region.size, Image.Resampling.LANCZOS)
                    img.paste(st, (x0 + (region.width - st.width) // 2, y0 + (region.height - st.height) // 2), st)
    ImageDraw.Draw(img).rectangle((x0, y0, x1 - 1, y1 - 1), outline=BOX_COLOR, width=max(2, H // 120))
    return img


def draw_grid(img: Image.Image, font: Any = None) -> Image.Image:
    """칸에 `GRID_N`칸 눈금(노란 선)과 비율 숫자(0.1~0.9: 가로는 아래 가장자리, 세로는 왼쪽 가장자리)를 그린다."""
    draw = ImageDraw.Draw(img, "RGBA")
    W, H = img.size
    font = font or ImageFont.load_default()
    lw = max(2, W // 240)  # JPEG로 저장해도 선이 보이게
    for k in range(1, GRID_N):
        x, y = round(W * k / GRID_N), round(H * k / GRID_N)
        draw.line((x, 0, x, H), fill=(*GRID_COLOR, 255), width=lw)
        draw.line((0, y, W, y), fill=(*GRID_COLOR, 255), width=lw)
    for k in range(1, GRID_N):
        label = f"{k / GRID_N:.1f}"
        x, y = round(W * k / GRID_N), round(H * k / GRID_N)
        x0, y0, x1, y1 = draw.textbbox((0, 0), label, font=font)
        tw, th = x1 - x0, y1 - y0
        for px, py in ((x - tw // 2, H - th - 4), (3, y - th // 2)):
            draw.rectangle((px - 2, py - 1, px + tw + 2, py + th + 2), fill=(0, 0, 0, 160))
            draw.text((px - x0, py - y0), label, font=font, fill=(*GRID_COLOR, 255))
    return img


def make_sheet(ws: Workspace, ln: CoverLine, *, duration: float, settings: Mapping[str, Any] | None = None,
               grid: bool = False) -> Path | None:
    """확인 시트를 만든다. 분석용 사본이 없으면 None. 줄에 상자(`boxes`)가 있으면 따라간 결과 상자를, 없으면 고정
    위치 상자를 그린다. `grid`면 칸을 키우고 상자는 테두리만, 눈금·비율 숫자를 그리며 칸 라벨을 상자 줄에 바로 쓸
    `@<원본 초>`로."""
    from . import proxy as proxy_mod

    video = ws.proxy(ln.clip)
    if not video.is_file():
        return None
    start = ln.start
    end = duration if ln.end is None else float(ln.end)
    end = max(end, start + 0.1)
    times = frame_times(start, end)
    frames = read_frames(video, times)
    width, height = graphics.output_size(settings or {})
    fixed = edit.cover_box(ln.place or edit.DEFAULT_COVER_PLACE, width, height)
    path = track.fill(video, ln.boxes, start, end) if ln.boxes else []
    cw = GRID_CELL_W if grid else CELL_W
    first = next((f for f in frames if f is not None), None)
    ch = round(cw * (first.height / first.width)) if first is not None else cw * 9 // 16
    rows = math.ceil(len(times) / COLS)
    sheet = Image.new("RGB", (cw * COLS, ch * rows), (0, 0, 0))
    try:
        font = proxy_mod._font()
        small = proxy_mod._font(13) if grid else None
    except proxy_mod.ProxyError:
        font = small = None
    for i, (t, frame) in enumerate(zip(times, frames)):
        box = track.at(path, t) if path else fixed
        if frame is None:
            cell = Image.new("RGB", (cw, ch), (0, 0, 0))
        else:
            cell = draw_cover(frame, box, ln.mode, fill=not grid).resize((cw, ch), Image.Resampling.BILINEAR)
        if grid:
            draw_grid(cell, small)
        if font is not None:
            proxy_mod._draw_label(cell, f"@{_num(round(t, 1))}" if grid else f"원본 {locate.fmt_time(t)}", font)
        sheet.paste(cell, ((i % COLS) * cw, (i // COLS) * ch))
    out = sheet_path(ws, ln.line_no)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.jpg")
    sheet.save(tmp, "JPEG", quality=85)
    os.replace(tmp, out)
    return out


# ---- 적용 ----
def apply(ws: Workspace, settings: Mapping[str, Any]) -> dict[str, Any] | None:
    """지금 `edl.json`에 가림만 다시 적용하고 단계 기록을 맞춘다. `edl.json`이 없으면 None."""
    from . import pipeline

    edl = edit.reapply_manual_covers(ws, settings)
    if edl is None:
        return None
    return {"edl": edl, **pipeline.after_cover_apply(ws, settings)}


# ---- 명령 ----
def run(folder: str | os.PathLike[str], when: str, *, sticker: str | None = None, pixel: bool = False,
        blur: bool = False, place: str | None = None, whole_clip: bool = False, do_apply: bool = False,
        grid: bool = False, boxes: Sequence[str] | None = None,
        settings: Mapping[str, Any] | None = None, echo: Callable[[str], None] = print) -> list[CoverLine]:
    """명령 본체. 오류는 `CoverError`·`locate.LocateError`로 올린다."""
    from . import launcher
    from .config import load_settings

    settings = load_settings() if settings is None else settings
    mode = resolve_mode(sticker, pixel, blur)
    norm_place = resolve_place(place)
    new_boxes = resolve_boxes(boxes)
    ws = Workspace(folder)
    busy = launcher.busy_message(ws) if do_apply else None
    if busy:
        raise CoverError(busy)
    t0, t1 = locate.parse_range(when)
    lines, notes = plan_lines(ws, t0, t1, mode=mode, place=norm_place, whole_clip=whole_clip, settings=settings)
    if new_boxes:
        if len(lines) > 1:
            raise CoverError("상자(--box)는 원본 장면 하나에만 줄 수 있습니다. 이 범위는 "
                             f"{', '.join(ln.text.split('  #')[0] for ln in lines)}로 나뉩니다. 범위를 장면 하나로 좁혀 주세요")
        lines[0].new_boxes = new_boxes
    path = append_lines(ws, lines)
    added = [ln for ln in lines if not ln.merged_into]
    if added:
        echo(f"{path.name}에 {len(added)}줄을 더했습니다:")
    for ln in lines:
        if ln.merged_into:
            echo(f"{path.name} {ln.line_no}줄({ln.text.split('  #')[0]})에 상자 {len(ln.new_boxes)}개를 더했습니다")
        else:
            echo(f"  {ln.line_no}줄: {ln.text}")
        for b in ln.new_boxes:
            echo(f"    {box_text(b).strip()}")
        end = float("inf") if ln.end is None else float(ln.end)
        outside = [b for b in ln.new_boxes if not ln.start - 1e-6 <= b["t"] <= end + 1e-6]
        if outside:
            echo(f"주의: 상자 시각 {', '.join(_num(b['t']) for b in outside)}초가 범위({_num(ln.start)}~) 밖입니다"
                 "(상자 시각은 원본 초)")
    for note in notes:
        echo(note)
    basis = locate.basis_note(ws)
    if basis:
        echo(basis)

    durations: dict[str, float] = {}
    if ws.manifest.is_file():
        durations = {str(c["id"]): float(c.get("duration_s") or 0) for c in read_json(ws.manifest).get("clips", [])}
    for ln in lines:
        ln.preview = make_sheet(ws, ln, duration=durations.get(ln.clip, 0.0), settings=settings, grid=grid)
        echo(f"확인 시트({ln.line_no}줄): {ln.preview}" if ln.preview else
             f"확인 시트({ln.line_no}줄): 분석용 사본이 없어 만들지 못했습니다({ws.proxy(ln.clip)})")

    if grid and not any(ln.boxes for ln in lines):
        echo("눈금 시트에서 가릴 대상의 상자를 몇 초 간격으로 읽어 같은 범위로 다시 실행하세요: "
             "--box \"@<칸의 원본 초> x,y,w,h\"(여러 번). 이 줄 아래에 상자가 더해지고 대상을 따라갑니다.")
    if not do_apply:
        echo("확인 시트를 보고 맞으면 --apply로 지금 편집본에 적용하세요(아니면 다음 start의 edit 단계에서 적용됩니다).")
        return lines
    done = apply(ws, settings)
    if done is None:
        echo("edl.json이 없어(아직 편집 전) 줄만 더했습니다. 편집할 때 적용됩니다.")
        return lines
    for note in done["edl"].get("cover_notes") or []:
        echo(f"경고: {note}")
    echo("edl.json에 가림을 다시 적용했습니다(컷은 그대로). 다음 start는 render부터 이어 갑니다.")
    return lines

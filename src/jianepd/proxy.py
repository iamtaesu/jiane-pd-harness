"""분석용 사본·프레임·접촉 시트(proxy 단계).

clip마다 다음을 만든다.
- `proxy/<clip>.mp4`: 960×540 사본(비율 유지. 화면 비율이 다른 원본은 흐리게 키운 같은 영상으로 남는 곳을 채운다,
  `fit.fit_filter`). 고정 프레임 속도로 만든다(가변 프레임 원본도 프레임 번호로 시각을 셀 수 있게). 소리가 있으면
  AAC로 함께 담는다.
- `frames/<clip>/<초>.jpg`: 사본에서 뽑은 1fps 프레임. 파일 이름의 숫자가 원본 안의 초(0부터).
- `sheets/<clip>_<시작초>.jpg`: 15초 창마다 3×3 접촉 시트. 각 칸 왼쪽 위에 원본 안의 시각(m:ss)을
  Pretendard로 적는다.

이미 있는 결과는 다시 만들지 않는다. 결과는 임시 이름으로 만든 뒤 바꿔 달아, 중간에 끊겨도 반쯤 만든
파일을 완성본으로 착각하지 않는다.
"""

from __future__ import annotations

import json
import math
import os
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont

from . import fit
from .config import ASSETS_DIR, rate_str
from .media import MediaError, hw_decode, planar_prefix, probe, run_ffmpeg
from .workspace import Workspace

PROXY_W, PROXY_H = 960, 540
FRAME_FPS = 1
WINDOW_S = 15.0
# 마지막 창이 이보다 짧으면 앞 창에 붙인다(예: 31초 → 0~15, 15~31).
MIN_TAIL_S = 3.0
GRID = 3  # 3×3
CELL_W, CELL_H = PROXY_W // GRID, PROXY_H // GRID  # 320×180 → 시트 960×540
FONT_PATH = ASSETS_DIR / "fonts" / "Pretendard-SemiBold.otf"
LABEL_SIZE = 22
PROXY_FALLBACK_FPS = 30.0  # 원본 프레임 속도를 읽지 못했을 때 사본의 프레임 속도
PROXY_MAX_FPS = 60.0  # 사본 프레임 속도 상한(고속 촬영 원본)


class ProxyError(RuntimeError):
    """proxy 단계 실패(원본 없음, 프레임 없음 등)."""


# ---- 창 ----
def _duration(clip: Mapping[str, Any] | float | int) -> float:
    if isinstance(clip, Mapping):
        return float(clip.get("duration_s") or 0.0)
    return float(clip)


def windows(clip: Mapping[str, Any] | float | int, size: float = WINDOW_S) -> list[tuple[float, float]]:
    """clip(manifest 항목 또는 길이 초)의 분석 창 목록 `[(start, end)]`.

    `size`초씩 자르고, 마지막 조각이 `MIN_TAIL_S`보다 짧으면 앞 창에 붙인다. 길이가 0이면 빈 목록.
    시간은 소수 셋째 자리까지.
    """
    dur = round(_duration(clip), 3)
    if dur <= 0:
        return []
    starts = [i * size for i in range(max(1, math.ceil(dur / size - 1e-9)))]
    if len(starts) > 1 and dur - starts[-1] < MIN_TAIL_S:
        starts.pop()
    out = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else dur
        out.append((round(s, 3), round(e, 3)))
    return out


def format_time(t: float) -> str:
    """원본 안의 시각 표기. 1시간 미만은 `m:ss`, 이상은 `h:mm:ss`."""
    s = max(0, int(t))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def sheet_times(start: float, end: float) -> list[float]:
    """접촉 시트 9칸의 원본 시각. 창을 9등분한 각 조각의 시작."""
    n = GRID * GRID
    return [round(start + (end - start) * i / n, 3) for i in range(n)]


# ---- 경로 ----
def proxy_path(ws: Workspace, clip_id: str) -> Path:
    return ws.proxy(clip_id)


def frames_dir(ws: Workspace, clip_id: str) -> Path:
    return ws.frames(clip_id)


def frame_path(ws: Workspace, clip_id: str, second: int) -> Path:
    return ws.frames(clip_id) / f"{int(second)}.jpg"


def sheet_path(ws: Workspace, clip_id: str, start: float) -> Path:
    return ws.sheets_dir / f"{clip_id}_{int(start)}.jpg"


def frame_seconds(ws: Workspace, clip_id: str) -> list[int]:
    """뽑아 둔 프레임의 초 목록(오름차순)."""
    d = ws.frames(clip_id)
    if not d.is_dir():
        return []
    return sorted(int(p.stem) for p in d.glob("*.jpg") if p.stem.isdigit())


# ---- 만들기 ----
def proxy_fps(fps: Any, vfr: Any = False) -> float:
    """사본의 고정 프레임 속도. 고정 프레임 원본은 원본 속도 그대로, 가변 프레임 원본은 평균 속도에 가장 가까운
    정수, 읽지 못했으면 `PROXY_FALLBACK_FPS`. `PROXY_MAX_FPS`를 넘지 않는다."""
    try:
        f = float(fps or 0.0)
    except (TypeError, ValueError):
        f = 0.0
    if not math.isfinite(f) or f <= 0:
        return PROXY_FALLBACK_FPS
    if vfr:
        f = float(max(1, round(f)))
    return min(f, PROXY_MAX_FPS)


def _source_shape(clip: Mapping[str, Any], src: Path) -> tuple[tuple[int, int] | None, float]:
    """`(표시 크기, 사본 프레임 속도)`. manifest clip에 적힌 값을 쓰고, 없으면 원본을 읽어 본다."""
    size = fit.clip_display_size(clip)
    fps, vfr = clip.get("fps"), clip.get("vfr")
    if size is None or not fps:
        try:
            info = probe(src)
        except MediaError:
            info = None
        if info is not None:
            size = size or fit.info_display_size(info)
            if not fps:
                fps, vfr = info.fps, info.vfr
    return size, proxy_fps(fps, vfr)


def proxy_filter(size: tuple[int, int] | None, *, hdr: Any = False, hdr_ok: bool | None = None) -> str:
    """분석용 사본의 `-vf` 글. `hdr`(manifest clip의 `hdr`)가 참이고 ffmpeg에 필터가 있으면 표준 범위로 바꾸는
    사슬을 맞춤 필터 앞에 넣는다(`fit.hdr_prefix`). `hdr_ok`는 필터 유무(안 주면 이 기기의 ffmpeg를 확인한다)."""
    return (f"{fit.hdr_prefix(hdr, hdr_ok)}{fit.fit_filter(PROXY_W, PROXY_H, size, pad_color=None)},"
            "setsar=1,format=yuv420p")


def make_proxy(ws: Workspace, clip: Mapping[str, Any]) -> Path:
    """960×540 고정 프레임 속도 사본. 이미 있으면 그대로 둔다."""
    out = proxy_path(ws, clip["id"])
    if out.is_file():
        return out
    src = Path(clip["path"])
    if not src.is_file():
        raise ProxyError(f"원본이 없습니다: {src}")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    size, fps = _source_shape(clip, src)
    # HDR 원본은 필터가 있으면 표준 범위로 바꾼 뒤 맞춘다(구간 렌더와 같은 판단. 없으면 그대로, 경고 한 번)
    vf = planar_prefix(src) + proxy_filter(size, hdr=clip.get("hdr"))
    args = [
        "-i", str(src),
        "-map", "0:v:0", "-map", "0:a:0?",
        "-vf", vf,
        "-fps_mode", "cfr", "-r", rate_str(fps),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2",
        "-map_metadata", "-1", "-movflags", "+faststart",
        str(tmp),
    ]
    try:
        run_ffmpeg(hw_decode(args))
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def extract_frames(ws: Workspace, clip: Mapping[str, Any]) -> Path:
    """사본에서 1fps JPG 프레임(`<초>.jpg`)을 뽑는다. 폴더가 이미 있으면 그대로 둔다."""
    out = frames_dir(ws, clip["id"])
    if out.is_dir():
        return out
    proxy = make_proxy(ws, clip)
    tmp = out.with_name(out.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        run_ffmpeg([
            "-i", str(proxy), "-map", "0:v:0",
            "-vf", f"fps={FRAME_FPS}", "-q:v", "3", "-start_number", "0",
            str(tmp / "%d.jpg"),
        ])
        if not any(tmp.glob("*.jpg")):
            raise ProxyError(f"프레임을 하나도 뽑지 못했습니다: {clip['id']}")
        os.replace(tmp, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def _font(size: int = LABEL_SIZE) -> ImageFont.FreeTypeFont:
    if not FONT_PATH.is_file():
        raise ProxyError(f"글꼴이 없습니다: {FONT_PATH}")
    return ImageFont.truetype(str(FONT_PATH), size)


def _draw_label(img: Image.Image, text: str, font: ImageFont.FreeTypeFont, at: str = "top") -> None:
    """칸에 라벨을 그린다. `at`이 "top"이면 왼쪽 위(프리뷰 시트), "bottom"이면 왼쪽 아래(검수 시트: 왼쪽 위
    장소 카드와 오른쪽 위 D-Day를 가리지 않게)."""
    draw = ImageDraw.Draw(img, "RGBA")
    pad = 4
    x, y = pad + 2, pad
    if at == "bottom":
        y = img.height - pad - draw.textbbox((0, 0), text, font=font)[3]
    x0, y0, x1, y1 = draw.textbbox((x, y), text, font=font)
    draw.rectangle((x0 - pad, y0 - pad, x1 + pad, y1 + pad), fill=(0, 0, 0, 170))
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 255))


def render_sheet(frames: list[tuple[float, Path | None]], out: Path, *, cell_w: int = CELL_W,
                 labels: Sequence[str] | None = None, label_at: str = "top", label_size: int = LABEL_SIZE) -> Path:
    """`(시각, 프레임 경로)` 최대 9개로 3×3 시트를 만든다. 경로가 None이면 검은 칸.

    기본값은 프리뷰 시트(칸 320×180, 왼쪽 위에 원본 시각). 검수 시트는 `cell_w`(칸 폭, 높이는 16:9),
    `labels`(칸마다 라벨 글, 없으면 시각), `label_at="bottom"`(왼쪽 아래)을 준다.
    """
    font = _font(label_size)
    cw, ch = int(cell_w), int(cell_w) * 9 // 16
    sheet = Image.new("RGB", (cw * GRID, ch * GRID), (0, 0, 0))
    for i, (t, path) in enumerate(frames[: GRID * GRID]):
        if path is not None:
            with Image.open(path) as im:
                cell = im.convert("RGB").resize((cw, ch), Image.Resampling.BILINEAR)
        else:
            cell = Image.new("RGB", (cw, ch), (0, 0, 0))
        text = labels[i] if labels is not None and i < len(labels) else format_time(t)
        _draw_label(cell, text, font, label_at)
        sheet.paste(cell, ((i % GRID) * cw, (i // GRID) * ch))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.jpg")
    sheet.save(tmp, "JPEG", quality=85)
    os.replace(tmp, out)
    return out


def make_sheets(ws: Workspace, clip: Mapping[str, Any]) -> list[Path]:
    """15초 창마다 접촉 시트를 만든다. 이미 있는 시트는 그대로 둔다."""
    cid = clip["id"]
    wins = windows(clip)
    paths = [sheet_path(ws, cid, s) for s, _ in wins]
    if all(p.is_file() for p in paths):
        return paths
    extract_frames(ws, clip)
    secs = frame_seconds(ws, cid)
    if not secs:
        raise ProxyError(f"프레임이 없습니다: {cid}")
    for (start, end), out in zip(wins, paths):
        if out.is_file():
            continue
        cells = []
        for t in sheet_times(start, end):
            sec = min(int(t), secs[-1])
            p = frame_path(ws, cid, sec)
            cells.append((t, p if p.is_file() else None))
        render_sheet(cells, out)
    return paths


def process_clip(ws: Workspace, clip: Mapping[str, Any]) -> dict[str, Any]:
    """clip 하나의 사본·프레임·시트를 만들고 경로를 돌려준다."""
    proxy = make_proxy(ws, clip)
    frames = extract_frames(ws, clip)
    sheets = make_sheets(ws, clip)
    return {
        "clip": clip["id"],
        "proxy": str(proxy),
        "frames": str(frames),
        "windows": windows(clip),
        "sheets": [str(p) for p in sheets],
    }


def run(input_dir: str | os.PathLike[str], manifest: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """proxy 단계: manifest의 모든 clip을 처리한다. manifest를 안 주면 `_jianepd/manifest.json`을 읽는다."""
    ws = Workspace(input_dir)
    if manifest is None:
        if not ws.manifest.is_file():
            raise ProxyError(f"manifest.json이 없습니다(ingest 먼저): {ws.manifest}")
        manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    results = []
    for clip in manifest.get("clips", []):
        try:
            results.append(process_clip(ws, clip))
        except MediaError as e:
            raise ProxyError(f"{clip.get('id')} 처리 실패: {e}") from e
    return results

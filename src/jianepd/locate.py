"""완성본 시각과 원본 시각의 환산.

사용자는 완성본 시각("5:00-5:30")으로 말하고, 가림·편집 요청은 원본 clip·초로 적는다. 이 모듈이 그 환산을
한 곳에서 한다. 시간표는 렌더와 같은 규칙(`stages.qa.timeline` → `render.timeline`: 설정의 실제 카드 길이,
구간 사이 겹침, 아웃트로 겹침)이고, 구간 안의 시각은 배속·램프를 반영한다(`원본 = Segment.src_at(완성본 − 구간 시작)`, 거꾸로는 `out_at`).
기준 판은 유튜브에 올라간 판(`_jianepd/published/edl.json`, publish가 남김)이고 없으면 지금 `edl.json`이다.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Mapping

from . import edl as edl_mod
from . import graphics
from .workspace import Workspace

INTRO = "intro"
OUTRO = "outro"
PUBLISHED_DIR = "published"  # `_jianepd/published/edl.json`: 유튜브에 올라간 판
BASIS_NOTE = "올라간 판 기준으로 바꿨습니다(유튜브 영상의 편집 목록 _jianepd/published/edl.json, 지금 edl.json과 다름)"


class LocateError(ValueError):
    """시각 글을 읽을 수 없거나 필요한 파일이 없다."""


# ---- 시각 글 ----
_NUM = r"\d+(?:\.\d+)?"
_CLOCK = re.compile(rf"^(?:(\d+):)?(\d+):({_NUM})$")


def parse_time(text: str) -> float:
    """`M:SS`, `H:MM:SS`, 초(소수 가능)를 초로 바꾼다."""
    s = str(text).strip()
    if re.fullmatch(_NUM, s):
        return float(s)
    m = _CLOCK.match(s)
    if not m:
        raise LocateError(f"시각을 읽을 수 없습니다: {text!r} (M:SS, H:MM:SS, 초)")
    h, mi, sec = m.groups()
    if float(sec) >= 60 or (h is not None and int(mi) >= 60):
        raise LocateError(f"시각을 읽을 수 없습니다: {text!r} (분·초는 60 미만)")
    return int(h or 0) * 3600 + int(mi) * 60 + float(sec)


def parse_range(text: str) -> tuple[float, float | None]:
    """시각 하나 또는 범위 `A-B`를 `(t0, t1 또는 None)`으로 바꾼다."""
    s = str(text).strip()
    if "-" in s:
        a, _, b = s.partition("-")
        t0, t1 = parse_time(a), parse_time(b)
        if t1 < t0:
            raise LocateError(f"범위의 끝이 시작보다 앞입니다: {text!r}")
        return t0, t1
    return parse_time(s), None


def fmt_time(t: float) -> str:
    """`M:SS.ss`(한 시간 넘으면 `H:MM:SS.ss`)."""
    t = max(0.0, round(float(t), 2))
    h, rest = divmod(t, 3600)
    m, s = divmod(rest, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}" if h else f"{int(m)}:{s:05.2f}"


# ---- 자료 읽기 ----
def _ws(ws: Workspace | str | os.PathLike[str]) -> Workspace:
    return ws if isinstance(ws, Workspace) else Workspace(ws)


def published_edl_path(ws: Workspace) -> Path:
    """유튜브에 올라간 판의 편집 목록(publish가 업로드할 때 남긴다)."""
    return ws.root / PUBLISHED_DIR / "edl.json"


def basis_path(ws: Workspace | str | os.PathLike[str]) -> Path:
    """완성본 시각을 바꿀 기준 판: 올라간 판(`published/edl.json`)이 있으면 그것, 없으면 지금 `edl.json`."""
    ws = _ws(ws)
    pub = published_edl_path(ws)
    return pub if pub.is_file() else ws.edl


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def basis_note(ws: Workspace | str | os.PathLike[str]) -> str:
    """올라간 판이 지금 `edl.json`과 다르면 출력에 붙일 한 줄, 아니면 빈 글."""
    ws = _ws(ws)
    pub = published_edl_path(ws)
    if not pub.is_file() or _read(pub) == _read(ws.edl):
        return ""
    return BASIS_NOTE


def _load(ws: Workspace, settings: Mapping[str, Any] | None, *, published: bool = False):
    """편집 목록·시간표·clip 파일 이름. `published`면 올라간 판이 있을 때 그 판(사용자가 보는 완성본 시각 기준)."""
    from .config import load_settings
    from .stages.qa import timeline

    path = basis_path(ws) if published else ws.edl
    if not path.is_file():
        raise LocateError(f"edl.json이 없습니다(edit 먼저): {ws.edl}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    edl = edl_mod.EDL.model_validate({k: v for k, v in raw.items() if k in edl_mod.EDL.model_fields})
    settings = load_settings() if settings is None else settings
    files: dict[str, str] = {}
    if ws.manifest.is_file():
        for c in json.loads(ws.manifest.read_text(encoding="utf-8")).get("clips", []):
            files[str(c.get("id"))] = Path(str(c.get("path") or "")).name
    return edl, timeline(edl, settings), files


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def _captions(seg: edl_mod.Segment, start: float, lo: float, hi: float) -> list[dict[str, Any]]:
    """완성본 [lo, hi]에 떠 있는 이 구간의 자막(시각은 완성본 기준과 원본 기준)."""
    out = []
    for c in seg.captions:
        t = start + float(c.t)
        if t <= hi and t + graphics.caption_duration(c.text, c.kind, c.dur) >= lo:
            out.append({"t": _r(t), "src_t": _r(seg.src_at(float(c.t))), "text": c.text, "kind": c.kind})
    return out


# ---- 환산 ----
def to_source(ws: Workspace | str | os.PathLike[str], t0: float, t1: float | None = None, *,
              settings: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """완성본 시각 `t0`(또는 범위 `t0~t1`)에 보이는 것을 차례로 돌려준다.

    항목: `{segment, clip, file, src_start, src_end, speed, place, captions, final_start, final_end}`.
    올라간 판(`published/edl.json`)이 있으면 그 판으로 바꾼다(사용자는 유튜브 영상의 시각으로 말한다. 원본 기준
    결과라 지금 판에도 맞다). 지금 `edl.json`과 다르면 호출하는 쪽이 `basis_note`를 출력에 붙인다.
    구간 사이 겹침에 걸리면 두 구간이 모두 나온다. 인트로·아웃트로는 `segment`가 `"intro"`·`"outro"`이고
    clip·원본 초는 None이다. 완성본 길이 밖이면 빈 목록.
    """
    t0 = float(t0)
    t1 = t0 if t1 is None else float(t1)
    if t1 < t0:
        raise LocateError(f"범위의 끝({t1})이 시작({t0})보다 앞입니다")
    edl, tl, files = _load(_ws(ws), settings, published=True)

    pieces: list[tuple[str, float, float, edl_mod.Segment | None]] = []
    if edl.intro:
        pieces.append((INTRO, 0.0, tl.intro_end, None))
    pieces += [(seg.id, s, e, seg) for seg, (s, e) in zip(edl.segments, tl.segments)]
    if edl.outro and tl.outro_start is not None:
        pieces.append((OUTRO, tl.outro_start, tl.total, None))

    out: list[dict[str, Any]] = []
    for name, start, end, seg in pieces:
        lo, hi = max(t0, start), min(t1, end)
        if lo > hi or (lo == hi and t1 > t0):  # 범위는 경계에서 닿기만 한 조각을 빼고, 한 시각은 경계도 넣는다
            continue
        row: dict[str, Any] = {"segment": name, "clip": None, "file": None, "src_start": None, "src_end": None,
                               "speed": None, "place": "", "captions": [],
                               "final_start": _r(lo), "final_end": _r(hi)}
        if seg is not None:
            row.update(clip=seg.clip, file=files.get(seg.clip, ""), speed=float(seg.speed), place=seg.place,
                       src_start=_r(seg.src_at(lo - start)),
                       src_end=_r(min(seg.src_out, seg.src_at(hi - start))),
                       captions=_captions(seg, start, lo, hi))
        out.append(row)
    return out


def to_final(ws: Workspace | str | os.PathLike[str], clip: str, src_t: float, *,
             settings: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """원본 `clip`의 `src_t`초가 완성본에 나오는 모든 시각: `[{segment, t, speed, place}]`(완성본 시각 순)."""
    src_t = float(src_t)
    edl, tl, _ = _load(_ws(ws), settings, published=True)
    out = []
    for seg, (start, _end) in zip(edl.segments, tl.segments):
        if seg.clip == clip and seg.src_in <= src_t <= seg.src_out:
            out.append({"segment": seg.id, "t": _r(start + seg.out_at(src_t)),
                        "speed": float(seg.speed), "place": seg.place})
    return sorted(out, key=lambda r: r["t"])


# ---- 사람이 읽는 표 ----
def format_rows(rows: list[dict[str, Any]]) -> str:
    """구간, 완성본 시각, 원본 파일, 원본 초, 배속, 장소 카드, 그 안의 자막."""
    if not rows:
        return "완성본 길이 밖입니다."
    lines = []
    for r in rows:
        span = fmt_time(r["final_start"]) if r["final_start"] == r["final_end"] else \
            f"{fmt_time(r['final_start'])}-{fmt_time(r['final_end'])}"
        if r["segment"] == INTRO:
            lines.append(f"[인트로] 완성본 {span}")
            continue
        if r["segment"] == OUTRO:
            lines.append(f"[아웃트로] 완성본 {span}")
            continue
        src = f"{r['src_start']:.2f}초" if r["src_start"] == r["src_end"] else \
            f"{r['src_start']:.2f}~{r['src_end']:.2f}초"
        speed = f" ({r['speed']:g}배속)" if r["speed"] and r["speed"] != 1 else ""
        where = " ".join(x for x in (r["clip"], r["file"]) if x)
        lines.append(f"[{r['segment']}] 완성본 {span} → {where} {src}{speed}")
        if r["place"]:
            lines.append(f"    장소: {r['place']}")
        for c in r["captions"]:
            kind = "대사" if c["kind"] == "dialogue" else "자막"
            lines.append(f"    {kind} {fmt_time(c['t'])} (원본 {c['src_t']:.2f}초): {c['text']}")
    return "\n".join(lines)

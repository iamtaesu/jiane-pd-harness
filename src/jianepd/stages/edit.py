"""편집 단계: story를 편집자에게 EDL 초안으로 받아 코드가 규칙 검증·보정해 `edl.json`을 쓴다.

흐름
1. 편집자에게 story 순서(항목마다 글이 뜨는 원본 시각 `text_at`, 자막·말풍선 원문은 주지 않는다)와 작가 인트로
   장면(`intro_moment`, 있을 때만. 규칙도 줄이기에서 그 앞뒤를 지킨다), 순서 항목별 신호 요약, clip 사실(촬영일·D+N·아이 주인공
   비율), 제외 구간, 규칙 값, 목표 길이, (검수 반려 시) 검수 의견을 준다. 검수 되돌림이면 지적 위치(원본
   `clip`·`src_t`)와 덮어쓰기 전 `edl.json`의 지난 편집 목록(`id`·`clip`·`src_in`·`src_out`·`speed`)도 싣고 "지적받은
   곳만 고친다"를 붙인다(지난 목록이 없으면 의견만). `길이`(작가 순서 출력 합·목표 본편 길이·모자란 초)를 싣고,
   모자라면 `늘릴 후보`(작가 순서와 겹치지 않는 점수 높은 창, 목욕·탈의 판정 창·제외 구간은 뺌, 점수 순)도 싣는다.
   편집자는 구간 범위(`clip`·`src_in`·`src_out`)와 배속만 정한다. 전환·D-Day·출력 길이·가림·인트로·아웃트로는
   코드가 정한다.
2. 초안에 story의 자막·말풍선을 clip·원본 시각으로 붙이고(`attach_story_overlays`, 편집자 글 중 작가 글과 같은
   것은 작가 것으로 바꾸고 새로 쓴 글은 남긴다. 옛 초안도 그대로 읽힌다), `edl.fix`로 고치고
   `edl.validate`로 검사한다. 고칠 때 `signals/<clip>.json`의 `per_second` 영상 신호
   (`quality_by_clip`)로 구간 처음·끝의 휙 돌림·흐림·어두움을 깎는다(`edl._trim_bad_edges`).
3. 남은 위반이 있으면 위반 목록과 고친 초안을 붙여 편집자를 **한 번 더** 부르고 다시 고치고 검사한다.
   두 결과 중 위반이 적은 쪽(같으면 나중 것)을 쓴다. 그래도 남은 위반은 `edl.json`의 `violations`에 남긴다
   (길이 부족·날마다 최소 부족처럼 소재가 없어 못 고치는 것). 구간이 하나도 없으면 실패.
4. 가림 트랙(`sensitive/<clip>.json`의 `covers`)을 구간 출력 기준 시각으로 옮겨 `covers`에 채운다
   (편집자 값은 버린다). 트랙마다 스티커 하나(`assets/stickers/*.png`를 돌려 씀).
5. 대사 자막 싱크 검사(`speech_align.caption_sync_report`) 결과를 `sync_notes`에 적는다(경고용, qa가 읽는다).
6. 구간 끝 겹침에 걸린 말풍선·포인트 자막은 구간 끝 늘리기 → 시작 당기기 → 빼기로 처리하고 `overlay_notes`에
   적는다(`extend_overlay_tails`, 뺀 것은 `warnings`에도). 늘리기는 전체 길이 통과 상한까지 남은 여유 안에서만
   한다. `violations`는 모든 뒤처리 뒤 상태로 다시 검사한 값이다.
7. 편집 요청(`편집요청.txt`): 빼기 범위는 규칙의 제외 구간에(편집자 프롬프트의 제외 구간에도 실린다), 넣기
   범위는 꼭 넣을 장면에 더한다(`Rules.add_requests`). 줄마다 결과(반영됨·못 함과 이유)를 `request_notes`에 적는다.
8. 손으로 고친 자막(`caption` 명령, `_jianepd/manual_edits.json`)을 작가 시각 맞추기 뒤에 다시 적용한다
   (`caption_cmd.reapply`). 적용한 수·못 한 글을 `manual_captions`에 적는다.
9. 편집자가 새로 쓴 말풍선·포인트 자막이 부모 호칭 규칙을 어기면 빼고 `warnings`에 적는다(`drop_new_parent_words`,
   기준 사진이 있는 부모만). 작가 글은 story 단계가 이미 확인했고, 손으로 고친 글은 사람이 정한 것이라 보지 않는다.

초안은 `edit/draft_<n>.json`(편집자 원래 답)으로 남긴다. 열쇠(프롬프트·지시문·스키마·backend·모델)와 답은
`edit/answer_<n>.json`에 남겨, 입력이 같으면 부르지 않고 그 답을 다시 쓴다(설정 `[agent] reuse_same_input`, 결과에 `draft_reused`).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .. import agents, caption_cmd, edit_requests, faces, graphics, parent_words, sensitive as sensitive_mod
from .. import speech_align, video_signals
from .. import edl as edl_mod
from .. import proxy as proxy_mod
from ..config import REPO_ROOT, load_settings
from ..workspace import Workspace
from . import story as story_mod
from .plan import StageError, bath_windows, is_excluded, load_json_file, read_json, scene_rows, write_json
from .preview import summarize

ROLE = "editor"
MAX_CALLS = 2  # 첫 초안 + 위반 목록을 붙인 재호출 한 번
STICKERS_DIR = REPO_ROOT / "assets" / "stickers"
TASK = (
    "작가의 story를 편집 목록(EDL) 초안으로 옮겨 줘. 아래 사실·규칙 값은 코드가 잰 값이다. "
    "구간마다 범위(clip·src_in·src_out)와 배속(speed)만 정해. 자막·말풍선은 코드가 작가 시각대로 붙이고, "
    "전환·D-Day·출력 길이·가림도 코드가 정한다."
)
REVIEW_TASK = (
    "검수 되돌림이다. '지난 편집 목록'이 검수가 본 편집이고 '지적 위치'는 지적의 원본 clip·초다. "
    "지적받은 곳만 고치고 나머지 구간은 지난 편집 목록 그대로 둬."
)
RETRY_TASK = (
    "네 초안을 코드가 규칙대로 고쳤는데도 아래 위반이 남았다. 위반부터 고친 EDL 전체를 다시 내 줘. "
    "'코드가 고친 초안'을 바탕으로 하되 story와 사실을 다시 보고 빠진 날·모자란 길이를 채워."
)

Caller = Callable[..., dict[str, Any]]


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def sticker_names(folder: Path = STICKERS_DIR) -> list[str]:
    return sorted(p.name for p in Path(folder).glob("*.png")) if Path(folder).is_dir() else []


# ---- 사용자가 지정한 가림 ----
COVER_FILE = "가림.txt"  # 주차 폴더. 편집본을 보고 사용자가 요청한 장면만 원본 기준으로 적는다
# 위치 이름 → (가로 가운데, 위쪽, 크기) 화면 높이 비율(상자는 화면 높이 기준 정사각형). bottom: 정중앙 아래(55%부터
# 높이 50%. 더 아래에서 시작하면 대상이 몸을 기울일 때 가림 위로 벗어난다). top·center·left·right는 같은 크기로 위쪽·가운데·왼쪽·오른쪽
COVER_PRESETS: dict[str, tuple[float, float, float]] = {
    "bottom": (0.5, 0.55, 0.50),
    "top": (0.5, 0.0, 0.50),
    "center": (0.5, 0.25, 0.50),
    "left": (0.25, 0.25, 0.50),
    "right": (0.75, 0.25, 0.50),
}
DEFAULT_COVER_PLACE = "bottom"
DEFAULT_COVER_STICKER = "bear.png"
COVER_MODES = ("pixel", "blur")  # 스티커 대신 그 영역을 픽셀화·흐림(render가 필터로 만든다)
MIN_STICKER_COVERAGE = 0.9  # 상자를 이만큼 못 덮는 스티커(별·리본 등)는 bear로 바꾼다


def parse_cover_place(text: str) -> str | None:
    """위치 글을 정규화한다: 프리셋 이름 또는 직접 상자 `x,y,w,h`(화면 비율 0~1). 모르면 None."""
    s = str(text).strip().lower()
    if s in COVER_PRESETS:
        return s
    parts = s.split(",")
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (float(v) for v in parts)
    except ValueError:
        return None
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1 and x + w <= 1 + 1e-6 and y + h <= 1 + 1e-6):
        return None
    return ",".join(f"{v:g}" for v in (x, y, w, h))


def cover_box(place: str, width: int, height: int) -> dict[str, float]:
    """위치(`parse_cover_place` 결과)의 상자 `{x, y, w, h}`(화면 비율)."""
    if place in COVER_PRESETS:
        cx, top, size = COVER_PRESETS[place]
        w = size * height / max(1, width)
        return {"x": _r(cx - w / 2), "y": _r(top), "w": _r(w), "h": _r(size)}
    x, y, w, h = (float(v) for v in place.split(","))
    return {"x": _r(x), "y": _r(y), "w": _r(w), "h": _r(h)}


def parse_cover_file(text: str, manifest: Mapping[str, Any], size: tuple[int, int] = (1920, 1080)
                     ) -> tuple[list[dict[str, Any]], list[str]]:
    """`가림.txt`의 줄 `<clip 또는 원본 파일 이름> <시작>-<끝|end> [스티커 이름|pixel|blur] [위치]`를 읽는다.
    `#` 뒤는 주석.

    시작·끝은 원본 초(`끝`을 `end`로 쓰면 원본 끝). 스티커는 `assets/stickers` 이름(기본 bear), `pixel`·`blur`면
    그 영역을 픽셀화·흐림. 위치는 `COVER_PRESETS`(기본 bottom) 또는 직접 상자 `x,y,w,h`(화면 비율). 세 번째 칸이
    위치면 스티커를 생략한 것으로 본다. 줄마다 독립된 가림이다(`track` = 줄 번호, 같은 clip에 두 범위를 적으면
    그 사이까지 가려졌다). 모르는 스티커는 bear, 모르는 위치는 bottom으로 쓰고, 상자(`size` 화면 기준)의 90% 미만을
    덮는 스티커는 bear로 바꾼다. 모두 경고에 남긴다.
    범위 줄 바로 아래에 들여쓴 상자 줄 `@<원본 초> x,y,w,h`(화면 비율)를 여러 개 적으면 그 줄은 고정 위치 대신
    이 상자들을 따라간다(`boxes`, `track_items`가 메운다). 범위 줄 바로 아래가 아닌 상자 줄(빈 줄이 끼었거나 바로 위
    범위 줄을 못 읽음)과 못 읽은 상자 줄은 경고에 남기고 뺀다.
    돌려주는 값: (`[{clip, start, end, sticker, place, track[, boxes]}]`, 경고).
    """
    clips = {c["id"]: c for c in manifest.get("clips", [])}
    by_name = {Path(str(c.get("path", ""))).name.lower(): c["id"] for c in clips.values()}
    by_name.update({Path(str(c.get("path", ""))).stem.lower(): c["id"] for c in clips.values()})
    known = {Path(n).stem.lower(): n for n in sticker_names()}
    width, height = size
    out, warns = [], []
    owner: dict[str, Any] | None = None  # 상자 줄을 붙일 바로 위 범위 줄(못 읽었거나 빈 줄이 끼면 None)
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            if not raw.strip():
                owner = None  # 빈 줄이 끼면 바로 아래가 아니다(주석만 있는 줄은 건너뛴다)
            continue
        if line.startswith("@"):
            box = parse_box_line(line) if raw[:1].isspace() else None
            if box is None:
                warns.append(f"가림.txt {n}줄 상자를 읽지 못함(들여쓴 '@<원본 초> x,y,w,h'): {raw.strip()}")
            elif owner is None:
                warns.append(f"가림.txt {n}줄 상자가 범위 줄 바로 아래가 아니라 뺌: {raw.strip()}")
            else:
                owner.setdefault("boxes", []).append(box)
            continue
        owner = None
        parts = line.split()
        cid = parts[0] if parts[0] in clips else by_name.get(parts[0].lower())
        if cid is None or len(parts) < 2 or "-" not in parts[1]:
            warns.append(f"가림.txt {n}줄을 읽지 못함: {raw.strip()}")
            continue
        a, b = parts[1].split("-", 1)
        dur = float(clips[cid].get("duration_s") or 0)
        try:
            start = float(a or 0)
            end = dur if b.strip().lower() in ("", "end", "끝") else float(b)
        except ValueError:
            warns.append(f"가림.txt {n}줄 시각을 읽지 못함: {raw.strip()}")
            continue
        rest = parts[2:]
        if rest and rest[0].lower() not in COVER_MODES and Path(rest[0]).stem.lower() not in known \
                and parse_cover_place(rest[0]) is not None:
            rest = [DEFAULT_COVER_STICKER, *rest]  # 스티커를 생략하고 위치만 적었다
        place_text = rest[1] if len(rest) > 1 else DEFAULT_COVER_PLACE
        place = parse_cover_place(place_text)
        if place is None:
            warns.append(f"가림.txt {n}줄 위치 {place_text}를 몰라 {DEFAULT_COVER_PLACE}로 씀")
            place = DEFAULT_COVER_PLACE
        name = rest[0] if rest else DEFAULT_COVER_STICKER
        if name.lower() in COVER_MODES:
            sticker = name.lower()
        elif Path(name).stem.lower() in known:
            sticker = known[Path(name).stem.lower()]
        else:
            warns.append(f"가림.txt {n}줄 스티커 {name}를 몰라 {Path(DEFAULT_COVER_STICKER).stem}로 씀")
            sticker = DEFAULT_COVER_STICKER
        if sticker not in COVER_MODES and sticker != DEFAULT_COVER_STICKER and known:
            box = cover_box(place, width, height)
            bw, bh = max(2, round(box["w"] * width)), max(2, round(box["h"] * height))
            cov = graphics.sticker_coverage(sticker, bw, bh)
            if cov < MIN_STICKER_COVERAGE:
                warns.append(f"가림.txt {n}줄 스티커 {Path(sticker).stem}는 상자의 {cov:.0%}만 덮어 "
                             f"{Path(DEFAULT_COVER_STICKER).stem}로 바꿈")
                sticker = DEFAULT_COVER_STICKER
        if end > start:
            owner = {"clip": cid, "start": start, "end": end, "sticker": sticker, "place": place, "track": n}
            out.append(owner)
        else:
            warns.append(f"가림.txt {n}줄 끝이 시작보다 앞이라 뺌: {raw.strip()}")
    return out, warns


def _parse_seconds(text: str) -> float | None:
    """원본 초: 소수 초 또는 `M:SS`·`H:MM:SS`."""
    try:
        parts = [float(v) for v in str(text).strip().split(":")]
    except ValueError:
        return None
    if not 1 <= len(parts) <= 3 or any(v < 0 for v in parts):
        return None
    sec = 0.0
    for v in parts:
        sec = sec * 60 + v
    return sec


def parse_box_line(text: str) -> dict[str, float] | None:
    """상자 줄 `@<원본 초> x,y,w,h`(화면 비율 0~1)을 `{t, x, y, w, h}`로. 못 읽으면 None."""
    s = str(text).split("#", 1)[0].strip()
    if not s.startswith("@"):
        return None
    parts = s[1:].split()
    if len(parts) != 2:
        return None
    t = _parse_seconds(parts[0])
    place = parse_cover_place(parts[1])
    if t is None or place is None or place in COVER_PRESETS:
        return None
    x, y, w, h = (float(v) for v in place.split(","))
    return {"t": _r(t), "x": x, "y": y, "w": w, "h": h}


def track_items(ws: Workspace, items: Sequence[dict[str, Any]]) -> Sequence[dict[str, Any]]:
    """상자를 적은 줄(`boxes`)마다 분석용 사본에서 따라간 상자 `path`(`track.fill`, 0.2초 간격)를 채운다.
    사본이 없으면 `track.fill`이 상자를 직선으로 잇는다."""
    from .. import track

    for it in items:
        if it.get("boxes"):
            it["path"] = track.fill(ws.proxy(it["clip"]), it["boxes"], float(it["start"]), float(it["end"]))
    return items


def apply_manual_covers(edl: edl_mod.EDL, items: Sequence[Mapping[str, Any]], width: int, height: int) -> edl_mod.EDL:
    """지정한 원본 구간과 겹치는 구간에 가림을 넣는다. 줄마다 `track`(줄 번호)을 달아 렌더가 줄별로 따로 켜고 끈다.
    따라간 상자(`path`, `track_items`)가 있으면 겹친 범위 안의 점들과 양 끝 보간 점을, 없으면 고정 위치 상자의
    시작·끝 두 점을 넣는다(렌더가 점 사이를 보간한다. 스티커·픽셀화·흐림 모두)."""
    for seg in edl.segments:
        for k, it in enumerate(items):
            if it["clip"] != seg.clip:
                continue
            lo, hi = max(float(it["start"]), seg.src_in), min(float(it["end"]), seg.src_out)
            if hi <= lo:
                continue
            track = it.get("track", k + 1)
            path = it.get("path") or []
            if path:
                pts = {_r(lo): _interp(path, lo) or path[0], _r(hi): _interp(path, hi) or path[-1]}
                pts.update({_r(float(p["t"])): p for p in path if lo < float(p["t"]) < hi})
                for t in sorted(pts):
                    box = {key: _r(float(pts[t][key])) for key in ("x", "y", "w", "h")}
                    seg.covers.append(edl_mod.Cover(t=_r(seg.out_at(t)), sticker=it["sticker"],
                                                    track=track, **box))
                continue
            box = cover_box(it.get("place") or DEFAULT_COVER_PLACE, width, height)
            for t in (seg.out_at(lo), seg.out_at(hi)):
                seg.covers.append(edl_mod.Cover(t=_r(t), sticker=it["sticker"], track=track, **box))
    return edl


def reapply_manual_covers(ws: Workspace, settings: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """지금 `edl.json`에 `가림.txt`의 가림만 다시 적용한다(`cover --apply`). 편집자를 부르지 않아 구간·자막은
    그대로다. 줄에서 온 가림(`track` 있음)을 지우고 새로 넣으며, 자동 가림(`track` 없음)은 둔다. `cover_notes`도
    새로 쓴다. `edl.json`이 없으면(아직 편집 전) None."""
    if not ws.edl.is_file():
        return None
    settings = load_settings() if settings is None else settings
    raw = read_json(ws.edl)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    model = edl_mod.EDL.model_validate({k: v for k, v in raw.items() if k in edl_mod.EDL.model_fields})
    for seg in model.segments:
        seg.covers = [c for c in seg.covers if c.track is None]
    width, height = graphics.output_size(settings)
    cover_file = ws.input_dir / COVER_FILE
    notes: list[str] = []
    if cover_file.is_file():
        items, notes = parse_cover_file(cover_file.read_text(encoding="utf-8-sig"), manifest, (width, height))
        apply_manual_covers(model, track_items(ws, items), width, height)
    raw["segments"] = model.to_json_dict()["segments"]
    raw["cover_notes"] = notes
    write_json(ws.edl, raw)
    return raw


# ---- 입력 ----
def load_sensitive(ws: Workspace, manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """clip별 sensitive 결과(없으면 빈 값). 프리뷰 단계가 `covers`·`exclude`를 채워 둔다."""
    out = {}
    for c in manifest.get("clips", []):
        path = ws.sensitive(c["id"])
        data = read_json(path) if path.is_file() else {}
        out[c["id"]] = {"covers": data.get("covers", data.get("tracks", [])) or [], "exclude": data.get("exclude", []) or []}
    return out


def item_facts(ws: Workspace, story: Mapping[str, Any], manifest: Mapping[str, Any], rules: edl_mod.Rules) -> list[dict[str, Any]]:
    """story 순서 항목마다 신호 요약과 아이 주인공 비율."""
    clips = {c["id"]: c for c in manifest.get("clips", [])}
    signals: dict[str, Any] = {}
    out = []
    for item in story.get("order", []):
        cid = item["clip"]
        if cid not in signals:
            signals[cid] = load_json_file(ws.signals(cid), f"signals/{cid}.json", "signals")
        s, e = float(item["start"]), float(item["end"])
        sig = summarize(signals[cid], s, e)
        probe = edl_mod.Segment(id="probe", clip=cid, src_in=s, src_out=max(e, s + 1e-3))
        ratio = edl_mod.child_ratio(probe, rules)
        out.append({
            "clip": cid, "start": _r(s), "end": _r(e), "role": item.get("role"),
            "caption_mode": item.get("caption_mode"),
            "child_ratio": None if ratio is None else round(ratio, 3),
            "d_plus": clips.get(cid, {}).get("d_plus"),
            "score": edl_mod.scene_score(probe, rules),
            "scene_cuts_at": [t for t in signals[cid].get("scene_cuts", []) if s <= float(t) < e],
            **{k: sig[k] for k in ("speech_ratio", "transit_ratio", "pan", "motion", "blur", "laughter_max", "utterances")},
        })
    return out


def speech_by_clip(ws: Workspace, story: Mapping[str, Any],
                   notes: list[str] | None = None) -> dict[str, list[tuple[float, float]]]:
    """story에 쓴 clip마다 말 구간(말하는 중에 자르지 않기, `edl._keep_speech`): `speech_align.spans_for`의 말소리
    구간을 0.3초 이하 쉼에서 이은 것(`edl.join_spans`). 받아쓰기 발화 구간은 실제 말보다 길어 쓰지 않는다.
    말소리 구간을 못 구한 clip은 발화 구간으로 대신하고 `notes`에 남긴다. signals가 없는 clip은 뺀다."""
    cids = sorted({str(item["clip"]) for item in story.get("order", [])})
    spans = speech_align.spans_by_clip(ws, [c for c in cids if ws.signals(c).is_file()], notes)
    return {cid: edl_mod.join_spans(s) for cid, s in spans.items()}


QUALITY_KEYS = ("blur", "brightness", "motion", "pan")


def quality_by_clip(ws: Workspace, story: Mapping[str, Any]) -> dict[str, list[dict[str, float]]]:
    """story에 쓴 clip마다 초 신호 `[{t, blur, brightness, motion, pan}]`(컷 끝 다듬기, `edl._trim_bad_edges`).
    `signals/<clip>.json`의 `per_second`에서 영상 값이 다 있는 초만 읽는다. signals가 없거나 영상 값이 없는 clip은
    뺀다(그 clip은 다듬지 않는다)."""
    out: dict[str, list[dict[str, float]]] = {}
    for cid in sorted({str(item["clip"]) for item in story.get("order", [])}):
        path = ws.signals(cid)
        if not path.is_file():
            continue
        try:
            rows = read_json(path).get("per_second") or []
        except (OSError, ValueError, AttributeError):
            continue
        keep = []
        for p in rows:
            if not isinstance(p, Mapping) or p.get("t") is None or any(p.get(k) is None for k in QUALITY_KEYS):
                continue
            try:
                keep.append({"t": float(p["t"]), **{k: float(p[k]) for k in QUALITY_KEYS}})
            except (TypeError, ValueError):
                continue
        if keep:
            out[cid] = keep
    return out


def rules_facts(rules: edl_mod.Rules, settings: Mapping[str, Any]) -> dict[str, Any]:
    edit = dict(settings.get("edit") or {})
    return {
        "max_cut_s": rules.max_cut_s, "max_take_s": rules.max_take_s, "transition_s": rules.transition_s,
        "day_transition_s": rules.day_transition_s,
        "transit_speed": edl_mod.transit_speed(settings),  # 이동 배속을 껐으면(`transit_speedup = false`) 1
        "target_s": rules.target_s, "tolerance_s": rules.tolerance_s,
        # 통과 기준 [하한, 상한](설정 target_min_s·target_max_s. 짧음 주는 하한이 목표 − 허용치)
        "allowed_total_s": list(rules.accept_bounds() or ()),
        "target_min_s": rules.min_s, "target_max_s": rules.max_s,
        "must_moments": [{"clip": c, "start": a, "end": b, "priority": p, "why": w}
                         for c, items in sorted(rules.must_moments.items()) for a, b, p, w in items],
        "intro_s": rules.intro_s, "outro_s": rules.outro_s, "outro_xfade_s": rules.outro_xfade_s,
        "day_min_s": rules.day_min_s, "day_min_dates": sorted(rules.day_min_dates),
        # 지시문에 숫자를 적지 않고 이름으로 부르는 코드 값
        "split_skip_s": edl_mod.SPLIT_SKIP_S, "min_visible_s": rules.min_visible_s,
        "speech_extend_s": edl_mod.SPEECH_EXTEND_S,
        # 같은 장면 안의 동적 배속: 속도 변화 길이와 배속이 다른 이웃을 잇는 원본 틈
        "ramp_s": edl_mod.RAMP_S, "speed_fill_gap_s": edl_mod.SPEED_FILL_GAP_S,
    }


# ---- 길이와 늘릴 후보 ----
FILL_MIN_SCORE = 6.0  # 늘릴 후보로 줄 창의 최소 하이라이트 점수
FILL_MAX = 30  # 늘릴 후보 수 상한(점수 순)
FILL_NEXT_TO_S = 5.0  # 창과 순서 항목 사이 원본 틈이 이 안이면 그 항목의 바로 앞뒤 창으로 본다


def story_out_s(story: Mapping[str, Any], settings: Mapping[str, Any]) -> float:
    """작가 순서의 출력 길이 합(이동 연결 `connector`는 이동 배속 반영, 배속을 껐으면 1배속. 구간 사이 겹침은
    빼지 않는다)."""
    speed = edl_mod.transit_speed(settings)
    total = 0.0
    for item in story.get("order") or []:
        a, b = float(item["start"]), float(item["end"])
        if b > a:
            probe = edl_mod.Segment(id="probe", clip=str(item["clip"]), src_in=a, src_out=b,
                                    speed=speed if item.get("role") == "connector" else 1.0)
            total += probe.computed_out
    return _r(total)


def length_facts(story: Mapping[str, Any], rules: edl_mod.Rules, settings: Mapping[str, Any]) -> dict[str, Any] | None:
    """편집자 프롬프트의 `길이`: 작가 순서 출력 합, 목표 본편 길이(목표 − 인트로 − 아웃트로 + 아웃트로 겹침,
    `plan.body_s`와 같은 계산), 모자란 초(넘치면 0). 목표가 없으면 None."""
    if rules.target_s is None:
        return None
    body = _r(max(0.0, rules.target_s - rules.intro_s - rules.outro_s + rules.outro_xfade_s))
    have = story_out_s(story, settings)
    return {"story_out_s": have, "body_target_s": body, "missing_s": _r(max(0.0, body - have))}


def _overlaps(ranges: Sequence[tuple[float, float]], a: float, b: float) -> bool:
    return any(s < b - 1e-6 and a < e - 1e-6 for s, e in ranges)


def fill_candidates(scenes: Any, story: Mapping[str, Any], rules: edl_mod.Rules,
                    manifest: Mapping[str, Any] | None = None, limit: int = FILL_MAX,
                    min_score: float = FILL_MIN_SCORE) -> list[dict[str, Any]]:
    """길이를 채울 늘릴 후보: `scenes.json` 창 가운데 점수 `min_score` 이상이고 작가 순서와 겹치지 않는 것을 점수 순
    (같으면 촬영 순·원본 시각 순)으로 `limit`개까지 `[{clip, start, end, highlight, summary[, next_to]}]`.

    목욕·탈의 판정 창(`plan.bath_windows`)과 겹치는 창, 제외 판정 창, 제외 구간(`rules.exclude`, 편집 요청 빼기
    포함)과 겹치는 창, manifest에 없는 clip의 창은 뺀다. 순서 항목 바로 앞뒤(원본 틈 `FILL_NEXT_TO_S`초 안)의 창은
    그 항목 범위를 `next_to`(`[[start, end], ...]`)로 붙인다."""
    order: dict[str, list[tuple[float, float]]] = {}
    for item in story.get("order") or []:
        order.setdefault(str(item["clip"]), []).append((float(item["start"]), float(item["end"])))
    bath = bath_windows(scenes)
    rank = {c["id"]: (str(c.get("captured_at", "")), i) for i, c in enumerate((manifest or {}).get("clips", []))}
    out = []
    for w in scene_rows(scenes or {}):
        cid = str(w["clip"])
        a, b = float(w["start"]), float(w["end"])
        hl = float(w.get("highlight", 0) or 0)
        if hl < min_score or b <= a or is_excluded(w) or w.get("bath_or_undressed"):
            continue
        if (manifest is not None and cid not in rank) or _overlaps(order.get(cid, []), a, b) \
                or _overlaps(bath.get(cid, []), a, b) or _overlaps(rules.exclude.get(cid, []), a, b):
            continue
        row: dict[str, Any] = {"clip": cid, "start": _r(a), "end": _r(b), "highlight": hl,
                               "summary": str(w.get("summary") or "")}
        near = [[_r(s), _r(e)] for s, e in sorted(order.get(cid, []))
                if -1e-6 <= a - e <= FILL_NEXT_TO_S or -1e-6 <= s - b <= FILL_NEXT_TO_S]
        if near:
            row["next_to"] = near
        out.append(row)
    out.sort(key=lambda r: (-r["highlight"], rank.get(r["clip"], ("", 0)), r["clip"], r["start"]))
    return out[:limit]


PREVIOUS_KEYS = ("id", "clip", "src_in", "src_out", "speed")


def previous_segments(edl_raw: Any) -> list[dict[str, Any]]:
    """지난 `edl.json`(검수가 본 편집)의 구간 요약 `[{id, clip, src_in, src_out, speed}]`. 못 읽으면 빈 목록."""
    segs = edl_raw.get("segments") if isinstance(edl_raw, Mapping) else None
    out = []
    for s in segs if isinstance(segs, list) else []:
        if isinstance(s, Mapping) and all(s.get(k) is not None for k in ("id", "clip", "src_in", "src_out")):
            out.append({**{k: s[k] for k in PREVIOUS_KEYS[:4]}, "speed": s.get("speed") or 1.0})
    return out


def load_previous_segments(ws: Workspace) -> list[dict[str, Any]]:
    """덮어쓰기 전의 `edl.json` 구간 요약. 없거나 못 읽으면 빈 목록(그러면 검수 의견만 준다)."""
    if not ws.edl.is_file():
        return []
    try:
        return previous_segments(read_json(ws.edl))
    except (OSError, ValueError):
        return []


def located_issues(review: Any) -> list[dict[str, Any]]:
    """검수 의견(`qa.feedback`)의 검수자 지적 중 원본 위치(`clip`·`src_t`)가 붙은 것만 `[{segment, clip, src_t, ...}]`."""
    issues = review.get("검수자 지적") if isinstance(review, Mapping) else None
    out = []
    for i in issues if isinstance(issues, list) else []:
        if isinstance(i, Mapping) and i.get("clip") is not None and i.get("src_t") is not None:
            out.append({k: i[k] for k in ("segment", "clip", "src_t", "kind", "detail", "fix") if k in i})
    return out


def build_prompt(story: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any],
                 rules: edl_mod.Rules, settings: Mapping[str, Any], review: Any = None,
                 previous: Sequence[Mapping[str, Any]] = (), scenes: Any = None) -> str:
    """편집자 프롬프트. 검수 되돌림(`review`)이면 의견 뒤에 지적 위치(원본 기준)와 지난 편집 목록(`previous`)을
    싣고 "지적받은 곳만 고친다"를 붙인다. 첫 편집(의견 없음)은 그대로다.

    목표 길이가 있으면 `길이`(`length_facts`)를 싣고, 모자라면 `늘릴 후보`(`fill_candidates`, `scenes`가 있을 때)도
    싣는다. 길이가 충분하면 후보는 싣지 않는다."""
    clips = [{"clip": c["id"], "date": c["date"], "captured_at": c.get("captured_at"), "duration_s": c.get("duration_s"),
              "d_plus": c.get("d_plus")} for c in manifest.get("clips", [])]
    body: dict[str, Any] = {}
    task = TASK
    if review:
        body["검수 의견(먼저 반영)"] = review
        located = located_issues(review)
        if located:
            body["지적 위치(원본 초)"] = located
        if previous:
            body["지난 편집 목록(검수가 본 것)"] = [dict(p) for p in previous]
            task = TASK + " " + REVIEW_TASK
    body.update({
        "story": story_for_prompt(story),
        "순서 항목별 사실": list(facts),
        "clip 목록(촬영 순)": clips,
        "제외 구간(원본 초)": {cid: rng for cid, rng in rules.exclude.items() if rng},
        "규칙 값": rules_facts(rules, settings),
    })
    length = length_facts(story, rules, settings)
    if length is not None:
        body["길이(초, 순서 합·목표 본편·모자란 초)"] = length
        if length["missing_s"] > 0 and scenes is not None:
            fill = fill_candidates(scenes, story, rules, manifest)
            if fill:
                body["늘릴 후보(순서 밖, 점수 순)"] = fill
    return agents.compose_prompt(task, body)


def story_for_prompt(story: Mapping[str, Any]) -> dict[str, Any]:
    """편집자에게 줄 story: 순서(`story_order_for_prompt`)와 작가 인트로 장면 `intro_moment`(`{clip, t}`, 있을 때만.
    코드가 줄이기에서 그 앞뒤를 지킨다)."""
    out: dict[str, Any] = {"order": story_order_for_prompt(story)}
    point = edl_mod.intro_point(story)
    if point is not None:
        out["intro_moment"] = {"clip": point[0], "t": point[1]}
    return out


def story_order_for_prompt(story: Mapping[str, Any]) -> list[dict[str, Any]]:
    """편집자에게 줄 story 순서: 항목마다 그 범위에 글(자막·말풍선)이 뜨는 원본 시각 `text_at`(원문은 주지 않는다).
    편집자는 경계를 글이 다 보이게 잡기만 하면 된다(글은 `attach_story_overlays`가 붙인다)."""
    texts = [(str(it.get("clip")), float(it["t"])) for key in ("captions", "bubbles")
             for it in story.get(key) or [] if isinstance(it, Mapping) and it.get("t") is not None]
    out = []
    for item in story.get("order") or []:
        a, b = float(item["start"]), float(item["end"])
        at = sorted({_r(t) for c, t in texts if c == item["clip"] and a - 1e-3 <= t <= b + 1e-3})
        out.append({**item, "text_at": at})
    return out


def length_moment_drops(dropped: Any) -> list[dict[str, Any]]:
    """`dropped`에서 길이 상한 때문에 뺀 순간 기록(`kind: moment`)만 고른다."""
    return [dict(d) for d in (dropped if isinstance(dropped, list) else [])
            if isinstance(d, Mapping) and d.get("kind") == "moment" and d.get("reason") == edl_mod.DROP_MOMENT_LENGTH]


def previous_length_moments(ws: Workspace) -> list[dict[str, Any]]:
    """지난 `edl.json`의 길이 때문에 뺀 순간 기록. 파일이 없거나 읽지 못하면 빈 목록."""
    if not ws.edl.is_file():
        return []
    try:
        data = read_json(ws.edl)
    except (OSError, ValueError):
        return []
    return length_moment_drops(data.get("dropped") if isinstance(data, Mapping) else None)


RETRY_KEYS = (*PREVIOUS_KEYS, "out_duration")


def build_retry_prompt(base: str, violations: Sequence[edl_mod.Violation], fixed: edl_mod.EDL) -> str:
    """위반 재호출 프롬프트. 코드가 고친 초안은 구간 범위·배속·출력 길이와 전체 길이만 싣는다(글·전환은 코드 몫)."""
    draft = {"segments": [{k: getattr(seg, k) for k in RETRY_KEYS} for seg in fixed.segments], "total_s": fixed.total_s}
    extra = agents.compose_prompt(RETRY_TASK, {
        "남은 위반": [v.to_dict() for v in violations],
        "코드가 고친 초안": draft,
    })
    return extra + "\n" + base


# ---- 가림 ----
def _interp(track: Sequence[Mapping[str, Any]], t: float) -> dict[str, float] | None:
    """트랙 범위 안의 시각 t 상자(선형 보간). 범위 밖이면 None."""
    if not track or t < float(track[0]["t"]) - 1e-6 or t > float(track[-1]["t"]) + 1e-6:
        return None
    for a, b in zip(track, track[1:]):
        ta, tb = float(a["t"]), float(b["t"])
        if ta - 1e-6 <= t <= tb + 1e-6:
            k = 0.0 if tb - ta <= 1e-9 else (t - ta) / (tb - ta)
            return {key: float(a[key]) + (float(b[key]) - float(a[key])) * k for key in ("x", "y", "w", "h")}
    p = track[0]
    return {key: float(p[key]) for key in ("x", "y", "w", "h")}


def segment_covers(seg: edl_mod.Segment, tracks: Sequence[Sequence[Mapping[str, Any]]],
                   stickers: Sequence[str]) -> list[edl_mod.Cover]:
    """구간 원본 범위에 걸치는 가림 트랙 점을 출력 기준 시각으로. 구간 경계는 보간한 점을 더한다."""
    out: list[edl_mod.Cover] = []
    for k, track in enumerate(tracks):
        track = sorted(track, key=lambda p: float(p["t"]))
        if not track or float(track[-1]["t"]) < seg.src_in or float(track[0]["t"]) > seg.src_out:
            continue
        sticker = stickers[k % len(stickers)] if stickers else ""
        pts: dict[float, dict[str, float]] = {}
        for edge in (seg.src_in, seg.src_out):
            box = _interp(track, edge)
            if box is not None:
                pts[_r(edge)] = box
        for p in track:
            t = float(p["t"])
            if seg.src_in - 1e-6 <= t <= seg.src_out + 1e-6:
                pts[_r(t)] = {key: float(p[key]) for key in ("x", "y", "w", "h")}
        for t in sorted(pts):
            box = pts[t]
            out.append(edl_mod.Cover(t=_r(max(0.0, seg.out_at(t))), sticker=sticker,
                                     **{key: _r(v) for key, v in box.items()}))
    return out


def apply_covers(edl: edl_mod.EDL, sensitive: Mapping[str, Mapping[str, Any]], stickers: Sequence[str]) -> edl_mod.EDL:
    for seg in edl.segments:
        seg.covers = segment_covers(seg, (sensitive.get(seg.clip) or {}).get("covers", []), stickers)
    return edl


STORY_KINDS = (("caption", "captions"), ("bubble", "bubbles"))  # (종류, story·구간의 칸 이름)
DROP_NO_SEGMENT = "작가 시각을 담는 편집 구간이 없음"


def _story_item(kind: str, seg: edl_mod.Segment, it: Mapping[str, Any]) -> edl_mod.Caption | edl_mod.Bubble:
    """작가 항목(원본 시각) → 구간 출력 기준 자막·말풍선(`seg.out_at`). 말한 길이 `dur`는 구간 출력 초로 바꾼다."""
    src = float(it["t"])
    t = _r(max(0.0, seg.out_at(src)))
    who = it.get("who") if it.get("who") in ("child", "adult") else None
    if kind == "caption":
        d = it.get("dur")
        dur = None if d is None else _r(seg.out_at(src + float(d)) - seg.out_at(src))
        cap_kind = it.get("kind") if it.get("kind") in ("point", "dialogue") else "point"
        return edl_mod.Caption(t=t, text=str(it["text"]), kind=cap_kind, dur=dur,
                               who=who if cap_kind == "dialogue" else None)
    anchor = it.get("anchor")
    return edl_mod.Bubble(t=t, text=str(it["text"]), anchor=int(anchor) if anchor in range(1, 10) else 5,
                          sfx=str(it.get("sfx") or ""), who=who or "child")


def attach_story_overlays(edl: edl_mod.EDL | Mapping[str, Any], story: Mapping[str, Any]) -> edl_mod.EDL:
    """story의 자막·말풍선을 clip과 원본 시각으로 편집자 초안 구간에 붙인다(`fix` 앞).

    편집자는 구간 범위와 배속만 낸다. 작가 항목마다 같은 clip에서 그 원본 시각을 담는 첫 구간에
    `seg.out_at(원본 시각)`으로 넣는다(경계 기준은 `sync_story_times`와 같다: 끝 0.3초 안은 구간 밖). 옛 초안처럼
    편집자가 글을 옮겨 적었으면 작가 글과 같은 (종류·clip·글)은 버리고 작가 것으로 바꾸고, 편집자가 새로 쓴 글은
    그대로 둔다(`drop_new_parent_words`가 본다). 어느 구간에도 들지 않는 작가 글은 `dropped`에 남긴다."""
    model = edl_mod.as_edl(edl)
    written = {(kind, str(it["clip"]), str(it["text"]).strip())
               for kind, key in STORY_KINDS for it in story.get(key) or []}
    for seg in model.segments:
        for kind, attr in STORY_KINDS:
            setattr(seg, attr, [it for it in getattr(seg, attr) if (kind, seg.clip, it.text.strip()) not in written])
    for kind, key in STORY_KINDS:
        for it in story.get(key) or []:
            src = float(it["t"])
            home = next((seg for seg in model.segments if seg.clip == it["clip"]
                         and seg.src_in - 1e-3 <= src < seg.src_out - 0.3), None)
            if home is None:
                model.dropped.append({"kind": kind, "segment": None, "clip": it["clip"], "text": str(it["text"]),
                                      "src_t": _r(src), "reason": DROP_NO_SEGMENT})
                continue
            getattr(home, key).append(_story_item(kind, home, it))
    for seg in model.segments:
        for _kind, attr in STORY_KINDS:
            getattr(seg, attr).sort(key=lambda x: float(x.t))
    return model


def sync_story_times(edl: edl_mod.EDL, story: Mapping[str, Any]) -> list[str]:
    """자막·말풍선 시각을 작가 원본 시각(`story`, clip 기준)에서 다시 계산한다.

    편집자가 구간 기준 시각을 잘못 옮겨 대사 자막이 말보다 크게 먼저 뜰 수 있다.
    같은 clip·글자의 작가 항목을 찾아 `seg.out_at(원본 시각)`으로 고치고, 그 시각이 구간 밖이면 뺀다.
    작가 답에 없는 글자(편집자가 새로 쓴 것)는 그대로 둔다. 자막의 말한 길이 `dur`(선택 칸)도 그 작가
    항목의 값으로 옮긴다(작가 항목에 없으면 비운다). 말풍선의 말하는 사람 `who`와 대사 자막을 말한 사람
    `who`(아이 대사 스타일을 고른다)도 작가 항목에서 옮긴다.
    """
    notes: list[str] = []
    times: dict[tuple[str, str, str], list[float]] = {}
    durs: dict[tuple[str, str, str, float], float | None] = {}
    whos: dict[tuple[str, str, str, float], str] = {}
    for kind, items in (("caption", story.get("captions") or []), ("bubble", story.get("bubbles") or [])):
        for it in items:
            key = (kind, it["clip"], str(it["text"]).strip())
            times.setdefault(key, []).append(float(it["t"]))
            d = it.get("dur")
            durs.setdefault((*key, float(it["t"])), None if d is None else float(d))
            if it.get("who") in ("child", "adult"):
                whos.setdefault((*key, float(it["t"])), str(it["who"]))
    for seg in edl.segments:
        for kind, attr in (("caption", "captions"), ("bubble", "bubbles")):
            kept = []
            for it in getattr(seg, attr):
                cands = times.get((kind, seg.clip, it.text.strip()))
                if not cands:
                    kept.append(it)
                    continue
                guess = seg.src_at(float(it.t))
                src = min(cands, key=lambda s: abs(s - guess))
                if not (seg.src_in - 1e-3 <= src < seg.src_out - 0.3):
                    notes.append(f"{seg.id} {it.text}: 작가 시각 {src}초가 구간 밖이라 뺌")
                    continue
                new = _r(seg.out_at(src))
                if abs(new - float(it.t)) > 0.05:
                    notes.append(f"{seg.id} {it.text}: {it.t}→{new}초(작가 시각에 맞춤)")
                    it.t = new
                if kind == "caption":
                    d = durs.get((kind, seg.clip, it.text.strip(), src))
                    it.dur = None if d is None else _r(seg.out_at(src + d) - seg.out_at(src))  # 원본 초 → 구간 출력 초
                    if it.kind == "dialogue":  # 대사를 말한 사람(선택 칸): 모르면 비운다(흰 대사 스타일)
                        it.who = whos.get((kind, seg.clip, it.text.strip(), src))  # type: ignore[assignment]
                else:  # 말하는 사람(선택 칸): 작가가 적지 않았으면 아이
                    it.who = whos.get((kind, seg.clip, it.text.strip(), src), "child")  # type: ignore[assignment]
                kept.append(it)
            setattr(seg, attr, kept)
    return notes


def drop_new_parent_words(edl: edl_mod.EDL, story: Mapping[str, Any], scenes: Any, parents: Sequence[str],
                          records: Sequence[Mapping[str, Any]] = ()) -> list[str]:
    """작가 답에 없는(편집자가 새로 쓴) 말풍선·포인트 자막이 확인되지 않은 부모를 부르면 빼고 경고를 돌려준다.
    `parents`는 기준 사진이 있는 부모(없으면 아무것도 하지 않는다), `records`는 손으로 고친 자막 기록(사람이 정한
    글이라 남긴다)."""
    written = {("bubbles", b["clip"], str(b["text"]).strip()) for b in story.get("bubbles") or []}
    written |= {("captions", c["clip"], str(c["text"]).strip()) for c in story.get("captions") or []
                if c.get("kind", "point") == "point"}
    by_hand = {(r.get("clip"), str(r.get("new_text") or r.get("text") or "").strip()) for r in records}
    notes: list[str] = []
    for seg in edl.segments if parents else ():
        confirmed = story_mod.item_parents(scenes, seg.clip, seg.src_in, seg.src_out)
        known = [] if isinstance(confirmed, str) else confirmed  # 글("모름")이면 확인된 부모가 없다
        for kind, name in parent_words.KINDS.items():
            kept = []
            for it in getattr(seg, kind):
                text = it.text.strip()
                new = (kind, seg.clip, text) not in written and (seg.clip, text) not in by_hand
                if (new and (kind == "bubbles" or it.kind == "point")
                        and any(who not in known for who in parent_words.mentioned(text, parents))):
                    notes.append(f"{parent_words.DROP_WARNING}: {text} ({name}, {seg.id}, 편집자가 새로 쓴 글)")
                else:
                    kept.append(it)
            setattr(seg, kind, kept)
    return notes


def drop_dialogue_captions(edl: edl_mod.EDL) -> int:
    """대사 자막(`kind`가 `dialogue`)을 모든 구간에서 빼고 뺀 수를 돌려준다(자막 방식 `point`)."""
    dropped = 0
    for seg in edl.segments:
        kept = [c for c in seg.captions if c.kind != "dialogue"]
        dropped += len(seg.captions) - len(kept)
        seg.captions = kept
    return dropped


# ---- 구간 끝에 걸린 말풍선·포인트 자막 ----
OVERLAY_SHOW_S = 2.5  # 말풍선·포인트 자막이 떠 있는 시간(render.BUBBLE_SHOW_S와 같은 값)
TAIL_EXTEND_S = 2.0  # 구간 끝을 늘리는 한도(출력 초)
TAIL_SHIFT_S = 1.0  # 그래도 걸리면 시작 시각을 앞당기는 한도
TAIL_MIN_SHOWN_S = 0.8  # 이보다 짧게만 보이면 뺀다


def _tail_overlap(edl: edl_mod.EDL, i: int, rules: edl_mod.Rules) -> float:
    """구간 i의 끝이 다음 장면(다음 구간 crossfade·slide 또는 아웃트로)에 덮이는 길이."""
    segs = edl.segments
    if i + 1 < len(segs):
        return edl_mod.overlap_in(segs, i + 1, rules.transition_s)
    return rules.outro_xfade_s if edl.outro else 0.0


def _tail_items(seg: edl_mod.Segment, vis_end: float) -> list[tuple[str, Any]]:
    """떠 있는 `OVERLAY_SHOW_S`초가 `vis_end`(다음 장면이 덮기 시작하는 구간 시각)를 넘는 말풍선·포인트 자막."""
    items = [("bubble", b) for b in seg.bubbles] + [("caption", c) for c in seg.captions if c.kind == "point"]
    return [(k, it) for k, it in items
            if float(it.t) < seg.computed_out - 1e-6 and float(it.t) + OVERLAY_SHOW_S > vis_end + 1e-6]


def _tail_room(seg: edl_mod.Segment, segments: Sequence[edl_mod.Segment], clips: Mapping[str, Mapping[str, Any]],
               rules: edl_mod.Rules) -> float:
    """구간 끝 뒤로 원본이 허락하는 길이(원본 초): 원본 끝, 제외 구간, 같은 clip의 뒤 구간(`SPLIT_SKIP_S` 간격)."""
    hi = float((clips.get(seg.clip) or {}).get("duration_s") or 0) or float("inf")
    for s, _e in rules.exclude.get(seg.clip, []):
        if float(s) >= seg.src_out - 1e-6:
            hi = min(hi, float(s))
    for o in segments:
        if o is not seg and o.clip == seg.clip and o.src_in >= seg.src_out - 1e-6:
            hi = min(hi, o.src_in - edl_mod.SPLIT_SKIP_S)
    return max(0.0, hi - seg.src_out)


def _tail_end(seg: edl_mod.Segment, want_out: float, room: float, rules: edl_mod.Rules,
              budget: float = math.inf) -> float:
    """구간 끝을 출력 `want_out`초 늘린 새 원본 끝. 말 한가운데면 그 말 끝(+여유)까지 한도 안에서 늘리고,
    한도를 넘으면 그 말 시작에서 끝낸다(원래 끝보다 앞이면 늘리지 않음). 출력 초 → 원본 초는 `src_at`이 구간
    끝 너머를 끝 배속으로 늘여 잰다(늘리는 구간은 다음이 crossfade·slide·아웃트로라 끝 램프가 없다).
    `budget`은 전체 길이 상한까지 남은 출력 초로, 말 끝까지 늘릴 때도 넘지 않는다."""
    out = seg.computed_out

    def ahead(w: float) -> float:  # 구간 끝에서 출력 w초 뒤까지의 원본 길이
        return seg.src_at(out + w) - seg.src_at(out)

    cap = seg.src_out + min(ahead(min(TAIL_EXTEND_S, budget)), room, ahead(max(0.0, rules.max_take_s - out)))
    nb = min(seg.src_out + ahead(want_out), cap)
    sp = edl_mod._speech_at(nb, rules.speech.get(seg.clip, []))
    if sp:
        s, e = sp
        if e + edl_mod.SPEECH_PAD_S <= cap + 1e-6:
            nb = e + edl_mod.SPEECH_PAD_S
        elif s > seg.src_out + 1e-6:
            nb = s
        else:
            nb = seg.src_out
    nb = _r(nb)
    while nb > seg.src_out and edl_mod.sub_segment(seg, seg.src_in, nb).computed_out - out > budget + 1e-6:
        nb = _r(nb - 0.001)  # 배속 구간은 밀리초 반올림으로 여유를 1ms쯤 넘을 수 있다
    return nb


def extend_overlay_tails(edl: edl_mod.EDL, clips: Mapping[str, Mapping[str, Any]], rules: edl_mod.Rules
                         ) -> list[dict[str, Any]]:
    """말풍선·포인트 자막이 떠 있는 `OVERLAY_SHOW_S`초가 구간 끝 겹침(다음 장면이 덮는 자리)에 걸리면
    1) 구간 끝을 원본이 허락하는 한 최대 `TAIL_EXTEND_S`초 늘리고(말 한가운데에서 끝나지 않게),
    2) 그래도 걸리면 시작 시각을 최대 `TAIL_SHIFT_S`초 앞당기고,
    3) 그래도 `TAIL_MIN_SHOWN_S`초 미만만 보이면 뺀다.
    한 일을 `[{segment, kind, text, action: extend|shift|drop, ...}]`로 돌려준다(뺀 것은 EDL `warnings`에도 남긴다).
    기록하지 않으면 구간 끝에 걸린 말풍선이 흔적 없이 빠진다.
    늘리기는 전체 길이가 통과 상한(`Rules.accept_bounds`)까지 남은 여유 안에서만 한다(상한이 없으면 한도 없음).
    길이 맞추기 뒤에 하는 일이라 한도가 없으면 늘린 만큼 완성본이 상한을 넘는다."""
    notes: list[dict[str, Any]] = []
    bounds = rules.accept_bounds()
    budget = math.inf if bounds is None else max(0.0, bounds[1] - edl_mod.total_duration(edl, rules))
    for i in range(len(edl.segments)):
        seg = edl.segments[i]
        overlap = _tail_overlap(edl, i, rules)
        if overlap <= 0:
            continue
        crossing = _tail_items(seg, seg.computed_out - overlap)
        if not crossing:
            continue
        need = max(float(it.t) + OVERLAY_SHOW_S - (seg.computed_out - overlap) for _k, it in crossing)
        nb = _tail_end(seg, need, _tail_room(seg, edl.segments, clips, rules), rules, budget)
        if nb > seg.src_out + 1e-6:
            notes.append({"segment": seg.id, "action": "extend", "src_out": [seg.src_out, nb],
                          "texts": [it.text for _k, it in crossing]})
            before = seg.computed_out
            seg = edl_mod.sub_segment(seg, seg.src_in, nb)
            edl.segments[i] = seg
            budget = max(0.0, budget - (seg.computed_out - before))
        vis_end = seg.computed_out - overlap
        drop: set[int] = set()
        for kind, it in _tail_items(seg, vis_end):
            t = float(it.t)
            new_t = _r(max(0.0, t - TAIL_SHIFT_S, vis_end - OVERLAY_SHOW_S))
            shown = min(OVERLAY_SHOW_S, vis_end - new_t)
            if shown < TAIL_MIN_SHOWN_S - 1e-6:
                drop.add(id(it))
                notes.append({"segment": seg.id, "kind": kind, "text": it.text, "action": "drop", "t": t,
                              "shown_s": _r(max(0.0, shown))})
                edl.warnings.append(f"{seg.id} {'말풍선' if kind == 'bubble' else '포인트 자막'} '{it.text}': "
                                    f"구간 끝에 걸려 {max(0.0, shown):.1f}초만 보여 뺌")
            elif new_t < t - 1e-6:
                notes.append({"segment": seg.id, "kind": kind, "text": it.text, "action": "shift", "t": [t, new_t]})
                it.t = new_t
        if drop:
            seg.bubbles = [b for b in seg.bubbles if id(b) not in drop]
            seg.captions = [c for c in seg.captions if id(c) not in drop]
    edl.total_s = edl_mod.total_duration(edl, rules)
    return notes


def place_finder(story: Mapping[str, Any], manifest: Mapping[str, Any] | None = None
                 ) -> Callable[[edl_mod.Segment], str]:
    """구간 → 그 구간에 해당하는 장소 카드 글자(`story.places`). 카드가 없으면 늘 빈 글자.

    순서(`story.order`)의 위치와 원본 시각으로 줄을 세워, 구간이 끝나기(`src_out`) 전의 마지막 카드를 쓴다. 작가의
    카드 시각은 구간 시작보다 조금 뒤인 일이 많아, 시작 이전 카드만 보면 카드가 한 구간씩 늦었다.
    `manifest`가 있으면 구간과 촬영일이 같은 카드만 고른다(카드 글에 요일이 들어간다). 그날 카드가 하나도 없으면
    앞 카드를 잇는다. 첫 카드(그날 첫 카드)보다 앞의 구간은 첫 카드를 쓴다. 전환(같은 장소 안은 하드컷)도 이 값으로
    정한다(`Rules.place_of`).
    """
    order = list(story.get("order") or [])
    dates = {c["id"]: c.get("date") for c in (manifest or {}).get("clips", [])}

    def pos(clip: str, t: float) -> tuple[int, float] | None:
        for i, item in enumerate(order):
            if item["clip"] == clip and float(item["start"]) - 1e-3 <= t <= float(item["end"]) + 1e-3:
                return (i, t)
        return None

    places = [(k, str(p["text"]), p["clip"]) for p in story.get("places") or []
              if (k := pos(p["clip"], float(p["t"]))) is not None]
    places.sort(key=lambda x: x[0])

    def seg_pos(seg: edl_mod.Segment) -> tuple[int, float] | None:
        """구간과 가장 많이 겹치는 순서 항목 위치. 말하는 중에 자르지 않으려고 구간 시작을 순서 항목보다 앞으로
        당기면 시작점이 어느 항목에도 없어 첫 카드가 붙었다."""
        a, b = float(seg.src_in), float(seg.src_out)
        best, best_ov = None, 0.0
        for i, item in enumerate(order):
            if item["clip"] != seg.clip:
                continue
            ov = min(b, float(item["end"])) - max(a, float(item["start"]))
            if ov > best_ov + 1e-6:
                best, best_ov = (i, max(a, float(item["start"]))), ov
        return best or pos(seg.clip, a + 0.01) or pos(seg.clip, a)

    def place_of(seg: edl_mod.Segment) -> str:
        if not places:
            return ""
        day = dates.get(seg.clip)
        cards = [p for p in places if day and dates.get(p[2]) == day] or places
        k = seg_pos(seg)
        end = None if k is None else (k[0], float(seg.src_out))
        text = cards[0][1]
        for pk, ptext, clip in cards:
            # 두 순서 항목에 걸친 구간은 뒤 항목의 카드도 구간 안에 있으면 쓴다
            inside = clip == seg.clip and seg.src_in <= pk[1] < seg.src_out
            if inside or (end is not None and pk < end):
                text = ptext
        return text

    return place_of


def scene_change_finder(ws: Workspace, pixel_diff: float = edl_mod.SCENE_CHANGE_PIXEL_DIFF,
                        ) -> Callable[[edl_mod.Segment, edl_mod.Segment], float | None]:
    """(앞 구간, 뒤 구간) → 화면 변화율(`video_signals.scene_change_ratio`) 또는 None.

    분석용 1fps 프레임(`_jianepd/frames/<clip>/<초>.jpg`)에서 앞은 `floor(src_out − 0.5)`, 뒤는 `ceil(src_in)`에 가장
    가까운 있는 프레임을 쓴다. 어느 쪽이든 프레임이 없거나 읽지 못하면 None(`Rules.scene_change`)."""
    seconds: dict[str, list[int]] = {}
    images: dict[tuple[str, int], Any] = {}

    def frame(clip: str, t: float) -> Any:
        if clip not in seconds:
            seconds[clip] = proxy_mod.frame_seconds(ws, clip)
        have = seconds[clip]
        if not have:
            return None
        sec = min(have, key=lambda s: (abs(s - t), s))
        key = (clip, sec)
        if key not in images:
            images[key] = sensitive_mod.read_image(proxy_mod.frame_path(ws, clip, sec))  # 한글 경로도 읽는다
        return images[key]

    def scene_change(prev: edl_mod.Segment, seg: edl_mod.Segment) -> float | None:
        a = frame(prev.clip, math.floor(prev.src_out - 0.5))
        b = frame(seg.clip, math.ceil(seg.src_in))
        if a is None or b is None:
            return None
        return video_signals.scene_change_ratio(a, b, pixel_diff)

    return scene_change


def apply_places(edl: edl_mod.EDL, story: Mapping[str, Any],
                 manifest: Mapping[str, Any] | None = None) -> edl_mod.EDL:
    """구간마다 장소 카드 글자(`place_finder`)를 붙인다."""
    place_of = place_finder(story, manifest)
    for seg in edl.segments:
        seg.place = place_of(seg)
    return edl


def caption_sync(ws: Workspace, edl: edl_mod.EDL) -> dict[str, Any]:
    """대사 자막 싱크 검사(`speech_align.caption_sync_report`, 경고용). signals가 없는 clip의 구간은 말소리 구간을
    몰라 보지 않는다. 말소리 구간을 못 구한 clip은 받아쓰기 발화로 재고 `notes`에 남긴다."""
    segs = [s for s in edl.segments if ws.signals(s.clip).is_file()]
    notes: list[str] = []
    spans = speech_align.spans_by_clip(ws, [s.clip for s in segs], notes)
    report = speech_align.caption_sync_report(segs, lambda cid: spans.get(cid, []))
    if notes:
        report["notes"] = notes
    return report


# ---- 단계 ----
def run(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    review: Any = None,
    stickers: Sequence[str] | None = None,
    **call_kwargs: Any,
) -> dict[str, Any]:
    """edit 단계를 실행하고 `edl.json` 내용을 돌려준다. `review`는 검수 반려 의견(qa 단계가 넘긴다)."""
    ws = Workspace(input_dir)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    scenes = load_json_file(ws.scenes, "scenes.json", "preview")
    plan = load_json_file(ws.plan, "plan.json", "plan")
    story = load_json_file(ws.story, "story.json", "story")
    if settings is None:
        settings = load_settings()
    captions_mode = story_mod.captions_mode(settings)  # 틀린 값이면 편집자를 부르기 전에 멈춘다
    speedup = edl_mod.transit_speedup(settings)
    call = call or agents.run
    stickers = sticker_names() if stickers is None else list(stickers)

    sensitive = load_sensitive(ws, manifest)
    speech_notes: list[str] = []
    rules = edl_mod.Rules.from_settings(settings, plan=plan, scenes=scenes, sensitive=sensitive, manifest=manifest,
                                        story=story, speech=speech_by_clip(ws, story, speech_notes),
                                        quality=quality_by_clip(ws, story))
    requests, bad_requests = edit_requests.read_requests(input_dir, manifest)
    rules.add_requests(edit_requests.exclude_ranges(requests), edit_requests.must_items(requests))
    rules.place_of = place_finder(story, manifest)  # 같은 장소 안은 하드컷, 장소가 바뀌면 디졸브
    rules.scene_change = scene_change_finder(ws, rules.scene_change_pixel_diff)  # 장소가 같거나 모를 때
    previous = load_previous_segments(ws) if review else []  # 검수 되돌림: 덮어쓰기 전 편집 목록
    base = build_prompt(story, item_facts(ws, story, manifest, rules), manifest, rules, settings, review, previous,
                        scenes=scenes)

    best: tuple[edl_mod.EDL, list[edl_mod.Violation]] | None = None
    # 검수 반려로 다시 편집할 때는 지난 `edl.json`의 기록에서 시작한다(순간이 다시 들어오면 `fix`가 지운다)
    length_moments = previous_length_moments(ws) if review else []
    prompt = base
    calls = 0
    reused = False
    for n in range(1, MAX_CALLS + 1):  # 입력이 지난번과 같으면 그때 답을 다시 쓴다(`edit/answer_<n>.json`)
        draft, again = agents.run_or_reuse(ROLE, prompt, ws.root / "edit" / f"answer_{n}.json", call=call,
                                           add_dirs=[ws.root], settings=settings, **call_kwargs)
        calls += 0 if again else 1
        reused = reused or again
        write_json(ws.root / "edit" / f"draft_{n}.json", draft)
        if not speedup:  # 이동 배속 끔: 보정 앞에서 모든 구간을 1배속으로
            draft = edl_mod.flatten_speed(draft)
        if length_moments:  # 앞에서 길이 때문에 뺀 순간 기록을 이어 준다(초안에서 빠져도 편집자가 빠뜨린 것으로 세지 않게)
            draft = {**draft, "dropped": length_moments}
        fixed, violations = edl_mod.fix_and_validate(attach_story_overlays(draft, story), manifest, rules)
        length_moments = length_moment_drops(fixed.dropped)
        if best is None or len(violations) <= len(best[1]):
            best = (fixed, violations)
        if not violations:
            break
        prompt = build_retry_prompt(base, violations, fixed)

    assert best is not None
    fixed, violations = best
    if not fixed.segments:
        raise StageError("편집 결과에 구간이 하나도 없습니다: " + "; ".join(v.message for v in violations))
    if (settings.get("qa") or {}).get("auto_cover", False):
        apply_covers(fixed, sensitive, stickers)
    else:  # 자동 가림 안 함: 편집자 값도 비운다
        for seg in fixed.segments:
            seg.covers = []
    cover_file = Path(input_dir) / COVER_FILE
    cover_notes: list[str] = []
    if cover_file.is_file():
        width, height = graphics.output_size(settings)
        items, cover_notes = parse_cover_file(cover_file.read_text(encoding="utf-8-sig"), manifest, (width, height))
        apply_manual_covers(fixed, track_items(ws, items), width, height)
    apply_places(fixed, story, manifest)
    timing = sync_story_times(fixed, story)
    mode_dropped = drop_dialogue_captions(fixed) if captions_mode == story_mod.CAPTIONS_POINT else 0
    # 손으로 고친 자막(caption 명령)은 다시 만들어도 남는다(자막 방식 point면 대사 자막은 빼고)
    manual = caption_cmd.reapply(ws, fixed, dialogue=captions_mode != story_mod.CAPTIONS_POINT)
    fixed.warnings += drop_new_parent_words(fixed, story, scenes, faces.parents_with_photos(),
                                            caption_cmd.load_manual_edits(ws).get("captions") or [])
    tails = extend_overlay_tails(fixed, {c["id"]: c for c in manifest.get("clips", [])}, rules)
    violations = edl_mod.validate(fixed, manifest, rules)  # 뒤처리 뒤 상태를 기록한다
    # 뒤처리로 글과 구간 길이가 바뀌므로 영상 리듬 경고는 마지막 상태로 다시 잰다
    fixed.warnings = ([w for w in fixed.warnings if not w.startswith(edl_mod.PACE_WARNING)]
                      + edl_mod.pace_warnings(fixed, rules))
    bounds = rules.accept_bounds()
    if bounds is not None and any(v.code == "too_long" for v in violations):  # 여기서 멈추지 않는다(qa가 막는다)
        fixed.warnings.append(f"편집 뒤처리 뒤 전체 길이 {_r(fixed.total_s)}초가 상한 {bounds[1]}초를 넘음")
    fixed.outro_s = rules.outro_s  # 렌더·시간표가 같은 길이의 카드를 쓴다
    result = {**fixed.to_json_dict(), "violations": [v.to_dict() for v in violations], "calls": calls,
              "timing_fixes": timing, "cover_notes": cover_notes,
              "request_notes": edit_requests.results(requests, bad_requests, fixed.segments)}
    if reused:  # 같은 입력의 지난 편집자 답을 다시 씀(선택 칸)
        result["draft_reused"] = True
    if mode_dropped:  # 자막 방식 point라 뺀 대사 자막 수(선택 칸)
        result["caption_notes"] = [story_mod.mode_drop_note(mode_dropped)]
    if tails:  # 구간 끝에 걸린 말풍선·포인트 자막을 늘리기·당기기·빼기로 처리한 기록(선택 칸)
        result["overlay_notes"] = tails
    if manual:  # 손으로 고친 자막을 다시 적용한 결과(선택 칸)
        result["manual_captions"] = manual
    if speech_notes:  # 말소리 구간을 못 구해 발화 구간으로 말 구간을 잰 clip(선택 칸)
        result["speech_notes"] = speech_notes
    result["sync_notes"] = caption_sync(ws, fixed)
    write_json(ws.edl, result)
    return result

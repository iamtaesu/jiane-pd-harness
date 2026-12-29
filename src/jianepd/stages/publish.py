"""퍼블리시 단계: 썸네일을 고르고 만든 뒤 최종 영상을 유튜브에 **비공개**로 올려 `upload.json`을 쓴다.

순서
1. `qa.json`이 통과(`passed: true`)가 아니면 올리지 않는다(`StageError`). 민감 의심 장면은 막지 않는다(자동 가림
   없음): 검수가 모은 시각(`sensitive_review`)을 알림으로 보내 사용자가 업로드 뒤 직접 확인한다.
   업로드 자격(업로더의 `check_credentials`: 토큰 권한·새로 고치기)을 후보 프레임 추출·퍼블리셔 호출보다
   먼저 확인한다. 실패하면 `StageError`(다시 `jiane-pd youtube-login`).
2. 썸네일 후보: EDL 구간 중 가림 스티커·배속이 없는 구간을 작가 인트로 장면(`story.json`의 `intro_moment`)이 든
   구간 → 반드시 넣을 순간(`plan.json`의 `must_moments`, 웃음 먼저)과 겹치는 구간 → 아이(D-Day) 구간·점수 순으로
   줄 세워 촬영일마다 1장 이상, clip당 1장으로 최대 9장 고른다. 시각은 인트로 지점, 순간 범위(구간과 겹친 부분)의
   가운데, 그 밖에는 구간 가운데 순으로 잡고, 자막·말풍선이 떠 있으면 가장 가까운 빈 때로 옮긴다(`clear_time`).
   인트로·순간 후보는 설명 앞에 "작가가 고른 인트로 장면"이나 순간의 까닭(`note`)을 붙인다.
   프레임은 원본 clip의 같은 순간(`Segment.src_at(t)`)에서 뽑아 장소 카드·D-Day·자막 없는 그림으로
   `publish/cand_<k>.jpg`(1280×720)에 둔다. 원본을 읽지 못하거나 가림 구간이면 완성본에서 뽑는다.
3. 퍼블리셔에게 후보 경로·시각·장면 요약과 제목·작가 설명을 보내 썸네일 프레임을 받는다. 작가 설명이 설명 규칙을
   어기거나 비었을 때만 그 위반(`FIX_KEY`)을 함께 보내 고친 설명 본문도 받는다.
   목록에 없는 경로를 고르면 첫 후보를 쓰고 경고를 남긴다.
4. `thumbnail.jpg`: 고른 프레임을 1280×720 JPG(2MB 이하)로. 후보 프레임은 영상과 같은 맞춤으로 만든다(`fit`:
   세로·4:3 원본은 흐린 배경 위에 비율대로).
   설정의 설명 규칙(`rules.prompt_facts`)을 함께 준다. 시작·끝 말은 `[rules]`에 적은 값이 없으면 아이 이름과
   보내는 사람(`[publish] letter_from`)으로 만든 값이다(`rules.description_start`·`description_end`).
5. 설명 본문: 작가 설명이 규칙(`rules.check_description`: 시작·끝 말, 금칙어, 이모지, 친구 이름)을 지키면 그대로
   쓴다(퍼블리셔 답에 설명이 있어도 쓰지 않는다. 설명이 든 옛 답도 읽힌다). 어기면 `settle_description`: 퍼블리셔가
   고친 설명이 규칙을 어기면 위반을 붙여 한 번 다시 쓰게 하고(후보 목록 없이 설명만, 썸네일은 앞 값), 그래도
   어기면 작가 설명, 그것도 어기면 경고와 함께 작가 설명을 그대로 쓴다. 퍼블리셔 설명이 비면 작가 설명.
   퍼블리셔가 고친 설명을 쓰면 따옴표 인용이 EDL의 자막·말풍선에 있는지 작가 설명과 같이 검사해 경고한다
   (`story.quote_warnings`).
   설명 = 본문 + 챕터(작가 챕터 `{clip, t}`를 그 원본 지점이 든 구간의 시작 시각으로,
   날짜가 바뀌는 첫 구간마다 챕터를 그 시작에 둠, 첫 챕터 0:00, `align_chapters`)
   + 음원 크레딧(`audio_plan.json`의 `credits`, 같은 글은 한 번)
   + 맨 끝 한 줄(`rules.credit_line`: "지안해PD로 만든 영상입니다.", 설정 `[publish] credit`이 거짓이면 없음).
   끝 줄은 퍼블리셔 본문의 규칙 검사 대상이 아니고, 설명이 길어도 잘리지 않는다(그 앞을 줄인다).
6. 업로드(`Uploader`, 기본 `youtube.YouTubeUploader`, 촬영일은 주 시작일 `manifest.week.start`)와 썸네일 설정
   (실패해도 경고만). 기본 업로더는 설정 `[publish] made_for_kids`·`category_id`를 따른다(`default_uploader`). 공개 범위는 늘 비공개다.
   업로드 중 10% 단위로 run.log에 `[publish] 업로드 40% (2.9/7.2GB)` 줄을 남긴다. 재개 세션
   주소는 `publish/upload_session.json`에만 완성본 지문·아동용·카테고리(`session_key`)와 함께 두어, 끊긴 뒤 다시 돌리면 모두 같을 때
   서버가 받은 곳부터 이어 올린다(만료·거부면 처음부터, 끝나면 세션 파일을 지움, `youtube` 모듈 설명).
7. 완료 알림 경고(`notable_warnings`): 확인할 시각을 "꼭 볼 곳"(민감 의심, `SENSITIVE_SHOWN`개까지 보이고 넘으면
   "외 N곳")과 "참고"(자막 싱크·한 색·흐림·무음·음량 차)로 나누고, 올린 영상이 있으면 시각마다
   `https://youtu.be/<video_id>?t=<초>` 링크를 붙인다(비공개라도 채널 주인은 열린다). 그래서 경고는 업로드 뒤에 짓는다.
   "참고"에는 받아쓰기 확신이 낮은 대사(`story.json`의 `doubtful`)를 "확인할 대사"로 완성본 시각·링크·글과 함께
   넣는다(`doubtful_warning`). 완성본에서 빠진 자막은 넣지 않는다.

같은 완성본은 두 번 올리지 않는다. `upload.json`에 영상 ID가 있고 완성본 지문 `final_sig`(크기·수정 시각)가
지금 완성본과 같으면 썸네일 설정만 실패했던 경우에 다시 시도하고 끝낸다(이어서 실행). 지문이 다르면(가림·자막을
고쳐 다시 만든 완성본) 새 영상으로 올리고 이전 영상은 `superseded`에 쌓는다(유튜브에서 지우지 않는다).
지문이 없는 예전 기록은 완성본 수정 시각이 `uploaded_at`보다 뒤면 다시 만든 것으로 본다.

업로드에 성공하면 그때의 `edl.json`을 `_jianepd/published/edl.json`으로 복사한다(이전 판은 덮어씀). 사후 명령
(`locate`·`cover`·`request`)은 사용자가 유튜브 영상에서 본 시각을 이 판으로 원본 시각으로 바꾼다. 같은 완성본이라
다시 올리지 않을 때도 이 파일이 없으면(예전 주차) 지금 `edl.json`으로 만든다.

`upload.json` = `{video_id, url, privacy, title, duration_s, description, thumbnail, thumbnail_frame,
thumbnail_reason, thumbnail_set, short, warnings, uploaded_at, final_sig, reuploaded, superseded}`.
`reuploaded`는 이번 실행에서 이전 영상을 대신해 새로 올렸을 때만 참이다. 완료 텔레그램 알림은 파이프라인이
이 내용으로 보낸다.

`update_meta`(`jiane-pd meta`): 다시 올리지 않고 올린 영상의 제목·설명(`videos.update`)과 썸네일(`thumbnails.set`)만
고친다. `rebuild`면 `story.json`·올라간 판의 `edl.json`·`audio_plan.json`으로 설명을 다시 짓는다. 고친 값과
`meta_updated_at`을 `upload.json`에 적는다.
"""

from __future__ import annotations

import datetime as dt
import inspect
import os
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import cv2
from PIL import Image

from .. import agents, fit, graphics, youtube
from .. import edl as edl_mod
from .. import locate, notify
from .. import render as render_mod
from .. import rules
from .. import sensitive as sensitive_mod
from ..config import SettingsError, load_settings
from ..media import probe
from ..workspace import Workspace
from .plan import StageError, load_json_file, read_json, scene_rows, write_json
from .qa import timeline
from . import story as story_mod
from .story import MEMO_KEY, RULES_KEY, read_memo

ROLE = "publisher"
ROLE_STAGE = "publish"  # run.log 줄 머리(`[publish]`)
PROGRESS_STEP = 10  # 업로드 진행을 run.log에 남기는 단위(%)
UPLOAD_SESSION = "upload_session.json"  # 이어 올리기 세션(`publish/` 안, 업로드가 끝나면 지움)
THUMB_W, THUMB_H = 1280, 720
THUMB_MAX_BYTES = 2 * 1024 * 1024  # 유튜브 썸네일 한도
MAX_CANDIDATES = 9
CLEAR_MARGIN_S = 0.3  # 후보 시각을 자막·말풍선이 뜨거나 사라지는 때에서 이만큼 떨어뜨린다
CHAPTER_MIN_GAP_S = 10.0  # 유튜브 챕터는 10초 이상
CHAPTER_DAY_PULL_S = 60.0  # 날짜 첫 구간 시작에서 이만큼 안의 그 날짜 챕터를 시작으로 당긴다
WEEKDAYS = "월화수목금토일"
LIBRARY_WARNING_MARK = "폴더가 비어"  # audio_plan 경고 중 알림에 올릴 것
SENSITIVE_SHOWN = 10  # 완료 알림에 보일 민감 의심 시각 수(넘으면 "외 N곳")
REFERENCE_SHOWN = 10  # "참고" 항목마다 보일 시각 수
DOUBT_LABEL = "확인할 대사"  # "참고" 묶음의 의심 대사 머리말(notify.REFERENCE_LABELS에 있다)
DOUBT_MATCH_S = 1.0  # 의심 대사의 완성본 시각 ± 이만큼 안에 같은 글의 대사 자막이 있어야 넣는다
DESCRIPTION_WARNING = "설명 규칙"  # 설명 검사 경고 머리말
REWRITE_KEY = "앞 설명이 어긴 규칙(모두 고쳐 다시 써 줘)"
FIX_KEY = "작가 설명이 어긴 규칙(모두 고쳐 description에 써 줘)"  # 있을 때만 퍼블리셔가 설명을 쓴다
PREVIOUS_FRAME_KEY = "앞 썸네일(thumbnail_frame에 그대로)"
GUESS_MARK = "(장면 짐작, 메모가 우선)"  # 썸네일 후보 설명(프리뷰어 요약) 뒤에 붙이는 표시
INTRO_NOTE = "작가가 고른 인트로 장면"  # 인트로 장면 후보의 설명 앞말
TASK = (
    "검수를 통과한 이번 주 영상을 비공개로 올리기 전에 썸네일 프레임을 하나 골라 줘. "
    "후보 프레임은 Read 도구로 보고, thumbnail_frame에는 아래 후보 경로 중 하나를 그대로 적어. 제목은 바꾸지 않는다. "
    "설명은 작가 설명을 그대로 쓰므로 description은 쓰지 않는다."
)
TASK_FIX = (
    "검수를 통과한 이번 주 영상을 비공개로 올리기 전에 썸네일 프레임을 하나 고르고, 작가 설명이 어긴 규칙을 고쳐 "
    "설명 본문을 description에 써 줘. 후보 프레임은 Read 도구로 보고, thumbnail_frame에는 아래 후보 경로 중 하나를 "
    "그대로 적어. 제목은 바꾸지 않는다."
)
TASK_REWRITE = (
    "앞 설명이 어긴 규칙을 모두 고쳐 설명 본문을 description에 다시 써 줘. 사진은 다시 보지 않는다. "
    "thumbnail_frame에는 아래 앞 썸네일 경로를 그대로 적는다. 제목은 바꾸지 않는다."
)

Caller = Callable[..., dict[str, Any]]


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


# ---- 썸네일 후보 ----
def busy_ranges(seg: edl_mod.Segment) -> list[tuple[float, float]]:
    """구간 안(구간 시작 0초)에서 자막·말풍선이 떠 있는 때."""
    out = [(float(c.t), float(c.t) + graphics.caption_duration(c.text, c.kind, c.dur)) for c in seg.captions]
    out += [(float(b.t), float(b.t) + render_mod.BUBBLE_SHOW_S) for b in seg.bubbles]
    return out


def clear_time(seg: edl_mod.Segment, head: float = 0.0, tail: float = 0.0, near: float | None = None) -> float:
    """구간 안에서 자막·말풍선이 떠 있지 않은 시각(구간 시작 0초 기준).

    앞뒤 장면 겹침(`head`·`tail`초)을 뺀 범위에서 `near`(구간 시각, 없으면 가운데)에 가장 가까운 빈 때를 고른다.
    빈 조각 안에서는 가장자리에서 조금(`CLEAR_MARGIN_S`, 조각이 짧으면 그 가운데) 떨어뜨린다. 빈 때가 없으면
    `near`(없으면 구간 가운데).
    """
    dur = seg.computed_out
    lo, hi = head, dur - tail
    if hi - lo <= 1e-3:
        lo, hi = 0.0, dur
    mid = (lo + hi) / 2 if near is None else min(max(float(near), lo), hi)
    free = edl_mod.subtract_ranges(lo, hi, busy_ranges(seg))
    free = [(a, b) for a, b in free if b - a > 1e-3]
    if not free:
        return dur / 2 if near is None else mid
    a, b = min(free, key=lambda p: (0.0 if p[0] <= mid <= p[1] else min(abs(p[0] - mid), abs(p[1] - mid)), p[0]))
    m = min(CLEAR_MARGIN_S, (b - a) / 2)
    return min(max(mid, a + m), b - m)


def _spread(pool: Sequence[Mapping[str, Any]], max_n: int) -> list[Mapping[str, Any]]:
    """점수순 `pool`에서 촬영일마다 1장(그날 구간이 있으면) 먼저, 그다음 점수순으로 채우되 clip당 1장.

    서로 다른 clip이 `max_n`보다 적을 때만 같은 clip에서 더 뽑는다.
    """
    picked: list[Mapping[str, Any]] = []
    clips: set[str] = set()

    def take(r: Mapping[str, Any]) -> None:
        picked.append(r)
        clips.add(r["seg"].clip)

    days: list[Any] = []
    for r in pool:  # 점수순이라 그날 가장 좋은 구간이 먼저 나온다
        if r["date"] is not None and r["date"] not in days:
            days.append(r["date"])
    for day in days[:max_n]:
        r = next((r for r in pool if r["date"] == day and r["seg"].clip not in clips), None)
        if r is not None:
            take(r)
    for r in pool:
        if len(picked) >= max_n:
            break
        if r["seg"].clip not in clips:
            take(r)
    for r in pool:
        if len(picked) >= max_n:
            break
        if not any(r is p for p in picked):
            take(r)
    return picked


def _moment_pick(seg: edl_mod.Segment, moments: Sequence[Mapping[str, Any]]) -> tuple[float, str, int] | None:
    """구간 원본 범위와 겹치는 반드시 넣을 순간 중 웃음(`laughter`) 먼저, 그다음 우선순위 높은 것의
    `(겹친 부분 가운데의 구간 시각, 까닭, 순위)`. 순위는 웃음 0, 그 밖 1. 겹치는 순간이 없으면 None."""
    best: tuple[tuple[int, int, float], float, str, int] | None = None
    for m in moments:
        if str(m.get("clip")) != seg.clip or m.get("start") is None or m.get("end") is None:
            continue
        a, b = max(float(seg.src_in), float(m["start"])), min(float(seg.src_out), float(m["end"]))
        if b - a <= 1e-3:
            continue
        rank = 0 if "laughter" in (m.get("kinds") or []) else 1
        key = (rank, -int(m.get("priority") or 0), a)
        if best is None or key < best[0]:
            best = (key, seg.out_at((a + b) / 2), str(m.get("why") or "").strip(), rank)
    return None if best is None else best[1:]


def candidate_times(edl: edl_mod.EDL, starts: Sequence[tuple[float, float]], duration: float,
                    max_n: int = MAX_CANDIDATES, dates: Mapping[str, Any] | None = None,
                    intro: Mapping[str, Any] | None = None,
                    moments: Sequence[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    """후보 시각 `[{t, segment, clip, src_t, covered, kind, note}]`(최종 영상 시각 순).

    가림·배속 구간은 빼고 작가 인트로 장면(`intro`: story의 `intro_moment` `{clip, t}`)이 든 구간 → 반드시 넣을
    순간(`moments`: plan의 `must_moments`)과 겹치는 구간(웃음 먼저) → 아이 구간(D-Day 있음)·점수 순으로 줄 세운 뒤
    촬영일(`dates`: clip → 날짜)마다 1장, clip당 1장으로 고르게 고른다(`_spread`). 시각은 인트로 지점, 순간과
    겹친 부분의 가운데, 그 밖에는 구간 가운데에 가장 가까운, 자막·말풍선이 떠 있지 않은 때(`clear_time`)다.
    `kind`는 `intro`·`moment`·`clear`, `note`는 후보 설명 앞에 붙일 말(인트로 표시·순간의 까닭, 없으면 빈 값).
    `src_t`는 원본 clip의 같은 순간(`Segment.src_at(t)`). 고를 구간이 없으면 모든 구간,
    구간이 하나도 없으면 영상 전체에서 고르게 뽑는다.
    """
    dates = dates or {}
    moments = [m for m in moments or [] if isinstance(m, Mapping)]
    intro_clip = str(intro["clip"]) if isinstance(intro, Mapping) and intro.get("clip") is not None \
        and intro.get("t") is not None else None
    rows = []
    n = len(edl.segments)
    for i, (seg, (a, b)) in enumerate(zip(edl.segments, starts)):
        head = max(0.0, starts[i - 1][1] - a) if i > 0 else 0.0
        tail = max(0.0, b - starts[i + 1][0]) if i + 1 < n and i + 1 < len(starts) else 0.0
        ok = not seg.covers and seg.speed <= 1 + 1e-6
        kind, note, rank, near = "clear", "", 3, None
        if ok and intro_clip == seg.clip and seg.src_in - 1e-6 <= float(intro["t"]) <= seg.src_out + 1e-6:
            kind, note, rank, near = "intro", INTRO_NOTE, 0, seg.out_at(float(intro["t"]))
        elif ok:
            got = _moment_pick(seg, moments)
            if got is not None:
                near, note, mrank = got
                kind, rank = "moment", 1 + mrank
        local = clear_time(seg, head, tail, near)
        rows.append({"seg": seg, "t": a + local, "local": local, "date": dates.get(seg.clip), "ok": ok,
                     "kind": kind, "note": note, "rank": rank})
    pool = [r for r in rows if r["ok"]] or rows
    pool.sort(key=lambda r: (r["rank"], r["seg"].dday is None,
                             -(r["seg"].score if r["seg"].score is not None else 5), r["t"]))
    picked = _spread(pool, max_n)
    limit = max(0.0, duration - 0.1)
    out = [{"t": _r(min(r["t"], limit)), "segment": r["seg"].id, "clip": r["seg"].clip,
            "src_t": _r(r["seg"].src_at(r["local"])), "covered": bool(r["seg"].covers),
            "kind": r["kind"], "note": r["note"]}
           for r in picked]
    if not out and duration > 0:
        n = max(1, min(max_n, 3))
        out = [{"t": _r(duration * (k + 1) / (n + 1)), "segment": None, "clip": None, "src_t": None,
                "covered": False, "kind": "clear", "note": ""}
               for k in range(n)]
    return sorted(out, key=lambda c: c["t"])


def scene_summary(scenes: Any, clip: str | None, src_t: float | None) -> str:
    """원본 시각이 들어간 프리뷰 창의 요약."""
    if clip is None or src_t is None:
        return ""
    for w in scene_rows(scenes or {"windows": []}):
        if w.get("clip") == clip and float(w.get("start", 0)) <= src_t < float(w.get("end", 0)):
            return str(w.get("summary", ""))
    return ""


def guess_note(summary: Any, note: Any = "") -> str:
    """후보 설명(프리뷰어 요약)에 장면 짐작이라는 표시를 붙인다(비면 빈 값). `note`(인트로 장면 표시·순간의
    까닭)가 있으면 앞에 붙인다."""
    text = str(summary or "").strip()
    head = str(note or "").strip()
    guess = f"{text} {GUESS_MARK}" if text else ""
    return f"{head}. {guess}".strip() if head and guess else (head or guess)


def fit_16_9(img: Image.Image, width: int = THUMB_W, height: int = THUMB_H) -> Image.Image:
    """그림을 width×height(16:9)로 맞춘다. 영상과 같은 맞춤이다(`fit.fit_image`): 화면 비율이 다른 그림(세로·4:3
    원본에서 뽑은 프레임)은 흐리게 키운 배경 위에 비율대로 올리고, 16:9는 그대로 줄인다."""
    return fit.fit_image(img, width, height)


def save_jpeg(img: Image.Image, dest: Path, max_bytes: int = THUMB_MAX_BYTES) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    for quality in (92, 85, 75, 65, 50):
        img.save(dest, "JPEG", quality=quality, optimize=True)
        if dest.stat().st_size <= max_bytes:
            break
    return dest


def _read_at(path: Path, times: Sequence[float]) -> dict[float, Any]:
    """`path`의 `times` 프레임들(`{t: frame}`). 읽지 못하면 빈 dict."""
    try:
        return {_r(t): f for t, f in sensitive_mod.read_frames(path, times)}
    except Exception:  # 원본이 없거나 열리지 않으면 완성본에서 뽑는다
        return {}


def _clean_source(c: Mapping[str, Any], clip_paths: Mapping[str, Any]) -> Path | None:
    """덧그림 없는 원본에서 뽑을 수 있는 후보면 그 원본 경로. 가림 구간은 원본에 가림이 없으므로 완성본에서."""
    if c.get("covered") or c.get("src_t") is None or c.get("clip") is None:
        return None
    raw = clip_paths.get(c["clip"])
    return Path(str(raw)) if raw and Path(str(raw)).is_file() else None


def extract_candidates(final: Path, cands: Sequence[Mapping[str, Any]], out_dir: Path,
                       scenes: Any = None, clip_paths: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """후보 프레임을 1280×720 JPG로. `[{path, t, segment, summary, source, note?}]`(완성본 시각 순).
    `note`(인트로 장면·순간의 까닭)는 후보에 있을 때만.

    원본 clip(`clip_paths`: clip → 파일)의 같은 순간(`src_t`)에서 뽑아 장소 카드·D-Day·자막이 없는 그림으로 만든다
    (`source: "clip"`). 원본을 읽지 못하거나 가림 구간이면 완성본의 그 시각에서 뽑는다(`source: "final"`).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("cand_*.jpg"):
        old.unlink()
    clip_paths = clip_paths or {}
    ordered = sorted(cands, key=lambda c: c["t"])
    frames: dict[int, tuple[Any, str]] = {}
    by_src: dict[Path, list[int]] = {}
    for i, c in enumerate(ordered):
        src = _clean_source(c, clip_paths)
        if src is not None:
            by_src.setdefault(src, []).append(i)
    for src, idx in by_src.items():
        got = _read_at(src, [ordered[i]["src_t"] for i in idx])
        for i in idx:
            f = got.get(_r(ordered[i]["src_t"]))
            if f is not None:
                frames[i] = (f, "clip")
    rest = [i for i in range(len(ordered)) if i not in frames]
    if rest:
        got = _read_at(final, [ordered[i]["t"] for i in rest])
        for i in rest:
            f = got.get(_r(ordered[i]["t"]))
            if f is not None:
                frames[i] = (f, "final")
    out = []
    for i, c in enumerate(ordered):
        if i not in frames:
            continue
        frame, source = frames[i]
        img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        p = save_jpeg(fit_16_9(img), out_dir / f"cand_{len(out) + 1:02d}.jpg")
        row = {"path": str(p), "t": _r(c["t"]), "segment": c.get("segment"), "source": source,
               "summary": scene_summary(scenes, c.get("clip"), c.get("src_t"))}
        if c.get("note"):
            row["note"] = str(c["note"])
        out.append(row)
    return out


def make_thumbnail(frame: Path, dest: Path) -> Path:
    with Image.open(frame) as img:
        return save_jpeg(fit_16_9(img), dest)


def choose_frame(output: Mapping[str, Any], cands: Sequence[Mapping[str, Any]],
                 warnings: list[str]) -> Mapping[str, Any]:
    """퍼블리셔가 고른 후보. 경로가 목록에 없으면 첫 후보(경고)."""
    want = str(output.get("thumbnail_frame", "")).strip()
    norm = os.path.normcase(os.path.normpath(want)) if want else ""
    for c in cands:
        if want and (want == c["path"] or norm == os.path.normcase(os.path.normpath(c["path"]))
                     or Path(want).name == Path(c["path"]).name):
            return c
    warnings.append(f"퍼블리셔가 후보에 없는 썸네일({want or '빈 값'})을 골라 첫 후보를 씀")
    return cands[0]


# ---- 설명 ----
def format_timestamp(seconds: float) -> str:
    """유튜브 챕터 시각: `0:00`, `12:05`, `1:02:03`."""
    s = max(0, int(float(seconds)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def weekday_title(date: str) -> str:
    """`2025-05-31` → `토요일`."""
    return WEEKDAYS[dt.date.fromisoformat(str(date)[:10]).weekday()] + "요일"


def chapter_rows(edl: edl_mod.EDL, starts: Sequence[tuple[float, float]],
                 manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    """구간마다 `{t(완성본 시작), clip, src_in, src_out, date}`(완성본 순)."""
    dates = {c["id"]: c.get("date") for c in manifest.get("clips", [])}
    return [{"t": _r(a), "clip": seg.clip, "src_in": float(seg.src_in), "src_out": float(seg.src_out),
             "date": dates.get(seg.clip)} for seg, (a, _) in zip(edl.segments, starts)]


def _row_for(rows: Sequence[Mapping[str, Any]], clip: str, t: float, clip_index: Mapping[str, int]) -> Mapping[str, Any]:
    """원본 지점이 든 구간. 든 구간이 없으면(잘려 나간 곳) 그 뒤 첫 구간, 그것도 없으면 마지막 구간."""
    for r in rows:
        if r["clip"] == clip and r["src_in"] - 1e-3 <= t < r["src_out"] - 1e-3:
            return r
    n = len(clip_index)
    point = (clip_index.get(clip, n), t)
    for r in rows:
        if (clip_index.get(r["clip"], n), r["src_in"]) >= point:
            return r
    return rows[-1]


def align_chapters(chapters: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
                   duration: float, clips: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """작가 챕터를 실제 구간 시작 시각에 맞추고 날짜가 바뀌는 첫 구간마다 챕터를 둔다.

    - 챕터 `{clip, t}`(원본 기준)는 그 지점이 든 구간의 시작으로, 예전 꼴 `{t_out}`은 가장 가까운 구간 시작으로.
    - 날짜가 바뀌는 첫 구간(`rows`의 `date`, 첫 구간은 0초)마다 그 날짜의 작가 챕터 중 `CHAPTER_DAY_PULL_S`
      안에서 가장 가까운 것을 그 시작으로 당기고, 없으면 "N요일" 챕터를 만든다. 날짜를 모르면 첫 챕터만 0초로.
    - 날짜 챕터를 먼저 두고, 나머지는 다른 챕터와 10초 이상 떨어지고 영상 끝 10초 밖인 것만 남긴다.
    """
    dates = {c["id"]: c.get("date") for c in clips}
    clip_index = {c["id"]: i for i, c in enumerate(clips)}
    items: list[dict[str, Any]] = []
    for ch in chapters:
        title = " ".join(str(ch.get("title", "")).split())
        if not title:
            continue
        if "clip" in ch and rows:
            row = _row_for(rows, str(ch["clip"]), float(ch.get("t", 0)), clip_index)
            t, date = float(row["t"]), dates.get(ch["clip"], row.get("date"))
        else:
            t = float(ch.get("t_out", 0))
            row = min(rows, key=lambda r: abs(float(r["t"]) - t)) if rows else None
            t, date = (float(row["t"]), row.get("date")) if row else (t, None)
        items.append({"t": t, "title": title, "date": date})
    items.sort(key=lambda c: c["t"])

    day_starts: list[tuple[float, Any]] = []
    for i, r in enumerate(rows):
        if i == 0 or (r.get("date") and r.get("date") != rows[i - 1].get("date")):
            day_starts.append((0.0 if i == 0 else float(r["t"]), r.get("date")))
    if not day_starts and items:
        day_starts = [(0.0, None)]

    pinned: list[dict[str, Any]] = []
    used: set[int] = set()
    for start, date in day_starts:
        if date is None:  # 날짜를 모르면(예전 manifest) 첫 챕터를 0초로
            near = [c for c in items if id(c) not in used][:1]
        else:
            near = [c for c in items if id(c) not in used and c["date"] == date
                    and abs(c["t"] - start) <= CHAPTER_DAY_PULL_S + 1e-6]
        if near:
            pick = min(near, key=lambda c: (abs(c["t"] - start), c["t"]))
            pick["t"] = start
            used.add(id(pick))
            pinned.append(pick)
        elif date:
            pinned.append({"t": start, "title": weekday_title(date), "date": date})

    kept: list[dict[str, Any]] = []
    for c in sorted(pinned, key=lambda c: c["t"]):
        if c["t"] == 0.0 or (all(abs(c["t"] - k["t"]) >= CHAPTER_MIN_GAP_S for k in kept)
                             and c["t"] <= duration - CHAPTER_MIN_GAP_S):
            kept.append(c)
    for c in items:
        if id(c) in used:
            continue
        if c["t"] > 0 and c["t"] <= duration - CHAPTER_MIN_GAP_S and all(
                abs(c["t"] - k["t"]) >= CHAPTER_MIN_GAP_S for k in kept):
            kept.append(c)
    return [{"t": _r(c["t"]), "title": c["title"]} for c in sorted(kept, key=lambda c: c["t"])]


def credit_texts(audio_plan: Mapping[str, Any] | None) -> list[str]:
    seen: list[str] = []
    for c in (audio_plan or {}).get("credits", []) or []:
        text = str(c.get("text", "")).strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def build_description(body: str, chapters: Sequence[Mapping[str, Any]], credits: Sequence[str],
                      credit_line: str = "") -> str:
    """설명 = 본문 + 챕터 + 음원 크레딧 + 맨 끝 한 줄(`credit_line`, 빈 글이면 없음). 부분 사이는 빈 줄."""
    parts = [body.strip()]
    if chapters:
        parts.append("\n".join(f"{format_timestamp(c['t'])} {c['title']}" for c in chapters))
    if credits:
        parts.append("음원\n" + "\n\n".join(credits))
    tail = "\n\n".join(p for p in parts[1:] if p)
    last = youtube.clean_description(credit_line)
    # 끝 줄의 자리를 먼저 떼어 둔다(길이를 다듬을 때 끝 줄이 잘리지 않게).
    limit = youtube.DESCRIPTION_MAX_BYTES - (len(last.encode("utf-8")) + 2 if last else 0)
    # 길면 본문을 줄여 챕터·크레딧을 지킨다.
    room = limit - len(tail.encode("utf-8")) - 2
    head = parts[0]
    if len(head.encode("utf-8")) > room:
        head = head.encode("utf-8")[:max(0, room)].decode("utf-8", errors="ignore").rstrip()
    text = youtube.clean_description("\n\n".join(p for p in (head, tail) if p))
    if len(text.encode("utf-8")) > limit:
        text = text.encode("utf-8")[:max(0, limit)].decode("utf-8", errors="ignore").rstrip()
    return "\n\n".join(p for p in (text, last) if p)


# ---- 경고 ----
def check_link(video_id: str, t: float) -> str:
    """올린 영상의 그 시각 링크(초 단위, 내림)."""
    return f"{youtube.video_url(video_id)}?t={max(0, int(float(t)))}"


def time_lines(times: Sequence[float], video_id: str | None, shown: int) -> list[str]:
    """시각마다 한 줄(`m:ss` + 영상 링크). `shown`개를 넘으면 마지막 줄에 "외 N곳"."""
    from .qa import mmss

    out = [f"{mmss(t)} {check_link(video_id, t)}" if video_id else mmss(t) for t in list(times)[:shown]]
    if len(times) > shown:
        out.append(f"외 {len(times) - shown}곳")
    return out


def _entry(head: str, lines: Sequence[str], video_id: str | None) -> str:
    """링크가 있으면 시각을 한 줄씩(알림에서 들여 쓴다), 없으면 예전처럼 괄호 안에 쉼표로."""
    if video_id:
        return "\n".join([head, *lines])
    return f"{head} (" + ", ".join(lines) + ")"


def sensitive_warning(qa: Mapping[str, Any] | None, video_id: str | None = None) -> str | None:
    """"꼭 볼 곳": 민감 의심 시각(`sensitive_review`). 자동 가림을 하지 않으므로 이 목록이
    유일한 안전장치라 하나도 말없이 빼지 않는다: `SENSITIVE_SHOWN`개를 넘으면 "외 N곳"을 붙인다."""
    review = [p for p in (qa or {}).get("sensitive_review") or [] if isinstance(p, Mapping) and "t_out" in p]
    if not review:
        return None
    times = sorted(float(p["t_out"]) for p in review)
    head = f"{notify.MUST_SEE_MARK} {len(times)}곳(가림 없음, 직접 확인)" + (":" if video_id else "")
    return _entry(head, time_lines(times, video_id, SENSITIVE_SHOWN), video_id)


def reference_warnings(qa: Mapping[str, Any] | None, video_id: str | None = None) -> list[str]:
    """"참고": 자막 싱크·한 색·흐림·무음·음량 차 경고를 검사 기록(`checks`의 시각)으로 다시 지어 링크를 붙인다.
    시각을 찾지 못한 `qa.json`의 경고(예전 기록 등)는 그대로 둔다."""
    from .qa import WARNING_LABELS

    qa = qa or {}
    out: list[str] = []
    labels: set[str] = set()
    for c in qa.get("checks") or []:
        if not isinstance(c, Mapping):
            continue
        data = c.get("data") or {}
        if c.get("name") == "caption_sync":
            label = "자막 싱크"
            times = [float(e["t_out"]) for e in data.get("early") or [] if isinstance(e, Mapping) and "t_out" in e]
        elif c.get("name") in WARNING_LABELS:
            label = WARNING_LABELS[str(c["name"])]
            times = [float(t) for t in data.get("times") or []]
        else:
            continue
        if not times:
            continue
        labels.add(label)
        out.append(_entry(f"{label}: {c.get('detail', '')}", time_lines(times, video_id, REFERENCE_SHOWN), video_id))
    out += [str(w) for w in qa.get("warnings") or [] if str(w).split(":", 1)[0].strip() not in labels]
    return out


def _same_text(a: Any, b: Any) -> bool:
    def norm(x: Any) -> str:
        return re.sub(r"[^0-9A-Za-z가-힣]", "", str(x))
    return norm(a) == norm(b)


def doubtful_times(story: Mapping[str, Any] | None, edl: edl_mod.EDL,
                   starts: Sequence[tuple[float, float]]) -> list[tuple[float, str]]:
    """의심 대사(`story.json`의 `doubtful` `{clip, t, text}`, 원본 기준)가 완성본에 나오는 시각과 글
    `[(완성본 초, 글)]`(완성본 순). 원본 → 완성본 환산은 `locate.to_final`과 같은 방향(`구간 시작 + out_at`)이다.
    그 구간에 같은 글의 대사 자막이 `DOUBT_MATCH_S` 안에 없으면(빠지거나 손으로 고친 자막) 넣지 않는다."""
    out: list[tuple[float, str]] = []
    for d in (story or {}).get("doubtful") or []:
        if not isinstance(d, Mapping) or d.get("clip") is None or d.get("t") is None:
            continue
        src_t, text = float(d["t"]), str(d.get("text", ""))
        for seg, (start, _end) in zip(edl.segments, starts):
            if seg.clip != d["clip"] or not seg.src_in - 1e-6 <= src_t <= seg.src_out + 1e-6:
                continue
            local = seg.out_at(src_t)
            if any(c.kind == "dialogue" and _same_text(c.text, text) and abs(float(c.t) - local) <= DOUBT_MATCH_S
                   for c in seg.captions):
                out.append((_r(start + local), text))
                break
    return sorted(out)


def doubtful_warning(story: Mapping[str, Any] | None, edl: edl_mod.EDL, starts: Sequence[tuple[float, float]],
                     video_id: str | None = None) -> str | None:
    """"참고"의 "확인할 대사": 받아쓰기 확신이 낮은 대사의 완성본 시각(링크)과 글. 없으면 None."""
    from .qa import mmss

    rows = doubtful_times(story, edl, starts)
    if not rows:
        return None
    lines = [f"{mmss(t)} {check_link(video_id, t)} \"{text}\"" if video_id else f"{mmss(t)} \"{text}\""
             for t, text in rows[:REFERENCE_SHOWN]]
    if len(rows) > REFERENCE_SHOWN:
        lines.append(f"외 {len(rows) - REFERENCE_SHOWN}개")
    return _entry(f"{DOUBT_LABEL}: 받아쓰기 확신이 낮은 대사 {len(rows)}개(들리는 말과 같은지 확인)",
                  lines, video_id)


def local_doubtful_warning(ws: Workspace, settings: Mapping[str, Any] | None) -> str | None:
    """업로드 없이 끝난 실행의 "확인할 대사"(링크 없이 완성본 시각과 글). 의심 대사가 없거나 자료를 못 읽으면 None
    (알림 때문에 끝난 실행을 실패로 만들지 않는다)."""
    try:
        story = read_json(ws.story)
        if not story.get("doubtful"):
            return None
        edl = edl_mod.EDL.model_validate(read_json(ws.edl))
        return doubtful_warning(story, edl, timeline(edl, settings).segments)
    except (OSError, ValueError, TypeError, AttributeError, StageError):
        return None


def local_warnings(ws: Workspace, doubtful: str | None = None) -> list[str]:
    """업로드 없이 끝난 실행의 완료 알림 경고: 꼭 볼 곳(민감 의심) → 참고(qa 경고, 확인할 대사 `doubtful`).
    링크 없이 완성본 시각만 적는다. `qa.json`이 없거나 못 읽으면 `doubtful`만 남긴다(알림 때문에 실패하지 않게)."""
    out: list[str] = []
    try:
        qa = read_json(ws.qa)
        must = sensitive_warning(qa)
        out = ([must] if must else []) + reference_warnings(qa)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, StageError):
        pass
    return out + ([doubtful] if doubtful else [])


def notable_warnings(plan: Mapping[str, Any], audio_plan: Mapping[str, Any] | None, duration: float,
                     qa: Mapping[str, Any] | None = None, video_id: str | None = None,
                     doubtful: str | None = None) -> list[str]:
    """완료 알림 경고: 꼭 볼 곳(민감 의심) → 참고(qa 경고, 확인할 대사 `doubtful`) → 짧음·음원 폴더.
    `video_id`가 있으면 시각마다 링크."""
    must = sensitive_warning(qa, video_id)
    out = [must] if must else []
    out += reference_warnings(qa, video_id)
    if doubtful:
        out.append(doubtful)
    if plan.get("short"):
        out.append(f"짧음: 쓸 만한 소재가 적어 {notify.format_duration(duration)}로 만들었습니다")
    for w in (audio_plan or {}).get("warnings", []) or []:
        if LIBRARY_WARNING_MARK in str(w):
            out.append(str(w))
    return out


def minor_notes(qa: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """검수자의 사소한 지적(`severity: minor`)을 완료 알림용 `(시각 m:ss, 한 줄)`로(영상 시각 순, 시각 없으면 뒤)."""
    from .qa import mmss

    issues = [i for i in ((qa or {}).get("agent_review") or {}).get("issues") or []
              if isinstance(i, Mapping) and i.get("severity") == "minor" and str(i.get("detail", "")).strip()]
    issues.sort(key=lambda i: (i.get("t_out") is None, float(i.get("t_out") or 0)))
    return [(mmss(i["t_out"]) if i.get("t_out") is not None else "-", notify.one_line(str(i["detail"])))
            for i in issues]


def dropped_bubble_count(ws: Workspace, qa: Mapping[str, Any] | None) -> int:
    """렌더에서 빠진 말풍선 수. `qa.json`에 `dropped_bubbles`가 있으면 그것, 없으면 마지막 검수 회차 기록에서 센다."""
    qa = qa or {}
    dropped = qa.get("dropped_bubbles")
    if dropped is None and qa.get("round"):
        path = ws.root / "qa" / f"round_{qa['round']}.json"
        if path.is_file():
            try:
                dropped = read_json(path).get("dropped_bubbles")
            except (OSError, ValueError):
                dropped = None
    return len(dropped) if isinstance(dropped, list) else 0


def build_prompt(title: str, writer_description: str, cands: Sequence[Mapping[str, Any]], memo: str = "",
                 settings: Mapping[str, Any] | None = None,
                 previous: tuple[str, Sequence[str]] | None = None, *,
                 fix: Sequence[str] | None = None, frame: str = "") -> str:
    """퍼블리셔 프롬프트.

    기본은 썸네일만 고르게 한다(설명은 작가 설명을 그대로 쓴다). `fix`(작가 설명이 어긴 규칙)를 주면 썸네일과 함께
    설명을 고치게 한다. `previous`(앞 설명, 어긴 규칙)를 주면 설명만 다시 쓰게 하고 후보 목록은 넣지 않는다
    (thumbnail_frame은 `frame`을 그대로 적게 한다).
    """
    facts: dict[str, Any] = {"제목(바꾸지 않음)": title, "작가 설명": writer_description or "(없음)"}
    if previous is None:
        facts["썸네일 후보(path 그대로 고르기)"] = [
            {"path": c["path"], "t_out": c["t"], "summary": guess_note(c.get("summary", ""), c.get("note", ""))}
            for c in cands]
    else:
        facts[PREVIOUS_FRAME_KEY] = frame or "(없음)"
    if settings is not None:
        facts[RULES_KEY] = rules.prompt_facts(settings)
    if memo.strip():
        facts[MEMO_KEY] = memo.strip()
    if previous is not None:
        facts["앞 설명"] = previous[0]
        facts[REWRITE_KEY] = "\n".join(f"- {p}" for p in previous[1])
        task = TASK_REWRITE
    elif fix:
        facts[FIX_KEY] = "\n".join(f"- {p}" for p in fix)
        task = TASK_FIX
    else:
        task = TASK
    return agents.compose_prompt(task, facts)


def screen_texts(edl: edl_mod.EDL) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """완성본 EDL의 대사·포인트 자막 글과 말풍선 글(설명 인용 검사용)."""
    caps = [{"text": c.text} for seg in edl.segments for c in seg.captions]
    bubs = [{"text": b.text} for seg in edl.segments for b in seg.bubbles]
    return caps, bubs


def publisher_quote_warnings(body: str, edl: edl_mod.EDL) -> list[str]:
    """퍼블리셔가 고친 설명의 따옴표 인용이 자막·말풍선에 없으면 경고(작가 설명과 같은 `story.quote_warnings`)."""
    caps, bubs = screen_texts(edl)
    out = []
    for w in story_mod.quote_warnings(body, caps, bubs):
        detail = w.split(": ", 1)[1] if w.startswith(story_mod.WRITER_CHECK_WARNING) else w
        out.append(f"{DESCRIPTION_WARNING}: 퍼블리셔가 고친 {detail}")
    return out


def settle_description(first: str, writer_description: str, settings: Mapping[str, Any] | None,
                       rewrite: Callable[[Sequence[str]], str], warnings: list[str]) -> str:
    """설명 규칙(`rules.check_description`)에 맞는 설명 본문을 정한다.

    퍼블리셔 설명이 어기면 위반을 붙여 `rewrite`로 한 번 다시 쓰게 하고, 그래도 어기면 작가 설명을 쓴다. 작가 설명도
    어기면 경고와 함께 작가 설명을 그대로 쓴다(작가 설명이 비면 다시 쓴 설명). 퍼블리셔 설명이 비면 작가 설명을 쓴다.
    """
    writer = writer_description.strip()
    body = first.strip()
    if body:
        problems = rules.check_description(body, settings)
        if not problems:
            return body
        again = str(rewrite(problems) or "").strip()
        again_problems = rules.check_description(again, settings) if again else ["비어 있음"]
        if not again_problems:
            warnings.append(f"{DESCRIPTION_WARNING}: 퍼블리셔 설명이 규칙을 어겨 다시 쓰게 함({', '.join(problems)})")
            return again
        if not writer:
            warnings.append(f"{DESCRIPTION_WARNING}: 다시 쓴 설명도 규칙을 어겼지만 그대로 올림"
                            f"({', '.join(again_problems)})")
            return again or body
        fallback = f"퍼블리셔 설명이 다시 써도 규칙을 어겨({', '.join(again_problems)}) 작가 설명을 씀"
    else:
        fallback = ""
    writer_problems = rules.check_description(writer, settings)
    if writer_problems:
        warnings.append(f"{DESCRIPTION_WARNING}: " + (fallback + ". " if fallback else "")
                        + f"작가 설명도 규칙을 어겼지만 그대로 올림({', '.join(writer_problems)})")
    elif fallback:
        warnings.append(f"{DESCRIPTION_WARNING}: {fallback}")
    return writer


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def final_signature(final: Path) -> dict[str, Any]:
    """완성본 지문: 파일 크기와 수정 시각(초, 소수 셋째 자리)."""
    st = final.stat()
    return {"size": int(st.st_size), "mtime": _r(st.st_mtime)}


def _parse_time(text: Any) -> float | None:
    try:
        when = dt.datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.astimezone()
    return when.timestamp()


def is_remade(done: Mapping[str, Any], final: Path) -> bool:
    """올린 뒤 완성본을 다시 만들었는가. 지문이 있으면 지문 비교, 없으면(예전 기록) 수정 시각 > `uploaded_at`."""
    now = final_signature(final)
    sig = done.get("final_sig")
    if isinstance(sig, Mapping):
        try:
            return int(sig.get("size", -1)) != now["size"] or abs(float(sig.get("mtime", 0)) - now["mtime"]) > 1e-3
        except (TypeError, ValueError):
            return True
    uploaded = _parse_time(done.get("uploaded_at"))
    return uploaded is not None and now["mtime"] > uploaded


def _superseded(done: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(x) for x in done.get("superseded") or [] if isinstance(x, Mapping)]


def superseded_list(done: Mapping[str, Any]) -> list[dict[str, Any]]:
    """이전 기록의 `superseded`에 이전 영상(`done`)을 더한 목록."""
    return _superseded(done) + [{"video_id": done.get("video_id"),
                                 "url": done.get("url") or youtube.video_url(str(done.get("video_id"))),
                                 "uploaded_at": done.get("uploaded_at")}]


def _set_thumbnail(uploader: youtube.Uploader, video_id: str, thumb: Path, warnings: list[str]) -> bool:
    try:
        uploader.set_thumbnail(video_id, thumb)
        return True
    except Exception as e:  # 채널 인증이 없으면 실패한다. 업로드는 성공으로 본다.
        warnings.append(f"썸네일 설정 실패(업로드는 됨): {notify.one_line(e)}")
        return False


# ---- 단계 ----
def run(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    uploader: youtube.Uploader | None = None,
    **call_kwargs: Any,
) -> dict[str, Any]:
    """publish 단계를 실행하고 `upload.json` 내용을 돌려준다."""
    ws = Workspace(input_dir)
    if settings is None:
        settings = load_settings()

    qa = load_json_file(ws.qa, "qa.json", "qa")
    if qa.get("passed") is not True:
        raise StageError("검수를 통과하지 않은 영상이라 업로드하지 않습니다(qa.json passed가 true 아님)")
    final = ws.final_video
    if not final.is_file():
        raise StageError(f"최종 영상이 없습니다(render 먼저): {final}")

    superseded: list[dict[str, Any]] = []
    if ws.upload.is_file():
        done = read_json(ws.upload)
        if done.get("video_id"):
            if not is_remade(done, final):
                return _resume(ws, done, uploader)
            superseded = superseded_list(done)  # 다시 만든 완성본: 새로 올리고 이전 영상은 기록만 남긴다
        else:
            superseded = _superseded(done)

    # 후보 프레임 추출·퍼블리셔 호출보다 먼저 업로드 자격을 본다(다 만든 뒤 invalid_scope로 실패).
    uploader = uploader or default_uploader(settings)
    check_credentials(uploader)
    last_line = credit_line(settings)  # 설정 값이 틀리면 퍼블리셔 호출 전에 멈춘다

    manifest =load_json_file(ws.manifest, "manifest.json", "ingest")
    plan = load_json_file(ws.plan, "plan.json", "plan")
    story = load_json_file(ws.story, "story.json", "story")
    edl = edl_mod.EDL.model_validate(load_json_file(ws.edl, "edl.json", "edit"))
    audio_plan = read_json(ws.audio_plan) if ws.audio_plan.is_file() else None
    scenes = read_json(ws.scenes) if ws.scenes.is_file() else None
    title = youtube.clean_title(plan.get("title") or (manifest.get("week") or {}).get("title") or "")

    duration = probe(final).duration_s
    tl = timeline(edl, settings)
    warnings: list[str] = []  # 썸네일·설명 경고. 확인할 시각 목록은 링크를 달려고 업로드 뒤에 앞에 붙인다

    clip_rows = manifest.get("clips", [])
    times = candidate_times(edl, tl.segments, duration, dates={c["id"]: c.get("date") for c in clip_rows},
                            intro=story.get("intro_moment"), moments=plan.get("must_moments"))
    cands = extract_candidates(final, times, ws.root / "publish", scenes,
                               clip_paths={c["id"]: c.get("path") for c in clip_rows})
    if not cands:
        raise StageError(f"썸네일 후보 프레임을 뽑지 못했습니다: {final}")
    call = call or agents.run
    writer_desc = str(story.get("description", "")).strip()
    memo = read_memo(input_dir)
    # 작가 설명이 규칙을 지키면 그대로 쓰고 퍼블리셔는 썸네일만 고른다. 어길 때(비었을 때)만 설명을 고치게 한다.
    fix = (rules.check_description(writer_desc, settings) if writer_desc else ["작가 설명이 비어 있음"]) or None
    output = call(ROLE, build_prompt(title, writer_desc, cands, memo, settings, fix=fix), add_dirs=[ws.root],
                  settings=settings, **call_kwargs)
    chosen = choose_frame(output, cands, warnings)
    thumb = make_thumbnail(Path(chosen["path"]), ws.thumbnail)

    if fix is None:
        body = writer_desc  # 옛 답처럼 description이 들어 있어도 쓰지 않는다
    else:
        first = str(output.get("description", "")).strip()

        def rewrite(problems: Sequence[str]) -> str:
            again = call(ROLE, build_prompt(title, writer_desc, cands, memo, settings, (first, problems),
                                            frame=chosen["path"]),
                         add_dirs=[ws.root], settings=settings, **call_kwargs)
            return str(again.get("description", ""))

        body = settle_description(first, writer_desc, settings, rewrite, warnings)
        if body != writer_desc:
            warnings += publisher_quote_warnings(body, edl)
    chapters = align_chapters(story.get("chapters", []), chapter_rows(edl, tl.segments, manifest), duration,
                              manifest.get("clips", []))
    description = build_description(body, chapters, credit_texts(audio_plan), last_line)

    final_sig = final_signature(final)
    video_id = upload_video(uploader, final, title, description, (manifest.get("week") or {}).get("start"),
                            log=stage_log(ws), session=upload_session_path(ws), session_key=session_key(final_sig, settings))
    warnings[:0] = notable_warnings(plan, audio_plan, duration, qa, video_id,
                                    doubtful_warning(story, edl, tl.segments, video_id))
    result = {
        "video_id": video_id, "url": youtube.video_url(video_id), "privacy": youtube.PRIVACY,
        "title": title, "duration_s": _r(duration), "description": description,
        "thumbnail": str(thumb), "thumbnail_frame": chosen["path"], "thumbnail_reason": output.get("thumbnail_reason", ""),
        "thumbnail_set": False, "short": bool(plan.get("short")), "warnings": warnings, "uploaded_at": _now_iso(),
        "final_sig": final_sig, "reuploaded": bool(superseded), "superseded": superseded,
    }
    write_json(ws.upload, result)  # 썸네일 설정 전에 남겨 두어 다시 실행해도 같은 완성본은 두 번 올리지 않게 한다
    save_published_edl(ws)
    result["thumbnail_set"] = _set_thumbnail(uploader, video_id, thumb, warnings)
    write_json(ws.upload, result)
    return result


def default_uploader(settings: Mapping[str, Any] | None) -> youtube.YouTubeUploader:
    """설정 `[publish] made_for_kids`·`category_id`를 따르는 기본 업로더. 값이 틀리면 `StageError`."""
    try:
        return youtube.YouTubeUploader(**youtube.publish_options(settings))
    except youtube.YouTubeError as e:
        raise StageError(str(e)) from e


def credit_line(settings: Mapping[str, Any] | None) -> str:
    """설명 맨 끝 한 줄(`rules.credit_line`). 설정 `[publish] credit` 값이 틀리면 `StageError`."""
    try:
        return rules.credit_line(settings)
    except SettingsError as e:
        raise StageError(str(e)) from e


def upload_session_path(ws: Workspace) -> Path:
    """이어 올리기 세션 파일(`publish/upload_session.json`)."""
    return ws.root / "publish" / UPLOAD_SESSION


def session_key(final_sig: Mapping[str, Any], settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """이어 올려도 되는지 보는 열쇠: 완성본 지문과 아동용·카테고리 설정. 이어 올리면 처음 보낸 메타데이터가 그대로
    쓰이므로, 그 설정을 바꾼 뒤에는 처음부터 올린다."""
    try:
        return {**final_sig, **youtube.publish_options(settings)}
    except youtube.YouTubeError as e:
        raise StageError(str(e)) from e


def stage_log(ws: Workspace) -> Callable[[str], None]:
    """run.log에 `[publish]` 줄을 덧붙이는 함수."""
    from ..pipeline import RunLog

    log = RunLog(ws.logs_dir / "run.log", echo=False)
    return lambda message: log(message, ROLE_STAGE)


def progress_logger(total_bytes: int, log: Callable[[str], None], step: int = PROGRESS_STEP) -> Callable[[float], None]:
    """업로드 진행(0~1)을 받아 `step`% 단위로 한 번씩 `업로드 40% (2.9/7.2GB)` 줄을 남기는 콜백.
    한 번에 여러 단위를 건너뛰면 마지막 단위만 남긴다(이어 올리기 첫 진행도 같음)."""
    last = [0]

    def on_progress(fraction: float) -> None:
        f = min(1.0, max(0.0, float(fraction)))
        pct = int(f * 100 + 1e-9) // step * step
        if pct > last[0]:
            last[0] = pct
            log(f"업로드 {pct}% ({youtube.gb(f * total_bytes)}/{youtube.gb(total_bytes)}GB)")

    return on_progress


def upload_video(uploader: youtube.Uploader, final: Path, title: str, description: str,
                 recording_date: Any = None, *, log: Callable[[str], None] | None = None,
                 session: Path | None = None, session_key: Any = None) -> str:
    """업로드. 업로더가 받는 것만 넘긴다(받지 않는 예전 업로더는 그대로 부른다): `recording_date`(주 시작일),
    `log`가 있으면 `on_progress`(10% 단위 진행 기록)·`on_note`(이어 올리기 알림), `session`·`session_key`(이어 올리기)."""
    extra: dict[str, Any] = {"recording_date": recording_date, "session": session,
                             "session_key": session_key if session is not None else None}
    if log is not None:
        try:
            size = int(Path(final).stat().st_size)
        except OSError:
            size = 0
        extra["on_progress"] = progress_logger(size, log)
        extra["on_note"] = log
    extra = {k: v for k, v in extra.items() if v is not None}
    if extra:
        try:
            params = inspect.signature(uploader.upload).parameters
        except (TypeError, ValueError):
            params = {}
        anything = any(p.kind is p.VAR_KEYWORD for p in params.values())
        extra = {k: v for k, v in extra.items() if anything or k in params}
    return uploader.upload(final, title=title, description=description, **extra)


def check_credentials(uploader: Any) -> None:
    """업로더에 `check_credentials`가 있으면 불러 자격을 확인한다. 실패하면 `StageError`(다시 로그인 안내)."""
    check = getattr(uploader, "check_credentials", None)
    if not callable(check):
        return
    try:
        check()
    except youtube.YouTubeError as e:
        raise StageError(f"유튜브 업로드 자격 확인 실패(영상은 그대로 남음): {e}") from e


def save_published_edl(ws: Workspace, *, overwrite: bool = True) -> Path | None:
    """올라간 판의 편집 목록을 `_jianepd/published/edl.json`으로 남긴다. `overwrite`가 거짓이면 없을 때만."""
    dest = locate.published_edl_path(ws)
    if not ws.edl.is_file() or (dest.is_file() and not overwrite):
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ws.edl, dest)
    return dest


# ---- 사후: 제목·설명·썸네일만 고치기(meta 명령) ----
def rebuild_description(ws: Workspace, body: str | None = None, *, settings: Mapping[str, Any] | None = None,
                        duration: float | None = None) -> str:
    """지금 `story.json`·`edl.json`·`audio_plan.json`으로 설명(본문 + 챕터 + 크레딧)을 다시 짓는다.
    본문은 `body`(주면) 또는 작가 설명(`story.json`의 `description`). 맨 끝 한 줄(`credit_line`)도 붙인다.
    챕터 시각은 올라간 판(`published/edl.json`)이 있으면 그 판으로 센다(고치는 것은 이미 올린 영상이다)."""
    settings = load_settings() if settings is None else settings
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    story = load_json_file(ws.story, "story.json", "story")
    edl = edl_mod.EDL.model_validate(load_json_file(locate.basis_path(ws), "edl.json", "edit"))
    audio_plan = read_json(ws.audio_plan) if ws.audio_plan.is_file() else None
    if duration is None:
        duration = probe(ws.final_video).duration_s
    tl = timeline(edl, settings)
    chapters = align_chapters(story.get("chapters", []), chapter_rows(edl, tl.segments, manifest), float(duration),
                              manifest.get("clips", []))
    text = str(story.get("description", "")) if body is None else body
    return build_description(text, chapters, credit_texts(audio_plan), credit_line(settings))


def update_meta(
    input_dir: str | os.PathLike[str],
    *,
    title: str | None = None,
    description: str | None = None,
    thumbnail: str | os.PathLike[str] | None = None,
    rebuild: bool = False,
    settings: dict[str, Any] | None = None,
    uploader: youtube.Uploader | None = None,
) -> dict[str, Any]:
    """올린 영상(`upload.json`의 `video_id`)의 제목·설명·썸네일만 고친다. 다시 올리지 않는다.

    - 제목·설명: `title`·`description`(글)을 주거나 `rebuild`면 `rebuild_description`(본문은 `description`이 있으면
      그 글, 없으면 작가 설명)으로 짓고 `update_metadata`(videos.update, 카테고리 그대로)를 한 번 부른다.
      주지 않은 쪽은 `upload.json`의 지금 값을 그대로 보낸다.
    - 썸네일: 이미지를 1280×720 JPG로 `thumbnail.jpg`에 만들고 `set_thumbnail`(thumbnails.set).
    결과를 `upload.json`의 `title`·`description`·`thumbnail`·`thumbnail_set`·`meta_updated_at`에 적는다.
    """
    ws = Workspace(input_dir)
    done = read_json(ws.upload) if ws.upload.is_file() else {}
    video_id = str(done.get("video_id") or "")
    if not video_id:  # 유튜브 로그인은 보지 않고 끝낸다(업로드를 쓰지 않는 사용자)
        raise StageError("유튜브에 업로드하지 않은 주차입니다. 고칠 영상이 없습니다(upload.json에 video_id 없음)")
    if title is None and description is None and thumbnail is None and not rebuild:
        raise StageError("고칠 것이 없습니다(--title, --description-file, --thumbnail, --rebuild-description 중 하나)")
    image = Path(thumbnail) if thumbnail is not None else None
    if image is not None and not image.is_file():
        raise StageError(f"썸네일 이미지가 없습니다: {image}")
    fitted = None
    if image is not None:  # 유튜브를 고치기 전에 읽어 본다(같은 thumbnail.jpg를 다시 줘도 된다)
        try:
            with Image.open(image) as img:
                fitted = fit_16_9(img)
        except OSError as e:
            raise StageError(f"썸네일 이미지를 읽지 못했습니다: {image} ({e})") from e

    new_title = youtube.clean_title(title) if title is not None else str(done.get("title") or "")
    if rebuild:
        dur = done.get("duration_s")
        new_desc = rebuild_description(ws, description, settings=settings,
                                       duration=float(dur) if dur is not None else None)
    elif description is not None:
        new_desc = youtube.clean_description(description)
    else:
        new_desc = str(done.get("description") or "")

    uploader = uploader or default_uploader(settings)
    check_credentials(uploader)
    if title is not None or description is not None or rebuild:
        try:
            uploader.update_metadata(video_id, title=new_title, description=new_desc)
        except youtube.YouTubeError as e:
            raise StageError(f"제목·설명을 고치지 못했습니다: {e}") from e
        done["title"], done["description"] = new_title, new_desc
    if fitted is not None:
        thumb = save_jpeg(fitted, ws.thumbnail)
        done["thumbnail"] = str(thumb)
        try:
            uploader.set_thumbnail(video_id, thumb)
        except Exception as e:  # 제목·설명은 이미 고쳤으니 기록은 남기고 알린다
            done["thumbnail_set"] = False
            done["meta_updated_at"] = _now_iso()
            write_json(ws.upload, done)
            raise StageError(f"썸네일 설정 실패: {notify.one_line(e)}") from e
        done["thumbnail_set"] = True
    done["meta_updated_at"] = _now_iso()
    write_json(ws.upload, done)
    return done


def _resume(ws: Workspace, done: dict[str, Any], uploader: youtube.Uploader | None) -> dict[str, Any]:
    """이미 올린 같은 완성본: 썸네일 설정만 못 했으면 다시 시도한다. 새로 올리지 않았으니 `reuploaded`는 끈다.
    올라간 판의 편집 목록이 없으면(예전 주차) 지금 `edl.json`으로 남긴다."""
    save_published_edl(ws, overwrite=False)
    if done.get("reuploaded"):
        done["reuploaded"] = False
        write_json(ws.upload, done)
    if done.get("thumbnail_set") or not Path(done.get("thumbnail") or ws.thumbnail).is_file():
        return done
    warnings = [w for w in done.get("warnings", []) if not str(w).startswith("썸네일 설정 실패")]
    uploader = uploader or youtube.YouTubeUploader()
    done["thumbnail_set"] = _set_thumbnail(uploader, done["video_id"], Path(done.get("thumbnail") or ws.thumbnail),
                                           warnings)
    done["warnings"] = warnings
    write_json(ws.upload, done)
    return done

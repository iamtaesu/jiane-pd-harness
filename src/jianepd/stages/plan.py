"""PD 단계: `scenes.json`과 manifest로 이번 주 길이·날짜별 배분·영상 종류를 정해 `plan.json`을 쓴다.

코드가 계산하는 사실(PD에게 그대로 준다)
- 날짜별 소재 길이: 점수 7 이상·5 이상·4 이상 창 길이 합, 아이 주인공·어른 구간 길이.
- 편집 필수 지침의 반드시 넣을 순간(`must_moments.build`: 친구와 어울림·웃음·적극적 행동·대화의 핵심 순간).
  `plan.json`의 `must_moments`에 남기고 작가 순서와 편집 길이 줄이기가 지킨다. 날마다 그날 순간 길이 합(`must_s`)
  이상을 배분한다.
- 길이 규칙: `target = clamp(하이라이트 소재 길이, target_min_s, target_max_s)`. 하이라이트 소재는 점수 7 이상 창과
  반드시 넣을 순간 범위를 합친(겹침은 한 번) 길이다(`highlight_s`). `target_min_s`는 하한일 뿐 맞출 목표가 아니다
  (하이라이트가 적으면 하한 안팎, 많으면 `target_max_s`까지). 두 값은 설정 `[edit]`에서 읽는다
  (`config.length_settings`). 점수 4 이상 합이
  `target_min_s`보다 짧으면 그 소재 길이(+인트로·아웃트로)를 목표로 하고 "짧음"으로 표시한다.
- 날마다 최소: 점수 5 이상 소재가 1분 이상인 날은 최소 60초.
- 영상 종류: 쓸 만한(점수 4 이상) 창 중 아이 주인공·어른 구간이 있는지로 child|adult|mixed.
  제목은 영상 종류와 관계없이 항상 `['YY.M.D~D] <앞말> <이름> N주차 일상`이다(앞말은 설정 `[style] title_prefix`).

PD에게 주는 날짜별 요약은 clip당 한 줄(`clip_rows`)이라 하루의 모든 clip을 본다. 주차 폴더의 사용자 메모(`메모.txt`)가
있으면 프롬프트에 사실로 싣는다(요약은 프리뷰어의 장면 짐작이라 메모와 다르면 메모를 따른다). 메모를 고치면 plan부터 다시 돈다.
PD는 꼭 넣을 장면 `must_include: [{clip, start, end, why}]`(6개까지, 선택)를 정할 수 있다. 코드는 manifest에 없는
clip·뒤집힌 범위를 빼고 원본 길이로 잘라 `plan.json`에 남긴다. 작가 단계가 순서에 넣고 편집 단계가 길이를 줄일 때 지킨다.
프리뷰어의 목욕·탈의 판정 창(`bath_or_undressed`)과 겹치는 범위는 꼭 넣을 장면에서 빼고 경고를 남긴다(그 장면을
고정·보호하지 않는다. 장면 자체는 점수로 겨루고 `must_moments`는 그대로다). PD에게 주는 clip 한
줄에는 그 clip의 판정 창 길이 합 `bath_s`를 싣는다.

날짜별 배분은 코드가 기본 배분(`default_per_day`: 날마다 하한을 먼저 주고 남은 몫을 `highlight_s − must_s` 비율로)을
만들어 PD에게 주고, PD가 날 사이로 조정한다. `finalize`는 하한을 올린 뒤 배분 합을 본편 길이 × `PER_DAY_OVERLAP`
(±`PER_DAY_SUM_TOL`)에 맞춘다(하한을 넘는 몫만 같은 비율로 줄이거나 늘리고 `warnings`에 남긴다). story 단계가 작가
순서의 날짜별 길이를 이 배분과 견줘 `[edit] day_share_tolerance`를 넘게 다르면 경고한다.

PD 답은 판단(배분·메모·꼭 넣을 장면)만 받아들이고, 규칙으로 정해지는 값(`target_s`, 제목, 영상 종류, 날마다 최소,
촬영하지 않은 날 제외, 배분 합)은 코드가 맞춘다. 스키마에서 `target_s`·`title`은 선택 칸이고(옛 답 호환), PD의
`video_kind`가 코드 판정과 다르면 코드 판정을 쓰고 경고만 남긴다.
`plan.json` = `{target_s, per_day_s, video_kind, title, notes}`에
`short`(짧음 여부)와 `warnings`(코드가 고친 내용)를 더한 것.

이 모듈의 `read_json`·`write_json`·`load_json_file`은 story·edit·sound 단계도 같이 쓴다.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .. import agents
from .. import intro as intro_mod
from .. import must_moments as must_mod
from .. import profile
from ..config import length_settings, load_settings
from ..edl import DAY_MIN_S, DAY_MIN_SCORE, OUTRO_XFADE_S
from ..ingest import DEFAULT_TITLE_PREFIX, title_prefix, week_title
from ..workspace import Workspace

ROLE = "pd"
HIGHLIGHT_SCORE = 7  # 목표 길이를 정하는 하이라이트 점수
USABLE_SCORE = 4  # 쓸 만한 소재 점수
MAX_CLIP_SUMMARIES = 2  # clip 한 줄에 보여 줄 대표 요약 수
MAX_MUST_INCLUDE = 6  # PD가 정하는 꼭 넣을 장면 수 상한
MIN_MUST_PIECE_S = 1.0  # 목욕·탈의 판정 창을 빼고 남은 꼭 넣을 장면 조각의 최소 길이
SHORT_NOTE = "짧음"
PER_DAY_OVERLAP = 1.035  # 배분 합 = 본편 길이 × 이 값(구간 사이 겹침 3~4%만큼 크게)
PER_DAY_SUM_TOL = 0.02  # 배분 합이 이 비율 안이면 그대로 둔다
BODY_NOTE = (
    "본편 길이 = target_s − intro_s − outro_s + 아웃트로 겹침. 실제 영상은 구간 사이 겹침(crossfade)만큼 줄어드니 "
    "per_day_s 배분 합은 본편 길이보다 3~4% 크게 잡는다(합은 코드가 맞추니 날 사이 비율만 정하면 된다)."
)
DEFAULT_PER_DAY_KEY = "코드 기본 배분(per_day_s, 이번 주 이야기에 맞게 날 사이로 옮기기만 해)"
WISH_MARK = "편집 희망:"  # 메모에서 편집 주문인 줄의 머리말
WISH_SCENES_KEY = "장면별 시각과 요약(편집 희망에 맞는 장면을 찾을 때 쓴다. start·end는 원본 초)"
TASK = (
    "이번 주 영상의 날짜별 배분·메모·꼭 넣을 장면을 정해 줘. 아래 사실(길이 규칙 계산값, 날짜별 소재 길이, "
    "코드 기본 배분)은 코드가 잰 값이니 그대로 믿어. 목표 길이·제목·영상 종류는 코드가 정한다."
)

Caller = Callable[..., dict[str, Any]]


class StageError(RuntimeError):
    """편집 단계(plan·story·edit·sound) 실패(앞 단계 결과 없음 등)."""


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_json_file(path: Path, what: str, stage: str) -> Any:
    """앞 단계 파일을 읽는다. 없으면 `StageError`."""
    if not Path(path).is_file():
        raise StageError(f"{what}이(가) 없습니다({stage} 먼저): {path}")
    return read_json(path)


def scene_rows(scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return list(scenes.get("windows", [])) if isinstance(scenes, Mapping) else list(scenes)


def is_child(w: Mapping[str, Any]) -> bool:
    return bool(w.get("child_main")) and not bool(w.get("adult_only"))


def is_excluded(w: Mapping[str, Any]) -> bool:
    return w.get("sensitive") == "exclude"


def bath_windows(scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None) -> dict[str, list[tuple[float, float]]]:
    """clip별 프리뷰어 목욕·탈의 판정 창 `(start, end)`(촬영 순). 칸이 없는 옛 `scenes.json`은 판정 없음."""
    out: dict[str, list[tuple[float, float]]] = {}
    for w in scene_rows(scenes or {}):
        if w.get("bath_or_undressed"):
            out.setdefault(str(w["clip"]), []).append((float(w["start"]), float(w["end"])))
    return {cid: sorted(r) for cid, r in out.items()}


def bath_overlap(bath: Mapping[str, Sequence[tuple[float, float]]], clip: Any, start: float, end: float) -> bool:
    """(clip, start~end)가 목욕·탈의 판정 창과 겹치는지. `start == end`면 그 시각이 창 안인지."""
    for a, b in bath.get(str(clip), ()):
        if (start < b and a < end) if end > start else (a - 1e-6 <= start < b - 1e-6):
            return True
    return False


# ---- 사실 계산 ----
def _clock(captured_at: Any) -> str:
    """촬영 시각 ISO 문자열에서 `시:분`(읽지 못하면 빈 값)."""
    try:
        return dt.datetime.fromisoformat(str(captured_at)).strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


def clip_rows(manifest: Mapping[str, Any], scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """날짜마다 clip당 한 줄(촬영 순): 촬영 시각(시:분), 길이, 최고 점수, 점수 7 이상인 초, 목욕·탈의 판정 초
    `bath_s`(제외 창을 포함한 판정 창 길이 합, 겹침은 한 번), 대표 요약 2개까지.

    대표 요약은 점수 높은 창부터(같으면 앞 창) 서로 다른 요약을 고른다. 제외 판정 창은 보지 않는다."""
    by_clip: dict[str, list[Mapping[str, Any]]] = {}
    for w in scene_rows(scenes):
        if not is_excluded(w):
            by_clip.setdefault(w["clip"], []).append(w)
    bath = bath_windows(scenes)
    out: dict[str, list[dict[str, Any]]] = {}
    clips = sorted(enumerate(manifest.get("clips", [])), key=lambda ic: (str(ic[1].get("captured_at", "")), ic[0]))
    for _, c in clips:
        rows = by_clip.get(c["id"], [])
        ranked = sorted(rows, key=lambda w: (-float(w.get("highlight", 0) or 0), float(w["start"])))
        summaries: list[str] = []
        for w in ranked:
            text = str(w.get("summary", "")).strip()
            if text and text not in summaries:
                summaries.append(text)
            if len(summaries) >= MAX_CLIP_SUMMARIES:
                break
        hl7 = sum(float(w["end"]) - float(w["start"]) for w in rows
                  if float(w.get("highlight", 0) or 0) >= HIGHLIGHT_SCORE)
        out.setdefault(c["date"], []).append({
            "clip": c["id"], "time": _clock(c.get("captured_at")), "duration_s": _r(float(c.get("duration_s") or 0)),
            "best": int(max((float(w.get("highlight", 0) or 0) for w in rows), default=0)),
            "hl7_s": _r(hl7), "bath_s": _r(_union_s(bath.get(c["id"], []))), "summaries": summaries,
        })
    return out


def _union_s(ranges: Sequence[tuple[float, float]]) -> float:
    """범위들을 합친 길이(겹침은 한 번)."""
    total, end = 0.0, None
    start = None
    for a, b in sorted(ranges):
        if end is None or a > end:
            if end is not None:
                total += end - start
            start, end = a, b
        else:
            end = max(end, b)
    if end is not None:
        total += end - start
    return total


def day_stats(manifest: Mapping[str, Any], scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]],
              must: Sequence[Mapping[str, Any]] = ()) -> dict[str, dict[str, Any]]:
    """촬영 날짜마다 소재 길이 합(초)과 clip당 한 줄 요약(`clip_rows`). 제외 판정 창은 세지 않는다.

    `must`(반드시 넣을 순간)를 주면 날마다 그 길이 합 `must_s`와, 점수 7 이상 창과 순간 범위를 합친 하이라이트
    소재 길이 `highlight_s`를 더한다(주지 않으면 `highlight_s` = `hl7_s`)."""
    clip_date = {c["id"]: c["date"] for c in manifest.get("clips", [])}
    out: dict[str, dict[str, Any]] = {}
    for c in manifest.get("clips", []):
        out.setdefault(c["date"], {"clips": 0, "raw_s": 0.0, "hl7_s": 0.0, "hl5_s": 0.0, "hl4_s": 0.0,
                                   "child_s": 0.0, "adult_s": 0.0})
        out[c["date"]]["clips"] += 1
        out[c["date"]]["raw_s"] += float(c.get("duration_s") or 0)
    for w in scene_rows(scenes):
        day = clip_date.get(w["clip"])
        if day is None or is_excluded(w):
            continue
        d = out[day]
        length = float(w["end"]) - float(w["start"])
        hl = float(w.get("highlight", 0) or 0)
        if hl >= HIGHLIGHT_SCORE:
            d["hl7_s"] += length
        if hl >= DAY_MIN_SCORE:
            d["hl5_s"] += length
        if hl >= USABLE_SCORE:
            d["hl4_s"] += length
            if is_child(w):
                d["child_s"] += length
            elif w.get("adult_only"):
                d["adult_s"] += length
    ranges: dict[str, dict[str, list[tuple[float, float]]]] = {}
    for w in scene_rows(scenes):
        day = clip_date.get(w["clip"])
        if day is None or is_excluded(w) or float(w.get("highlight", 0) or 0) < HIGHLIGHT_SCORE:
            continue
        ranges.setdefault(day, {}).setdefault(w["clip"], []).append((float(w["start"]), float(w["end"])))
    for day in out:
        out[day]["must_s"] = 0.0
    for m in must:
        day = clip_date.get(m["clip"])
        if day is None:
            continue
        out[day]["must_s"] += float(m["end"]) - float(m["start"])
        ranges.setdefault(day, {}).setdefault(m["clip"], []).append((float(m["start"]), float(m["end"])))
    for day, d in out.items():
        d["highlight_s"] = sum(_union_s(r) for r in ranges.get(day, {}).values())
    rows = clip_rows(manifest, scenes)
    for day, d in out.items():
        for k in ("raw_s", "hl7_s", "hl5_s", "hl4_s", "child_s", "adult_s", "must_s", "highlight_s"):
            d[k] = _r(d[k])
        d["clip_rows"] = rows.get(day, [])
    return dict(sorted(out.items()))


def length_rule(stats: Mapping[str, Mapping[str, Any]], settings: Mapping[str, Any]) -> dict[str, Any]:
    """길이 규칙 계산값 `{target_s, short, highlight_s, usable_s, min_s, max_s, intro_s, outro_s}`에 지시문이 이름으로
    부르는 설정 값 `target_min_s`·`target_max_s`·`tolerance_s`(완성 영상 길이)와 `max_cut_s`(권장 장면 길이)를 더한 것.
    `min_s`·`max_s`는 `target_min_s`·`target_max_s`와 같은 값이다.

    인트로·아웃트로 길이는 `intro.card_duration`(설정 `[style]`의 카드 파일 길이, `generated`면 만든 카드 길이)."""
    lengths = length_settings(settings)
    lo, hi = lengths.target_min_s, lengths.target_max_s
    intro_s = intro_mod.card_duration(settings, "intro")
    outro_s = intro_mod.card_duration(settings, "outro")
    hl = sum(float(d.get("highlight_s", d["hl7_s"])) for d in stats.values())
    usable = sum(float(d["hl4_s"]) for d in stats.values())
    if usable < lo:
        # 쓸 만한 소재가 설정 최소(target_min_s)보다 짧으면 그 길이로(인트로·아웃트로 포함, 아웃트로 겹침 뺌)
        target = min(lo, usable + intro_s + outro_s - OUTRO_XFADE_S) if usable > 0 else 0.0
        short = True
    else:
        target = min(max(hl, lo), hi)
        short = False
    return {"target_s": _r(target), "short": short, "highlight_s": _r(hl), "usable_s": _r(usable),
            "min_s": lo, "max_s": hi, "intro_s": _r(intro_s), "outro_s": _r(outro_s),
            **lengths.facts(), "max_cut_s": lengths.max_cut_s}


def body_s(rule: Mapping[str, Any]) -> float:
    """본편 길이: 목표 길이에서 인트로·아웃트로를 빼고 아웃트로 겹침을 더한 값."""
    return _r(max(0.0, float(rule["target_s"]) - float(rule["intro_s"]) - float(rule["outro_s"]) + OUTRO_XFADE_S))


def video_kind(stats: Mapping[str, Mapping[str, Any]]) -> str:
    """쓸 만한 소재 중 아이 주인공·어른 구간이 있는지로 child|adult|mixed. 둘 다 없으면 child."""
    child = sum(float(d["child_s"]) for d in stats.values()) > 0
    adult = sum(float(d["adult_s"]) for d in stats.values()) > 0
    if adult and not child:
        return "adult"
    if adult and child:
        return "mixed"
    return "child"


def title_for(manifest: Mapping[str, Any], kind: str = "child", child_name: str = "",
              prefix: str = DEFAULT_TITLE_PREFIX) -> str:
    """manifest 주 정보로 제목. 영상 종류(`kind`)와 관계없이 항상 `['YY.M.D~D] <앞말> <아이 이름> N주차 일상`.
    `child_name`은 프로필의 아이 이름(`profile.child_name`), `prefix`는 제목 앞말(`ingest.title_prefix`: 설정
    `[style] title_prefix`, 빈 값이면 앞말 없이).

    `kind`는 호환을 위해 받지만 제목에 영향을 주지 않는다. 주 정보가 모자라면 manifest 제목.
    """
    week = manifest.get("week") or {}
    try:
        start = dt.date.fromisoformat(str(week["start"]))
        end = dt.date.fromisoformat(str(week["end"]))
        number = int(week["number"])
    except (KeyError, TypeError, ValueError):
        return str(week.get("title") or "")
    return week_title(start, end, number, "child", child_name, prefix)


def must_moments_for(ws: Workspace, manifest: Mapping[str, Any], scenes: Any) -> list[dict[str, Any]]:
    """반드시 넣을 순간(`must_moments.build`). 웃음 신호는 `signals/<clip>.json`의 `per_second`(없으면 창 판정만)."""
    durations = {c["id"]: float(c.get("duration_s") or 0) for c in manifest.get("clips", [])}
    laughter: dict[str, list[Mapping[str, Any]]] = {}
    for clip in durations:
        path = ws.signals(clip)
        if Path(path).is_file():
            laughter[clip] = list(read_json(path).get("per_second") or [])
    return must_mod.build(scenes, durations, laughter)


def day_min_dates(stats: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return [d for d, s in stats.items() if float(s["hl5_s"]) >= DAY_MIN_S - 1e-6]


def day_floors(stats: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    """날마다 하한: 반드시 넣을 순간 길이 합(`must_s`)과 날마다 최소(대상 날짜만) 중 큰 값."""
    mins = set(day_min_dates(stats))
    return {d: max(float(s.get("must_s", 0.0) or 0.0), DAY_MIN_S if d in mins else 0.0) for d, s in stats.items()}


def per_day_goal(rule: Mapping[str, Any]) -> float:
    """배분 합의 목표: 본편 길이 × `PER_DAY_OVERLAP`."""
    return _r(body_s(rule) * PER_DAY_OVERLAP)


def _share_weights(stats: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    """하한을 넘는 몫을 나누는 날짜별 비율: `highlight_s − must_s`(모두 0이면 `hl5_s`, 점수 5 이상도
    없으면 쓸 만한 소재 `hl4_s`)."""
    w = {d: max(0.0, float(s.get("highlight_s", s.get("hl7_s", 0.0)) or 0.0) - float(s.get("must_s", 0.0) or 0.0))
         for d, s in stats.items()}
    for key in ("hl5_s", "hl4_s"):
        if sum(w.values()) <= 1e-9:
            w = {d: max(0.0, float(s.get(key, 0.0) or 0.0)) for d, s in stats.items()}
    return w


def _spread(floors: Mapping[str, float], extra: Mapping[str, float], room: float) -> dict[str, float]:
    """하한에 `room`초를 `extra` 비율로 나눠 더한다(비율이 모두 0이면 하한 그대로)."""
    total = sum(extra.values())
    if room <= 0 or total <= 1e-9:
        return {d: _r(v) for d, v in floors.items()}
    return {d: _r(floors[d] + room * extra.get(d, 0.0) / total) for d in floors}


def default_per_day(stats: Mapping[str, Mapping[str, Any]], rule: Mapping[str, Any]) -> dict[str, float]:
    """코드 기본 배분: 날마다 하한(`day_floors`)을 먼저 주고, 남은 몫(`per_day_goal − 하한 합`)을
    `highlight_s − must_s`(모두 0이면 `hl5_s`, 그것도 0이면 `hl4_s`) 비율로 나눈다. PD는 이 값에서 날 사이로 옮기기만 한다."""
    floors = day_floors(stats)
    return _spread(floors, _share_weights(stats), per_day_goal(rule) - sum(floors.values()))


def fit_per_day(per_day: Mapping[str, float], stats: Mapping[str, Mapping[str, Any]], rule: Mapping[str, Any],
                warnings: list[str]) -> dict[str, float]:
    """배분 합을 `per_day_goal`(±`PER_DAY_SUM_TOL`)에 맞춘다. 하한(`day_floors`)은 그대로 두고 하한을 넘는 몫만
    같은 비율로 줄이거나 늘린다(넘는 몫이 없으면 기본 배분 비율로 늘린다). 하한 합이 목표보다 크면 하한 그대로."""
    goal = per_day_goal(rule)
    total = sum(per_day.values())
    if goal <= 0 or abs(total - goal) <= goal * PER_DAY_SUM_TOL:
        return dict(per_day)
    floors = {d: min(day_floors(stats).get(d, 0.0), v) for d, v in per_day.items()}
    extra = {d: per_day[d] - floors[d] for d in per_day}
    if sum(extra.values()) <= 1e-9:
        extra = {d: _share_weights(stats).get(d, 0.0) for d in per_day}
    out = _spread(floors, extra, goal - sum(floors.values()))
    warnings.append(f"날짜별 배분 합 {total:.0f}초 → {sum(out.values()):.0f}초(본편 {body_s(rule):.0f}초 × "
                    f"{PER_DAY_OVERLAP:g})로 맞춤")
    return out


def build_prompt(manifest: Mapping[str, Any], stats: Mapping[str, Any], rule: Mapping[str, Any],
                 kind: str, title: str, memo: str = "", scenes: Any = None) -> str:
    """PD에게 줄 프롬프트. 메모에 편집 희망이 있으면 장면마다 시각과 요약도 싣는다(꼭 넣을 장면의 범위를 짐작하지 않게)."""
    clips = [{"clip": c["id"], "date": c["date"], "d_plus": c.get("d_plus"), "duration_s": c.get("duration_s")}
             for c in manifest.get("clips", [])]
    week = dict(manifest.get("week") or {})
    week["title"] = title
    facts = {
        "주 정보(제목은 이대로)": week,
        "clip 목록": clips,
        "날짜별 소재 길이(초)와 clip별 한 줄(clip_rows: 촬영 시각, 길이, 최고 점수 best, 점수 7 이상 초 hl7_s, 목욕·탈의 판정 초 bath_s, 대표 요약). "
        "must_s는 그날 반드시 넣을 순간 길이 합, highlight_s는 하이라이트 소재 길이": stats,
        "길이 규칙 계산값": {**rule, "body_s": body_s(rule), "body_s 설명": BODY_NOTE},
        "날마다 최소 1분 대상 날짜": day_min_dates(stats),
        DEFAULT_PER_DAY_KEY: default_per_day(stats, rule),
        "코드가 본 영상 종류(video_kind는 이대로)": kind,
    }
    if memo.strip():
        from .story import MEMO_KEY  # story가 이 모듈을 불러오므로 여기서 불러온다

        facts[MEMO_KEY] = memo.strip()
        if WISH_MARK in memo:
            bath = bath_windows(scenes)
            facts[WISH_SCENES_KEY] = [
                {"clip": w["clip"], "start": w["start"], "end": w["end"], "highlight": w.get("highlight"),
                 "summary": w.get("summary", "")}
                for w in scene_rows(scenes or {})
                if not is_excluded(w) and not bath_overlap(bath, w["clip"], float(w["start"]), float(w["end"]))]
    return agents.compose_prompt(TASK, facts)


def finalize(output: Mapping[str, Any], stats: Mapping[str, Mapping[str, Any]], rule: Mapping[str, Any],
             manifest: Mapping[str, Any], child_name: str = "",
             must: Sequence[Mapping[str, Any]] = (), prefix: str = DEFAULT_TITLE_PREFIX,
             scenes: Any = None) -> dict[str, Any]:
    """PD 답에 규칙 값을 맞춘 `plan.json` 내용. `prefix`는 제목 앞말(`ingest.title_prefix`).
    `scenes`를 주면 꼭 넣을 장면에서 목욕·탈의 판정 창을 뺀다.
    `rule`에 카드 길이(`intro_s`·`outro_s`)가 없으면(옛 호출) 배분 합은 맞추지 않는다."""
    warnings: list[str] = []
    target = float(rule["target_s"])
    if abs(float(output.get("target_s", target)) - target) > 1e-3:
        warnings.append(f"target_s {output.get('target_s')} → 길이 규칙 값 {target}")

    kind = video_kind(stats)  # 영상 종류는 코드 판정을 쓴다. PD 답이 다르면 경고만
    if output.get("video_kind") and output.get("video_kind") != kind:
        warnings.append(f"영상 종류 {output.get('video_kind')} → 코드 판정 {kind}")
    title = title_for(manifest, kind, child_name, prefix)
    if output.get("title") and output.get("title") != title:
        warnings.append(f"제목을 코드 규칙 제목으로: {title}")

    has_cards = "intro_s" in rule and "outro_s" in rule  # 본편 길이를 잴 수 있을 때만 배분 합을 맞춘다
    per_day: dict[str, float] = {}
    for day, secs in dict(output.get("per_day_s") or {}).items():
        if day not in stats:
            warnings.append(f"촬영하지 않은 날 {day} 배분을 뺌")
            continue
        per_day[day] = _r(max(0.0, float(secs)))
    if not per_day and has_cards:
        per_day = default_per_day(stats, rule)
        warnings.append("PD 배분이 없어 코드 기본 배분을 씀")
    for day in day_min_dates(stats):
        if per_day.get(day, 0.0) < DAY_MIN_S:
            warnings.append(f"{day}: 최소 {DAY_MIN_S:.0f}초로 올림")
            per_day[day] = DAY_MIN_S
    for day, st in stats.items():
        need = _r(float(st.get("must_s", 0.0)))
        if need > per_day.get(day, 0.0) + 1e-6:
            warnings.append(f"{day}: 반드시 넣을 순간 {need:.0f}초 이상으로 올림")
            per_day[day] = need
    if has_cards:
        per_day = fit_per_day(per_day, stats, rule, warnings)

    notes = str(output.get("notes") or "").strip()
    if rule["short"] and SHORT_NOTE not in notes:
        notes = (notes + " " if notes else "") + f"{SHORT_NOTE}: 쓸 만한 소재가 {rule['usable_s']:.0f}초뿐이다."
    return {
        "target_s": target,
        "per_day_s": dict(sorted(per_day.items())),
        "video_kind": kind,
        "title": title,
        "notes": notes,
        "must_include": finalize_must_include(output.get("must_include") or [], manifest, warnings,
                                              bath_windows(scenes)),
        "must_moments": [dict(m) for m in must],
        "short": bool(rule["short"]),
        "warnings": warnings,
    }


def _minus(s: float, e: float, cuts: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """s~e에서 cuts 범위를 뺀 나머지 조각(`MIN_MUST_PIECE_S`초보다 짧은 조각은 버린다)."""
    pieces = [(s, e)]
    for a, b in cuts:
        pieces = [q for p0, p1 in pieces for q in ((p0, min(p1, a)), (max(p0, b), p1)) if q[1] > q[0]]
    return [p for p in pieces if p[1] - p[0] >= MIN_MUST_PIECE_S - 1e-6]


def finalize_must_include(items: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any],
                          warnings: list[str],
                          bath: Mapping[str, Sequence[tuple[float, float]]] | None = None) -> list[dict[str, Any]]:
    """PD의 꼭 넣을 장면 `{clip, start, end, why}`: manifest에 없는 clip·뒤집힌 범위는 빼고 원본 길이로 자른다.
    `MAX_MUST_INCLUDE`개까지만 남긴다(PD가 적은 장면 수로 센다).

    `bath`(clip별 목욕·탈의 판정 창)와 겹치는 범위는 빼고 경고를 남긴다. 남은 조각은 같은 까닭으로 둔다."""
    bath = bath or {}
    clips = {c["id"]: c for c in manifest.get("clips", [])}
    out: list[dict[str, Any]] = []
    kept = 0
    for m in items:
        clip = clips.get(m.get("clip"))
        try:
            s, e = float(m["start"]), float(m["end"])
        except (KeyError, TypeError, ValueError):
            warnings.append(f"꼭 넣을 장면 범위를 읽지 못해 뺌: {m}")
            continue
        if clip is None:
            warnings.append(f"꼭 넣을 장면: manifest에 없는 clip {m.get('clip')}을 뺌")
            continue
        dur = float(clip.get("duration_s") or 0)
        if dur:
            e = min(e, dur)
        if e <= s:
            warnings.append(f"꼭 넣을 장면: {m.get('clip')} {s}~{e} 범위가 뒤집혀 뺌")
            continue
        if kept >= MAX_MUST_INCLUDE:
            warnings.append(f"꼭 넣을 장면은 {MAX_MUST_INCLUDE}개까지라 뺌: {m.get('clip')} {s}~{e}")
            continue
        s = max(0.0, s)
        why = str(m.get("why", "")).strip()
        kept += 1
        pieces = [(s, e)]
        if bath_overlap(bath, clip["id"], s, e):
            pieces = _minus(s, e, bath.get(clip["id"], []))
            left = ", ".join(f"{a:g}~{b:g}" for a, b in pieces) or "없음"
            warnings.append(f"꼭 넣을 장면: {clip['id']} {s:g}~{e:g}가 목욕·탈의 판정 창과 겹쳐 그 범위를 뺌(남은 범위: {left})")
        out += [{"clip": clip["id"], "start": _r(a), "end": _r(b), "why": why} for a, b in pieces]
    return out


def run(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    **call_kwargs: Any,
) -> dict[str, Any]:
    """plan 단계를 실행하고 `plan.json` 내용을 돌려준다. `call`은 역할 호출 함수(기본 `agents.run`)."""
    ws = Workspace(input_dir)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    scenes = load_json_file(ws.scenes, "scenes.json", "preview")
    if settings is None:
        settings = load_settings()
    call = call or agents.run
    child_name = profile.child_name(settings)

    must = must_moments_for(ws, manifest, scenes)
    stats = day_stats(manifest, scenes, must)
    rule = length_rule(stats, settings)
    kind = video_kind(stats)
    from .story import read_memo  # story가 이 모듈을 불러오므로 여기서 불러온다

    prefix = title_prefix(settings)
    prompt = build_prompt(manifest, stats, rule, kind, title_for(manifest, kind, child_name, prefix),
                          read_memo(input_dir), scenes)
    output = call(ROLE, prompt, add_dirs=[ws.root], settings=settings, **call_kwargs)
    plan = finalize(output, stats, rule, manifest, child_name, must, prefix, scenes)
    write_json(ws.plan, plan)
    return plan

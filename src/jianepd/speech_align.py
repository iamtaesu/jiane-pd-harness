"""대사 자막을 실제 말소리 시작에 맞춘다(자막이 음성보다 빨리 뜬다).

1. 단어 맞추기(먼저): 받아쓰기 단어 시각(`words`, [시작, 끝, 단어])에서 자막 글자와 가장 비슷한 단어 묶음을 찾아
   그 첫 단어 시작으로 옮긴다(묶음의 첫 단어는 자막 글자에 들어 있어야 한다). 작가는 몇 초짜리 발화 덩어리의 시작 시각을 적는데 자막 구절은 덩어리 중간에
   나오는 일이 많아 2~4초 먼저 떴다. 자막 시각 앞
   `WORD_SEARCH_BEFORE_S`·뒤 `WORD_SEARCH_AFTER_S` 안에서 찾고, 같은 구절이 되풀이되면 작가 시각에 가까운 쪽을 고른다.
   받아쓰기 단어의 끝은 믿을 만한데 시작은 앞 무음으로 늘어나므로(대사 자막이 0.5~1.5초 먼저 떴다)
   `speech_onset`으로 첫 단어 안이나 구절 안의 실제 말소리 시작에 붙인다(기록 `(말소리)`). 없으면 단어 시작
   가까이(`VAD_SNAP_S`)의 VAD 말소리 시작에 붙인다. 구절을 찾은 대사 자막에는 말한 길이 `dur`을 적는다.
   포인트 자막도 그 자리(± `POINT_SEARCH_S`) 받아쓰기와 같은 글이면 같은 방법으로 맞춘다.
2. VAD(단어를 못 맞췄을 때): Silero VAD 말소리 구간에서 자막 시각 직후의 첫 말소리 시작으로 옮긴다.

장면 안에서만 옮긴다(`scenes`, 작가 순서 항목): 자막이 처음 놓인 장면의 시작부터 끝 `SCENE_TAIL_S` 전까지.
장면 밖에 같은 말이 있어도 그쪽으로 가지 않는다(옮긴 자막이 장면 밖으로 나가면 편집에서 빠진다).
같은 clip 안 자막 순서는 바꾸지 않는다. 옮길 시각을 모두 정한 뒤 이웃과 `GAP_S`보다 가까워지거나 순서가
뒤집히는 자막만 원래 시각으로 되돌린다(뒤 자막의 옮기기 전 시각에 막혀 앞 자막이 4초 일찍 뜨던 문제).
"""
from __future__ import annotations

import difflib
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

from . import edl as edl_mod

SEARCH_BEFORE_S = 0.3  # 자막 시각보다 이만큼 앞에서 시작한 말소리도 그 자막의 말로 본다
SEARCH_AFTER_S = 2.5  # 자막 시각 뒤로 이만큼까지 말소리 시작을 찾는다
LEAD_S = 0.05  # 말소리 시작보다 살짝 먼저 띄운다(눈이 따라오는 시간)
SR = 16000
WORD_SEARCH_BEFORE_S = 1.5  # 작가 시각보다 이만큼 앞에서 시작한 구절도 찾는다(작가가 늦게 적은 경우. 3초면 앞의 비슷한 말에 붙었다)
WORD_SEARCH_AFTER_S = 8.0  # 긴 발화 속 구절은 덩어리 시작에서 몇 초 뒤에 나온다
WORD_MIN_MATCH = 0.6  # 자막 글자와 단어 묶음의 비슷함(0~1) 하한
WORD_DIST_PENALTY = 0.1  # 초당 감점: 되풀이 구절은 작가 시각에 가까운 쪽
VAD_SNAP_S = 0.4
SCENE_TAIL_S = 1.0  # 장면 끝 이만큼 안쪽으로는 옮기지 않는다(다음 장면으로 넘어가 읽을 시간이 없다)
GAP_S = 0.3  # 같은 clip의 이웃 대사 자막 사이 최소 간격
POINT_SEARCH_S = 1.5  # 포인트 자막은 자막 시각 ± 이만큼 안의 같은 글 구절에만 맞춘다

Onsets = Callable[[str], list[tuple[float, float]]]
Words = Callable[[str], list[Sequence[Any]]]


def _norm(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(text))


_NUM_WORDS = {"한": "1", "두": "2", "세": "3", "네": "4", "다섯": "5", "여섯": "6"}
_NUM_RE = re.compile(r"^(한|두|세|네|다섯|여섯)(시간|시|개|번|살|명|입)")


def _norm_word(word: str) -> str:
    """받아쓰기 단어를 자막 글자와 비교할 꼴로("두시간" → "2시간": 작가는 숫자로 쓴다)."""
    w = _norm(word)
    return _NUM_RE.sub(lambda m: _NUM_WORDS[m.group(1)] + m.group(2), w)


def phrase_span(text: str, words: Sequence[Sequence[Any]], t: float,
                lo: float | None = None, hi: float | None = None) -> tuple[float, float, float] | None:
    """자막 글자 `text`에 맞는 받아쓰기 구절의 (시작, 첫 단어 끝, 구절 끝). 못 찾으면 None. `lo`~`hi`(장면 범위)를
    주면 그 안에서 시작하는 구절만 찾는다. 단어 시작은 앞 무음으로 늘어나는 일이 많아 `speech_onset`으로 바로잡는다."""
    target = _norm(text)
    if len(target) < 2 or not words:
        return None
    first_s = t - WORD_SEARCH_BEFORE_S if lo is None else max(t - WORD_SEARCH_BEFORE_S, lo)
    last_s = t + WORD_SEARCH_AFTER_S if hi is None else min(t + WORD_SEARCH_AFTER_S, hi)
    best: tuple[float, float, float, float] | None = None
    for i, w in enumerate(words):
        s = float(w[0])
        if not (first_s <= s <= last_s):
            continue
        first = _norm_word(w[2])
        if not first or first[:2] not in target:  # 구절 앞의 다른 말("자", "이제")로 시작하는 묶음은 쓰지 않는다
            continue
        acc = ""
        for j in range(i, min(i + 15, len(words))):
            acc += _norm_word(words[j][2])
            if not acc:
                continue
            r = difflib.SequenceMatcher(None, target, acc).ratio()
            if r >= WORD_MIN_MATCH:
                key = r - WORD_DIST_PENALTY * abs(s - t)
                if best is None or key > best[0]:
                    best = (key, s, float(w[1]), float(words[j][1]))
            if len(acc) > len(target) * 1.6:
                break
    return (best[1], best[2], best[3]) if best else None


def phrase_start(text: str, words: Sequence[Sequence[Any]], t: float,
                 lo: float | None = None, hi: float | None = None) -> float | None:
    """자막 글자 `text`가 들리기 시작하는 시각(단어 시각 기준, `phrase_span`의 시작). 못 찾으면 None."""
    span = phrase_span(text, words, t, lo, hi)
    return span[0] if span else None


def snap_to_vad(start: float, spans: Sequence[tuple[float, float]]) -> float:
    """단어 시작 가까이의 VAD 말소리 시작(없으면 단어 시작)."""
    near = [s for s, _ in spans if abs(s - start) <= VAD_SNAP_S]
    return min(near, key=lambda s: abs(s - start)) if near else start


ONSET_TAIL_S = 0.12  # 첫 단어 끝 바로 앞의 말소리 시작은 그 단어의 들리는 부분으로 보지 않는다(다음 말 꼬리)


def _onset(start: float, first_word_end: float, phrase_end: float,
           spans: Sequence[tuple[float, float]]) -> tuple[float, bool]:
    """(말소리 시작, (가)·(나)로 옮겼는지)."""
    inside = [s for s, _ in spans if start < s < first_word_end - ONSET_TAIL_S]
    if inside:  # (가) 첫 단어가 앞 무음까지 늘어났다: 들리는 부분은 끝 바로 앞
        return max(inside), True
    if not any(s <= start < e for s, e in spans):  # (나) 무음에서 시작: 구절 안의 첫 말소리
        after = [s for s, _ in spans if s > start]
        if after and min(after) < phrase_end:
            return min(after), True
    return snap_to_vad(start, spans), False  # (다)


def speech_onset(start: float, first_word_end: float, phrase_end: float,
                 spans: Sequence[tuple[float, float]]) -> float:
    """구절(`phrase_span`)이 실제로 들리기 시작하는 시각. 받아쓰기 단어의 끝은 믿을 만한데 시작은 앞 무음으로
    늘어난다(한 글자 낱말이 2초 가까이 되기도 한다). `spans`는 말소리 구간 [(시작, 끝)].

    (가) `start`와 첫 단어 끝 − `ONSET_TAIL_S` 사이의 말소리 시작이 있으면 그중 마지막 것.
    (나) 아니고 `start`가 무음이면 `start` 뒤 첫 말소리 시작(구절 끝보다 앞일 때만).
    (다) 그 밖에는 `start` 가까이(`VAD_SNAP_S`)의 말소리 시작, 없으면 `start`."""
    return _onset(start, first_word_end, phrase_end, spans)[0]


def speech_spans(audio: np.ndarray, sr: int = SR) -> list[tuple[float, float]]:
    """Silero VAD 말소리 구간(초). 짧은 쉼도 끊어 낸다."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    opts = VadOptions(threshold=0.45, min_speech_duration_ms=120, min_silence_duration_ms=150, speech_pad_ms=30)
    spans = get_speech_timestamps(np.asarray(audio, dtype=np.float32), opts, sampling_rate=sr)
    return [(s["start"] / sr, s["end"] / sr) for s in spans]


def clip_spans(path: str | os.PathLike[str]) -> list[tuple[float, float]]:
    from .audio_signals import load_audio

    with tempfile.TemporaryDirectory() as d:
        audio = load_audio(path, Path(d) / "a.wav")
    return speech_spans(audio)


def spans_for(ws: Any, clip: Mapping[str, Any] | str,
              compute: Callable[[str], list[tuple[float, float]]] | None = None) -> list[tuple[float, float]]:
    """clip의 말소리 구간(단일 출처). `signals/<clip>.json`의 `speech_spans`가 있으면 읽고, 없으면(이전에 만든
    주차) 원본 소리에서 계산해(`compute(경로)`, 기본 `clip_spans` → `speech_spans`) 그 파일에 적어 둔다.

    `clip`은 manifest의 clip 항목이나 clip ID(ID면 manifest에서 찾는다). 소리가 없는 clip은 빈 목록."""
    import json

    if isinstance(clip, str):
        manifest = json.loads(ws.manifest.read_text(encoding="utf-8")) if ws.manifest.is_file() else {}
        clip = next((c for c in manifest.get("clips", []) if c.get("id") == clip), {"id": clip})
    path = ws.signals(clip["id"])
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    if data is not None and isinstance(data.get("speech_spans"), list):
        return [(float(s), float(e)) for s, e in data["speech_spans"]]
    if not clip.get("has_audio", True):
        spans: list[tuple[float, float]] = []
    elif not clip.get("path"):
        return []  # 원본을 모른다: 적어 두지 않는다
    else:
        spans = [(round(float(s), 3), round(float(e), 3)) for s, e in (compute or clip_spans)(str(clip["path"]))]
    if data is not None:
        data["speech_spans"] = [list(s) for s in spans]
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    return spans


def known_spans(ws: Any, clip: Mapping[str, Any] | str,
                compute: Callable[[str], list[tuple[float, float]]] | None = None) -> list[tuple[float, float]] | None:
    """`spans_for`와 같은 말소리 구간이되, 모르면 None: 적어 둔 구간이 없고 원본 경로도 모르거나 계산에 실패한 clip.
    소리가 없는 clip(`has_audio` false)은 빈 목록(말이 없다고 안다). BGM 덕킹(`render.render_final`)이 쓴다."""
    import json

    if isinstance(clip, str):
        manifest = json.loads(ws.manifest.read_text(encoding="utf-8")) if ws.manifest.is_file() else {}
        clip = next((c for c in manifest.get("clips", []) if c.get("id") == clip), {"id": clip})
    path = ws.signals(clip["id"])
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        data = None
    has_record = isinstance(data, Mapping) and isinstance(data.get("speech_spans"), list)
    if not has_record and clip.get("has_audio", True) and not clip.get("path"):
        return None
    try:
        return spans_for(ws, clip, compute)
    except Exception:  # noqa: BLE001 - 원본을 읽지 못함: 모르는 것으로 본다
        return None


def speech_ratio(spans: Iterable[Sequence[float]], start: float, end: float) -> float:
    """[start, end] 중 말소리 구간이 차지하는 비율(0~1, 겹치는 구간은 합쳐 센다). 자막 판정·BGM 판정이 쓴다.
    받아쓰기 발화 구간은 실제 말보다 길어서 말소리 구간으로 잰다."""
    length = float(end) - float(start)
    if length <= 0:
        return 0.0
    clipped = sorted((max(float(start), float(s)), min(float(end), float(e))) for s, e in spans)
    covered, cur_s, cur_e = 0.0, 0.0, None
    for s, e in clipped:
        if e <= s:
            continue
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                covered += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        covered += cur_e - cur_s
    return round(min(1.0, covered / length), 3)


def utterance_spans(utterances: Iterable[Mapping[str, Any]]) -> list[tuple[float, float]]:
    """받아쓰기 발화의 (시작, 끝). 말소리 구간을 구하지 못했을 때만 대신 쓴다(기록을 남긴다)."""
    return sorted((float(u["start"]), float(u["end"])) for u in utterances
                  if float(u.get("end", 0)) > float(u.get("start", 0)))


def spans_by_clip(ws: Any, clip_ids: Iterable[str], notes: list[str] | None = None,
                  compute: Callable[[str], list[tuple[float, float]]] | None = None) -> dict[str, list[tuple[float, float]]]:
    """clip ID마다 `spans_for`의 말소리 구간. 구하지 못하면(원본이 없거나 읽기 실패) 받아쓰기 발화 구간으로 대신하고
    `notes`에 남긴다."""
    import json

    manifest = json.loads(ws.manifest.read_text(encoding="utf-8")) if ws.manifest.is_file() else {}
    clips = {c.get("id"): c for c in manifest.get("clips", [])}
    out: dict[str, list[tuple[float, float]]] = {}
    for cid in clip_ids:
        if cid in out:
            continue
        try:
            out[cid] = spans_for(ws, clips.get(cid, {"id": cid}), compute)
        except Exception as e:  # 원본을 읽지 못함: 받아쓰기 발화로 잰다
            path = ws.signals(cid)
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            out[cid] = utterance_spans(data.get("utterances") or [])
            if notes is not None:
                notes.append(f"{cid} 말소리 구간을 못 구해({e.__class__.__name__}) 받아쓰기 발화로 잼")
    return out


def aligned_time(t: float, spans: Sequence[tuple[float, float]]) -> float | None:
    """자막 시각 `t`에 맞는 말소리 시작. 이미 말하는 중이면(앞 0.3초 안 시작) 그 시작, 없으면 None."""
    for s, e in spans:
        if t - SEARCH_BEFORE_S <= s <= t + SEARCH_AFTER_S:
            return max(0.0, s - LEAD_S)
        if s < t - SEARCH_BEFORE_S < e and t <= e:  # 오래 이어지는 말 한가운데: 그대로
            return None
    return None


def scene_bounds(scenes: Sequence[Mapping[str, Any]] | None, clip: str, t: float) -> tuple[float | None, float | None]:
    """자막(clip, t)이 놓인 장면의 옮길 수 있는 범위(시작, 끝 − `SCENE_TAIL_S`). 장면을 모르면 (None, None)."""
    for item in scenes or []:
        if item.get("clip") == clip and float(item["start"]) - 1e-6 <= t < float(item["end"]) - 1e-6:
            lo = float(item["start"])
            return lo, max(lo, float(item["end"]) - SCENE_TAIL_S)
    return None, None


def keep_order(orig: Sequence[float], cand: Sequence[float | None]) -> list[float]:
    """옮길 시각 후보(`None`은 그대로)를 이웃과 `GAP_S` 이상 떨어진 같은 순서로 정한다. 어긋나는 이웃 쌍에서는
    옮긴 쪽을(둘 다 옮겼으면 더 많이 옮긴 쪽을) 원래 시각으로 되돌린다. 둘 다 원래 시각인 쌍은 그대로 둔다."""
    plan = [c if c is not None else o for o, c in zip(orig, cand)]
    moved = [c is not None for c in cand]
    while True:
        bad = next((i for i in range(1, len(plan))
                    if (moved[i] or moved[i - 1]) and plan[i] <= plan[i - 1] + GAP_S), None)
        if bad is None:
            return plan
        if moved[bad] and moved[bad - 1]:
            j = bad if abs(plan[bad] - orig[bad]) >= abs(plan[bad - 1] - orig[bad - 1]) else bad - 1
        else:
            j = bad if moved[bad] else bad - 1
        plan[j], moved[j] = orig[j], False


def align_captions(captions: list[dict[str, Any]], clip_paths: Mapping[str, str],
                   spans_of: Onsets | None = None, words_of: Words | None = None,
                   scenes: Sequence[Mapping[str, Any]] | None = None) -> list[str]:
    """대사 자막(`kind == dialogue`)의 `t`를 그 구절이 들리는 시각으로 옮기고 바꾼 내용(기록)을 돌려준다.

    `words_of(clip)`가 단어 시각을 주면 단어 맞추기(`phrase_span` → `speech_onset` → − `LEAD_S`)를 먼저 하고,
    구절을 찾은 대사 자막에 말한 길이 `dur`(구절 끝 − 옮긴 시각)을 적는다. 못 찾으면 VAD만으로 맞춘다.
    포인트 자막은 자막 시각 ± `POINT_SEARCH_S` 안에 비슷한 구절이 있을 때만 같은 방법으로 옮긴다.
    `scenes`(작가 순서 항목 `{clip, start, end}`)를 주면 자막이 놓인 장면 안에서만 옮긴다. 같은 clip·같은 종류
    자막의 순서는 바꾸지 않는다(`keep_order`)."""
    spans_of = spans_of or clip_spans
    cache: dict[str, list[tuple[float, float]]] = {}
    word_cache: dict[str, list[Sequence[Any]]] = {}
    notes: list[str] = []
    by_clip: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in captions:
        kind = c.get("kind")
        if kind in ("dialogue", "point") and c.get("clip") in clip_paths:
            if kind == "point" and words_of is None:
                continue  # 포인트 자막은 단어 맞추기로만 옮긴다
            by_clip.setdefault((c["clip"], kind), []).append(c)
    for (clip, kind), items in by_clip.items():
        if clip not in cache:
            try:
                cache[clip] = spans_of(clip_paths[clip])
            except Exception as e:  # 소리가 없거나 읽기 실패: 그대로 둔다
                notes.append(f"{clip} 말소리 찾기 실패({e.__class__.__name__}), 자막 시각 그대로")
                cache[clip] = []
        if words_of is not None and clip not in word_cache:
            try:
                word_cache[clip] = list(words_of(clip) or [])
            except Exception as e:  # 단어 시각을 못 구하면 VAD만
                notes.append(f"{clip} 단어 시각 실패({e.__class__.__name__}), VAD로 맞춤")
                word_cache[clip] = []
        label = "대사 자막" if kind == "dialogue" else "포인트 자막"
        items.sort(key=lambda c: float(c["t"]))
        orig = [float(c["t"]) for c in items]
        cands: list[float | None] = []
        hows: list[str] = []
        ends: list[float | None] = []  # 찾은 구절 끝(옮긴 시각이 자리를 지키면 `dur`을 적는다)
        for c, t in zip(items, orig):
            lo, hi = scene_bounds(scenes, clip, t)
            if kind == "dialogue":
                c.pop("dur", None)  # 다시 맞출 때 지난 값이 남지 않게
                span = phrase_span(str(c.get("text", "")), word_cache.get(clip, []), t, lo, hi)
            else:  # 포인트 자막: 그 자리의 받아쓰기와 같은 글일 때만
                plo = t - POINT_SEARCH_S if lo is None else max(t - POINT_SEARCH_S, lo)
                phi = t + POINT_SEARCH_S if hi is None else min(t + POINT_SEARCH_S, hi)
                span = phrase_span(str(c.get("text", "")), word_cache.get(clip, []), t, plo, phi)
            end: float | None = None
            if span is not None:
                onset, by_speech = _onset(span[0], span[1], span[2], cache[clip])
                new: float | None = max(0.0, onset - LEAD_S)
                how = "말소리" if by_speech else "단어"
                end = span[2]
            elif kind == "dialogue":
                new = aligned_time(t, cache[clip])
                how = "VAD"
            else:
                new, how = None, ""
            if new is not None and lo is not None:
                new = max(new, lo)  # 장면 첫 단어의 VAD·LEAD 여유가 장면 앞으로 나가지 않게
                if new > hi + 1e-6:
                    new, end = None, None  # 말소리가 장면 끝 가까이나 밖: 그대로
            if new is not None and abs(new - t) < 0.05:
                new = None  # 이미 제자리
            else:
                end = end if new is not None else None
            cands.append(new)
            hows.append(how)
            ends.append(end)
        plan = keep_order(orig, cands)
        for c, t, cand, new, how, end in zip(items, orig, cands, plan, hows, ends):
            if cand is not None and new == cand:
                notes.append(f"{clip} {label} {c['t']}→{round(new, 3)}초({how}): {c.get('text')}")
                c["t"] = round(new, 3)
            elif cand is not None:
                notes.append(f"{clip} {label} {t}초 그대로(옮기면 이웃 자막과 겹침): {c.get('text')}")
                end = None
            if kind == "dialogue" and end is not None and end - float(c["t"]) > 0:
                c["dur"] = round(end - float(c["t"]), 2)
    return notes


# ---- 대사 자막을 말한 사람 ----
WHO_VALUES = ("child", "adult")
WHO_NEAR_S = 1.0  # 자막 시각을 품은 발화가 없으면 이만큼 안의 가장 가까운 발화를 본다


def matched_utterance(caption: Mapping[str, Any], utterances: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """대사 자막(`t`, `text`)에 맞는 받아쓰기 발화. 자막 시각을 품은 발화(앞 `SEARCH_BEFORE_S` 여유) 중 글이 가장
    비슷한 것, 없으면 `WHO_NEAR_S` 안의 가장 가까운 발화. 없으면 None."""
    t = float(caption["t"])
    target = _norm(caption.get("text", ""))

    def sim(u: Mapping[str, Any]) -> float:
        text = _norm(u.get("text", ""))
        return difflib.SequenceMatcher(None, target, text).ratio() if target and text else 0.0

    inside = [u for u in utterances if float(u["start"]) - SEARCH_BEFORE_S <= t <= float(u["end"])]
    if inside:
        return max(inside, key=lambda u: (sim(u), -abs(float(u["start"]) - t)))

    def gap(u: Mapping[str, Any]) -> float:
        return max(float(u["start"]) - t, t - float(u["end"]), 0.0)

    near = [u for u in utterances if gap(u) <= WHO_NEAR_S]
    return min(near, key=gap) if near else None


def fill_who(captions: Iterable[dict[str, Any]], utterances: Mapping[str, Sequence[Mapping[str, Any]]]) -> int:
    """`who`가 없는 대사 자막에 맞춘 발화(`matched_utterance`)의 `speaker_guess`(`child`·`adult`)를 적는다.
    작가가 적은 `who`는 그대로 둔다. 둘 다 모르면 칸을 두지 않는다(어른 스타일). 채운 수를 돌려준다."""
    n = 0
    for c in captions:
        if c.get("kind") != "dialogue" or c.get("who") in WHO_VALUES:
            continue
        u = matched_utterance(c, utterances.get(str(c.get("clip")), []))
        guess = str((u or {}).get("speaker_guess", ""))
        if guess in WHO_VALUES:
            c["who"] = guess
            n += 1
    return n


# ---- 자막 싱크 검사 ----
SYNC_ONSET_S = 0.3  # 자막 뒤 이만큼 안에 말이 시작하면 맞은 것으로 본다(무음 0)
SYNC_EARLY_S = 0.4  # 무음이 이만큼 이상이면 "말보다 먼저 뜸"


def _field(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, Mapping) else getattr(obj, name, default)


def silent_lead(src_t: float, spans: Sequence[Sequence[float]], until: float | None = None) -> tuple[float, bool]:
    """원본 시각 `src_t`에서 다음 말소리 시작까지의 무음(초)과 말소리를 찾았는지. 말소리 구간 안이거나
    `SYNC_ONSET_S` 안에 말이 시작하면 0. `until`(구간 끝)까지 말이 없으면 그때까지의 길이와 False."""
    if any(float(s) <= src_t < float(e) for s, e in spans):
        return 0.0, True
    after = [float(s) for s, _ in spans if float(s) > src_t and (until is None or float(s) < until)]
    if not after:
        end = src_t if until is None else max(src_t, float(until))
        return round(end - src_t, 3), False
    lead = round(min(after) - src_t, 3)
    return (0.0 if lead <= SYNC_ONSET_S + 1e-6 else lead), True


def caption_sync_report(segments: Iterable[Any], spans_of: Callable[[str], Sequence[Sequence[float]]]) -> dict[str, Any]:
    """EDL 대사 자막마다 원본 시각(`Segment.src_at(t)`, 램프 반영)에서 다음 말소리 시작까지의 무음 `silent_lead_s`(원본 초)를
    잰다(포인트 자막은 보지 않는다). 무음이 `SYNC_EARLY_S` 이상이면 `early`(말보다 먼저 뜸). 구간 끝까지 말이 없으면
    `speech: false`이고 무음은 구간 끝까지의 길이다. `segments`는 EDL 구간(모델이나 dict), `spans_of(clip)`은 말소리
    구간. 돌려주는 값 `{dialogue, early, early_s, captions: [{segment, clip, t, src_t, text, silent_lead_s,
    speech, early}]}`(`t`는 구간 출력 초)."""
    cache: dict[str, list[tuple[float, float]]] = {}
    rows: list[dict[str, Any]] = []
    for seg in segments:
        model = edl_mod.timing(seg)
        clip = str(model.clip)
        src_out = _field(seg, "src_out")
        for c in _field(seg, "captions", None) or []:
            if _field(c, "kind") != "dialogue":
                continue
            if clip not in cache:
                cache[clip] = [(float(s), float(e)) for s, e in (spans_of(clip) or [])]
            t = float(_field(c, "t", 0.0))
            src_t = model.src_at(t)
            lead, found = silent_lead(src_t, cache[clip], None if src_out is None else float(src_out))
            rows.append({"segment": model.id, "clip": clip, "t": round(t, 3), "src_t": round(src_t, 3),
                         "text": _field(c, "text"), "silent_lead_s": lead, "speech": found,
                         "early": lead >= SYNC_EARLY_S - 1e-6})
    return {"dialogue": len(rows), "early": sum(r["early"] for r in rows), "early_s": SYNC_EARLY_S, "captions": rows}

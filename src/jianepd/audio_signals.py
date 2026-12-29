"""오디오 신호(signals 단계의 오디오 부분): 초별 음량·무음, 받아쓰기, 소리 분류.

clip마다 `signals/<clip>.json`에 다음을 쓴다.
- `per_second[]`의 `t`, `loudness_lufs`, `speech`, `laughter`, `child_voice`, `noise`(확률 0~1).
  같은 파일의 영상 항목(`motion`, `pan`, `blur`, `brightness`)과 `scene_cuts`는 건드리지 않는다.
- `utterances: [{start, end, text, speaker_guess, words?, min_prob?}]`(`words`는 `[시작, 끝, 글]` 세 칸)
- `silences: [[시작초, 끝초]]`: 순간 음량이 `SILENCE_LUFS`보다 작은 초를 이은 구간.
- `speech_spans: [[시작초, 끝초]]`: Silero VAD 말소리 구간(`speech_align.speech_spans`). 읽을 때는 `speech_align.spans_for`.

무거운 모델은 두 인터페이스 뒤에 둔다.
- `Transcriber.transcribe(audio, sr)` → `[{start, end, text}]`. 기본 구현은 faster-whisper(한국어, VAD).
- `AudioTagger.label_probs(audio, sr)` → 초마다 `{AudioSet 라벨: 확률}`. 기본 구현은 AST(CPU).
라벨을 네 묶음으로 합치는 일(`group_scores`)과 음량·발화와의 병합(`combine`)은 이 모듈이 한다.
"""

from __future__ import annotations

import json
import math
import os
import re
import wave
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

import numpy as np

from .config import load_settings
from .media import MediaError, run_ffmpeg
from .workspace import Workspace

SAMPLE_RATE = 16000  # 모델 입력(모노)
LOUDNESS_FLOOR = -70.0  # 이보다 작은 음량(디지털 무음 -120.7 등)은 이 값으로 적는다
SILENCE_LUFS = -50.0  # 순간 음량이 이보다 작으면 무음인 초
CHILD_GUESS = 0.3  # 발화 구간 child_voice 평균이 이 이상이면 speaker_guess = "child"
VAD_MIN_SILENCE_MS = 500  # 받아쓰기 VAD(설정 [whisper] vad_min_silence_ms). faster-whisper 기본 2000
VAD_SPEECH_PAD_MS = 200  # 받아쓰기 VAD(설정 [whisper] vad_speech_pad_ms). faster-whisper 기본 400

AST_MODEL = "MIT/ast-finetuned-audioset-10-10-0.4593"
AST_WINDOW_S = 1.0  # 초마다 [t, t+1) 소리를 분류한다
AST_BATCH = 16

# ---- AudioSet 라벨 묶음(모델 config의 id2label 이름 그대로) ----
SPEECH_LABELS: tuple[str, ...] = (
    "Speech",
    "Male speech, man speaking",
    "Female speech, woman speaking",
    "Child speech, kid speaking",
    "Conversation",
    "Narration, monologue",
    "Babbling",
    "Whispering",
)
LAUGHTER_LABELS: tuple[str, ...] = (
    "Laughter",
    "Baby laughter",
    "Giggle",
    "Snicker",
    "Belly laugh",
    "Chuckle, chortle",
)
CHILD_VOICE_LABELS: tuple[str, ...] = (
    "Child speech, kid speaking",
    "Baby laughter",
    "Babbling",
    "Baby cry, infant cry",
    "Children shouting",
    "Child singing",
    "Children playing",
)
NOISE_LABELS: tuple[str, ...] = (
    "Wind",
    "Wind noise (microphone)",
    "Traffic noise, roadway noise",
    "Vehicle",
    "Motor vehicle (road)",
    "Car",
    "Car passing by",
    "Motorcycle",
    "Train",
    "Crowd",
    "Hubbub, speech noise, speech babble",
    "Engine",
    "Light engine (high frequency)",
    "Medium engine (mid frequency)",
    "Heavy engine (low frequency)",
    "Aircraft engine",
    "Mechanisms",
    "Mechanical fan",
    "Air conditioning",
    "Rumble",
    "Noise",
    "Environmental noise",
    "White noise",
    "Pink noise",
    "Static",
    "Hum",
)
LABEL_GROUPS: dict[str, tuple[str, ...]] = {
    "speech": SPEECH_LABELS,
    "laughter": LAUGHTER_LABELS,
    "child_voice": CHILD_VOICE_LABELS,
    "noise": NOISE_LABELS,
}
AUDIO_KEYS: tuple[str, ...] = ("loudness_lufs", *LABEL_GROUPS)


class AudioSignalError(RuntimeError):
    """오디오 신호 단계 실패."""


class Transcriber(Protocol):
    def transcribe(self, audio: np.ndarray, sr: int) -> list[dict[str, Any]]:
        """발화 목록 `[{start, end, text}]`(초)."""
        ...


class AudioTagger(Protocol):
    def label_probs(self, audio: np.ndarray, sr: int) -> list[Mapping[str, float]]:
        """초마다(0초부터) AudioSet 라벨별 확률."""
        ...


# ---- 음량 ----
_EBUR_RE = re.compile(r"\bt:\s*([0-9.]+)\s+TARGET:.*?\bM:\s*(-?[0-9.]+|-?inf|nan)", re.IGNORECASE)


def parse_ebur128(stderr: str) -> list[tuple[float, float]]:
    """ffmpeg `ebur128` 로그에서 `(시각, 순간 음량 M)` 목록(0.1초 간격)을 읽는다."""
    out = []
    for m in _EBUR_RE.finditer(stderr):
        try:
            v = float(m.group(2))
        except ValueError:
            continue
        if math.isnan(v):
            v = -math.inf
        out.append((float(m.group(1)), v))
    return out


def per_second_loudness(points: Iterable[tuple[float, float]], n_seconds: int) -> list[float]:
    """0.1초 간격 순간 음량을 초별로 묶는다. 초 k에는 `k < t ≤ k+1`인 값의 에너지 평균을 쓴다.

    값이 없거나 `LOUDNESS_FLOOR`보다 작으면 `LOUDNESS_FLOOR`. 소수 첫째 자리.
    """
    acc = [0.0] * n_seconds
    cnt = [0] * n_seconds
    for t, m in points:
        k = math.ceil(round(t, 3)) - 1
        if not 0 <= k < n_seconds:
            continue
        cnt[k] += 1
        if m > LOUDNESS_FLOOR:
            acc[k] += 10 ** (m / 10)
    out = []
    for e, c in zip(acc, cnt):
        lufs = 10 * math.log10(e / c) if c and e > 0 else LOUDNESS_FLOOR
        out.append(round(max(LOUDNESS_FLOOR, lufs), 1))
    return out


def measure_loudness(path: str | os.PathLike[str], n_seconds: int) -> list[float]:
    """첫 오디오 스트림의 초별 순간 음량(LUFS)."""
    r = run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-af", "ebur128", "-f", "null", "-"])
    return per_second_loudness(parse_ebur128(r.stderr), n_seconds)


def silent_seconds(loudness: Sequence[float], threshold: float = SILENCE_LUFS) -> list[bool]:
    return [v < threshold for v in loudness]


def silence_ranges(silent: Sequence[bool]) -> list[list[float]]:
    """무음인 초를 이은 구간 `[[시작, 끝]]`."""
    out: list[list[float]] = []
    start = None
    for i, s in enumerate([*silent, False]):
        if s and start is None:
            start = i
        elif not s and start is not None:
            out.append([float(start), float(i)])
            start = None
    return out


# ---- 소리 분류 묶기 ----
def group_scores(probs: Mapping[str, float]) -> dict[str, float]:
    """AudioSet 라벨 확률을 `speech`·`laughter`·`child_voice`·`noise`로 묶는다(묶음 안 최댓값)."""
    return {
        key: float(max((probs.get(label, 0.0) for label in labels), default=0.0))
        for key, labels in LABEL_GROUPS.items()
    }


def utterance_coverage(utterances: Iterable[Mapping[str, Any]], n_seconds: int) -> list[float]:
    """초마다 발화가 차지하는 비율(0~1)."""
    cov = [0.0] * n_seconds
    for u in utterances:
        s, e = float(u["start"]), float(u["end"])
        for k in range(max(0, math.floor(s)), min(n_seconds, math.ceil(e))):
            cov[k] += max(0.0, min(e, k + 1) - max(s, k))
    return [min(1.0, c) for c in cov]


def _clip01(x: float) -> float:
    return round(min(1.0, max(0.0, float(x))), 3)


# ---- 받아쓰기 다듬기 ----
SPLIT_GAP_S = 1.0  # 한 발화 안 단어 사이가 이보다 길면 발화를 나눈다
_PUNCT_RE = re.compile(r"^([^0-9A-Za-z가-힣]*)(.*?)([^0-9A-Za-z가-힣]*)$", re.DOTALL)


def split_utterance(words: Sequence[Sequence[Any]], gap_s: float = SPLIT_GAP_S) -> list[dict[str, Any]]:
    """한 발화의 단어 `[시작, 끝, 글, (확률)]`을 앞 단어 끝과 뒤 단어 시작 사이가 `gap_s`를 넘는 곳에서 나눈다.

    나눈 발화마다 `{start, end, text, words}`(글은 단어를 띄어 이어 붙인 것). 단어가 없으면 빈 목록."""
    groups: list[list[Sequence[Any]]] = []
    for w in words:
        if groups and float(w[0]) - float(groups[-1][-1][1]) > gap_s:
            groups.append([])
        if not groups:
            groups.append([])
        groups[-1].append(w)
    return [{"start": float(g[0][0]), "end": float(g[-1][1]), "text": " ".join(str(w[2]).strip() for w in g),
             "words": [list(w) for w in g]} for g in groups]


def fix_name(token: str, name_fixes: Mapping[str, str]) -> str:
    """문장부호를 뺀 낱말 전체가 `name_fixes`의 키와 같을 때만 바꾼다(앞뒤 문장부호는 둔다)."""
    m = _PUNCT_RE.match(token)
    if not m or m.group(2) not in name_fixes:
        return token
    return m.group(1) + str(name_fixes[m.group(2)]) + m.group(3)


def fix_names(text: str, name_fixes: Mapping[str, str] | None) -> str:
    """글의 띄어 쓴 낱말마다 `fix_name`."""
    if not name_fixes:
        return text
    return " ".join(fix_name(t, name_fixes) for t in str(text).split(" "))


ECHO_RUN = 3  # 힌트 목록 순서 그대로 이어진 낱말 수, 또는 같은 힌트 낱말이 연달아 되풀이된 수
ECHO_MIN_WORDS = 4  # 비율로 판정할 최소 낱말 수
ECHO_RATIO = 0.75  # 낱말 중 힌트 낱말 비율이 이 이상이면 힌트 되풀이


def _bare(token: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", str(token))


def is_hotword_echo(text: str, hotwords: str) -> bool:
    """받아쓰기가 말 없는 곳에서 인식 힌트(사람 이름 목록)를 그대로 지어낸 발화인가.

    예: 말 없는 부분이 "하늘 도토리 마루 마루 마루 …"으로 받아써진다. 다음 중 하나면 지어낸 것으로 본다.
    - 힌트 목록 순서 그대로 `ECHO_RUN`개 낱말이 이어짐("하늘 도토리 마루")
    - 같은 힌트 낱말이 `ECHO_RUN`번 이상 연달아 나옴("마루 마루 마루"). 힌트 첫 낱말인 아이 이름은 실제로
      "하늘 하늘 하늘" 하고 부르므로 보지 않는다.
    - 낱말이 `ECHO_MIN_WORDS`개 이상이고 그중 `ECHO_RATIO` 이상이 힌트 낱말 그대로(조사 없이)
    "구름아"처럼 부르는 말은 힌트 낱말과 꼴이 달라 남고, "누리 언니 왔다"처럼 짧은 말도 남는다."""
    seq = [w for w in str(hotwords or "").split() if w]
    vocab = set(seq)
    tokens = [_bare(t) for t in str(text).split() if _bare(t)]
    if not vocab or len(tokens) < ECHO_RUN:
        return False
    slices = {tuple(seq[i:i + ECHO_RUN]) for i in range(len(seq) - ECHO_RUN + 1)}
    for i in range(len(tokens) - ECHO_RUN + 1):
        run = tokens[i:i + ECHO_RUN]
        if tuple(run) in slices or (run[0] in vocab - {seq[0]} and len(set(run)) == 1):
            return True
    if len(tokens) >= ECHO_MIN_WORDS:
        return sum(t in vocab for t in tokens) / len(tokens) >= ECHO_RATIO - 1e-9
    return False


NAME_MIN_PROB = 0.1  # 힌트 이름 낱말의 확률이 이보다 낮으면 지어낸 것으로 보고 뺀다(지어낸 이름 0.0~0.01, 실제 0.5 이상)


def drop_unsure_names(item: dict[str, Any], hotwords: str) -> dict[str, Any]:
    """확률(단어 네 번째 칸)이 `NAME_MIN_PROB`보다 낮은 힌트 이름 낱말을 단어와 발화 글에서 뺀다."""
    vocab = {w for w in str(hotwords or "").split() if w}
    words = item.get("words") or []
    if not vocab or not words:
        return item
    keep, text = [], str(item.get("text", ""))
    for w in words:
        if len(w) > 3 and w[3] is not None and float(w[3]) < NAME_MIN_PROB and _bare(w[2]) in vocab:
            tokens = text.split(" ")
            for i, t in enumerate(tokens):
                if _bare(t) == _bare(w[2]):
                    del tokens[i]
                    break
            text = " ".join(tokens)
            continue
        keep.append(w)
    if len(keep) == len(words):
        return item
    out = {**item, "text": text.strip(), "words": keep}
    if keep:
        out["start"], out["end"] = float(keep[0][0]), max(float(keep[-1][1]), float(keep[0][0]) + 0.1)
    return out


def tidy_utterances(utterances: Sequence[Mapping[str, Any]], name_fixes: Mapping[str, str] | None = None,
                    gap_s: float = SPLIT_GAP_S, hotwords: str = "") -> list[dict[str, Any]]:
    """받아쓰기 결과를 다듬는다(순수 함수).

    - 단어 사이가 `gap_s`를 넘는 발화는 나눈다(`split_utterance`). 나누지 않은 발화의 글은 그대로.
    - 이름 바로잡기(`name_fixes`): 발화 글과 단어 둘 다.
    - 단어에 확률(네 번째 칸)이 있으면 발화에 `min_prob`(최솟값, 소수 둘째 자리)을 적고 단어는 `[시작, 끝, 글]`
      세 칸으로 둔다(다른 코드가 세 칸으로 읽는다).
    - 인식 힌트(`hotwords`)를 그대로 지어낸 발화(`is_hotword_echo`)는 버리고, 확률이 아주 낮은 힌트 이름 낱말은
      뺀다(`drop_unsure_names`). 낱말이 모두 빠진 발화는 버린다.
    """
    out: list[dict[str, Any]] = []
    for u in utterances:
        u = drop_unsure_names({**u, "words": [list(w) for w in (u.get("words") or [])]}, hotwords)
        if u.get("words") == [] and not str(u.get("text", "")).strip():
            continue
        words = [list(w) for w in (u.get("words") or [])]
        parts = split_utterance(words, gap_s) if words else []
        if len(parts) <= 1:
            parts = [{**u, "words": words}] if words else [{k: v for k, v in u.items() if k != "words"}]
        for p in parts:
            item = dict(p)
            item["text"] = fix_names(str(item.get("text", "")).strip(), name_fixes)
            if is_hotword_echo(item["text"], hotwords):
                continue
            ws = item.get("words") or []
            probs = [float(w[3]) for w in ws if len(w) > 3 and w[3] is not None]
            if probs:
                item["min_prob"] = round(min(probs), 2)
            if ws:
                item["words"] = [[w[0], w[1], fix_names(str(w[2]), name_fixes)] for w in ws]
            else:
                item.pop("words", None)
            out.append(item)
    return out


def refine_words(words: Sequence[Sequence[Any]], spans: Sequence[Sequence[float]]) -> list[list[Any]]:
    """발화 단어의 첫 단어 시작을 말소리 시작(`speech_align.speech_onset`)으로 바로잡는다(순수 함수).

    받아쓰기 단어 시작은 앞 무음으로 늘어나는 일이 많다. 첫 단어 끝을 넘지 않게 둔다."""
    from .speech_align import speech_onset

    out = [list(w) for w in words]
    if not out or not spans:
        return out
    first = out[0]
    s, e = float(first[0]), float(first[1])
    onset = speech_onset(s, e, float(out[-1][1]), [(float(a), float(b)) for a, b in spans])
    first[0] = round(max(0.0, min(onset, e)), 2)
    return out


def refine_utterances(utterances: Sequence[Mapping[str, Any]], spans: Sequence[Sequence[float]]) -> list[dict[str, Any]]:
    """발화마다 `refine_words`로 첫 단어 시작을 바로잡고 발화 `start`도 그 값으로 맞춘다."""
    out = []
    for u in utterances:
        item = dict(u)
        if u.get("words"):
            item["words"] = refine_words(u["words"], spans)
            item["start"] = item["words"][0][0]
        out.append(item)
    return out


def combine(
    loudness: Sequence[float],
    label_probs: Sequence[Mapping[str, float]],
    utterances: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """음량·소리 분류·발화를 합쳐 signals의 오디오 부분을 만든다.

    - 초 수는 `loudness` 길이. 분류 결과가 모자란 초는 0, 남는 초는 버린다.
    - 무음인 초는 확률을 모두 0으로 둔다.
    - 무음 초만 덮는 발화는 버린다(무음에서 생긴 받아쓰기 환각).
    - `speech`는 분류 확률과 그 초의 발화 비율 중 큰 값.
    - `speaker_guess`: 발화 구간 child_voice 평균이 `CHILD_GUESS` 이상이면 "child", 아니면 "adult".
      분류 결과가 아예 없으면 "unknown".
    """
    n = len(loudness)
    silent = silent_seconds(loudness)
    kept = []
    for u in utterances:
        s, e = max(0.0, float(u["start"])), min(float(n), float(u["end"]))
        secs = range(math.floor(s), math.ceil(e))
        if e <= s or all(silent[k] for k in secs):
            continue
        item = {"start": round(s, 2), "end": round(e, 2), "text": str(u.get("text", "")).strip()}
        if u.get("words"):
            item["words"] = [list(w) for w in u["words"]]
        if u.get("min_prob") is not None:
            item["min_prob"] = u["min_prob"]
        kept.append(item)
    coverage = utterance_coverage(kept, n)

    per_second = []
    for k in range(n):
        g = group_scores(label_probs[k]) if k < len(label_probs) else dict.fromkeys(LABEL_GROUPS, 0.0)
        if silent[k]:
            g = dict.fromkeys(LABEL_GROUPS, 0.0)
        else:
            g["speech"] = max(g["speech"], coverage[k])
        per_second.append({"t": k, "loudness_lufs": loudness[k], **{key: _clip01(v) for key, v in g.items()}})

    for u in kept:
        secs = range(math.floor(u["start"]), min(n, math.ceil(u["end"])))
        if not label_probs:
            u["speaker_guess"] = "unknown"
            continue
        vals = [per_second[k]["child_voice"] for k in secs]
        u["speaker_guess"] = "child" if vals and sum(vals) / len(vals) >= CHILD_GUESS else "adult"

    return {"per_second": per_second, "utterances": kept, "silences": silence_ranges(silent)}


# ---- 파일 ----
def n_seconds(clip: Mapping[str, Any]) -> int:
    return max(0, math.ceil(round(float(clip.get("duration_s") or 0.0), 3)))


def load_audio(path: str | os.PathLike[str], tmp_wav: Path) -> np.ndarray:
    """첫 오디오 스트림을 16kHz 모노 float32(−1~1)로 읽는다. 중간 WAV는 지운다."""
    tmp_wav.parent.mkdir(parents=True, exist_ok=True)
    try:
        run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                    "-c:a", "pcm_s16le", str(tmp_wav)])
        with wave.open(str(tmp_wav), "rb") as w:
            data = w.readframes(w.getnframes())
    finally:
        tmp_wav.unlink(missing_ok=True)
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def merge_into_signals(existing: Mapping[str, Any] | None, audio: Mapping[str, Any]) -> dict[str, Any]:
    """기존 signals(영상 항목이 있을 수 있음)에 오디오 부분을 겹친다. 초별 항목은 `t`로 맞춘다."""
    out = dict(existing or {})
    old = {int(p["t"]): dict(p) for p in out.get("per_second", [])}
    merged = []
    for p in audio["per_second"]:
        row = old.pop(int(p["t"]), {})
        row.update(p)
        merged.append(row)
    merged.extend(old[t] for t in sorted(old))
    merged.sort(key=lambda p: p["t"])
    out["per_second"] = merged
    out["utterances"] = list(audio["utterances"])
    out["silences"] = list(audio["silences"])
    if "speech_spans" in audio:
        out["speech_spans"] = [list(s) for s in audio["speech_spans"]]
    if "transcribe" in audio:
        out["transcribe"] = dict(audio["transcribe"])
    return out


def has_audio_part(data: Mapping[str, Any]) -> bool:
    return "utterances" in data and all("loudness_lufs" in p for p in data.get("per_second", []))


def write_signals(ws: Workspace, clip_id: str, audio: Mapping[str, Any]) -> Path:
    path = ws.signals(clip_id)
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    data = merge_into_signals(existing, audio)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


Vad = Callable[[np.ndarray, int], list[tuple[float, float]]]


def _default_vad(audio: np.ndarray, sr: int) -> list[tuple[float, float]]:
    from .speech_align import speech_spans

    return speech_spans(audio, sr)


def analyze_clip(ws: Workspace, clip: Mapping[str, Any], transcriber: Transcriber, tagger: AudioTagger,
                 vad: Vad | None = None) -> dict[str, Any]:
    """clip 하나의 오디오 부분을 계산한다(쓰지는 않는다). 소리가 없으면 전부 무음.

    말소리 구간(`speech_spans`, 기본 `speech_align.speech_spans`)을 함께 적고, 발화 첫 단어 시작을 그 구간으로
    바로잡는다(`refine_utterances`)."""
    n = n_seconds(clip)
    src = Path(clip["path"])
    if not clip.get("has_audio", True):
        return {**combine([LOUDNESS_FLOOR] * n, [], []), "speech_spans": []}
    if not src.is_file():
        raise AudioSignalError(f"원본이 없습니다: {src}")
    loudness = measure_loudness(src, n)
    if all(silent_seconds(loudness)):
        return {**combine(loudness, [], []), "speech_spans": []}
    audio = load_audio(src, ws.signals_dir / f"{clip['id']}.part.wav")
    probs = tagger.label_probs(audio, SAMPLE_RATE)
    spans = [(round(float(s), 3), round(float(e), 3)) for s, e in (vad or _default_vad)(audio, SAMPLE_RATE)]
    utterances = refine_utterances(transcriber.transcribe(audio, SAMPLE_RATE), spans)
    return {**combine(loudness, probs, utterances), "speech_spans": [list(s) for s in spans]}


def process_clip(ws: Workspace, clip: Mapping[str, Any], transcriber: Transcriber, tagger: AudioTagger,
                 vad: Vad | None = None) -> Path:
    """오디오 부분을 계산해 `signals/<clip>.json`에 쓴다. 이미 있으면 건너뛴다."""
    path = ws.signals(clip["id"])
    key = getattr(transcriber, "settings_key", None)
    if path.is_file():
        old = json.loads(path.read_text(encoding="utf-8"))
        # 받아쓰기 설정이 바뀌었으면(이전에 만든 주차의 `--from signals`) 다시 받아쓴다
        if has_audio_part(old) and old.get("transcribe") == key:
            return path
    try:
        audio = analyze_clip(ws, clip, transcriber, tagger, vad)
    except MediaError as e:
        raise AudioSignalError(f"{clip.get('id')} 오디오 분석 실패: {e}") from e
    if key is not None:
        audio = {**audio, "transcribe": key}
    return write_signals(ws, clip["id"], audio)


def run(
    input_dir: str | os.PathLike[str],
    manifest: Mapping[str, Any] | None = None,
    *,
    transcriber: Transcriber | None = None,
    tagger: AudioTagger | None = None,
    settings: Mapping[str, Any] | None = None,
    vad: Vad | None = None,
) -> list[Path]:
    """모든 clip의 오디오 신호를 쓴다. 모델을 안 주면 설정의 Whisper 모델(`whisper_from_settings`)과 AST를,
    `vad`를 안 주면 `speech_align.speech_spans`를 쓴다."""
    ws = Workspace(input_dir)
    if manifest is None:
        if not ws.manifest.is_file():
            raise AudioSignalError(f"manifest.json이 없습니다(ingest 먼저): {ws.manifest}")
        manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    if transcriber is None:
        transcriber = whisper_from_settings(settings if settings is not None else load_settings())
    if tagger is None:
        tagger = ASTTagger()
    return [process_clip(ws, clip, transcriber, tagger, vad) for clip in manifest.get("clips", [])]


def whisper_from_settings(settings: Mapping[str, Any]) -> "WhisperTranscriber":
    """설정 `[whisper]`(model, vad_min_silence_ms, vad_speech_pad_ms, name_fixes)와 프로필(아이 이름·애칭·주변 사람
    이름, 인식 힌트 `rules.hotwords`)으로 만든 받아쓰기."""
    from . import rules

    w = settings.get("whisper") or {}
    return WhisperTranscriber(
        str(w.get("model") or "large-v3-turbo"),
        vad_min_silence_ms=int(w.get("vad_min_silence_ms", VAD_MIN_SILENCE_MS)),
        vad_speech_pad_ms=int(w.get("vad_speech_pad_ms", VAD_SPEECH_PAD_MS)),
        name_fixes=dict(w.get("name_fixes") or {}),
        hotwords=rules.hotwords(settings),
    )


# ---- 진짜 모델 ----
class WhisperTranscriber:
    """faster-whisper 받아쓰기(한국어, VAD 사용, CPU int8). 모델은 처음 쓸 때 읽는다.

    VAD 무음·여유는 faster-whisper 기본(2000·400ms)보다 짧게 준다(기본값이면 발화가 길게 뭉친다). 결과는
    `tidy_utterances`로 다듬는다(1초 넘는 쉼에서 나누기, 이름 바로잡기, `min_prob`). `hotwords`(아이 주변 사람 이름)는
    faster-whisper `hotwords`로 줘 그 이름이 들릴 때 바르게 받아쓰게 돕는다."""

    def __init__(self, model: str = "large-v3-turbo", device: str = "cpu", compute_type: str = "int8", *,
                 vad_min_silence_ms: int = VAD_MIN_SILENCE_MS, vad_speech_pad_ms: int = VAD_SPEECH_PAD_MS,
                 name_fixes: Mapping[str, str] | None = None, hotwords: str = ""):
        self.model_name = model
        self.hotwords = str(hotwords or "").strip()
        self.device = device
        self.compute_type = compute_type
        self.vad_min_silence_ms = vad_min_silence_ms
        self.vad_speech_pad_ms = vad_speech_pad_ms
        self.name_fixes = dict(name_fixes or {})
        self._model = None

    @property
    def settings_key(self) -> dict[str, Any]:
        """signals에 적는 받아쓰기 설정. 바뀌면 `process_clip`이 다시 받아쓴다."""
        return {"model": self.model_name, "vad_min_silence_ms": self.vad_min_silence_ms,
                "vad_speech_pad_ms": self.vad_speech_pad_ms, "name_fixes": dict(sorted(self.name_fixes.items())),
                **({"hotwords": self.hotwords} if self.hotwords else {})}

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio: np.ndarray, sr: int) -> list[dict[str, Any]]:
        if sr != SAMPLE_RATE:
            raise ValueError(f"Whisper 입력은 {SAMPLE_RATE}Hz여야 합니다: {sr}")
        segments, _ = self._load().transcribe(
            np.asarray(audio, dtype=np.float32), language="ko", vad_filter=True, beam_size=5,
            condition_on_previous_text=False, word_timestamps=True, hotwords=self.hotwords or None,
            vad_parameters={"min_silence_duration_ms": self.vad_min_silence_ms,
                            "speech_pad_ms": self.vad_speech_pad_ms},
        )
        out = []
        for s in segments:
            if not s.text.strip():
                continue
            # 구간 시각은 2초 단위로 뭉개질 때가 있어 첫·끝 단어 시각을 쓴다(자막이 말보다 빨리 뜨던 문제)
            words = [w for w in (getattr(s, "words", None) or []) if getattr(w, "word", "").strip()]
            start = float(words[0].start) if words else float(s.start)
            end = float(words[-1].end) if words else float(s.end)
            out.append({"start": start, "end": max(end, start + 0.1), "text": s.text.strip(),
                        # 단어 시각: 대사 자막을 긴 발화 속 그 구절에 맞출 때 쓴다(speech_align)
                        # 네 번째 칸(확률)은 tidy_utterances가 min_prob으로 바꾸고 뺀다
                        "words": [[round(float(w.start), 2), round(float(w.end), 2), w.word.strip(),
                                   float(getattr(w, "probability", 1.0))] for w in words]})
        return tidy_utterances(out, self.name_fixes, hotwords=self.hotwords)


class ASTTagger:
    """Hugging Face AST(AudioSet) 소리 분류. 초마다 `AST_WINDOW_S`초 소리를 분류한다. Mac은 그래픽 장치(mps)로
    돌리고(CPU와 확률 차이 0.00001 미만, 두 배 넘게 빠름), 없거나 실패하면 CPU로 돌린다."""

    def __init__(self, model: str = AST_MODEL, batch_size: int = AST_BATCH):
        self.model_name = model
        self.batch_size = batch_size
        self._model = None
        self._extractor = None
        self._device = "cpu"

    def _load(self):
        if self._model is None:
            import torch
            from transformers import ASTFeatureExtractor, ASTForAudioClassification

            self._extractor = ASTFeatureExtractor.from_pretrained(self.model_name)
            self._model = ASTForAudioClassification.from_pretrained(self.model_name).to("cpu").eval()
            self._device = "mps" if torch.backends.mps.is_available() else "cpu"
        return self._model, self._extractor

    def _probs(self, model: Any, feats: Mapping[str, Any]) -> np.ndarray:
        import torch

        def run(device: str) -> np.ndarray:
            return torch.sigmoid(model.to(device)(**{k: v.to(device) for k, v in feats.items()}).logits).cpu().numpy()

        if self._device != "cpu":
            try:
                return run(self._device)
            except RuntimeError:  # 메모리 부족, 지원하지 않는 연산
                self._device = "cpu"
        return run("cpu")

    def label_probs(self, audio: np.ndarray, sr: int) -> list[Mapping[str, float]]:
        import torch

        model, extractor = self._load()
        audio = np.asarray(audio, dtype=np.float32)
        n = math.ceil(len(audio) / sr)
        win = int(AST_WINDOW_S * sr)
        chunks = [audio[k * sr: k * sr + win] for k in range(n)]
        labels = model.config.id2label
        out: list[Mapping[str, float]] = []
        for i in range(0, n, self.batch_size):
            batch = [c if len(c) >= sr // 10 else np.pad(c, (0, sr // 10 - len(c))) for c in chunks[i: i + self.batch_size]]
            feats = extractor(batch, sampling_rate=sr, return_tensors="pt")
            with torch.no_grad():
                probs = self._probs(model, feats)
            for row in probs:
                out.append({labels[j]: float(p) for j, p in enumerate(row)})
        return out

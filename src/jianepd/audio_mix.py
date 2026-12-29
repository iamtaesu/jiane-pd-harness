"""오디오 믹스: 잡음 제거·초별 감쇠·BGM과 덕킹·효과음·loudnorm 2패스.

`audio_plan.json`의 구간 항목(`{segment, denoise, noise_gain_db_by_second,
bgm: {file, gain_db, offset_s, fade_in, fade_out} | null, duck, sfx: [{t, file}], voice_fade_in?, voice_fade_out?,
transit_voice_db?}`)을 ffmpeg 필터 그래프로 바꾸는 순수 함수와, 그 그래프를 실제로 돌리는 실행 함수를 나눈다.

- 필터 만들기: `gain_expression`, `voice_chain`, `segment_filter`, `loudnorm_filter`, `duck_filter`(BGM 덕킹 곡선)
- 이득 계산: `segment_gain_db`(구간 원본 소리 → `segment_lufs`), `bgm_gain_db`(BGM 파일 음량 → `bgm_lufs`)
- BGM 한 트랙: `plan_bgm_track`(순수 계산) → `bgm_track_graph` → `build_bgm_track`(본문 길이 wav 하나)
- 실행: `mix_segment`(구간 하나 믹스), `loudnorm_measure`·`normalize`(최종 2패스), `measure_ebur128`(측정)

구간 믹스 그래프(BGM은 넣지 않는다: 현장음·효과음만)
  [0:a] 형식 맞춤 → 저음 차단(highpass 90Hz) → (denoise면) afftdn → 지연(`DENOISE_DELAY_SAMPLES`)만큼 앞당김
        → EQ(3kHz +2dB, 250Hz −2dB) → (계획에 `segment_lufs`가 있으면) 구간 음량 이득(−12~+8dB, 말소리 없는
        `ambient` 구간은 +3dB까지) → acompressor → alimiter → 초별 감쇠 volume(eval=frame, 초 경계에서 0.1초 선형 전환)
        → (선택 칸 `transit_voice_db`가 있으면, BGM 없는 2배 이상 배속 구간에 같은 배속으로 남긴 원본 소리) 그 dB 감쇠 → (선택 칸
        `voice_fade_in`·`voice_fade_out`이 있으면, 체인 경계에서 배속 구간과 맞닿은 쪽) 원본 소리 페이드 → [voice]
  [k:a] 효과음 → adelay(t초) → [sfxN]
  [voice][sfx…] amix(normalize=0) → 구간 길이로 자르고 모자라면 무음으로 채움
BGM 트랙 그래프(`audio_plan`의 구간별 `bgm`을 본문 시간표에 놓음)
  같은 곡이 이어지는 구간들은 첫 구간 `offset_s`부터 끊김 없이 한 조각, 곡이 바뀌면 2초 `acrossfade`(qsin),
  곡 끝 규칙(남은 길이 10초 미만이면 같은 폴더 다음 곡), BGM 없는 곳에서 들어갈 때 1.2초·나갈 때 2초 페이드
  → 덩어리마다 adelay(본문 시각) → amix(normalize=0) → 본문 길이. 최종 합치기(`render.render_final`)가 본문 말소리
  구간(원본 VAD를 최종 시간표로 옮김)으로 만든 덕킹 곡선(`duck_filter`: 말 안 −9dB, 들어갈 때 0.15초·0.3초 유지·나올 때
  0.6초, `volume` 식)을 걸어 섞는다. 사이드체인 압축은 쓰지 않는다(말소리 밖 큰 현장음에 BGM이 줄지 않게).
최종 음량은 `normalize`가 loudnorm 2패스(−14 LUFS, −1 dBTP)로 맞춘다. 2패스가 linear로 돌지 않으면(동적 모드)
그 결과를 버리고 고정 이득 `volume` + 오버샘플 리미터로 다시 만들며, 어느 쪽인지 결과(`normalization`)에 남긴다.
중간 소리(구간 믹스·BGM 트랙 wav)는 `pcm_f32le`로 쓰고(`WAV_CODEC_ARGS`), AAC는 `normalize`의 완성본에서 한 번만
인코딩한다.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .media import MediaError, run_ffmpeg, sum_expr

SAMPLE_RATE = 48000
CHANNEL_LAYOUT = "stereo"
TARGET_LUFS = -14.0
TRUE_PEAK_DB = -1.0
TARGET_LRA = 11.0
# loudnorm 뒤 AAC 인코딩에서 표본 사이 피크가 0.3~0.5dB 올라간다(실측 −0.70 dBTP).
# 목표 true peak보다 이만큼 낮게 표본 피크를 리미터로 누른다.
LIMITER_MARGIN_DB = 0.8
# 인코딩 뒤 잰 실제 피크가 목표를 넘으면 넘은 만큼(+ 여유) 리미터를 더 낮춰 다시 인코딩한다(실측 −0.70 dBTP).
PEAK_RETRY_MAX = 2
PEAK_RETRY_EXTRA_DB = 0.2
GAIN_RAMP_S = 0.1  # 초별 감쇠가 바뀌는 경계의 선형 전환 길이
DENOISE_FILTER = "afftdn=nr=10:nf=-50:tn=1"  # 약한 잡음 제거(잡음 추적)
# afftdn은 소리를 1200표본(48kHz에서 25.0ms) 늦춘다. 합성 소리(사인 버스트·딸깍)를 거치기 전후로 상호상관해 잰 값
# (ffmpeg 9.1). 거친 뒤 이만큼 앞을 잘라 내고 끝을 같은 길이의 무음으로 채운다.
DENOISE_DELAY_SAMPLES = 1200
SEGMENT_LUFS = -18.0  # 구간 원본 소리 목표 음량(설정 sound.segment_lufs)
SEGMENT_GAIN_MIN_DB = -12.0  # 큰 소리 구간을 충분히 내린다
SEGMENT_GAIN_MAX_DB = 8.0
# 말소리가 없는 구간(VAD 말소리 비율 20% 미만, 음향 단계가 `ambient: true`로 적음)은 조금 낮게, 조금만 올린다.
AMBIENT_SEGMENT_LUFS = -24.0
AMBIENT_GAIN_MAX_DB = 3.0
# 원래 소리 다듬기: 저음 차단 → (잡음 제거) → EQ → 구간 이득 → 컴프레서 → 리미터
VOICE_HIGHPASS = "highpass=f=90"
VOICE_EQ = ("equalizer=f=3000:t=q:w=1.2:g=2", "equalizer=f=250:t=q:w=1:g=-2")  # 말소리 또렷하게·웅웅거림 줄이기
VOICE_COMPRESSOR = "acompressor=threshold=-26dB:ratio=3:knee=6:attack=8:release=150:makeup=3dB"
# alimiter는 기본으로 출력을 0dBFS까지 다시 키우고(level) 미리보기만큼 늦추므로, 앞의 것은 끄고 늦춤은 보정한다(latency).
VOICE_LIMITER = "alimiter=limit=0.89:level=disabled:latency=1"
SEGMENT_SILENT_LUFS = -45.0  # 잰 값이 이보다 작으면(거의 무음) 올리지 않는다
SEGMENT_PEAK_MAX_DB = -1.0  # 구간 이득이 실제 피크를 이 위로 올리지 않는다(중간 wav 16비트 잘림 방지)
BGM_LUFS = -26.0  # BGM 목표 음량(설정 sound.bgm_lufs)
BGM_ADJUST_DB = 3.0  # 음향감독 gain_db로 하는 조정의 폭(±)
# BGM이 없는 2배 이상 배속 구간(BGM 끔이거나 BGM 음원이 없음)은 무음이 되지 않게 원본 소리를 같은 배속으로 남기고
# 이만큼 줄인다(계획 항목의 선택 칸 `transit_voice_db`, 컴프레서·리미터 뒤에 건다)
TRANSIT_VOICE_DB = -12.0
# BGM 덕킹: 말소리 구간(`speech_align.spans_for`)으로 만든 이득 곡선. 현장음이 커도(말소리가 아니면) BGM이 줄지 않는다.
DUCK_DB = -9.0  # 말하는 동안
DUCK_ATTACK_S = 0.15  # 들어갈 때(말 시작 전 이만큼에 걸쳐 내려감)
DUCK_HOLD_S = 0.3  # 말이 끝난 뒤 내려간 채 유지
DUCK_RELEASE_S = 0.6  # 나올 때(되돌아오는 시간)
# BGM 한 트랙
BGM_XFADE_S = 2.0  # 곡이 바뀔 때 qsin 크로스페이드
BGM_FADE_IN_S = 1.2  # BGM 없는 곳에서 들어갈 때
BGM_FADE_OUT_S = 2.0  # BGM 없는 곳으로 나갈 때
BGM_SONG_TAIL_S = 10.0  # 곡의 남은 길이가 이보다 짧으면 반복하지 않고 같은 폴더 다음 곡으로
BGM_EXTS = (".mp3", ".wav")
AUDIO_CODEC_ARGS = ["-c:a", "aac", "-b:a", "256k"]


class AudioMixError(RuntimeError):
    """믹스 입력이 잘못됐거나 측정 결과를 읽지 못함."""


def _num(x: float) -> str:
    """필터 문자열용 숫자(불필요한 0 없이)."""
    s = f"{float(x):.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def db_to_linear(db: float) -> float:
    return 10 ** (float(db) / 20.0)


def _fmt(label_in: str, label_out: str, extra: str = "") -> str:
    chain = f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts={CHANNEL_LAYOUT}"
    return f"[{label_in}]{chain}{',' + extra if extra else ''}[{label_out}]"


# ---- 필터 문자열 ----
def gain_expression(gains_db: Sequence[float], ramp_s: float = GAIN_RAMP_S) -> str:
    """초별 감쇠(dB 목록, k번째가 [k, k+1)초)를 `volume` 식으로. 바뀌는 초 경계마다 `ramp_s` 선형 전환.

    식 = g0 + Σ (g_k − g_{k−1}) · clip((t − (k − ramp/2)) / ramp, 0, 1). 값은 선형 배율.
    """
    if not gains_db:
        return "1"
    lin = [db_to_linear(g) for g in gains_db]
    steps = [(k - ramp_s / 2, ramp_s, lin[k] - lin[k - 1]) for k in range(1, len(lin))]
    return _ramp_expression(lin[0], steps)


def _ramp_expression(base: float, steps: Sequence[tuple[float, float, float]]) -> str:
    """선형 배율 식 = base + Σ d · clip((t − 시작) / 전환, 0, 1). `steps`는 (시작 초, 전환 초, 배율 변화 d)."""
    terms = [_num(base)]
    for start, ramp, d in steps:
        if abs(d) < 1e-6:
            continue
        terms.append(f"{_num(d)}*clip((t-{_num(start)})/{_num(ramp)},0,1)")
    return sum_expr(terms)


# ---- BGM 덕킹: 말소리 구간으로 만든 이득 곡선 ----
def duck_windows(speech_spans: Sequence[Sequence[float]], *, attack_s: float = DUCK_ATTACK_S,
                 hold_s: float = DUCK_HOLD_S, release_s: float = DUCK_RELEASE_S) -> list[tuple[float, float]]:
    """말소리 구간(트랙 시각)을 덕킹 창 (내려가 있는 시작, 끝)으로. 끝은 말이 끝난 뒤 `hold_s`만큼 더 유지한다.

    앞 창의 되돌아오기(`release_s`)가 끝나기 전에 다음 창의 내려가기(`attack_s`)가 시작되면 한 창으로 잇는다
    (그 사이에서 BGM이 잠깐 올라왔다 내려가지 않게, 그리고 곡선 항들이 겹쳐 더해지지 않게)."""
    rows = sorted((max(0.0, float(s)), float(e)) for s, e in speech_spans if float(e) > float(s))
    out: list[tuple[float, float]] = []
    for s, e in rows:
        e += hold_s
        if out and s - attack_s <= out[-1][1] + release_s + 1e-9:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def duck_expression(speech_spans: Sequence[Sequence[float]], *, duck_db: float = DUCK_DB,
                    attack_s: float = DUCK_ATTACK_S, hold_s: float = DUCK_HOLD_S,
                    release_s: float = DUCK_RELEASE_S) -> str:
    """BGM 덕킹 `volume` 식(`gain_expression`과 같은 방식, 값은 선형 배율, t는 트랙 시각).

    말소리 구간 안은 `duck_db`(−9dB), 밖은 0dB. 말이 시작하기 `attack_s`(0.15초) 전부터 말 시작까지 내려가고
    (말소리 구간을 미리 알아 말 첫소리부터 다 내려가 있다), 말이 끝난 뒤 `hold_s`(0.3초) 유지하고 `release_s`(0.6초)에
    걸쳐 되돌아온다. 말소리 구간이 없으면 "1"."""
    d = db_to_linear(duck_db) - 1.0
    steps: list[tuple[float, float, float]] = []
    for s, e in duck_windows(speech_spans, attack_s=attack_s, hold_s=hold_s, release_s=release_s):
        steps.append((s - attack_s, attack_s, d))
        steps.append((e, release_s, -d))
    return _ramp_expression(1.0, steps)


def duck_filter(speech_spans: Sequence[Sequence[float]]) -> str | None:
    """BGM 트랙에 거는 덕킹 `volume` 필터. 말소리 구간이 없으면 None(덕킹 없음)."""
    if not duck_windows(speech_spans):
        return None
    return f"volume='{duck_expression(speech_spans)}':eval=frame"


def volume_filter(gains_db: Sequence[float]) -> str | None:
    """초별 감쇠 `volume` 필터. 모두 0dB면 None."""
    if not gains_db or all(abs(float(g)) < 1e-6 for g in gains_db):
        return None
    return f"volume='{gain_expression(gains_db)}':eval=frame"


def segment_gain_db(measured_lufs: float | None, target_lufs: float = SEGMENT_LUFS,
                    true_peak_db: float | None = None, max_db: float = SEGMENT_GAIN_MAX_DB) -> float:
    """구간 원본 소리를 목표 음량에 맞추는 이득(dB). `SEGMENT_GAIN_MIN_DB`~`max_db`(기본 `SEGMENT_GAIN_MAX_DB`,
    말소리 없는 구간은 `AMBIENT_GAIN_MAX_DB`)로 제한한다.

    잰 값이 없거나 `SEGMENT_SILENT_LUFS`보다 작으면(거의 무음) 올리지 않는다(줄이지도 않으므로 0).
    `true_peak_db`를 주면 피크가 `SEGMENT_PEAK_MAX_DB`를 넘지 않게 올리는 쪽을 더 줄인다.
    """
    try:
        m = float(measured_lufs)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(m) or m < SEGMENT_SILENT_LUFS:
        return 0.0
    gain = max(SEGMENT_GAIN_MIN_DB, min(float(max_db), float(target_lufs) - m))
    if gain > 0 and true_peak_db is not None and math.isfinite(float(true_peak_db)):
        gain = max(0.0, min(gain, SEGMENT_PEAK_MAX_DB - float(true_peak_db)))
    return round(gain + 0.0, 2)


def bgm_gain_db(file_lufs: float | None, adjust_db: float = 0.0, target_lufs: float = BGM_LUFS,
                fallback_db: float = -15.0) -> float:
    """BGM 이득 = 목표 − 파일 통합 음량 + 조정(±`BGM_ADJUST_DB`로 제한). 파일 음량을 모르면 `fallback_db` + 조정."""
    adj = max(-BGM_ADJUST_DB, min(BGM_ADJUST_DB, float(adjust_db or 0.0)))
    try:
        f = float(file_lufs)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        f = math.nan
    base = float(target_lufs) - f if math.isfinite(f) else float(fallback_db)
    return round(base + adj + 0.0, 2)


def denoise_filters() -> list[str]:
    """잡음 제거와 그 지연 보정: afftdn → 앞 `DENOISE_DELAY_SAMPLES` 잘라 냄 → 끝을 같은 길이 무음으로."""
    pad = _num(DENOISE_DELAY_SAMPLES / SAMPLE_RATE)
    return [DENOISE_FILTER, f"atrim=start_sample={DENOISE_DELAY_SAMPLES}", "asetpts=PTS-STARTPTS",
            f"apad=pad_dur={pad}"]


def _seconds(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) and v > 0 else 0.0


def voice_fade_filters(entry: Mapping[str, Any], duration_s: float | None) -> list[str]:
    """체인 경계(배속 구간과 맞닿은 쪽) 원본 소리 페이드: 선택 칸 `voice_fade_in`·`voice_fade_out`(초).
    페이드아웃은 구간 길이(`duration_s`)를 알아야 건다."""
    chain = []
    fin = _seconds(entry.get("voice_fade_in"))
    if fin > 0:
        if duration_s is not None:
            fin = min(fin, float(duration_s))
        chain.append(f"afade=t=in:st=0:d={_num(fin)}")
    fout = _seconds(entry.get("voice_fade_out"))
    if fout > 0 and duration_s is not None and duration_s > 0:
        fout = min(fout, float(duration_s))
        chain.append(f"afade=t=out:st={_num(max(0.0, duration_s - fout))}:d={_num(fout)}")
    return chain


def transit_voice_db(entry: Mapping[str, Any]) -> float | None:
    """선택 칸 `transit_voice_db`(BGM 없는 2배 이상 배속 구간에 남긴 원본 소리의 감쇠, dB). 없거나 숫자가 아니면 None."""
    try:
        v = float(entry.get("transit_voice_db"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def voice_chain(entry: Mapping[str, Any], level_gain_db: float = 0.0, duration_s: float | None = None) -> list[str]:
    """원본 소리에 거는 필터 목록: 저음 차단 → 잡음 제거와 지연 보정(denoise면) → EQ → 구간 음량 이득 →
    컴프레서 → 리미터 → 초별 감쇠 → (선택 칸 `transit_voice_db`가 있으면) 배속 구간 원본 소리 감쇠 → 체인 경계 페이드.

    두 감쇠는 컴프레서 뒤에 둬서 내린 소리를 컴프레서가 다시 끌어올리지 않게 한다."""
    chain = [VOICE_HIGHPASS]
    if entry.get("denoise"):
        chain += denoise_filters()
    chain += list(VOICE_EQ)
    if abs(float(level_gain_db)) >= 0.01:
        chain.append(f"volume={_num(level_gain_db)}dB")
    chain += [VOICE_COMPRESSOR, VOICE_LIMITER]
    vol = volume_filter(entry.get("noise_gain_db_by_second") or [])
    if vol:
        chain.append(vol)
    transit = transit_voice_db(entry)
    if transit is not None:
        chain.append(f"volume={_num(transit)}dB")
    chain += voice_fade_filters(entry, duration_s)
    return chain


@dataclass
class MixGraph:
    """`-filter_complex` 문자열과 입력 순서. 구간 믹스는 inputs[0]이 구간 소리(None이면 무음), 이어서 효과음들.
    BGM 트랙(`bgm_track_graph`)은 곡 조각들(`kind: bgm`, `loop`이면 반복 입력)."""

    filter_complex: str
    inputs: list[dict[str, Any]]  # {kind: voice|bgm|sfx, file, loop?}
    out_label: str = "mix"


def segment_filter(entry: Mapping[str, Any], duration_s: float, level_gain_db: float = 0.0) -> MixGraph:
    """구간 하나의 믹스 그래프(원본 소리·효과음)를 만든다. `duration_s`는 구간 출력 길이, `level_gain_db`는 구간
    음량 이득. 항목의 `bgm`·`duck`은 보지 않는다(BGM은 `build_bgm_track`이 영상 전체 한 트랙으로 만든다)."""
    if duration_s <= 0:
        raise AudioMixError(f"구간 길이가 0 이하입니다: {duration_s}")
    dur = _num(duration_s)
    inputs: list[dict[str, Any]] = [{"kind": "voice", "file": None}]
    parts: list[str] = []

    voice_extra = ",".join(voice_chain(entry, level_gain_db, duration_s))
    parts.append(_fmt("0:a", "voice", voice_extra))
    mix_labels = ["voice"]

    for n, s in enumerate(entry.get("sfx") or []):
        t = float(s.get("t", 0))
        if not s.get("file") or not 0 <= t < duration_s:
            continue
        idx = len(inputs)
        inputs.append({"kind": "sfx", "file": str(s["file"])})
        ms = int(round(t * 1000))
        label = f"sfx{n}"
        parts.append(_fmt(f"{idx}:a", label, f"adelay={ms}:all=1"))
        mix_labels.append(label)

    tail = f"apad,atrim=0:{dur},asetpts=PTS-STARTPTS"
    if len(mix_labels) == 1:
        parts.append(f"[voice]{tail}[mix]")
    else:
        joined = "".join(f"[{x}]" for x in mix_labels)
        parts.append(f"{joined}amix=inputs={len(mix_labels)}:duration=first:normalize=0:dropout_transition=0,{tail}[mix]")
    return MixGraph(filter_complex=";".join(parts), inputs=inputs)


def loudnorm_filter(
    measured: Mapping[str, Any] | None = None,
    target_lufs: float = TARGET_LUFS,
    true_peak_db: float = TRUE_PEAK_DB,
    lra: float = TARGET_LRA,
) -> str:
    """loudnorm 필터. `measured`가 없으면 1패스(측정용), 있으면 2패스(측정값 넣고 linear)."""
    base = f"loudnorm=I={_num(target_lufs)}:TP={_num(true_peak_db)}:LRA={_num(lra)}"
    if not measured:
        return f"{base}:print_format=json"
    m = {k: measured[k] for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    for k, v in m.items():
        try:
            fv = float(v)
        except (TypeError, ValueError) as e:
            raise AudioMixError(f"loudnorm 측정값 {k}={v!r}을 숫자로 읽지 못했습니다") from e
        if not math.isfinite(fv):
            raise AudioMixError(f"loudnorm 측정값 {k}={v!r}이 유한하지 않습니다(무음 입력?)")
    return (
        f"{base}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
        f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true:print_format=json"
    )


# ---- 실행 ----
WAV_CODEC_ARGS = ["-c:a", "pcm_f32le"]  # 중간 소리(구간 믹스·BGM 트랙): 압축·깎임 없이


def _audio_out_args(out: Path) -> list[str]:
    """출력 소리 인자: wav는 `pcm_f32le`(중간 소리), 그 밖은 AAC(완성본, `normalize`에서 한 번만)."""
    if out.suffix.lower() == ".wav":
        return list(WAV_CODEC_ARGS)
    return list(AUDIO_CODEC_ARGS)


def mix_segment(
    source: str | os.PathLike[str] | None,
    entry: Mapping[str, Any],
    duration_s: float,
    out_path: str | os.PathLike[str],
    *,
    timeout: float | None = 600,
) -> Path:
    """구간 소리(`source`의 첫 오디오, None이면 무음)를 계획대로 믹스해 `out_path`(.wav 또는 .m4a 등)에 쓴다.

    계획 항목에 `segment_lufs`가 있으면 `source`의 통합 음량을 재서 `segment_gain_db`만큼 원본 소리에 건다
    (못 재면 이득 없음). 선택 칸 `ambient`가 참이면(말소리가 없는 구간) 올리는 이득을 `AMBIENT_GAIN_MAX_DB`까지만.
    """
    level = 0.0
    if source is not None and entry.get("segment_lufs") is not None:
        level = measure_segment_gain(source, float(entry["segment_lufs"]), timeout=timeout,
                                     max_db=segment_gain_max(entry))
    graph = segment_filter(entry, duration_s, level)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    args: list[str] = []
    for inp in graph.inputs:
        if inp["kind"] == "voice":
            if source is None:
                args += ["-f", "lavfi", "-t", _num(duration_s),
                         "-i", f"anullsrc=channel_layout={CHANNEL_LAYOUT}:sample_rate={SAMPLE_RATE}"]
            else:
                args += ["-i", str(source)]
        else:
            if not Path(inp["file"]).is_file():
                raise AudioMixError(f"음원 파일이 없습니다: {inp['file']}")
            args += ["-i", inp["file"]]
    args += ["-filter_complex", graph.filter_complex, "-map", f"[{graph.out_label}]", "-vn",
             "-ar", str(SAMPLE_RATE), "-ac", "2", *_audio_out_args(out), str(out)]
    run_ffmpeg(args, timeout=timeout)
    return out


# ---- BGM 한 트랙 ----
@dataclass
class BgmPiece:
    """BGM 트랙의 곡 조각 하나: `file`을 `src_start`초부터 `length`초, `gain_db`로. `loop`면 곡 길이를 몰라(또는
    `BGM_SONG_TAIL_S`보다 짧아) 반복 입력으로 튼다."""

    file: str
    src_start: float
    length: float
    gain_db: float
    loop: bool = False


@dataclass
class BgmGroup:
    """끊김 없이 이어지는 BGM 한 덩어리. 본문 `start`초에 시작하고, 조각 사이는 `xfades[k]`초 qsin 크로스페이드,
    처음은 `fade_in`, 끝은 `fade_out`초 페이드."""

    start: float
    pieces: list[BgmPiece]
    xfades: list[float]
    fade_in: float = 0.0
    fade_out: float = 0.0

    @property
    def length(self) -> float:
        return sum(p.length for p in self.pieces) - sum(self.xfades)


def _timeline_slots(timeline: Sequence[Any]) -> list[tuple[str, float, float]]:
    """시간표 항목(`{segment, start, duration}` 또는 `(segment, start, duration)`)을 (구간, 시작, 길이)로."""
    out = []
    for row in timeline:
        if isinstance(row, Mapping):
            sid, start, dur = row.get("segment"), row.get("start"), row.get("duration")
        else:
            sid, start, dur = row
        out.append((str(sid), float(start), float(dur)))
    return out


def _bgm_offset(bgm: Mapping[str, Any]) -> float:
    try:
        v = float(bgm.get("offset_s") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) and v > 0 else 0.0


def song_length(path: str | os.PathLike[str]) -> float | None:
    """곡 길이(초). 못 재면 None."""
    from .media import run_ffprobe

    try:
        out = run_ffprobe(["-v", "error", "-show_entries", "format=duration", "-of",
                           "default=noprint_wrappers=1:nokey=1", str(path)], timeout=30)
        v = float(out.strip())
    except Exception:  # noqa: BLE001 - 길이를 모르면 반복 입력으로 튼다
        return None
    return v if math.isfinite(v) and v > 0 else None


def next_song(path: str | os.PathLike[str]) -> str:
    """같은 분위기 폴더(곡 파일이 든 폴더)의 다음 곡(이름순, 끝이면 처음). 다른 곡이 없으면 같은 곡."""
    p = Path(path)
    try:
        songs = sorted(f for f in p.parent.iterdir() if f.is_file() and f.suffix.lower() in BGM_EXTS)
    except OSError:
        return str(path)
    names = [os.path.normcase(str(f)) for f in songs]
    key = os.path.normcase(str(p))
    if key not in names or len(songs) < 2:
        return str(path)
    return str(songs[(names.index(key) + 1) % len(songs)])


def plan_bgm_track(
    audio_plan: Mapping[str, Any] | None,
    timeline: Sequence[Any],
    *,
    length_of: Any = None,
    next_of: Any = None,
    file_lufs: Any = None,
) -> list[BgmGroup]:
    """구간별 `bgm` 계획을 본문 시간표에 놓은 BGM 덩어리들(순수 계산, 곡 길이·다음 곡·곡 음량은 함수로 받는다).

    - 같은 곡이 이어지는 구간들(줄)은 첫 구간의 `offset_s`부터 끊김 없이 한 번에 튼다(뒤 구간의 offset은 보지 않음).
      이득은 줄 첫 구간의 `gain_db`.
    - 바로 이어진 구간에서 곡이 바뀌면 두 구간 겹침의 가운데에서 `BGM_XFADE_S`초 qsin 크로스페이드(새 곡은 그만큼
      앞에서 시작하되 곡 처음보다 앞으로는 가지 않는다).
    - BGM 없는 구간을 지나 들어갈 때 `BGM_FADE_IN_S`초, 나갈 때 `BGM_FADE_OUT_S`초 페이드.
    - 곡의 남은 길이가 모자라면 반복하지 않는다: 남은 길이가 `BGM_SONG_TAIL_S`초보다 짧으면 곧바로 같은 폴더 다음 곡
      처음부터, 아니면 곡 끝까지 틀고 끝 `BGM_XFADE_S`초를 다음 곡과 크로스페이드. 다음 곡 이득은 지금 이득 +
      (지금 곡 음량 − 다음 곡 음량)(못 재면 같은 이득). 곡 길이를 모르거나 `BGM_SONG_TAIL_S`보다 짧은 곡은 반복 입력.
    """
    length_of = length_of or (lambda _f: None)
    next_of = next_of or (lambda f: f)
    file_lufs = file_lufs or (lambda _f: None)
    entries = {str(e.get("segment")): e for e in ((audio_plan or {}).get("segments") or [])}
    slots = _timeline_slots(timeline)

    # 1. 줄: 같은 곡이 이어지는 구간들
    runs: list[dict[str, Any]] = []
    prev_file: str | None = None
    for k, (sid, start, dur) in enumerate(slots):
        bgm = (entries.get(sid) or {}).get("bgm")
        f = str(bgm["file"]) if isinstance(bgm, Mapping) and bgm.get("file") else None
        if f is None or dur <= 0:
            prev_file = None
            continue
        if prev_file == f:
            runs[-1]["t1"] = start + dur
            runs[-1]["last"] = k
        else:
            try:
                gain = float(bgm.get("gain_db", 0) or 0)
            except (TypeError, ValueError):
                gain = 0.0
            runs.append({"file": f, "gain": gain, "offset": _bgm_offset(bgm), "t0": start, "t1": start + dur,
                         "first": k, "last": k, "adjacent": prev_file is not None, "xf_in": 0.0})
        prev_file = f

    # 2. 곡이 바뀌는 바로 이어진 경계: 겹침 가운데에서 크로스페이드
    for a, b in zip(runs, runs[1:]):
        if not b["adjacent"]:
            continue
        _, start_b, _ = slots[b["first"]]
        overlap = max(0.0, a["t1"] - start_b)
        center = start_b + overlap / 2
        xf = min(BGM_XFADE_S, (a["t1"] - a["t0"]) / 2, (b["t1"] - b["t0"]) / 2)
        a["t1"] = center + xf / 2
        new_t0 = center - xf / 2
        b["offset"] = max(0.0, b["offset"] + (new_t0 - b["t0"]))
        b["t0"] = new_t0
        b["xf_in"] = xf

    # 3. 줄을 곡 조각으로(곡 끝 규칙) 펴서 덩어리로 묶는다
    lufs_cache: dict[str, Any] = {}

    def lufs(f: str) -> Any:
        if f not in lufs_cache:
            lufs_cache[f] = file_lufs(f)
        return lufs_cache[f]

    def switch_gain(gain: float, cur: str, nxt: str) -> float:
        a, b = lufs(cur), lufs(nxt)
        try:
            if a is not None and b is not None and math.isfinite(float(a)) and math.isfinite(float(b)):
                return round(gain + float(a) - float(b), 2)
        except (TypeError, ValueError):
            pass
        return gain

    groups: list[BgmGroup] = []
    for run in runs:
        need = run["t1"] - run["t0"]
        if need <= 1e-3:
            continue
        if run["adjacent"] and groups:
            group = groups[-1]
            group.xfades.append(run["xf_in"])
        else:
            group = BgmGroup(start=run["t0"], pieces=[], xfades=[])
            groups.append(group)
        f, pos, gain = run["file"], run["offset"], run["gain"]
        n = length_of(f)
        if n is not None and n > BGM_SONG_TAIL_S and pos >= n:
            pos = pos % n
        if n is not None and n > BGM_SONG_TAIL_S and n - pos < BGM_SONG_TAIL_S and need > n - pos:
            nxt = next_of(f)
            gain = switch_gain(gain, f, nxt)
            f, pos, n = nxt, 0.0, length_of(nxt)
        guard = 0
        while n is not None and n > BGM_SONG_TAIL_S and need > n - pos + 1e-6 and guard < 1000:
            guard += 1
            seg_len = n - pos
            group.pieces.append(BgmPiece(f, round(pos, 4), round(seg_len, 4), gain))
            group.xfades.append(BGM_XFADE_S)
            need -= seg_len - BGM_XFADE_S
            nxt = next_of(f)
            gain = switch_gain(gain, f, nxt)
            f, pos, n = nxt, 0.0, length_of(nxt)
        loop = n is None or n <= BGM_SONG_TAIL_S
        if loop and n:
            pos = pos % n
        group.pieces.append(BgmPiece(f, round(pos, 4), round(need, 4), gain, loop=loop))

    for g in groups:
        total = g.length
        g.fade_in = round(min(BGM_FADE_IN_S, total / 2), 4)
        g.fade_out = round(min(BGM_FADE_OUT_S, total / 2), 4)
    return groups


# 반복 입력(-stream_loop)한 AAC 곡은 고리마다 시각이 어긋나 adelay·atrim이 길이를 잘못 잰다. 표본 수로 시각을 다시 매긴다.
SAMPLE_PTS = "asetpts=N/SR/TB"


def bgm_track_graph(groups: Sequence[BgmGroup], total_s: float) -> MixGraph:
    """BGM 덩어리들을 본문 길이(`total_s`) 한 트랙으로 만드는 그래프. 조각마다 입력 하나."""
    if total_s <= 0:
        raise AudioMixError(f"본문 길이가 0 이하입니다: {total_s}")
    inputs: list[dict[str, Any]] = []
    parts: list[str] = []
    group_labels: list[str] = []
    for gi, g in enumerate(groups):
        cur = ""
        for pi, p in enumerate(g.pieces):
            idx = len(inputs)
            inputs.append({"kind": "bgm", "file": p.file, "loop": p.loop})
            label = f"b{gi}_{pi}"
            trim = (f"atrim=start={_num(p.src_start)}:end={_num(p.src_start + p.length)}" if p.src_start > 0
                    else f"atrim=0:{_num(p.length)}")
            parts.append(_fmt(f"{idx}:a", label, f"{trim},{SAMPLE_PTS},volume={_num(p.gain_db)}dB"))
            if pi == 0:
                cur = label
            else:
                out = f"x{gi}_{pi}"
                parts.append(f"[{cur}][{label}]acrossfade=d={_num(g.xfades[pi - 1])}:c1=qsin:c2=qsin[{out}]")
                cur = out
        chain = []
        if g.fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={_num(g.fade_in)}")
        if g.fade_out > 0:
            chain.append(f"afade=t=out:st={_num(max(0.0, g.length - g.fade_out))}:d={_num(g.fade_out)}")
        ms = int(round(g.start * 1000))
        if ms > 0:
            chain += [f"adelay={ms}:all=1", SAMPLE_PTS]
        parts.append(f"[{cur}]{','.join(chain) or 'anull'}[g{gi}]")
        group_labels.append(f"g{gi}")
    tail = f"apad,atrim=0:{_num(total_s)},{SAMPLE_PTS}"
    if not group_labels:
        raise AudioMixError("BGM 트랙에 놓을 곡이 없습니다")
    if len(group_labels) == 1:
        parts.append(f"[{group_labels[0]}]{tail}[bgm]")
    else:
        joined = "".join(f"[{x}]" for x in group_labels)
        parts.append(f"{joined}amix=inputs={len(group_labels)}:duration=longest:normalize=0:dropout_transition=0,"
                     f"{tail}[bgm]")
    return MixGraph(filter_complex=";".join(parts), inputs=inputs, out_label="bgm")


def build_bgm_track(
    audio_plan: Mapping[str, Any] | None,
    timeline: Sequence[Any],
    out_wav: str | os.PathLike[str],
    *,
    file_lufs: Any = None,
    timeout: float | None = 1800,
) -> Path | None:
    """구간별 `bgm` 계획을 최종 시간표(`render.timeline`의 본문 부분, 첫 구간 시작이 0초)에 놓아 본문 길이의 BGM wav
    하나를 `out_wav`에 쓴다. `timeline`은 `{segment, start, duration}`(또는 같은 순서의 튜플) 목록. 놓을 BGM이 없으면
    아무것도 쓰지 않고 None. `file_lufs`는 곡 경로 → 통합 음량(곡 끝에서 다음 곡으로 넘어갈 때 이득 맞춤, 없으면 잰다).
    예전 `audio_plan.json`(`offset_s`·`fade_in`·`fade_out` 없음)도 그대로 읽는다(offset 0)."""
    slots = _timeline_slots(timeline)
    total = max((s + d for _, s, d in slots), default=0.0)
    lengths: dict[str, float | None] = {}

    def length_of(f: str) -> float | None:
        if f not in lengths:
            if not Path(f).is_file():
                raise AudioMixError(f"음원 파일이 없습니다: {f}")
            lengths[f] = song_length(f)
        return lengths[f]

    def measured(f: str) -> float | None:
        try:
            v = measure_ebur128(f, timeout=timeout).integrated_lufs
        except (MediaError, AudioMixError):
            return None
        return v if math.isfinite(v) else None

    groups = plan_bgm_track(audio_plan, slots, length_of=length_of, next_of=next_song,
                            file_lufs=file_lufs or measured)
    if not groups or total <= 0:
        return None
    graph = bgm_track_graph(groups, total)
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    args: list[str] = []
    for inp in graph.inputs:
        if not Path(inp["file"]).is_file():
            raise AudioMixError(f"음원 파일이 없습니다: {inp['file']}")
        if inp.get("loop"):
            args += ["-stream_loop", "-1"]
        args += ["-i", inp["file"]]
    args += ["-filter_complex", graph.filter_complex, "-map", f"[{graph.out_label}]", "-vn",
             "-ar", str(SAMPLE_RATE), "-ac", "2", *_audio_out_args(out), str(out)]
    run_ffmpeg(args, timeout=timeout)
    return out


def segment_gain_max(entry: Mapping[str, Any]) -> float:
    """구간 항목의 올리는 이득 상한: 말소리 없는 구간(`ambient`)은 `AMBIENT_GAIN_MAX_DB`, 아니면 `SEGMENT_GAIN_MAX_DB`."""
    return AMBIENT_GAIN_MAX_DB if entry.get("ambient") else SEGMENT_GAIN_MAX_DB


def measure_segment_gain(source: str | os.PathLike[str], target_lufs: float = SEGMENT_LUFS, *,
                         timeout: float | None = 600, max_db: float = SEGMENT_GAIN_MAX_DB) -> float:
    """구간 소리 파일의 통합 음량·실제 피크를 재서 `segment_gain_db`. 소리가 없거나 못 재면 0."""
    try:
        loud = measure_ebur128(source, timeout=timeout)
    except (MediaError, AudioMixError):
        return 0.0
    return segment_gain_db(loud.integrated_lufs, target_lufs, loud.true_peak_db, max_db)


_JSON_BLOCK = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.S)


def parse_loudnorm_json(stderr: str) -> dict[str, Any]:
    """loudnorm `print_format=json` 출력(표준 오류 끝의 JSON 블록)을 읽는다."""
    found = _JSON_BLOCK.findall(stderr or "")
    if not found:
        raise AudioMixError("loudnorm 측정 결과(JSON)를 찾지 못했습니다")
    try:
        return json.loads(found[-1])
    except json.JSONDecodeError as e:
        raise AudioMixError(f"loudnorm 측정 결과 해석 실패: {e}") from e


def loudnorm_measure(
    path: str | os.PathLike[str],
    target_lufs: float = TARGET_LUFS,
    true_peak_db: float = TRUE_PEAK_DB,
    lra: float = TARGET_LRA,
    *,
    timeout: float | None = 1800,
) -> dict[str, Any]:
    """loudnorm 1패스: 입력의 통합 음량·실제 피크·음량 범위·임계값·오프셋을 잰다."""
    r = run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn",
                    "-af", loudnorm_filter(None, target_lufs, true_peak_db, lra), "-f", "null", "-"], timeout=timeout)
    return parse_loudnorm_json(r.stderr)


MAX_LRA = 50.0  # loudnorm LRA 옵션 상한


def second_pass_lra(measured: Mapping[str, Any], lra: float = TARGET_LRA) -> float:
    """2패스 LRA 목표. 측정 LRA가 목표보다 크면 loudnorm이 linear 대신 동적 모드로 바뀌어
    (짧은 입력에서) 통합 음량이 목표에서 크게 벗어나므로, 측정 LRA보다 조금 크게 올려 linear를 유지한다."""
    try:
        m = float(measured.get("input_lra", 0))
    except (TypeError, ValueError):
        m = 0.0
    if not math.isfinite(m):
        m = 0.0
    return min(MAX_LRA, max(float(lra), math.ceil(m + 1.0)))


def normalize(
    src: str | os.PathLike[str],
    out_path: str | os.PathLike[str],
    target_lufs: float = TARGET_LUFS,
    true_peak_db: float = TRUE_PEAK_DB,
    lra: float = TARGET_LRA,
    *,
    copy_video: bool = True,
    timeout: float | None = 3600,
) -> dict[str, Any]:
    """loudnorm 2패스로 `src`의 소리를 맞춰 `out_path`에 쓴다. 영상이 있으면 그대로 복사한다.

    돌려주는 값: `{"first_pass": 1패스 측정, "second_pass": 2패스 loudnorm 보고, "peak_retries": [다시 인코딩한 기록],
    "normalization": "linear"|"volume", "volume_db"?: volume 경로의 이득}`. 같은 내용(과 출력 파일 크기)을
    `normalize_record_path(src)`에도 남겨 검수(`qa.json`)가 읽는다.

    `linear=true`를 넘겨도 loudnorm은 조건에 따라 동적 모드로 바뀌어(조용한 장면이 슬금슬금 커지는 펌핑) 2패스
    보고의 `normalization_type`이 `dynamic`이 된다. 그러면 그 결과를 버리고 1패스 측정값으로
    `volume=(목표 − input_i)dB` 한 번 + 오버샘플(`OVERSAMPLE_RATE`)한 리미터로 다시 만든다(`volume_filter_chain`).

    표본 피크를 리미터로 `true_peak_db − LIMITER_MARGIN_DB`까지 누른 뒤 인코딩하는데, AAC 인코딩에서 표본 사이 피크가
    다시 올라갈 수 있다. 그래서 인코딩한 파일의 실제 피크(`measure_ebur128`)를 재고, 목표를 넘으면 넘은 만큼에
    `PEAK_RETRY_EXTRA_DB`를 더해 리미터를 낮춰 다시 인코딩한다(최대 `PEAK_RETRY_MAX`번, 두 경로 모두). wav 출력은
    재지 않는다.

    영상을 복사하는 완성본이면 소리를 영상 스트림 길이에 맞춘다(`fit_to_video_filter`: 모자라면 끝에 무음, 넘치면
    자름). 구간 100여 개를 이으면 영상은 프레임 단위 반올림이 쌓여 소리보다 한 프레임 넘게 길어질 수 있다(예:
    영상 1200.04초, 소리 1200.00초).
    """
    measured = loudnorm_measure(src, target_lufs, true_peak_db, lra, timeout=timeout)
    # loudnorm 1패스의 input_i는 동적 모드 측정이라 상대 게이트 근처(감쇠한 소음 구간 등)에서 ebur128과
    # 몇 LU씩 어긋난다. linear 2패스의 이득은 `목표 − measured_I`이므로 검수(ebur128)와 같은 값을 넣는다.
    ebu = measure_ebur128(src, timeout=timeout)
    if math.isfinite(ebu.integrated_lufs):
        measured = {**measured, "loudnorm_input_i": measured.get("input_i"), "input_i": f"{ebu.integrated_lufs:.2f}"}
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lra2 = second_pass_lra(measured, lra)
    margin = LIMITER_MARGIN_DB
    retries: list[dict[str, float]] = []
    mode = "linear"
    second: dict[str, Any] = {}
    gain_db = volume_gain_db(measured, target_lufs)
    fit = (fit_to_video_filter(video_stream_duration(src))
           if copy_video and out.suffix.lower() != ".wav" else "")
    while True:
        limit = 10 ** ((true_peak_db - margin) / 20)
        if mode == "linear":
            af = (f"{loudnorm_filter(measured, target_lufs, true_peak_db, lra2)},aresample={SAMPLE_RATE},"
                  f"alimiter=limit={limit:.4f}:attack=5:release=50:level=disabled")
        else:
            af = volume_filter_chain(gain_db, limit)
        af += fit
        args = ["-i", str(src)]
        if copy_video and out.suffix.lower() != ".wav":
            args += ["-map", "0:v?", "-c:v", "copy"]
        args += ["-map", "0:a:0", "-af", af, "-ar", str(SAMPLE_RATE), "-ac", "2", *_audio_out_args(out), str(out)]
        r = run_ffmpeg(args, timeout=timeout)
        if mode == "linear":
            try:
                second = parse_loudnorm_json(r.stderr)
            except AudioMixError:
                second = {}
            kind = str(second.get("normalization_type") or "linear").strip().lower()
            if kind != "linear":
                # 동적 모드로 돌았다: 이 결과를 버리고 volume 경로로 처음부터(피크 재시도 기록도 새로)
                mode, margin, retries = "volume", LIMITER_MARGIN_DB, []
                continue
        if out.suffix.lower() == ".wav" or len(retries) >= PEAK_RETRY_MAX:
            break
        peak = measure_ebur128(out, timeout=timeout).true_peak_db
        if not math.isfinite(peak) or peak <= true_peak_db + 1e-6:
            break
        retries.append({"true_peak_db": round(peak, 2), "margin_db": round(margin, 2)})
        margin += (peak - true_peak_db) + PEAK_RETRY_EXTRA_DB
    report: dict[str, Any] = {"first_pass": measured, "second_pass": second, "peak_retries": retries,
                              "normalization": mode}
    if mode == "volume":
        report["volume_db"] = gain_db
    if out.suffix.lower() != ".wav":
        # 완성본: AAC는 여기서 한 번만 인코딩한다(중간 소리는 PCM). 소리 스트림이 AAC 하나이고 길이가 영상과
        # 한 프레임 안인지 확인한다
        report["audio_check"] = check = final_stream_check(out)
        if not check["ok"]:
            write_normalize_record(src, out, report)
            raise AudioMixError(f"완성본 소리 검사 실패: {check['reason']} ({out})")
    write_normalize_record(src, out, report)
    return report


def video_stream_duration(path: str | os.PathLike[str]) -> float | None:
    """첫 영상 스트림 길이(초). 영상이 없거나 못 재면 None."""
    from .media import run_ffprobe

    try:
        out = run_ffprobe(["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of",
                           "default=noprint_wrappers=1:nokey=1", str(path)], timeout=60)
        v = float(out.strip().splitlines()[0])
    except Exception:  # noqa: BLE001 - 길이를 모르면 소리 길이를 맞추지 않는다(전과 같음)
        return None
    return v if math.isfinite(v) and v > 0 else None


def fit_to_video_filter(video_s: float | None) -> str:
    """소리를 영상 길이 `video_s`에 맞추는 필터 꼬리(`,apad=...,atrim=...`). 길이를 모르면 빈 글."""
    if video_s is None or not math.isfinite(video_s) or video_s <= 0:
        return ""
    d = f"{video_s:.6f}"
    return f",apad=whole_dur={d},atrim=0:{d}"


def final_stream_check(path: str | os.PathLike[str], fps: float | None = None) -> dict[str, Any]:
    """완성본의 소리 검사: 소리 스트림이 AAC 하나이고, 영상이 있으면 소리 길이가 영상 길이와 한 프레임(1/fps, 없으면
    영상 스트림의 프레임 속도) 안인지. 돌려주는 값: `{"ok", "audio_streams": [코덱…], "video_s", "audio_s",
    "diff_s", "frame_s", "reason"?}`."""
    from fractions import Fraction

    from .media import run_ffprobe

    try:
        data = json.loads(run_ffprobe(["-v", "error", "-print_format", "json", "-show_streams", str(path)]) or "{}")
    except (MediaError, ValueError) as e:
        return {"ok": False, "audio_streams": [], "video_s": None, "audio_s": None, "diff_s": None,
                "frame_s": None, "reason": f"ffprobe 실패: {e}"}
    streams = data.get("streams") or []
    codecs = [str(s.get("codec_name")) for s in streams if s.get("codec_type") == "audio"]
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def dur(s: Mapping[str, Any] | None) -> float | None:
        try:
            v = float((s or {}).get("duration"))
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    rate = float(fps) if fps else 0.0
    if not rate and video is not None:
        try:
            rate = float(Fraction(str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "0")))
        except (ValueError, ZeroDivisionError):
            rate = 0.0
    frame = 1.0 / rate if rate > 0 else 1.0 / 30
    v, a = dur(video), dur(audio)
    out: dict[str, Any] = {"ok": True, "audio_streams": codecs, "video_s": v, "audio_s": a, "diff_s": None,
                           "frame_s": round(frame, 5)}
    if codecs != ["aac"]:
        out.update(ok=False, reason=f"소리 스트림이 AAC 하나가 아님({', '.join(codecs) or '없음'})")
        return out
    if video is None:
        return out
    if v is None or a is None:
        out.update(ok=False, reason="소리·영상 길이를 읽지 못함")
        return out
    out["diff_s"] = round(abs(a - v), 4)
    if out["diff_s"] > frame + 1e-3:
        out.update(ok=False, reason=f"소리 길이 {a:.3f}초가 영상 {v:.3f}초와 한 프레임 넘게 다름")
    return out


OVERSAMPLE_RATE = 192000  # volume 경로 리미터의 오버샘플(표본 사이 피크를 리미터가 보게)


def volume_gain_db(measured: Mapping[str, Any], target_lufs: float = TARGET_LUFS) -> float:
    """volume 경로 이득 = 목표 − 1패스 `input_i`(dB). 읽지 못하면 0."""
    try:
        i = float(measured.get("input_i"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return round(float(target_lufs) - i, 2) if math.isfinite(i) else 0.0


def volume_filter_chain(gain_db: float, limit: float) -> str:
    """loudnorm이 linear로 돌지 않을 때 쓰는 체인: 고정 이득 한 번 + 오버샘플한 리미터."""
    return (f"volume={_num(gain_db)}dB,aresample={OVERSAMPLE_RATE},"
            f"alimiter=limit={limit:.4f}:attack=1:release=80:level=disabled,aresample={SAMPLE_RATE}")


def normalize_record_path(src: str | os.PathLike[str]) -> Path:
    """`normalize` 기록 파일 경로: 입력 옆 `<이름>.loudnorm.json`(최종 렌더면 `render/assembled.loudnorm.json`)."""
    p = Path(src)
    return p.with_name(f"{p.stem}.loudnorm.json")


def write_normalize_record(src: str | os.PathLike[str], out: Path, report: Mapping[str, Any]) -> None:
    """`normalize` 결과를 검수가 읽게 남긴다. 출력 파일 크기를 함께 적어 다른 완성본과 섞이지 않게 한다.
    기록 실패는 무시한다(음량 맞춤 자체는 끝났다)."""
    try:
        size = out.stat().st_size if out.is_file() else None
        rec = {"output": str(out), "output_size": size, "normalization": report.get("normalization"),
               "volume_db": report.get("volume_db"),
               "normalization_type": (report.get("second_pass") or {}).get("normalization_type"),
               "peak_retries": report.get("peak_retries") or []}
        path = normalize_record_path(src)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError:
        pass


def read_normalize_record(src: str | os.PathLike[str], final: str | os.PathLike[str]) -> dict[str, Any] | None:
    """`write_normalize_record`가 남긴 기록. 완성본(`final`)의 크기와 다르면(다른 판) None."""
    try:
        rec = json.loads(normalize_record_path(src).read_text(encoding="utf-8"))
        size = Path(final).stat().st_size
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("output_size") != size:
        return None
    return rec


# ---- 측정 ----
@dataclass
class Loudness:
    integrated_lufs: float
    lra_lu: float
    true_peak_db: float


_SUMMARY_I = re.compile(r"I:\s*(-?[\d.]+|-inf)\s*LUFS")
_SUMMARY_LRA = re.compile(r"LRA:\s*(-?[\d.]+)\s*LU")
_SUMMARY_PEAK = re.compile(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS")


def _to_float(text: str) -> float:
    return -math.inf if text == "-inf" else float(text)


def parse_ebur128_summary(stderr: str) -> Loudness:
    """`ebur128=peak=true` 로그의 Summary에서 통합 음량·음량 범위·실제 피크를 읽는다."""
    idx = (stderr or "").rfind("Summary:")
    if idx < 0:
        raise AudioMixError("ebur128 요약을 찾지 못했습니다")
    tail = stderr[idx:]
    mi, ml, mp = _SUMMARY_I.search(tail), _SUMMARY_LRA.search(tail), _SUMMARY_PEAK.search(tail)
    if not mi:
        raise AudioMixError("ebur128 요약에서 통합 음량을 읽지 못했습니다")
    return Loudness(
        integrated_lufs=_to_float(mi.group(1)),
        lra_lu=float(ml.group(1)) if ml else 0.0,
        true_peak_db=_to_float(mp.group(1)) if mp else -math.inf,
    )


def measure_ebur128(
    path: str | os.PathLike[str],
    start_s: float | None = None,
    end_s: float | None = None,
    *,
    timeout: float | None = 1800,
) -> Loudness:
    """파일(또는 [start_s, end_s) 구간)의 통합 음량·음량 범위·실제 피크를 잰다."""
    trim = ""
    if start_s is not None or end_s is not None:
        a = _num(start_s or 0)
        trim = f"atrim=start={a}" + (f":end={_num(end_s)}" if end_s is not None else "") + ",asetpts=PTS-STARTPTS,"
    r = run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-af", f"{trim}ebur128=peak=true",
                    "-f", "null", "-"], timeout=timeout)
    return parse_ebur128_summary(r.stderr)

"""음향 단계: EDL·오디오 신호·음원 목록으로 음향감독에게 구간별 소리 계획을 받아 `audio_plan.json`을 쓴다.

음원 목록은 설정 `library_dir`을 훑는다: `bgm/<분위기>/*.mp3|wav`, `sfx/<종류>/*.mp3|wav`, 파일 옆의
`<파일명>.credit.txt`는 크레딧. 폴더가 없거나 비어 있으면 BGM·효과음 없이 진행하고 경고를 남긴다.

코드가 계산해 음향감독에게 사실로 주는 것
- 구간 말소리 비율(`speech_align.speech_ratio`, 말소리 구간 `spans_for`가 덮는 비율). 말소리 구간을 못 구한
  clip은 받아쓰기 발화로 재고 `warnings`에 남긴다.
- 구간 현장 소리 `ambient_lufs`(원본 초별 음량의 중앙값).
- BGM 구간 판정(`plan_bgm_zones`, 장면 단위):
  1. 장면 묶음(같은 장소 카드가 이어지는 구간들)의 말소리 비율이 20% 미만이면 묶음 전체가 BGM 구간.
     장소 카드가 없는 구간은 혼자 한 묶음. 배속 구간은 늘 BGM 구간.
  2. 묶음이 아니어도 조용한 구간(말소리 비율 35% 미만, 현장 소리 −20 LUFS 이하)은 BGM 구간.
     조용한 구간 사이에 낀 8초 이하 한 구간은 음악이 끊기지 않게 함께 넣는다(말할 때는 덕킹).
  3. 현장 소리가 −20 LUFS보다 크고 말소리 비율이 20% 미만인 구간(공연·놀이기구 음악)은 뺀다.
  4. 이어지는 BGM 구간들(BGM 묶음)이 20초보다 짧으면 뺀다. 배속 구간은 예외로 남는다.
- 장면 요약 `summary`: 구간 원본 범위와 겹치는 `scenes.json` 창들의 프리뷰어 요약(곡 분위기 판단용).
- 출력 초마다 말소리·웃음·소음 확률과 권장 감쇠(말소리·웃음 없이 소음만 높은 초는 −12dB)는 `per_second`로 사실에
  남기지만 프롬프트에는 넣지 않는다(`prompt_facts`). 초별 감쇠·denoise·duck·BGM 자리·곡 음량은 코드가 정하고
  음향감독에게는 곡·효과음만 묻는다(스키마 필수 칸 `segment`·`bgm`·`sfx`, 나머지 칸은 선택이고 옛 답도 그대로 읽는다).

음향감독 답 정리(코드가 규칙을 지킨다)
- EDL 구간마다 정확히 하나. 없는 구간은 코드 기본값으로 채우고 모르는 구간은 버린다.
- `noise_gain_db_by_second`는 출력 초 수에 맞추고(모자라면 권장값), 말소리·웃음이 있는 초는 0dB로 되돌린다.
- BGM은 목록에 있는 파일만, BGM 구간에만, BGM 구간에는 늘(답이 빠져도) 깐다. 곡은 코드가 이어 튼다:
  한 번 시작한 곡은 60초를 흐르기 전에는 바꾸지 않고, 끊겼다 다시 나오면 같은 곡을 멈춘 자리에서 잇는다.
  60초를 넘겼고 장면 묶음이 바뀔 때만 다음 곡(음향감독이 그 자리에 고른 다른 곡, 없으면 선호 분위기 폴더의
  곡을 차례로)으로 간다.
- 2배 이상 배속 구간: 경쾌한 곡(설정 `sound.transit_moods`, 기본 밝음·행복 중 음원 폴더에 곡이
  있는 분위기, 선호 분위기를 앞에)을 깐다. 지금 곡이 그 분위기면 이어 틀고(이어지는 배속 구간은 같은 곡), 아니면
  음향감독이 고른 그 분위기 곡 → 앞서 배속 구간에 쓴 곡 → 그 분위기의 첫 곡으로 바꾼다. 그 분위기 곡이 하나도
  없으면 지금 규칙(배속 구간에서는 곡을 바꾸지 않음)대로 고르고 `warnings`에 남긴다. 2배 미만 배속은 곡을 바꾸지 않는다.
- BGM 끔(설정 `[sound] bgm = false`): 음원 목록에서 BGM을 빼고(`without_bgm`) 모든 구간을 BGM 구간이 아닌 것으로
  고쳐(`no_bgm_zones`) BGM을 계획하지 않는다. 음향감독 프롬프트의 음원 목록에도 BGM이 없다. 효과음은 그대로다.
- BGM이 없는 2배 이상 배속 구간(BGM 끔이거나 BGM 음원이 없을 때): 구간 항목에 `transit_voice_db`
  (`TRANSIT_VOICE_DB`, −12)를 적는다. 렌더가 그 구간의 원본 소리를 같은 배속으로 남기고 믹스가 그만큼 줄인다.
  BGM이 있는 배속 구간은 칸이 없고 지금처럼 원본 소리가 빠진다.
- 체인 경계(`transition_in = none`): 2배 이상 배속 구간과 맞닿은 2배 미만 구간에 원본 소리 페이드
  `voice_fade_in`·`voice_fade_out`(초, `VOICE_FADE_S`)을 적는다.
- BGM 이득: 곡 파일마다 통합 음량을 한 번 재서 `_jianepd/bgm_loudness.json`에 적어 두고(파일 크기·수정 시각이
  같으면 다시 재지 않는다) `gain_db = sound.bgm_lufs(−26) − 파일 음량 + 조정`. 음향감독의 `gain_db`는 예전 기본
  −15dB와의 차이를 ±3dB 안의 조정으로만 쓴다. 파일 음량을 못 재면 −15dB + 조정으로 깔고 `warnings`에 남긴다.
- 구간 원본 소리 음량: 구간 항목마다 `segment_lufs`(설정 `sound.segment_lufs`, −18)를 적는다. 말소리 비율이
  20% 미만인 구간은 `segment_lufs = −24`(`AMBIENT_SEGMENT_LUFS`, 설정이 더 낮으면 설정값)와 `ambient: true`를
  적는다(`transit_voice_db`로 줄이는 BGM 없는 배속 구간은 빼고). 믹스(`audio_mix.mix_segment`, 현장음·효과음만)가
  구간 소리를 재서 −12~+8dB(`ambient`면 +3dB까지) 안에서 맞춘다(거의 무음이면 올리지 않음).
- 구간 BGM 계획 `{file, gain_db, offset_s, fade_in, fade_out}`: `offset_s`는 그 곡이 지금까지 흐른 시간에서
  앞 구간과의 겹침(crossfade)을 뺀 값이고, 곡 길이를 넘으면 처음으로 돌아간다.
- 렌더는 이 계획을 구간마다 섞지 않고 영상 전체 BGM 한 트랙으로 만든다(`audio_mix.build_bgm_track`): 같은 곡이
  이어지는 구간들은 첫 구간 `offset_s`부터 끊김 없이, 곡이 바뀌면 2초 qsin 크로스페이드, 곡의 남은 길이가 10초보다
  짧으면 같은 분위기 폴더의 다음 곡, BGM 없는 곳에서 들어갈 때 1.2초·나갈 때 2초 페이드(덩어리 길이 절반 상한).
  곡 끝에서 넘어가 나오는 곡도 `credits`에 넣는다(`track_songs`).
  계획의 `fade_in`·`fade_out`은 이 페이드를 적어 두는 기록이다(초, 페이드가 없으면 0, `bgm_fades`). 렌더는 이 칸을
  읽지 않으므로 옛 계획의 true/false도 그대로 읽힌다.
- `duck`은 BGM이 있고 말소리가 있을 때만 true(기록만: 렌더는 이 칸을 보지 않고 최종 합치기가 BGM 트랙에
  말소리 구간 덕킹 곡선을 건다, `audio_mix.duck_filter`).
- `denoise`는 말소리가 있는 구간이면 항상 true(약한 잡음 제거).
- 효과음은 목록에 있는 파일만, 구간 안 시각만. 말풍선마다 효과음 하나가 없으면 말풍선의 `sfx` 종류 폴더
  (없으면 아무 효과음 폴더)의 첫 파일을 넣는다.
- `loudness_lufs`는 설정 `output.loudness_lufs`(−14).

`audio_plan.json` = `{segments, loudness_lufs, warnings, credits}`. 파일 경로는 절대 경로.
음향감독 답은 열쇠(프롬프트·지시문·스키마·backend·모델)와 함께 `_jianepd/sound_answer.json`에 남기고, 입력이 같으면 부르지 않고
그 답으로 `finalize`부터 돈다(설정 `[agent] reuse_same_input`, 계획에 `answer_reused`).
"""

from __future__ import annotations

import json
import math
import os
import statistics
import unicodedata
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .. import agents, audio_mix, speech_align
from .. import edl as edl_mod
from ..config import load_settings
from ..media import run_ffprobe
from ..workspace import Workspace
from .plan import StageError, load_json_file, read_json, scene_rows, write_json

ROLE = "sound"
AUDIO_EXTS = (".mp3", ".wav")
BGM_SPEECH_RATIO = 0.2  # 말소리 비율이 이보다 낮으면 BGM 구간
QUIET_SPEECH_RATIO = 0.35  # 장면 묶음에 말이 많아도 말소리 비율이 이보다 낮은 조용한 구간은 BGM 구간
BGM_BRIDGE_S = 8.0  # BGM 구간 사이에 낀 이만큼 이하 한 구간은 음악을 끊지 않고 잇는다
AMBIENT_LOUD_LUFS = -20.0  # 현장 소리(원본 음량 중앙값)가 이보다 크고 말소리가 적으면 BGM을 깔지 않는다
BGM_MIN_SPAN_S = 20.0  # 이어지는 BGM 구간들이 이보다 짧으면 깔지 않는다(배속 구간 예외)
BGM_MIN_PLAY_S = 60.0  # 한 곡을 이만큼 흐르기 전에는 바꾸지 않는다
DEFAULT_TRANSITION_S = 0.75  # 구간 사이 crossfade(설정 edit.transition_s)
SPEECH_PROB = 0.5  # 초별 말소리·웃음 확률이 이 이상이면 말이 있는 초
NOISE_PROB = 0.5  # 말이 없고 소음 확률이 이 이상이면 소음 초
NOISE_GAIN_DB = -12.0
DEFAULT_BGM_GAIN_DB = -15.0  # 음향감독 gain_db의 기준(이 값과의 차이가 조정), 파일 음량을 모를 때의 이득
SEGMENT_LUFS = audio_mix.SEGMENT_LUFS  # 설정 sound.segment_lufs
AMBIENT_SEGMENT_LUFS = audio_mix.AMBIENT_SEGMENT_LUFS  # 말소리 비율이 BGM_SPEECH_RATIO 미만인 구간의 목표
BGM_LUFS = audio_mix.BGM_LUFS  # 설정 sound.bgm_lufs
BGM_LOUDNESS_FILE = "bgm_loudness.json"  # 작업 폴더(_jianepd) 안 곡별 통합 음량 기록
ANSWER_FILE = "sound_answer.json"  # 작업 폴더(_jianepd) 안 지난 음향감독 답과 열쇠(같은 입력이면 다시 씀)
SFX_MATCH_S = 0.5  # 말풍선 시각과 이만큼 안의 효과음은 그 말풍선 것으로 본다
TRANSIT_MOODS = ("밝음", "행복")  # 배속 구간 경쾌한 BGM 분위기(설정 sound.transit_moods)
TRANSIT_BGM_SPEED = edl_mod.RAMP_MIN_SPEED  # 이 배속 이상이면 원본 소리가 빠지고 경쾌한 곡을 깐다
VOICE_FADE_S = 0.3  # 체인 경계(none)에서 배속 구간과 맞닿은 쪽 원본 소리 페이드
TRANSIT_MOODS_MISSING = "배속 구간 경쾌한 BGM 분위기(설정 sound.transit_moods) 폴더에 곡이 없음"
EMPTY_LIBRARY_WARNING = "음원 폴더가 비어 있어 BGM·효과음 없이 진행합니다"
TRANSIT_VOICE_DB = audio_mix.TRANSIT_VOICE_DB  # BGM 없는 2배 이상 배속 구간에 남기는 원본 소리의 감쇠(계획 `transit_voice_db`)
BGM_OFF_KEY = "BGM"  # 프롬프트에서 BGM 끔(설정 `[sound] bgm = false`)을 알리는 제목
BGM_OFF_NOTE = "끔: 모든 구간의 bgm은 null. 2배 이상 배속 구간은 코드가 원본 소리를 같은 배속으로 작게 넣는다"
TASK = (
    "편집 목록의 구간마다 BGM 곡과 말풍선 효과음을 골라 줘. BGM 구간 판정(장면 단위)·말소리 비율·현장 소리는 코드가 잰 "
    "사실이고, 초별 감쇠·잡음 제거·덕킹·곡 이어 틀기·곡 음량은 코드가 정한다. 곡은 장면 요약(summary)에 맞는 분위기로 "
    "고른다. 음원은 아래 목록의 파일(path 그대로)만 써. bgm.gain_db는 기준 −15에서 ±3dB 안의 조정으로만 쓴다."
)
PROMPT_DROP = ("per_second",)  # 프롬프트에 넣지 않는 사실 칸(초별 표는 finalize만 쓴다)

Caller = Callable[..., dict[str, Any]]


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


# ---- 음원 목록 ----
def scan_library(library_dir: str | os.PathLike[str] | None) -> dict[str, Any]:
    """`{root, bgm: {분위기: [상대경로]}, sfx: {종류: [상대경로]}, credits: {상대경로: 글}}`. 상대경로는 `/` 구분.

    분위기·종류 이름은 NFC로 맞춘다(Mac에서 만든 한글 폴더 이름이 자모로 풀려 있어도 설정의 `행복`과 같게). 경로는
    실제 이름 그대로 둔다."""
    out: dict[str, Any] = {"root": str(library_dir or ""), "bgm": {}, "sfx": {}, "credits": {}}
    if not library_dir or not Path(library_dir).is_dir():
        return out
    root = Path(library_dir)
    for kind in ("bgm", "sfx"):
        base = root / kind
        if not base.is_dir():
            continue
        for group in sorted(p for p in base.iterdir() if p.is_dir()):
            files = sorted(f for f in group.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS)
            if not files:
                continue
            rels = [f.relative_to(root).as_posix() for f in files]
            out[kind].setdefault(unicodedata.normalize("NFC", group.name), []).extend(rels)
            for f, rel in zip(files, rels):
                credit = f.with_name(f.name + ".credit.txt")
                if credit.is_file():
                    out["credits"][rel] = credit.read_text(encoding="utf-8").strip()
    return out


def library_files(library: Mapping[str, Any], kind: str) -> list[str]:
    return [f for files in library.get(kind, {}).values() for f in files]


def _abs(library: Mapping[str, Any], rel: str) -> str:
    return str(Path(library["root"]) / Path(rel))


def _resolve(library: Mapping[str, Any], kind: str, name: str) -> str | None:
    """답의 파일 이름을 목록의 상대경로로. 상대경로·절대경로 모두 받는다. 목록에 없으면 None."""
    files = library_files(library, kind)
    norm = str(name or "").replace("\\", "/").strip()
    if norm in files:
        return norm
    for rel in files:
        if norm and os.path.normcase(os.path.normpath(_abs(library, rel))) == os.path.normcase(os.path.normpath(norm)):
            return rel
    return None


# ---- 신호 ----
def out_seconds(seg: Mapping[str, Any]) -> int:
    return max(1, math.ceil(float(seg["out_duration"]) - 1e-6))


def per_output_second(seg: Mapping[str, Any], signals: Mapping[str, Any]) -> list[dict[str, Any]]:
    """구간 출력 초마다 원본 초들의 말소리·웃음(최대)·소음(평균)·음량(최대)과 권장 감쇠."""
    rows = {int(float(p["t"])): p for p in signals.get("per_second", [])}
    model = edl_mod.timing(seg)  # 출력 초 → 원본 초는 Segment에서(램프 반영)
    out = []
    for k in range(out_seconds(seg)):
        a, b = model.src_at(k), model.src_at(k + 1)
        ts = range(int(math.floor(a + 1e-6)), max(int(math.floor(a + 1e-6)) + 1, int(math.ceil(b - 1e-6))))
        picked = [rows[t] for t in ts if t in rows]
        sp = max((float(p.get("speech", 0)) for p in picked), default=0.0)
        la = max((float(p.get("laughter", 0)) for p in picked), default=0.0)
        no = sum(float(p.get("noise", 0)) for p in picked) / len(picked) if picked else 0.0
        lu = max((float(p.get("loudness_lufs", -70)) for p in picked), default=-70.0)
        voiced = sp >= SPEECH_PROB or la >= SPEECH_PROB
        out.append({"t": k, "speech": _r(sp), "laughter": _r(la), "noise": _r(no), "loudness_lufs": _r(lu),
                    "voiced": voiced, "suggest_db": NOISE_GAIN_DB if (not voiced and no >= NOISE_PROB) else 0.0})
    return out


def scene_summary(scenes: Any, clip: str, start: float, end: float) -> str:
    """구간 원본 범위와 겹치는 `scenes.json` 창들의 요약(시각 순, 같은 글은 한 번)을 " / "로 잇는다. 없으면 ""."""
    texts: list[str] = []
    rows = sorted((w for w in scene_rows(scenes or []) if w.get("clip") == clip and w.get("summary")
                   and float(w["start"]) < end - 1e-6 and start < float(w["end"]) - 1e-6),
                  key=lambda w: float(w["start"]))
    for w in rows:
        text = str(w["summary"]).strip()
        if text and text not in texts:
            texts.append(text)
    return " / ".join(texts)


def segment_facts(seg: Mapping[str, Any], signals: Mapping[str, Any],
                  spans: Sequence[Sequence[float]], scenes: Any = None) -> dict[str, Any]:
    """구간 사실. `spans`는 그 clip의 말소리 구간(`speech_align.spans_for`), `scenes`는 `scenes.json`(장면 요약용).
    `per_second`는 `finalize`만 쓰고 프롬프트에는 넣지 않는다(`prompt_facts`)."""
    ratio = speech_align.speech_ratio(spans, float(seg["src_in"]), float(seg["src_out"]))
    speed = float(seg.get("speed", 1.0))
    ambient = ambient_lufs(seg, signals)
    loud = ambient is not None and ambient > AMBIENT_LOUD_LUFS and ratio < BGM_SPEECH_RATIO
    return {
        "segment": seg["id"], "clip": seg["clip"], "out_duration": seg["out_duration"], "speed": speed,
        "speech_ratio": ratio,
        "ambient_lufs": ambient,
        "loud_ambient": loud,
        "bgm_zone": speed > 1 + 1e-6 or (ratio < BGM_SPEECH_RATIO and not loud),
        "caption_kinds": sorted({c["kind"] for c in seg.get("captions", [])}),
        "bubbles": [{"t": b["t"], "text": b["text"], "sfx": b.get("sfx", "")} for b in seg.get("bubbles", [])],
        "summary": scene_summary(scenes, seg["clip"], float(seg["src_in"]), float(seg["src_out"])),
        "per_second": per_output_second(seg, signals),
    }


def ambient_lufs(seg: Mapping[str, Any], signals: Mapping[str, Any]) -> float | None:
    """구간 원본 범위 초들의 음량 중앙값(현장 소리 크기). 신호가 없으면 None."""
    a, b = float(seg["src_in"]), float(seg["src_out"])
    vals = [float(p["loudness_lufs"]) for p in signals.get("per_second", [])
            if p.get("loudness_lufs") is not None and a - 1e-6 <= float(p["t"]) < b - 1e-6]
    return _r(statistics.median(vals)) if vals else None


def seg_length(seg: Mapping[str, Any]) -> float:
    """구간 출력 길이(렌더와 같은 값: `Segment.out_at(src_out)`, 배속·램프 반영)."""
    model = edl_mod.timing(seg)
    return model.out_at(model.src_out)


def overlap_before(segments: Sequence[Mapping[str, Any]], i: int, transition_s: float) -> float:
    """i번째 구간이 앞 구간과 겹치는 길이(렌더와 같음: `edl.overlap_in`, crossfade면 그 구간의 겹침 길이)."""
    return edl_mod.overlap_in(segments, i, transition_s)


def scene_groups(segments: Sequence[Mapping[str, Any]]) -> list[int]:
    """구간마다 장면 묶음 번호. 같은 장소 카드(`place`)가 이어지는 구간들이 한 묶음, 카드가 없는 구간은 혼자 한 묶음."""
    out: list[int] = []
    for i, seg in enumerate(segments):
        place = str(seg.get("place") or "")
        if i and place and place == str(segments[i - 1].get("place") or ""):
            out.append(out[-1])
        else:
            out.append(out[-1] + 1 if out else 0)
    return out


def plan_bgm_zones(segments: Sequence[Mapping[str, Any]], facts: Sequence[Mapping[str, Any]],
                   transition_s: float = DEFAULT_TRANSITION_S) -> list[dict[str, Any]]:
    """구간 사실에 장면 단위 BGM 판정을 더한 새 목록. 칸: `scene`, `scene_speech_ratio`, `bgm_span_s`, `bgm_zone`.

    1. 장면 묶음의 말소리 비율(배속 아닌 구간들의 원본 길이 가중)이 20% 미만이면 묶음 전체가 BGM 구간.
    2. 묶음에 말이 많아도 조용한 구간(말소리 35% 미만, 현장 소리 −20 LUFS 이하)은 BGM 구간. BGM 구간 사이에 낀
    8초 이하 한 구간은 현장 소리가 크지 않으면 잇는다.
    3. 현장 소리가 큰 구간(`loud_ambient`)은 뺀다. 4. 이어지는 BGM 구간들이 20초보다 짧으면 뺀다.
    배속 구간은 늘 BGM 구간이다. `bgm_span_s`는 그 구간이 속한 BGM 묶음의 출력 길이(BGM이 아니면 0).
    """
    scenes = scene_groups(segments)
    fast = [float(f.get("speed", 1.0)) > 1 + 1e-6 for f in facts]
    ratio_of: dict[int, float] = {}
    for g in set(scenes):
        idx = [i for i, s in enumerate(scenes) if s == g and not fast[i]]
        total = sum(float(segments[i]["src_out"]) - float(segments[i]["src_in"]) for i in idx)
        spoken = sum(float(facts[i]["speech_ratio"]) * (float(segments[i]["src_out"]) - float(segments[i]["src_in"]))
                     for i in idx)
        ratio_of[g] = round(spoken / total, 3) if total > 0 else 0.0

    def soft(i: int) -> bool:  # 현장 소리가 크지 않은 구간(모르면 크지 않은 것으로 본다)
        ambient = facts[i].get("ambient_lufs")
        return ambient is None or float(ambient) <= AMBIENT_LOUD_LUFS

    def quiet(i: int) -> bool:
        return float(facts[i]["speech_ratio"]) < QUIET_SPEECH_RATIO and soft(i)

    zone = [fast[i] or (not facts[i].get("loud_ambient") and (ratio_of[scenes[i]] < BGM_SPEECH_RATIO or quiet(i)))
            for i in range(len(facts))]
    bridges = [i for i in range(1, len(zone) - 1) if zone[i - 1] and zone[i + 1] and not zone[i] and soft(i)
               and seg_length(segments[i]) <= BGM_BRIDGE_S + 1e-6]
    for i in bridges:
        zone[i] = True

    def runs() -> list[list[int]]:
        out: list[list[int]] = []
        for i, z in enumerate(zone):
            if not z:
                continue
            if out and out[-1][-1] == i - 1:
                out[-1].append(i)
            else:
                out.append([i])
        return out

    def run_length(run: Sequence[int]) -> float:
        return sum(seg_length(segments[i]) - (overlap_before(segments, i, transition_s) if i != run[0] else 0.0)
                   for i in run)

    for run in runs():
        if run_length(run) < BGM_MIN_SPAN_S - 1e-6:
            for i in run:
                zone[i] = fast[i]
    span_of = {i: _r(run_length(run)) for run in runs() for i in run}
    return [{**f, "scene": scenes[i], "scene_speech_ratio": ratio_of[scenes[i]], "bgm_span_s": span_of.get(i, 0.0),
             "bgm_zone": zone[i]} for i, f in enumerate(facts)]


def favorite_moods(library: Mapping[str, Any], settings: Mapping[str, Any] | None) -> list[str]:
    """설정 `sound.favorite_moods` 중 음원 폴더에 실제로 곡이 있는 분위기(설정 순서)."""
    wanted = ((settings or {}).get("sound") or {}).get("favorite_moods") or []
    if isinstance(wanted, str):
        wanted = [wanted]
    bgm = library.get("bgm", {})
    return [str(m) for m in wanted if bgm.get(str(m))]


def wanted_transit_moods(settings: Mapping[str, Any] | None) -> list[str]:
    """설정 `sound.transit_moods`(없으면 `TRANSIT_MOODS`)."""
    sound_cfg = (settings or {}).get("sound") or {}
    wanted = sound_cfg.get("transit_moods", list(TRANSIT_MOODS))
    if isinstance(wanted, str):
        wanted = [wanted]
    return [str(m) for m in wanted or []]


def transit_moods(library: Mapping[str, Any], settings: Mapping[str, Any] | None) -> list[str]:
    """배속 구간 경쾌한 BGM 분위기 중 음원 폴더에 실제로 곡이 있는 것(설정 순서)."""
    bgm = library.get("bgm", {})
    return [m for m in wanted_transit_moods(settings) if bgm.get(m)]


def transit_rotation(library: Mapping[str, Any], moods: Sequence[str], favorites: Sequence[str] = ()) -> list[str]:
    """배속 구간에 쓸 곡 목록: 경쾌한 분위기 폴더의 곡, 그중 선호 분위기를 앞에(설정 순서)."""
    ordered = [m for m in moods if m in favorites] + [m for m in moods if m not in favorites]
    return [f for mood in ordered for f in library.get("bgm", {}).get(mood) or []]


def is_transit(seg: Mapping[str, Any]) -> bool:
    """원본 소리가 빠지고 경쾌한 BGM을 까는 배속 구간(2배 이상)."""
    return float(seg.get("speed", 1.0)) >= TRANSIT_BGM_SPEED - 1e-6


def bgm_enabled(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[sound] bgm`(기본 true). false면 BGM을 계획하지 않는다(효과음은 그대로)."""
    return bool(((settings or {}).get("sound") or {}).get("bgm", True))


def without_bgm(library: Mapping[str, Any]) -> dict[str, Any]:
    """BGM을 뺀 음원 목록(BGM 끔). 효과음과 크레딧은 그대로."""
    return {**library, "bgm": {}}


def no_bgm_zones(facts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """BGM 끔: 모든 구간을 BGM 구간이 아닌 것으로 고친 새 목록."""
    return [{**f, "bgm_zone": False, "bgm_span_s": 0.0} for f in facts]


def prompt_facts(facts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """음향감독에게 줄 구간 요약: 사실에서 초별 표(`PROMPT_DROP`)를 뺀 것."""
    return [{k: v for k, v in f.items() if k not in PROMPT_DROP} for f in facts]


def build_prompt(facts: Sequence[Mapping[str, Any]], library: Mapping[str, Any], loudness: float,
                 favorites: Sequence[str] = (), transit: Sequence[str] = (), bgm: bool = True) -> str:
    """`bgm`이 False(설정 `[sound] bgm = false`)면 음원 목록에서 BGM을 빼고 `BGM_OFF_KEY` 안내를 싣는다."""
    listing = {"bgm": library.get("bgm", {}), "sfx": library.get("sfx", {})}
    if not bgm:
        library = without_bgm(library)
        listing = {"sfx": library.get("sfx", {})}
    data: dict[str, Any] = {
        "구간별 사실": prompt_facts(facts),
        "음원 목록(path)": listing if library_files(library, "bgm") or library_files(library, "sfx") else "비어 있음: bgm은 null, sfx는 빈 배열",
        "규칙 값": {"bgm_min_play_s": BGM_MIN_PLAY_S, "bgm_gain_db_base": DEFAULT_BGM_GAIN_DB,
                  "bgm_adjust_db": audio_mix.BGM_ADJUST_DB, "transit_bgm_speed": TRANSIT_BGM_SPEED},
    }
    if not bgm:
        data[BGM_OFF_KEY] = BGM_OFF_NOTE
        return agents.compose_prompt(TASK, data)
    if favorites:
        data["선호 BGM 분위기"] = list(favorites)
    if transit:
        data["배속 구간 경쾌한 BGM 분위기"] = list(transit)
    return agents.compose_prompt(TASK, data)


# ---- 답 정리 ----
def bgm_rotation(library: Mapping[str, Any], favorites: Sequence[str] = ()) -> list[str]:
    """곡을 차례로 고를 목록: 선호 분위기 폴더의 곡(설정 순서), 없으면 목록의 모든 곡."""
    songs = [f for mood in favorites for f in library.get("bgm", {}).get(mood) or []]
    return songs or library_files(library, "bgm")


def _next_song(rotation: Sequence[str], current: str | None) -> str | None:
    if not rotation:
        return current
    if current in rotation:
        return rotation[(list(rotation).index(current) + 1) % len(rotation)]
    return rotation[0]


def song_length_prober(library: Mapping[str, Any]) -> Callable[[str], float | None]:
    """곡 상대경로 → 길이(초). ffprobe로 한 번씩 재고 못 재면 None(그때는 처음으로 돌아가지 않는다)."""
    cache: dict[str, float | None] = {}

    def length(rel: str) -> float | None:
        if rel not in cache:
            try:
                out = run_ffprobe(["-v", "error", "-show_entries", "format=duration", "-of",
                                   "default=noprint_wrappers=1:nokey=1", _abs(library, rel)], timeout=30)
                v = float(out.strip())
                cache[rel] = v if math.isfinite(v) and v > 0 else None
            except Exception:  # noqa: BLE001 - 길이를 모르면 이어 틀기만 하고 돌아가기는 안 한다
                cache[rel] = None
        return cache[rel]

    return length


def bgm_loudness_meter(cache_path: str | os.PathLike[str] | None,
                       measure: Callable[[str], float | None] | None = None) -> Callable[[str], float | None]:
    """곡 절대경로 → 통합 음량(LUFS, 못 재면 None). `cache_path`(`_jianepd/bgm_loudness.json`)에 적어 두고 파일 크기·수정
    시각이 같으면 다시 재지 않는다. 잰 값이 새로 생기면 곧바로 파일에 쓴다. `measure`는 테스트에서 바꿔 끼운다."""
    path = Path(cache_path) if cache_path else None
    cache: dict[str, Any] = {}
    if path is not None and path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cache = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            cache = {}
    measure = measure or _measure_integrated

    def stamp(f: str) -> dict[str, Any] | None:
        try:
            st = Path(f).stat()
        except OSError:
            return None
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}

    def lufs(f: str) -> float | None:
        key = str(f)
        st = stamp(key)
        old = cache.get(key)
        if st is not None and isinstance(old, dict) and all(old.get(k) == v for k, v in st.items()):
            return old.get("lufs")
        if st is None:
            return None
        v = measure(key)
        cache[key] = {**st, "lufs": None if v is None else _r(v)}
        if path is not None:
            write_json(path, cache)
        return cache[key]["lufs"]

    return lufs


def _measure_integrated(f: str) -> float | None:
    try:
        v = audio_mix.measure_ebur128(f, timeout=600).integrated_lufs
    except Exception:  # noqa: BLE001 - 못 재면 기본 이득으로 깔고 경고한다
        return None
    return v if math.isfinite(v) else None


def _sfx_for(library: Mapping[str, Any], kind: str) -> str | None:
    group = library.get("sfx", {}).get(kind) or []
    if group:
        return group[0]
    files = library_files(library, "sfx")
    return files[0] if files else None


def track_songs(planned: Sequence[Mapping[str, Any]], segments: Sequence[Mapping[str, Any]],
                library: Mapping[str, Any], transition_s: float,
                song_length: Callable[[str], float | None]) -> set[str]:
    """렌더가 만드는 BGM 한 트랙에 실제로 나오는 곡(상대경로). 곡이 모자라면 렌더가 같은 폴더 다음 곡으로 넘어가므로
    (`audio_mix.plan_bgm_track`) 구간 계획에 없는 곡도 들 수 있다. 크레딧에 넣으려고 같은 계산을 해 본다."""
    slots, end = [], 0.0
    for i, seg in enumerate(segments):
        start = max(0.0, end - overlap_before(segments, i, transition_s))
        length = seg_length(seg)
        slots.append((seg["id"], start, length))
        end = start + length

    def length_of(f: str) -> float | None:
        rel = _resolve(library, "bgm", f)
        return song_length(rel) if rel else None

    groups = audio_mix.plan_bgm_track({"segments": planned}, slots, length_of=length_of, next_of=audio_mix.next_song)
    rels = {_resolve(library, "bgm", p.file) for g in groups for p in g.pieces}
    return {r for r in rels if r}


def finalize(output: Mapping[str, Any], segments: Sequence[Mapping[str, Any]], facts: Sequence[Mapping[str, Any]],
             library: Mapping[str, Any], loudness: float, warnings: list[str] | None = None,
             favorites: Sequence[str] = (), transition_s: float = DEFAULT_TRANSITION_S,
             song_length: Callable[[str], float | None] | None = None,
             file_lufs: Callable[[str], float | None] | None = None, bgm_lufs: float = BGM_LUFS,
             segment_lufs: float | None = None, transit: Sequence[str] | None = None) -> dict[str, Any]:
    """음향감독 답을 규칙대로 정리한다. `facts`의 `bgm_zone`이 최종 BGM 판정(`plan_bgm_zones`를 거친 값).
    `song_length`는 곡 상대경로 → 길이(초, 모르면 None). `file_lufs`는 곡 절대경로 → 통합 음량(모르면 None,
    함수가 없으면 음량을 재지 않고 −15dB + 조정). `segment_lufs`를 주면 구간 항목마다 적는다.
    `transit`은 배속 구간 경쾌한 분위기(없으면 기본 `TRANSIT_MOODS` 중 음원 폴더에 곡이 있는 것)."""
    warnings = list(warnings or [])
    song_length = song_length or (lambda _rel: None)
    rotation = bgm_rotation(library, favorites)
    if transit is None:
        transit = transit_moods(library, None)
    transit_rot = transit_rotation(library, transit, favorites)
    transit_set = set(transit_rot)
    last_transit: str | None = None  # 앞서 배속 구간에 쓴 경쾌한 곡
    if rotation and not transit_rot and any(is_transit(s) and f["bgm_zone"] for s, f in zip(segments, facts)):
        warnings.append(f"{TRANSIT_MOODS_MISSING}: 지금 규칙(선호 분위기 → 아무 곡)으로 고름")
    current: str | None = None  # 지금 곡
    played = 0.0  # 지금 곡이 시작한 뒤 흐른 시간
    pos: dict[str, float] = {}  # 곡마다 멈춘 자리(처음으로 돌아가기 전 값)
    last_scene: int | None = None
    prev_song: str | None = None  # 바로 앞 구간의 곡(없으면 None)
    answers: dict[str, Mapping[str, Any]] = {}
    for a in output.get("segments", []):
        sid = str(a.get("segment"))
        if sid in answers:
            warnings.append(f"구간 {sid} 답이 둘 이상이라 첫 답만 씀")
        elif not any(s["id"] == sid for s in segments):
            warnings.append(f"EDL에 없는 구간 {sid} 답을 뺌")
        else:
            answers[sid] = a

    used: set[str] = set()
    unmeasured: set[str] = set()
    planned = []
    for i, (seg, fact) in enumerate(zip(segments, facts)):
        sid = seg["id"]
        a = answers.get(sid)
        if a is None:
            warnings.append(f"구간 {sid} 답이 없어 코드 기본값으로 채움")
            a = {}
        n = out_seconds(seg)
        per = fact["per_second"]

        gains = [float(g) for g in (a.get("noise_gain_db_by_second") or [])][:n]
        # 칸이 없는 답(기본)은 코드 권장값을 그대로 쓰고 경고하지 않는다
        if a.get("noise_gain_db_by_second") is not None and len(a["noise_gain_db_by_second"]) != n:
            warnings.append(f"구간 {sid}: 초별 감쇠 {len(a.get('noise_gain_db_by_second') or [])}개 → {n}개로 맞춤")
        gains += [per[k]["suggest_db"] for k in range(len(gains), n)]
        for k in range(n):
            gains[k] = 0.0 if per[k]["voiced"] else max(-60.0, min(0.0, gains[k]))

        bgm = None
        want = a.get("bgm") if a else None
        want_rel = None
        adjust = 0.0
        if want:
            want_rel = _resolve(library, "bgm", want.get("file", ""))
            if want_rel is None:
                warnings.append(f"구간 {sid}: 목록에 없는 BGM {want.get('file')}을 뺌")
            elif not fact["bgm_zone"]:
                warnings.append(f"구간 {sid}: BGM 구간이 아니라(말소리·현장 소리·20초 미만) BGM을 뺌")
                want_rel = None
            else:
                try:
                    adjust = float(want.get("gain_db", DEFAULT_BGM_GAIN_DB)) - DEFAULT_BGM_GAIN_DB
                except (TypeError, ValueError):
                    adjust = 0.0
        fast = float(fact.get("speed", 1.0)) > 1 + 1e-6
        scene = int(fact.get("scene", i))
        if fact["bgm_zone"] and (rotation or current or want_rel):
            if is_transit(seg) and transit_set:
                if current not in transit_set:
                    pick = want_rel if want_rel in transit_set else (last_transit or transit_rot[0])
                    current, played = pick, 0.0
                if want_rel and want_rel != current:
                    warnings.append(f"구간 {sid}: 배속 구간이라 경쾌한 곡 {current}을 이어 씀({want_rel} 대신)")
                last_transit = current
            elif current is None:
                current, played = want_rel or rotation[0], 0.0
            elif not fast and scene != last_scene and played >= BGM_MIN_PLAY_S - 1e-6:
                nxt = want_rel if want_rel and want_rel != current else _next_song(rotation, current)
                if nxt and nxt != current:
                    current, played = nxt, 0.0
            elif want_rel and want_rel != current:
                warnings.append(f"구간 {sid}: 곡을 {BGM_MIN_PLAY_S:g}초 이상 이어 쓰려고 {want_rel} 대신 {current}을 씀")
            if a and not want:
                warnings.append(f"구간 {sid}: BGM 구간이라 BGM {current}을 깖")
            overlap = overlap_before(segments, i, transition_s) if prev_song == current else 0.0
            start = max(0.0, pos.get(current, 0.0) - overlap)
            length = seg_length(seg)
            pos[current] = start + length
            played += length - overlap
            n_len = song_length(current)
            offset = start % n_len if n_len else start
            f_lufs = None
            if file_lufs is not None:
                f_lufs = file_lufs(_abs(library, current))
                if f_lufs is None and current not in unmeasured:
                    unmeasured.add(current)
                    warnings.append(f"BGM {current} 음량을 재지 못해 기본 이득 {DEFAULT_BGM_GAIN_DB:g}dB로 깖")
            gain = audio_mix.bgm_gain_db(f_lufs, adjust, bgm_lufs, DEFAULT_BGM_GAIN_DB)
            bgm = {"file": current, "gain_db": gain, "offset_s": _r(offset)}
            last_scene = scene
            used.add(current)
        prev_song = bgm["file"] if bgm else None

        sfx = []
        for item in (a.get("sfx") or []) if a else []:
            rel = _resolve(library, "sfx", item.get("file", ""))
            t = float(item.get("t", -1))
            if rel is None:
                warnings.append(f"구간 {sid}: 목록에 없는 효과음 {item.get('file')}을 뺌")
            elif not 0 <= t < float(seg["out_duration"]):
                warnings.append(f"구간 {sid}: 구간 밖 효과음({t}초)을 뺌")
            else:
                sfx.append({"t": _r(t), "file": rel})
        for b in seg.get("bubbles", []):
            if any(abs(s["t"] - float(b["t"])) <= SFX_MATCH_S for s in sfx):
                continue
            rel = _sfx_for(library, str(b.get("sfx", "")))
            if rel:
                sfx.append({"t": _r(b["t"]), "file": rel})
        sfx.sort(key=lambda s: s["t"])
        used.update(s["file"] for s in sfx)

        voiced_any = any(p["voiced"] for p in per) or fact["speech_ratio"] > 0
        planned.append({
            "segment": sid,
            # 말소리가 있는 구간은 약한 잡음 제거(afftdn)를 꼭 한다(음향감독이 빠뜨려도).
            "denoise": voiced_any or (bool(a.get("denoise")) if a else False),
            "noise_gain_db_by_second": [_r(g) for g in gains],
            "bgm": None if bgm is None else {**bgm, "file": _abs(library, bgm["file"])},
            "duck": bool(bgm) and voiced_any,
            "sfx": [{"t": s["t"], "file": _abs(library, s["file"])} for s in sfx],
        })
        if segment_lufs is not None:
            quiet_voice = bgm is None and is_transit(seg)  # BGM 없는 배속 구간은 `transit_voice_db`만 줄인다(두 번 줄이지 않게)
            if float(fact.get("speech_ratio", 0.0)) < BGM_SPEECH_RATIO and not quiet_voice:
                # 말소리가 없는 구간(현장음): 조금 낮은 목표, 올리는 이득은 작게(믹스가 `ambient`로 상한을 고름).
                # 설정 목표가 더 낮으면 그 값을 쓴다(현장음이 말소리보다 커지지 않게)
                planned[-1]["segment_lufs"] = min(AMBIENT_SEGMENT_LUFS, float(segment_lufs))
                planned[-1]["ambient"] = True
            else:
                planned[-1]["segment_lufs"] = float(segment_lufs)
        if bgm is None and is_transit(seg):  # BGM 없는 배속 구간: 무음 대신 원본 소리를 같은 배속으로 작게
            planned[-1]["transit_voice_db"] = TRANSIT_VOICE_DB

    bgm_fades(planned, segments, transition_s)

    def chained(k: int) -> bool:  # k번째 구간이 앞 구간과 체인 경계(none)로 이어짐
        return 0 < k < len(segments) and segments[k].get("transition_in") == "none"

    # 체인 경계에서 배속 구간과 맞닿은 원본 소리 쪽은 VOICE_FADE_S초 페이드
    for k, p in enumerate(planned):
        if is_transit(segments[k]):
            continue
        if chained(k) and is_transit(segments[k - 1]):
            p["voice_fade_in"] = VOICE_FADE_S
        if chained(k + 1) and is_transit(segments[k + 1]):
            p["voice_fade_out"] = VOICE_FADE_S

    if abs(float(output.get("loudness_lufs", loudness)) - loudness) > 1e-6:
        warnings.append(f"loudness_lufs → {loudness}")
    used |= track_songs(planned, segments, library, transition_s, song_length)
    credits = [{"file": _abs(library, rel), "text": library["credits"][rel]}
               for rel in sorted(used) if rel in library.get("credits", {})]
    return {"segments": planned, "loudness_lufs": loudness, "warnings": warnings, "credits": credits}


def bgm_fades(planned: Sequence[dict[str, Any]], segments: Sequence[Mapping[str, Any]],
              transition_s: float = DEFAULT_TRANSITION_S) -> None:
    """계획의 `bgm.fade_in`·`fade_out`에 렌더가 실제로 거는 페이드(초)를 적는다(`audio_mix.plan_bgm_track`과 같은 규칙):
    BGM이 이어지는 구간들(곡이 바뀌어도 크로스페이드라 한 덩어리)의 처음에 `BGM_FADE_IN_S`, 끝에 `BGM_FADE_OUT_S`,
    덩어리 길이의 절반을 넘지 않게. 나머지는 0."""
    k = 0
    while k < len(planned):
        if planned[k]["bgm"] is None:
            k += 1
            continue
        end = k
        while end + 1 < len(planned) and planned[end + 1]["bgm"] is not None:
            end += 1
        total = sum(seg_length(segments[i]) - (overlap_before(segments, i, transition_s) if i != k else 0.0)
                    for i in range(k, end + 1))
        for i in range(k, end + 1):
            planned[i]["bgm"]["fade_in"] = _r(min(audio_mix.BGM_FADE_IN_S, total / 2)) if i == k else 0.0
            planned[i]["bgm"]["fade_out"] = _r(min(audio_mix.BGM_FADE_OUT_S, total / 2)) if i == end else 0.0
        k = end + 1


def run(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    library_dir: str | os.PathLike[str] | None = None,
    **call_kwargs: Any,
) -> dict[str, Any]:
    """sound 단계를 실행하고 `audio_plan.json` 내용을 돌려준다. `library_dir`이 없으면 설정 `library_dir`."""
    ws = Workspace(input_dir)
    edl = load_json_file(ws.edl, "edl.json", "edit")
    if settings is None:
        settings = load_settings()
    call = call or agents.run
    loudness = float((settings.get("output") or {}).get("loudness_lufs", -14))
    sound_cfg = settings.get("sound") or {}
    segment_lufs = float(sound_cfg.get("segment_lufs", SEGMENT_LUFS))
    bgm_lufs = float(sound_cfg.get("bgm_lufs", BGM_LUFS))

    library = scan_library(library_dir if library_dir is not None else settings.get("library_dir"))
    use_bgm = bgm_enabled(settings)
    if not use_bgm:  # BGM 끔: 음원 목록에서 BGM을 빼 계획하지 않는다(효과음은 그대로)
        library = without_bgm(library)
    warnings: list[str] = []
    has_bgm, has_sfx = bool(library_files(library, "bgm")), bool(library_files(library, "sfx"))
    if not use_bgm:
        if not has_sfx:
            warnings.append("효과음 폴더가 비어 있어 효과음 없이 진행합니다")
    elif not has_bgm and not has_sfx:
        warnings.append(f"{EMPTY_LIBRARY_WARNING}: {library['root'] or '(설정 없음)'}")
    elif not has_bgm:
        warnings.append("BGM 폴더가 비어 있어 BGM 없이 진행합니다")
    elif not has_sfx:
        warnings.append("효과음 폴더가 비어 있어 효과음 없이 진행합니다")

    segments = list(edl.get("segments", []))
    if not segments:
        raise StageError("edl.json에 구간이 없습니다")
    signals: dict[str, Any] = {}
    for seg in segments:
        cid = seg["clip"]
        if cid not in signals:
            signals[cid] = load_json_file(ws.signals(cid), f"signals/{cid}.json", "signals")
    spans = speech_align.spans_by_clip(ws, signals, warnings)  # 말소리 구간(BGM 판정)
    transition_s = float((settings.get("edit") or {}).get("transition_s", DEFAULT_TRANSITION_S))
    try:
        scenes = read_json(ws.scenes) if ws.scenes.is_file() else None  # 장면 요약(없거나 못 읽으면 빈 요약)
    except (OSError, ValueError):
        scenes = None
    facts = [segment_facts(seg, signals[seg["clip"]], spans[seg["clip"]], scenes) for seg in segments]
    facts = plan_bgm_zones(segments, facts, transition_s)  # 장면 단위 BGM 판정
    if not use_bgm:
        facts = no_bgm_zones(facts)

    favorites = favorite_moods(library, settings)
    transit = transit_moods(library, settings)
    # 입력이 지난번과 같으면 그때 답을 다시 쓴다(`finalize`는 결정적이라 같은 계획이 나온다)
    output, reused = agents.run_or_reuse(ROLE, build_prompt(facts, library, loudness, favorites, transit, bgm=use_bgm),
                                         ws.root / ANSWER_FILE, call=call, add_dirs=[ws.root], settings=settings,
                                         **call_kwargs)
    plan = finalize(output, segments, facts, library, loudness, warnings, favorites, transition_s,
                    song_length_prober(library), file_lufs=bgm_loudness_meter(ws.root / BGM_LOUDNESS_FILE),
                    bgm_lufs=bgm_lufs, segment_lufs=segment_lufs, transit=transit)
    if reused:  # 같은 입력의 지난 음향감독 답을 다시 씀(선택 칸)
        plan["answer_reused"] = True
    write_json(ws.audio_plan, plan)
    return plan

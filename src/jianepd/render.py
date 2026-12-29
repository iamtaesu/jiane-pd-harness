"""렌더: EDL 구간을 `render/seg_<n>.mp4`로 만들고(구간 부분), 합쳐 `render/final.mp4`로 인코딩한다(최종 부분).

최종 부분(`render_final`): 구간 소리(현장음·효과음)를 `audio_plan`대로 믹스 → 구간들을 EDL 전환(crossfade·slide 또는 하드컷)으로
묶어(`group_size_for`) 단계적으로 합침 → 인트로(끝이 검은 화면) 뒤 첫 구간 0.4초 페이드인(겹침 없음) → 아웃트로 0.5초 crossfade, ASS 자막
입혀 최종 HEVC(`output.codec` → `output.fallback_codec`), 합친 소리 위에 영상 전체 BGM 한 트랙을 말소리 구간
덕킹 곡선(말 안 −9dB)과 함께 섞음
→ loudnorm 2패스로 소리만 다시 써 `final.mp4`.
인트로·아웃트로 파일은 설정 `[style] intro`·`outro`가 정한다(`intro.resolve_card`): `generated`(기본)면
`render/intro.mp4`·`outro.mp4`를 직접 만들어 쓰고, 파일 경로면 그 파일을 쓴다. EDL의 `intro`·`outro`는
카드를 넣을지(null이면 뺌)만 뜻한다.

렌더 방식:
- 원본에서 자르기(입력 `-ss`/`-t`) → 배속(`setpts`, 소리는 2배 미만이면 `atempo`, 2배 이상(이동 구간)은 무음.
  속도 램프가 있는 구간은 `ramp_pts_expr`의 조각별 식으로 가변 배속을 만들고 소리는 뺀다.
  BGM이 없는 2배 이상 배속 구간(`audio_plan` 항목에 `transit_voice_db`, BGM 끔이거나 BGM 음원이 없을 때)은 무음이
  되지 않게 원본 소리를 같은 배속(`fast_tempo_filters`, 램프가 있으면 출력 길이에 맞춘 평균 배속)으로 남기고,
  감쇠(−12 dB)는 최종 부분의 믹스가 건다)
  → 출력 크기(`output.width/height × render.scale`, 비율이 다르면 검은 여백)·`fps` 맞춤
  → 색·밝기 맞추기(설정 `[render] match_color`, 촬영일별 아이 구간 가운데 값으로 밝기 ±0.3stop·색온도 ±500K,
  `color_corrections`, 구간별 잰 값과 보정값은 `render/color_match.json`)
  → 스티커 가림 overlay(맨 뒤 층) → D-Day PNG overlay(첫 구간은 0.8초 뒤 0.5초 페이드인) → 그 아래 개월·일 줄
  (아이 구간 내내, `age_lines`, 설정 `[style] age_line`) → 날짜 꼬리표(첫 아이 구간과 날이 바뀌는 구간,
  `date_labels`. D-Day 바로 아래에 뜨고, 그동안 개월·일 줄은 숨었다가 꼬리표가 사라지면서 나타난다) → 장소 카드(카드가 바뀌는 경계는 앞 카드를 겹침 전에
  페이드아웃하고 새 카드를 겹침 뒤에 페이드인해 글자가 포개지지 않게 한다, `place_fades`).
- 층(위에서부터): 말풍선 > 예능(지문) 자막 > 대화 자막 > 가림. 가림은 구간에서 맨 먼저
  얹고, 자막(ASS, 지문 1·2층이 대화 0층 위)은 최종 합치기에서 입히며, 말풍선은 그 뒤 최종 합치기에서 맨 위에 얹는다.
  구간 렌더는 말풍선 PNG와 자리·시각만 `seg_<n>.bubbles.json`에 남긴다(말풍선이 자막에 가렸다).
  그 파일의 `dropped`에 뺀 말풍선과 이유(얼굴 없음, 구간 끝, 구간 길이 밖)를 함께 남긴다.
- 자막은 최종 단계에서 ASS로 한 번에 입힌다(구간 captions의 t는 구간 기준 → 최종 시각으로 옮김).
- 중간 형식 인코더는 이 기기에서 탐지한 그래픽 HEVC 인코더(`encoders.py`: `hevc_nvenc`·`hevc_qsv`·`hevc_amf`·
  `hevc_videotoolbox`), 실패하면 `libx264`. Mac은 ProRes LT(`prores_videotoolbox`)를 먼저 쓴다.
  인코더가 하드웨어면 구간을 `PARALLEL_SEGMENTS`개씩 동시에 압축하고(그림은 차례로 그린다), CPU 인코더면 하나씩
  한다(`parallel_segments`). Mac은 영상 입력을 하드웨어로 푼다(`media.hw_decode`).
  구간 파일의 소리는 AAC 48kHz 스테레오. 그 뒤의 소리는 PCM으로 들고 간다: 구간 믹스·
  BGM 트랙은 `pcm_f32le` wav, 묶음 파일(`tmp/stageK_M.mov`)과 최종 합치기(`assembled.mov`)는 mov에 `pcm_s24le`
  (`PCM_AUDIO_ARGS`). AAC는 마지막 음량 맞춤(`audio_mix.normalize`)에서 한 번만 인코딩한다(`final_audio_check`).
  구간 사이 겹침의 소리는 `acrossfade=c1=qsin:c2=qsin`(BGM이 따로 있어 겹쳐도 곡이 커지지 않는다).
- 화질(원본에 가깝게): 영상은 구간 → 묶어 합치기(`group_size_for`) → 최종으로 세 번 다시 압축하므로
  중간 파일(구간·단계 합치기)은 거의 손실 없는 품질(`QUALITY_ARGS["mid"]`), 최종은 높은 품질(`"final"`)로 둔다.
  프레임 속도는 원본과 같게(`output.fps` 29.97 → 정확히 30000/1001), 색 깊이는 최종 하드웨어 인코더가 10비트를
  낼 수 있으면 10비트(`bit_depth`), 색 정보는 BT.709로 적는다.
- 캐시(설정 `[render] cache`): 구간·묶음 파일 옆 `.key.json`의 내용 열쇠가 같고 길이가 맞으면 다시 만들지
  않는다. 자막·말풍선은 열쇠에 없다(최종 합치기에서만 입힌다). 렌더 결과에 "구간 N개 중 M개 다시 씀"을 남긴다.

가림(covers)의 x·y·w·h는 프레임에 대한 0~1 비율(sensitive.py)이고 t는 구간 출력 기준 초다. 같은 `track`(가림.txt
줄 번호)·스티커의 점들이 한 트랙이고, `track`이 없으면(자동 가림) 같은 스티커 이름의 점들이 한 트랙이다(edit 단계가
트랙마다 스티커 하나를 준다). 스티커 크기는 트랙에서 가장 큰 상자를 덮는 크기로 고정하고, 상자 가운데를 따라
위치를 시간에 따라 선형 보간한다. 트랙의 첫 점~마지막 점 사이에만 보인다. 스티커가 `pixel`·`blur`면 그 영역을
잘라(crop, 위치는 같은 시간식) 줄였다 키워(픽셀화는 최근접, 흐림은 bicubic) 같은 자리에 다시 얹는다
(`cover_regions`). 구간 영상과 같은 픽셀 형식(10비트면 10비트)에서 처리하고 다른 PNG 층보다 먼저(맨 뒤) 얹는다.
"""

from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import nullcontext
import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from . import fit, graphics
from . import intro as intro_mod
from .config import platform_codec, rate_str
from .edl import BUBBLE_SHOW_S, Segment  # 말풍선이 떠 있는 시간(편집 목록의 자막 유지와 같은 값)
from .media import MediaError, grab_bmp, hw_decode, planar_prefix, probe, run_ffmpeg, sum_expr

# 구간 인코더: 탐지한 그래픽 HEVC 인코더 → libx264. 최종: 설정 output.codec(auto면 탐지 결과) → fallback.
# 첫 후보는 쓸 때 정한다(`default_encoders`, `default_final_encoders`). 가져오기만 해서는 시험 인코딩을 하지 않는다.
SEGMENT_FALLBACK = "libx264"
FINAL_FALLBACK = "libx265"
# Mac 중간 파일은 ProRes LT가 먼저다: HEVC보다 두 배쯤 빠르다(둘 다 원본과 눈으로 같다).
# 파일은 2.5배(4K 1분 약 2.9GB)다. ProRes 압축 장치가 없는 Mac은 다음 인코더(HEVC)로 넘어간다.
PRORES = "prores_videotoolbox"
PRORES_FIRST = sys.platform == "darwin"
PARALLEL_SEGMENTS = 3  # 하드웨어 인코더로 동시에 압축하는 구간 수(CPU 인코더는 1, `parallel_segments`)
ENCODER_BASE: dict[str, list[str]] = {
    "hevc_amf": ["-c:v", "hevc_amf", "-quality", "quality"],  # 속도 제어(-rc)는 품질 단계마다 다르다
    "hevc_nvenc": ["-c:v", "hevc_nvenc", "-rc", "constqp"],
    "hevc_qsv": ["-c:v", "hevc_qsv"],
    # 속도 우선: 최종 45M에서 4K 10초가 6.3초 → 4.0초, 휘도 PSNR 51.4 → 50.7dB
    "hevc_videotoolbox": ["-c:v", "hevc_videotoolbox", "-prio_speed", "1"],
    # 구간 파일 이름은 `.mp4`로 두되 mp4는 ProRes를 담지 못해 내용은 mov로 쓴다(ffmpeg·OpenCV는 내용으로 알아본다)
    PRORES: ["-c:v", PRORES, "-profile:v", "lt", "-f", "mov"],
    "libx264": ["-c:v", "libx264", "-preset", "medium"],
    "libx265": ["-c:v", "libx265", "-preset", "medium", "-x265-params", "log-level=error"],
}
# 품질: mid = 구간·단계 합치기(다시 압축할 중간 파일, 거의 손실 없게), final = 올리는 최종.
# 4K 원본 3초로 잰 값(hevc_amf, 세 번 압축 뒤 원본 대비 PSNR): 16/18 세 번 44.6~49.2dB →
# 중간 10/12 + 최종 14/16 46.4~50.5dB(한 번만 16/18로 압축한 것과 1dB 안팎 차이). 중간 파일은 2배쯤 커진다
# (hevc_amf 최종은 그 뒤 아래 비트레이트 상한으로 바꿨다).
QUALITY_ARGS: dict[str, dict[str, list[str]]] = {
    # 최종은 Mac과 같은 45M 상한(4K 기준). 4K 15초 8비트로 잰 값: 보통 장면 cqp 14/16 37.1Mbps 44.06dB → 44.6Mbps 44.21dB,
    # 움직임 많은 장면 237Mbps 43.18dB → 44.7Mbps 35.65dB(상한 몫). qvbr·hqvbr는 단계 51도 −1.1dB에 상한이 안 묶여 뺐다.
    "hevc_amf": {"mid": ["-rc", "cqp", "-qp_i", "10", "-qp_p", "12"],
                 "final": ["-rc", "vbr_peak", "-b:v", "45M", "-maxrate", "60M", "-bufsize", "90M"]},
    # NVIDIA·Intel은 hevc_amf의 예전 고정 품질(중간 10/12, 최종 14/16)에 맞춘 값이다
    # (nvenc 고정 QP, qsv global_quality). 실제 기기에서 재지 않았다.
    "hevc_nvenc": {"mid": ["-qp", "11"], "final": ["-qp", "15"]},
    "hevc_qsv": {"mid": ["-global_quality", "11"], "final": ["-global_quality", "15"]},
    # Apple 하드웨어 인코더. 고정 품질(-q:v)은 Intel Mac에서 안 되므로 비트레이트로 둔다(4K30 기준).
    # 최종 45M: 유튜브 4K30 권장(35~45Mbps) 상한. 평균 38Mbps 원본 15초를 중간 150M → 최종으로 잰 값:
    # 원본 대비 PSNR 43.8~51.1dB(90M은 47.4~54.1dB), 확대해도 눈으로 차이가 없고 크기는 절반이다.
    "hevc_videotoolbox": {"mid": ["-b:v", "150M", "-maxrate", "200M", "-bufsize", "300M"],
                          "final": ["-b:v", "45M", "-maxrate", "60M", "-bufsize", "90M"]},
    "libx264": {"mid": ["-crf", "10"], "final": ["-crf", "14"]},
    "libx265": {"mid": ["-crf", "12"], "final": ["-crf", "16"]},
}
# hevc_videotoolbox(중간·최종)와 hevc_amf(최종)의 4K 기준 비트레이트(Mbps)와 하한. 실제 값은 출력 화소 수에
# 비례하게 `videotoolbox_rate_args`가 만든다(QUALITY_ARGS의 값은 크기를 모를 때의 4K 값과 같다).
VT_BASE_SIZE = (3840, 2160)
VT_BASE_MBPS = {"mid": 150, "final": 45}
VT_MIN_MBPS = {"mid": 12, "final": 8}
HW_ENCODERS = frozenset({"hevc_amf", "hevc_nvenc", "hevc_qsv", "hevc_videotoolbox", PRORES})
BT709 = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"  # 프레임에도 색 정보를 적는다
COLOR_ARGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
AUDIO_ARGS = ["-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2"]  # 구간 파일(`seg_N.mp4`)
# 묶음·최종 합치기 소리: 압축하지 않고 들고 가 AAC는 `normalize`에서 한 번만.
# mp4는 ffmpeg 판에 따라 PCM을 못 담으므로 이 파일들은 mov에 담는다(`PCM_EXT`).
PCM_AUDIO_ARGS = ["-c:a", "pcm_s24le", "-ar", "48000", "-ac", "2"]
PCM_EXT = ".mov"
PCM_EXTS = (".mov", ".mkv")
XFADE_CURVE = "qsin"  # 구간 사이 겹침의 소리 acrossfade 곡선(c1·c2)
DEFAULT_XFADE = "fade"  # 구간 사이 겹침의 그림 xfade 전환 이름(날 경계 slide는 slideleft, `edl.XFADE_NAMES`)
SAMPLE_RATE = 48000
# 이 배속 미만만 원본 소리를 atempo로 살린다. 이동 구간 배속(설정 2~8배)은 원본 소리를 빼고
# BGM을 깐다(2배 이동 구간도 무음이 되도록 2배는 포함하지 않는다).
MAX_ATEMPO_SPEED = 2.0
ATEMPO_STEP = 2.0  # atempo 하나는 이 배속까지만 쓴다(더 빠르면 표본을 건너뛰어 소리가 거칠다). 넘으면 여러 개를 잇는다
BUBBLE_FADE_S = 0.15  # 말풍선 페이드인
PLACE_FADE_S = 0.3  # 장소 카드가 바뀔 때 페이드인·페이드아웃
PUNCH_IN_ZOOM = 1.1  # 같은 clip을 하드컷으로 이은 뒤 조각(`Segment.punch_in`)의 가운데 확대 배율
HEAD_DETECT_PX = 1280  # 얼굴 검출에 쓰는 프레임 긴 변
HEAD_MIN_SCORE = 0.25
HEAD_SAMPLE_S = (0.1, 0.8, 1.6, 2.4)  # 말풍선이 뜬 뒤 얼굴을 찾는 시각(떠 있는 2.5초 동안)
SPEAKER_MIN_SCORE = 0.35  # 말하는 사람으로 고를 얼굴의 최소 검출 점수
HEAD_MATCH_DIST = 0.4  # 작가가 적은 칸 가운데에서 이만큼(화면 비율) 안의 얼굴만 그 사람으로 본다
FAR_SPEAKER_MIN_SCORE = 0.6  # 작가가 적은 칸에서 먼 얼굴을 말하는 사람으로 고를 최소 검출 점수
CHILD_FACE_RATIO = 0.6  # 가장 큰 얼굴 넓이의 이 비율 이하면 아이 얼굴 후보(아이 얼굴이 작다)
# 작은 얼굴이 없을 때 "더 아래쪽 얼굴"로 볼 최소 높이 차(화면 비율). 크기·높이가 비슷한
# 얼굴 사이에서는 아래쪽이 의미가 없어 가운데·크기 가중 규칙으로 고른다
CHILD_LOWER_MIN = 0.05
BUBBLE_MIN_SHOWN_S = 0.3  # 최종 합치기에서 이보다 짧게 보이는 말풍선은 얹지 않는다
# 렌더가 뺀 말풍선의 이유(말풍선 계획 파일의 `dropped`, qa와 완료 알림이 읽는다)
DROP_NO_FACE = "얼굴 없음"
DROP_TAIL = "구간 끝"
DROP_OUTSIDE = "구간 길이 밖"
SINGLE_COVER_PAD_S = 0.5  # 점이 하나뿐인 가림 트랙은 그 시각 앞뒤로 이만큼 보인다
# 스티커 대신 영역을 바꾸는 가림. 픽셀화 블록은 화면 높이의 2% 이상(작으면 알아볼 수 있다),
# 흐림은 더 크게 줄였다가 부드럽게 키운다
REGION_MODES = ("pixel", "blur")
PIXEL_BLOCK_RATIO = 0.02
BLUR_BLOCK_RATIO = 0.05

# 이 프로세스에서 실패가 확인된(다음 인코더는 성공한) 인코더. 구간마다 다시 시도하지 않는다.
_FAILED_ENCODERS: set[str] = set()
_SOFTWARE_LOCK = threading.Lock()

# ---- 구간·묶음 렌더 캐시 ----
# 구간 파일(`seg_N.mp4`)과 묶음 파일(`stageK_M.mov`) 옆에 `.key.json`(내용 열쇠)을 두고, 열쇠가 같고 파일 길이가
# 맞으면 다시 만들지 않는다. 자막·말풍선은 최종 합치기에서만 입히므로 열쇠에 넣지 않는다(자막만 바뀌면 전부 다시 쓴다).
# 구간 화면을 만드는 코드(필터·그래픽 PNG)를 바꾸면 이 판 번호를 올린다. 그러면 모든 캐시가 무효가 된다.
# 2: 날짜 꼬리표를 D-Day 바로 아래로, 개월·일 줄은 꼬리표가 사라지며
# 3: hevc_videotoolbox 비트레이트를 출력 크기에 맞춤
# 4: 카드 글꼴(Jua)에 없는 글자(`·`·`…`·`♪` 등)를 대체 글꼴로 그림(장소 카드·날짜 꼬리표)
# 5: 구간 소리에서 BGM을 빼고 최종 합치기에서 영상 전체 BGM 한 트랙을 섞음
RENDER_CACHE_VERSION = 5
CACHE_SETTINGS = ("output", "render", "style")  # 열쇠에 넣는 설정 절(`CACHE_SKIP_RENDER`는 뺀다)
# `match_color`는 구간마다 실제 보정값을 열쇠에 넣으므로 설정 값 자체는 뺀다(보정 없는 구간은 예전 열쇠 그대로)
CACHE_SKIP_RENDER = ("cache", "match_color")
CACHE_DURATION_TOL_S = 0.1  # 파일 길이가 계획 길이와 이만큼 안이면 온전한 파일로 본다


def cache_enabled(settings: Mapping[str, Any] | None, cache: bool | None = None) -> bool:
    """렌더 캐시를 쓸지: 인자(`--no-cache`면 False)가 있으면 그것, 없으면 설정 `[render] cache`(기본 true)."""
    if cache is not None:
        return bool(cache)
    return bool(((settings or {}).get("render") or {}).get("cache", True))


def key_path(media_file: str | os.PathLike[str]) -> Path:
    """구간·묶음 파일의 열쇠 파일 `seg_N.key.json`."""
    return Path(media_file).with_suffix(".key.json")


def _cache_settings(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in CACHE_SETTINGS:
        v = (settings or {}).get(k)
        if isinstance(v, Mapping):
            v = {kk: vv for kk, vv in v.items() if not (k == "render" and kk in CACHE_SKIP_RENDER)}
        out[k] = v
    return out


def content_key(parts: Mapping[str, Any]) -> str:
    """열쇠 재료의 해시(판 번호 포함)."""
    import hashlib
    import json

    text = json.dumps({"version": RENDER_CACHE_VERSION, **parts}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def read_key(media_file: str | os.PathLike[str]) -> str | None:
    """열쇠 파일의 열쇠. 없거나 깨졌으면 None."""
    import json

    try:
        data = json.loads(key_path(media_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return str(data.get("key")) if isinstance(data, Mapping) and data.get("key") else None


def write_key(media_file: str | os.PathLike[str], key: str, parts: Mapping[str, Any]) -> Path:
    import json

    path = key_path(media_file)
    path.write_text(json.dumps({"key": key, "version": RENDER_CACHE_VERSION, "parts": parts}, ensure_ascii=False,
                               indent=1, default=str), encoding="utf-8")
    return path


def drop_key(media_file: str | os.PathLike[str]) -> None:
    try:
        key_path(media_file).unlink()
    except FileNotFoundError:
        pass


def cache_hit(media_file: str | os.PathLike[str], key: str, duration_s: float) -> bool:
    """`media_file`이 있고 열쇠가 같고 길이가 계획과 맞으면 True(다시 만들지 않아도 된다)."""
    f = Path(media_file)
    if not f.is_file() or read_key(f) != key:
        return False
    try:
        return abs(probe(f).duration_s - float(duration_s)) <= CACHE_DURATION_TOL_S
    except MediaError:
        return False


def clear_cache(render_dir: str | os.PathLike[str]) -> int:
    """`render_dir`의 구간·묶음 열쇠 파일을 모두 지운다(`start --no-cache`). 지운 수를 돌려준다."""
    render_dir = Path(render_dir)
    n = 0
    for pattern in ("seg_*.key.json", "tmp/stage*.key.json"):
        for p in render_dir.glob(pattern):
            p.unlink(missing_ok=True)
            n += 1
    return n


def file_hash(path: str | os.PathLike[str]) -> str:
    """파일 내용 해시(소리 믹스 파일)."""
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:24]


def mix_key(entry: Mapping[str, Any], duration_s: float) -> str:
    """구간 소리 믹스의 열쇠: `audio_plan` 항목(BGM·덕킹 칸 빼고), 길이, 항목이 가리키는 음원 파일들의 크기·수정 시각.

    ffmpeg 믹스 결과는 같은 입력이어도 바이트가 매번 같지 않아(시험에서 확인) 결과 파일 대신 믹스를 정하는 재료로
    열쇠를 만든다. 구간 원본 소리는 구간 열쇠에 들어 있다. BGM은 구간 믹스에 들지 않고 최종 합치기에서 한 트랙으로
    섞으므로(`audio_mix.build_bgm_track`) BGM만 바뀌면 묶음을 다시 만들지 않는다."""
    entry = {k: v for k, v in entry.items() if k not in ("bgm", "duck")}
    files: dict[str, Any] = {}

    def walk(v: Any) -> None:
        if isinstance(v, Mapping):
            for k, x in v.items():
                if k == "file" and isinstance(x, str) and x:
                    try:
                        st = Path(x).stat()
                        files[x] = [st.st_size, st.st_mtime_ns]
                    except OSError:
                        files[x] = None
                else:
                    walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)

    walk(entry)
    return content_key({"mix": dict(entry), "duration_s": round(float(duration_s), 4), "files": files})


def cache_note(total: int, reused: int) -> str:
    """렌더 결과 요약: "구간 N개 중 M개 다시 씀"(M은 캐시에서 그대로 다시 쓴 구간 수)."""
    return f"구간 {total}개 중 {reused}개 다시 씀"


class RenderError(RuntimeError):
    """구간 렌더 실패(원본 없음, 모든 인코더 실패 등)."""


def _num(x: float) -> str:
    s = f"{float(x):.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


# ---- overlay 재료 ----
@dataclass(frozen=True)
class Overlay:
    """화면에 얹을 PNG 하나. x·y는 숫자 또는 ffmpeg 식, `enable`이 있으면 그 시간에만 보인다."""

    png: Path
    x: str
    y: str
    enable: str | None = None
    fade_in: tuple[float, float] | None = None  # (시작초, 길이) 알파 페이드인
    fade_out: tuple[float, float] | None = None  # (시작초, 길이) 알파 페이드아웃
    sequence: bool = False  # png가 프레임 번호 패턴(%03d)인 짧은 애니메이션(한 번 재생하고 끝)
    index: int | None = None  # 말풍선이면 구간 `bubbles` 안 순서(검수가 렌더된 말풍선을 가려낸다)


@dataclass
class SegmentGraph:
    """ffmpeg 입력 인자·filter_complex·출력 매핑."""

    input_args: list[str]
    filter_complex: str
    video_label: str
    audio_label: str | None  # None이면 `audio_input`(무음 lavfi)을 그대로 쓴다
    duration_s: float
    audio_input: int | None = None
    notes: list[str] = field(default_factory=list)


def piecewise_expr(points: Sequence[tuple[float, float]]) -> str:
    """(t, 값) 점들을 지나는 시간 t의 선형 보간 식(첫 점 전·마지막 점 뒤는 끝값 유지)."""
    pts = sorted((float(t), float(v)) for t, v in points)
    if not pts:
        return "0"
    terms = [_num(pts[0][1])]
    for (ta, va), (tb, vb) in zip(pts, pts[1:]):
        dv = vb - va
        if abs(dv) < 1e-9:
            continue
        if tb - ta <= 1e-6:
            terms.append(f"({_num(dv)})*gte(t,{_num(tb)})")
        else:
            terms.append(f"({_num(dv)})*clip((t-{_num(ta)})/{_num(tb - ta)},0,1)")
    return sum_expr(terms)


TRACK_SEP = "#"


def cover_tracks(covers: Sequence[Any]) -> dict[str, list[dict[str, float]]]:
    """구간 covers를 트랙 `[{t, x, y, w, h}]`(시간순)으로 묶는다. 열쇠는 `track`이 없으면 스티커 이름,
    있으면 `스티커#track`(`track_sticker`로 스티커 이름을 되찾는다). 같은 스티커라도 가림.txt 줄이 다르면 다른
    트랙이라 두 범위 사이는 가려지지 않는다."""
    tracks: dict[str, list[dict[str, float]]] = {}
    for c in covers:
        d = c.model_dump() if hasattr(c, "model_dump") else dict(c)
        key = str(d.get("sticker") or "")
        if d.get("track") is not None:
            key += f"{TRACK_SEP}{d['track']}"
        tracks.setdefault(key, []).append({k: float(d[k]) for k in ("t", "x", "y", "w", "h")})
    for pts in tracks.values():
        pts.sort(key=lambda p: p["t"])
    return tracks


def track_sticker(key: str) -> str:
    """`cover_tracks` 열쇠의 스티커 이름(또는 `pixel`·`blur`)."""
    return key.split(TRACK_SEP, 1)[0]


def _track_window(pts: Sequence[Mapping[str, float]], duration_s: float) -> tuple[float, float]:
    t0, t1 = pts[0]["t"], pts[-1]["t"]
    if t1 - t0 < 1e-6:
        t0, t1 = max(0.0, t0 - SINGLE_COVER_PAD_S), min(duration_s, t1 + SINGLE_COVER_PAD_S)
    return t0, t1


@dataclass(frozen=True)
class RegionCover:
    """픽셀화·흐림 가림 하나: `w×h`(픽셀, 짝수) 영역을 x·y 시간식 자리에서 잘라 `block`배 줄였다 키워 다시 얹는다."""

    mode: str  # pixel | blur
    w: int
    h: int
    x: str
    y: str
    block: int
    enable: str

    def chain(self, in_label: str, out_label: str, k: int) -> list[str]:
        sw, sh = max(1, self.w // self.block), max(1, self.h // self.block)
        up = "neighbor" if self.mode == "pixel" else "bicubic"
        return [
            f"[{in_label}]split[rb{k}][rs{k}]",
            f"[rs{k}]crop=w={self.w}:h={self.h}:x='{self.x}':y='{self.y}',"
            f"scale={sw}:{sh}:flags=area,scale={self.w}:{self.h}:flags={up}[rp{k}]",
            f"[rb{k}][rp{k}]overlay=x='{self.x}':y='{self.y}':eof_action=pass:format=auto:enable='{self.enable}'"
            f"[{out_label}]",
        ]


def _even(v: float, hi: int) -> int:
    return max(2, min(hi - hi % 2, int(round(v / 2.0)) * 2))


def cover_regions(covers: Sequence[Any], width: int, height: int, duration_s: float) -> list[RegionCover]:
    """`pixel`·`blur` 가림 트랙마다 영역 필터를 만든다(크기는 트랙의 가장 큰 상자, 화면 안으로 자름).
    위치는 상자 가운데를 시간 보간하고 화면 밖으로 나가지 않게 `clip`한다(잘라 내기·얹기에 같은 식)."""
    out: list[RegionCover] = []
    for key, pts in cover_tracks(covers).items():
        mode = track_sticker(key)
        if mode not in REGION_MODES:
            continue
        rw = _even(max(p["w"] for p in pts) * width, width)
        rh = _even(max(p["h"] for p in pts) * height, height)
        xs = [(p["t"], (p["x"] + p["w"] / 2) * width - rw / 2) for p in pts]
        ys = [(p["t"], (p["y"] + p["h"] / 2) * height - rh / 2) for p in pts]
        ratio = PIXEL_BLOCK_RATIO if mode == "pixel" else BLUR_BLOCK_RATIO
        block = max(2, math.ceil(ratio * height))
        t0, t1 = _track_window(pts, duration_s)
        out.append(RegionCover(mode=mode, w=rw, h=rh, block=block,
                               x=f"clip({piecewise_expr(xs)},0,{width - rw})",
                               y=f"clip({piecewise_expr(ys)},0,{height - rh})",
                               enable=f"between(t,{_num(t0)},{_num(t1)})"))
    return out


def cover_overlays(covers: Sequence[Any], width: int, height: int, work_dir: Path, prefix: str,
                   duration_s: float) -> list[Overlay]:
    """가림 트랙마다 크기를 맞춘 스티커 PNG를 쓰고, 위치를 시간 보간하는 overlay를 만든다.
    `pixel`·`blur` 트랙은 PNG가 아니라 `cover_regions`가 맡는다."""
    out: list[Overlay] = []
    for k, (key, pts) in enumerate(cover_tracks(covers).items()):
        name = track_sticker(key)
        if name in REGION_MODES:
            continue
        bw = max(2, int(round(max(p["w"] for p in pts) * width)))
        bh = max(2, int(round(max(p["h"] for p in pts) * height)))
        img, _ = graphics.fit_sticker(graphics.sticker_path(name), bw, bh)
        png = work_dir / f"{prefix}_cover_{k}.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        img.save(png, "PNG")
        iw, ih = img.size
        xs = [(p["t"], (p["x"] + p["w"] / 2) * width - iw / 2) for p in pts]
        ys = [(p["t"], (p["y"] + p["h"] / 2) * height - ih / 2) for p in pts]
        t0, t1 = _track_window(pts, duration_s)
        out.append(Overlay(png=png, x=piecewise_expr(xs), y=piecewise_expr(ys),
                           enable=f"between(t,{_num(t0)},{_num(t1)})"))
    return out


def caption_boxes_during(captions: Sequence[Any], t0: float, t1: float, width: int, height: int
                         ) -> list[tuple[int, int, int, int]]:
    """[t0, t1]에 떠 있는 구간 자막들의 화면 상자(말풍선이 피할 자리)."""
    out = []
    for c in captions:
        d = c.model_dump() if hasattr(c, "model_dump") else dict(c)
        kind = d.get("kind") or "point"
        s = float(d["t"])
        if s < t1 and s + graphics.caption_duration(str(d.get("text", "")), kind, d.get("dur")) > t0:
            out.append(graphics.caption_box(str(d.get("text", "")), kind, width, height, d.get("who")))
    return out


def bubble_overlays(bubbles: Sequence[Any], width: int, height: int, work_dir: Path, prefix: str,
                    duration_s: float, heads: Sequence[Any] | None = None,
                    avoid_px: Sequence[tuple[int, int, int, int]] = (),
                    captions: Sequence[Any] = (),
                    timed_avoid_px: Sequence[tuple[float, float, tuple[int, int, int, int]]] = (),
                    dropped: list[dict[str, Any]] | None = None) -> list[Overlay]:
    """말풍선마다 PNG를 쓰고 t부터 `BUBBLE_SHOW_S`초 보이는 overlay를 만든다(0.15초 페이드인). 구간 밖은 뺀다.
    `dropped` 목록을 주면 뺀 말풍선을 `{index, text, t, reason}`(이유: 구간 길이 밖, 구간 끝, 얼굴 없음)으로 덧붙인다.

    `heads[k]`는 k번째 말풍선 시점의 `(머리 상자 또는 None, 그 프레임의 얼굴 상자들)`(비율). 머리가 없으면
    `anchor` 칸을 머리로 본다. 말풍선은 얼굴들, `avoid_px`(장소 카드), 떠 있는 동안의 자막(`captions`),
    떠 있는 시간과 겹치는 `timed_avoid_px`(시작초, 끝초, 상자: 날짜 꼬리표)를 피한다.
    피할 자리가 없으면 겹치되 층 순서상 말풍선이 자막 위다.
    """
    out: list[Overlay] = []
    for k, b in enumerate(bubbles):
        d = b.model_dump() if hasattr(b, "model_dump") else dict(b)
        t = float(d["t"])

        def drop(reason: str) -> None:
            if dropped is not None:
                dropped.append({"index": k, "text": str(d.get("text", "")), "t": t, "reason": reason})

        if t >= duration_s:
            drop(DROP_OUTSIDE)
            continue
        if duration_s - t < BUBBLE_MIN_SHOWN_S:
            drop(DROP_TAIL)
            continue
        png = work_dir / f"{prefix}_bubble_{k}.png"
        entry = (heads[k] if heads is not None and k < len(heads) else None) or (None, [])
        head, faces = entry[0], entry[1]
        if len(entry) > 2 and entry[2]:  # 말한 사람이 화면에 없다(bubble_speakers)
            drop(str(entry[2]))
            continue
        if heads is not None and head is None and not faces:
            # 얼굴을 하나도 못 찾았으면(뒷모습·옆모습) 넣지 않는다. 짐작한 자리는 안 보이는 얼굴을 가릴 수 있다
            drop(DROP_NO_FACE)
            continue
        end = min(duration_s, t + BUBBLE_SHOW_S)
        blocks = [*avoid_px, *caption_boxes_during(captions, t, end, width, height),
                  *[tuple(box) for s, e, box in timed_avoid_px if s < end and e > t]]
        x, y = graphics.write_bubble_png(str(d["text"]), png, width, height, int(d.get("anchor", 5)), head,
                                         faces, blocks)
        out.append(Overlay(png=png, x=str(x), y=str(y), enable=f"between(t,{_num(t)},{_num(end)})",
                           fade_in=(t, BUBBLE_FADE_S), index=k))
    return out


def punch_in_filter(width: int, height: int) -> str:
    """출력 크기 화면의 가운데를 잘라 `PUNCH_IN_ZOOM`배 키우는 필터 글. 화면 맞춤(`fit.fit_filter`) 뒤에 쓴다."""
    cw, ch = 2 * round(width / PUNCH_IN_ZOOM / 2), 2 * round(height / PUNCH_IN_ZOOM / 2)
    return f"crop={cw}:{ch},scale={width}:{height}:flags=lanczos"


def zoom_box(box: Sequence[float], zoom: float = PUNCH_IN_ZOOM) -> list[float]:
    """화면 비율 상자 `[x, y, w, h]`를 가운데 `zoom`배 확대한 화면에서의 상자로."""
    x, y, w, h = (float(v) for v in box)
    return [0.5 + (x - 0.5) * zoom, 0.5 + (y - 0.5) * zoom, w * zoom, h * zoom]


def zoom_head(entry: Any) -> Any:
    """말풍선 `heads` 칸 하나(`(말한 사람 상자 또는 None, 얼굴 상자들[, 뺀 이유])`)를 확대한 화면 좌표로."""
    if not entry:
        return entry
    head = zoom_box(entry[0]) if entry[0] is not None else None
    return (head, [zoom_box(b) for b in entry[1]], *entry[2:])


def bubble_face_frames(seg: Segment, clip_path: str | os.PathLike[str], detector: Any, *,
                       keep_images: bool = False, out_size: Sequence[int] | None = None,
                       ) -> list[list[tuple[float, list[dict[str, float]], Any]]]:
    """말풍선마다 `HEAD_SAMPLE_S` 프레임의 `(원본 초, 얼굴들, 프레임 또는 None)` 목록.

    얼굴은 `sensitive.FACE_LABELS`, 점수 `HEAD_MIN_SCORE` 이상(x, y, w, h 비율과 score). `keep_images`면 원본
    프레임(BGR 배열)도 남긴다(`bubble_speakers`가 물어볼 사진을 그린다).

    얼굴 좌표는 원본 프레임 비율이다. `out_size`(출력 가로·세로)를 주면 출력 화면 비율 좌표로 바꿔 준다
    (`fit.faces_to_output`: 화면 비율이 다른 원본은 화면 가운데에 놓이므로 좌표가 달라진다)."""
    from . import sensitive

    dur = seg.out_at(seg.src_out)  # 구간 출력 길이(배속·램프 반영)
    plan = []
    for b in seg.bubbles:
        ts = [min(float(b.t) + d, max(0.0, dur - 0.05)) for d in HEAD_SAMPLE_S]
        plan.append([round(seg.src_at(t), 3) for t in ts])
    wanted = sorted({t for ts in plan for t in ts})
    found: dict[float, list[dict[str, float]]] = {}
    images: dict[float, Any] = {}
    for t, frame in sensitive.read_frames(clip_path, wanted):
        t = round(t, 3)
        h, w = frame.shape[:2]
        k = HEAD_DETECT_PX / max(h, w)
        small = cv2.resize(frame, (max(1, int(w * k)), max(1, int(h * k)))) if k < 1 else frame
        sh, sw = small.shape[:2]
        found[t] = sensitive.filter_detections(detector.detect(small), sw, sh, labels=sensitive.FACE_LABELS,
                                               min_score=HEAD_MIN_SCORE)
        if out_size is not None:
            found[t] = fit.faces_to_output(found[t], (w, h), out_size)
        if keep_images:
            images[t] = small
    return [[(t, found.get(t, []), images.get(t)) for t in ts] for ts in plan]


def bubble_heads(seg: Segment, clip_path: str | os.PathLike[str], detector: Any,
                 out_size: Sequence[int] | None = None) -> list[tuple[Any, list]]:
    """말풍선마다 `(말하는 사람의 얼굴 상자 또는 None, 떠 있는 동안 찾은 모든 얼굴 상자)`(x, y, w, h 비율)를 찾는다.
    `out_size`(출력 가로·세로)를 주면 좌표가 출력 화면 기준이다(화면 비율이 다른 원본).

    말풍선이 떠 있는 동안(`HEAD_SAMPLE_S`) 프레임 여러 장에서 얼굴을 찾는다(`bubble_face_frames`). 아이가
    움직여도 얼굴을 가리지 않게 모든 얼굴을 피할 상자로 돌려준다. 말하는 사람은 얼굴이 처음 보인 프레임에서
    `pick_speaker`로 고른다. 렌더 단계는 보통 `bubble_speakers.resolve`(Claude가 사진을 보고 고름)의 결과를 쓰고,
    이 함수는 그 결과가 없을 때 쓴다.
    """
    out: list[tuple[Any, list]] = []
    for b, per in zip(seg.bubbles, bubble_face_frames(seg, clip_path, detector, out_size=out_size)):
        boxes = [[f["x"], f["y"], f["w"], f["h"]] for _, faces, _ in per for f in faces]
        first = next((faces for _, faces, _ in per if faces), [])
        out.append((pick_speaker(first, int(b.anchor), getattr(b, "who", "child") or "child"), boxes))
    return out


def pick_speaker(faces: Sequence[Mapping[str, float]], anchor: int, who: str = "child") -> list[float] | None:
    """말하는 사람 얼굴. 작가가 가운데(5)가 아닌 칸을 적었으면 그 칸에 가까운 얼굴(`HEAD_MATCH_DIST` 안).

    가운데(5)이고 얼굴이 둘 이상이면 `who`(작가 선택 칸)로 고른다: `child`면 가장 큰 얼굴 넓이의
    `CHILD_FACE_RATIO` 이하인 얼굴(아이 얼굴이 작다) 중 화면 가운데에 가까운 것, 그런 얼굴이 없으면 화면에서 더
    아래쪽 얼굴(다음 얼굴보다 `CHILD_LOWER_MIN` 이상 아래일 때). `adult`면 가장 큰 얼굴. 가운데(5)의 그 밖(얼굴 하나, 높이가 비슷함)은
    `검출 점수 × √넓이 × 가로 가운데 가까움`이 가장 큰 얼굴.

    가운데가 아닌 칸인데 그 칸 가까이에 얼굴이 없으면 작가의 칸이 빗나갔거나 말하는 사람 얼굴이 검출되지 않은
    것이다. 점수 `FAR_SPEAKER_MIN_SCORE` 이상 얼굴만 남겨 가운데(5)처럼 고르고, 그런 얼굴이 없으면 None(칸을 머리로
    본다). 예: 혼자 나온 아이의 또렷한 얼굴은 칸이 빗나가도 아이 옆에 붙고, 아이가 검출되지 않은 장면에서는
    멀리 있는 작고 흐린 어른 얼굴에 붙지 않는다.

    가장 큰 얼굴만 고르면 여럿이 함께 나온 장면에서 어른이나 인형을 고른다.
    점수 `SPEAKER_MIN_SCORE` 미만 얼굴은 말하는 사람으로 고르지 않는다(피할 상자로는 남는다).
    """
    faces = [f for f in faces if float(f.get("score", 1.0)) >= SPEAKER_MIN_SCORE]
    if not faces:
        return None

    def box(f: Mapping[str, float]) -> list[float]:
        return [f["x"], f["y"], f["w"], f["h"]]

    if anchor != 5:
        gx, gy, gw, gh = graphics.head_guess(anchor, 1, 1)
        cx, cy = gx + gw / 2, gy + gh / 2
        near = min(faces, key=lambda f: math.hypot(f["x"] + f["w"] / 2 - cx, f["y"] + f["h"] / 2 - cy))
        if math.hypot(near["x"] + near["w"] / 2 - cx, near["y"] + near["h"] / 2 - cy) <= HEAD_MATCH_DIST:
            return box(near)
        # 칸이 빗나갔다. 확실한 얼굴만 말하는 사람 후보로 남기고, 없으면 칸을 머리로 본다
        faces = [f for f in faces if float(f.get("score", 1.0)) >= FAR_SPEAKER_MIN_SCORE]
        if not faces:
            return None
    if len(faces) >= 2:
        largest = max(faces, key=lambda f: f["w"] * f["h"])
        if who == "adult":
            return box(largest)
        small = [f for f in faces if f["w"] * f["h"] <= CHILD_FACE_RATIO * largest["w"] * largest["h"] + 1e-12]
        if small:
            return box(min(small, key=lambda f: math.hypot(f["x"] + f["w"] / 2 - 0.5, f["y"] + f["h"] / 2 - 0.5)))
        lows = sorted(faces, key=lambda f: f["y"] + f["h"] / 2, reverse=True)
        if (lows[0]["y"] + lows[0]["h"] / 2) - (lows[1]["y"] + lows[1]["h"] / 2) >= CHILD_LOWER_MIN:
            return box(lows[0])

    def weight(f: Mapping[str, float]) -> float:
        cx = f["x"] + f["w"] / 2
        return float(f.get("score", 1.0)) * math.sqrt(f["w"] * f["h"]) * max(0.1, 1 - 1.2 * abs(cx - 0.5))

    return box(max(faces, key=weight))


def place_fades(i: int, places: Sequence[str | None], durations: Sequence[float], overlaps: Sequence[float]
                ) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    """`i`번째 구간 장소 카드의 (페이드인, 페이드아웃) `(시작초, 길이)` 또는 None.

    `overlaps[k]`는 k번째 구간이 앞 구간과 겹치는 길이(crossfade면 `transition_s`, 아니면 0). 카드가 바뀌는
    경계에서는 앞 카드를 겹침이 시작되기 전에 `PLACE_FADE_S` 페이드아웃하고, 새 카드는 겹침이 끝난 뒤
    `PLACE_FADE_S` 페이드인해 두 카드의 글자가 포개지지 않게 한다. 같은 카드가 이어지면 페이드 없이 잇는다.
    첫 구간의 카드는 구간 시작에 페이드인한다."""
    place = places[i]
    if not place:
        return None, None
    fade_in = None
    if i == 0:
        fade_in = (0.0, PLACE_FADE_S)
    elif places[i - 1] != place:
        fade_in = (min(float(overlaps[i]), max(0.0, float(durations[i]) - PLACE_FADE_S)), PLACE_FADE_S)
    fade_out = None
    if i + 1 < len(places) and places[i + 1] != place:
        fade_out = (max(0.0, float(durations[i]) - float(overlaps[i + 1]) - PLACE_FADE_S), PLACE_FADE_S)
    return fade_in, fade_out


def place_overlay(text: str, width: int, height: int, work_dir: Path, fade: bool,
                  fade_in: tuple[float, float] | None = None, fade_out: tuple[float, float] | None = None) -> Overlay:
    """좌측 상단 장소 카드(같은 글자면 PNG를 한 번만 만든다). `fade`면 구간 시작에 0.3초 페이드인.
    `fade_in`·`fade_out`(`place_fades`)을 주면 그 시각에 페이드한다(카드가 바뀌는 경계)."""
    import hashlib

    key = hashlib.sha1(f"{text}|{width}x{height}".encode("utf-8")).hexdigest()[:12]
    png = work_dir / f"place_{key}.png"
    x, y = graphics.write_place_card_png(text, png, width, height)
    if fade_in is None and fade:
        fade_in = (0.0, PLACE_FADE_S)
    return Overlay(png=png, x=str(x), y=str(y), fade_in=fade_in if fade else None, fade_out=fade_out)


def dday_change_overlays(prev: int, n: int, width: int, height: int, work_dir: Path, fps: float,
                         delay: float = graphics.DDAY_CHANGE_DELAY_S) -> list[Overlay]:
    """날짜가 바뀌는 구간: 바뀌는 애니메이션(프레임 PNG) 뒤에 평소 D+N을 이어 붙인다. `delay`(`change_delay`)
    동안은 앞 숫자를 그대로 보여 준다.
    프레임은 늘 새로 그린다. 폴더 이름이 같아도 내용이 다를 수 있어
    옛 프레임을 다시 쓰지 않는다."""
    seq_dir = work_dir / f"dday_change_{int(prev)}_{int(n)}_{width}x{height}_{_num(fps)}_{_num(delay)}"
    if seq_dir.is_dir():
        shutil.rmtree(seq_dir)
    seq_dir.mkdir(parents=True, exist_ok=True)
    frames, (x, y) = graphics.dday_change_frames(int(prev), int(n), width, height, fps, delay=delay)
    for i, f in enumerate(frames):
        f.save(seq_dir / f"f{i:03d}.png", "PNG")
    end = _num(delay + graphics.DDAY_CHANGE_S)
    static = dataclasses.replace(dday_overlay(n, width, height, work_dir, fade=False), enable=f"gte(t,{end})")
    return [Overlay(png=seq_dir / "f%03d.png", x=str(x), y=str(y), sequence=True), static]


def dday_overlay(n: int, width: int, height: int, work_dir: Path, fade: bool) -> Overlay:
    """D+N PNG(날짜별로 한 번만 만든다) overlay. `fade`면 0.8초 뒤 0.5초 페이드인."""
    png = work_dir / f"dday_{int(n)}_{width}x{height}.png"
    img, (x, y) = graphics.dday_image(int(n), width, height)
    png.parent.mkdir(parents=True, exist_ok=True)
    img.save(png, "PNG")  # 늘 새로 쓴다(그림 코드가 바뀌어도 옛 PNG를 쓰지 않게)
    return Overlay(png=png, x=str(x), y=str(y),
                   fade_in=(graphics.DDAY_FADE_START_S, graphics.DDAY_FADE_S) if fade else None)


def age_line_overlay(text: str, width: int, height: int, work_dir: Path, fade: bool,
                     after: float | None = None) -> Overlay:
    """D-Day 아래 개월·일 줄 overlay(구간 내내). `fade`면 D-Day와 함께 0.8초 뒤 0.5초 페이드인.
    `after`를 주면 그 시각부터 `DATE_LABEL_FADE_S`초 페이드인해 보인다(날짜 꼬리표가 사라지면서 나타남)."""
    import hashlib

    key = hashlib.sha1(f"{text}|{width}x{height}".encode("utf-8")).hexdigest()[:12]
    png = work_dir / f"age_{key}.png"
    x, y = graphics.write_age_line_png(text, png, width, height)
    if after is not None:
        return Overlay(png=png, x=str(x), y=str(y), enable=f"gte(t,{_num(after)})",
                       fade_in=(after, graphics.DATE_LABEL_FADE_S))
    return Overlay(png=png, x=str(x), y=str(y),
                   fade_in=(graphics.DDAY_FADE_START_S, graphics.DDAY_FADE_S) if fade else None)


def change_delay(overlap: float) -> float:
    """구간이 시작하고 앞 날짜를 그대로 보여 주는 시간: 앞 장면과 겹치는 동안(`DDAY_CHANGE_DELAY_S` 이상)."""
    return max(graphics.DDAY_CHANGE_DELAY_S, float(overlap))


def date_label_start(first: bool, changing: bool, delay: float = graphics.DDAY_CHANGE_DELAY_S) -> float:
    """날짜 꼬리표가 뜨는 구간 기준 시각. 첫 구간은 D-Day 페이드인과 함께, 날짜가 바뀌는 구간은 숫자가 바뀌기
    시작하고 조금 뒤, 그 밖(앞이 어른 구간이던 날의 첫 아이 구간)은 장면 전환 겹침이 끝날 때(`delay`)."""
    if first:
        return graphics.DDAY_FADE_START_S
    if changing:
        return delay + graphics.DATE_LABEL_AFTER_CHANGE_S
    return delay


def date_label_overlay(text: str, width: int, height: int, work_dir: Path, start: float,
                       duration_s: float) -> tuple[Overlay, tuple[float, float, tuple[int, int, int, int]]]:
    """날짜 꼬리표 overlay(D-Day 바로 아래, `start`부터 `DATE_LABEL_S`초, 앞뒤 페이드)와 말풍선이 피할
    (시작, 끝, 상자)."""
    import hashlib

    key = hashlib.sha1(f"{text}|{width}x{height}".encode("utf-8")).hexdigest()[:12]
    png = work_dir / f"date_{key}.png"
    x, y = graphics.write_date_label_png(text, png, width, height)
    end = min(float(duration_s), start + graphics.DATE_LABEL_S)
    fd = graphics.DATE_LABEL_FADE_S
    ov = Overlay(png=png, x=str(x), y=str(y), enable=f"between(t,{_num(start)},{_num(end)})",
                 fade_in=(start, fd), fade_out=(max(start, end - fd), fd))
    return ov, (start, end, graphics.date_label_box(text, width, height))


# ---- 필터 그래프 ----
def _n6(x: float) -> str:
    """식 계수용 숫자(램프 식은 오차가 쌓이지 않게 `_num`보다 자리를 더 둔다)."""
    s = f"{float(x):.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def ramp_pts_expr(seg: Segment) -> str:
    """램프가 있는 구간의 `setpts` 식(순수 함수): 원본 경과 초 `X = (PTS−STARTPTS)·TB` → 구간 출력 초(`Segment.out_at`
    과 같은 조각별 식)를 TB 단위로. 처음 램프·끝 램프는 선형 배속 적분의 역함수 `2x / (s0 + √(s0² + 2ax))`."""
    v = float(seg.speed)
    ri, fi, ro, fo, a_in, mid, mid_out = seg._ramp_parts()
    x = "((PTS-STARTPTS)*TB)"
    pieces: list[tuple[float | None, str]] = []  # (이 조각이 끝나는 원본 경과 초, 식)
    if ri > 1e-9:
        acc = (v - fi) / ri
        pieces.append((a_in, f"2*{x}/({_n6(fi)}+sqrt(max(0,{_n6(fi * fi)}+{_n6(2 * acc)}*{x})))"))
    if ro > 1e-9:
        pieces.append((a_in + mid, f"{_n6(ri)}+({x}-{_n6(a_in)})/{_n6(v)}"))
        y = f"max(0,{x}-{_n6(a_in + mid)})"
        acc = (fo - v) / ro
        pieces.append((None, f"{_n6(ri + mid_out)}+2*{y}/({_n6(v)}+sqrt(max(0,{_n6(v * v)}+{_n6(2 * acc)}*{y})))"))
    else:
        pieces.append((None, f"{_n6(ri)}+({x}-{_n6(a_in)})/{_n6(v)}"))
    expr = pieces[-1][1]
    for end, e in reversed(pieces[:-1]):
        expr = f"if(lt({x},{_n6(end)}),{e},{expr})"
    return f"({expr})/TB"


def fast_tempo_filters(tempo: float) -> list[str]:
    """배속 구간에 원본 소리를 남길 때 쓰는 `atempo` 목록(순수 함수). `ATEMPO_STEP`(2)배씩 나눠 잇는다:
    4배 → `atempo=2,atempo=2`, 3배 → `atempo=2,atempo=1.5`. 1배면 빈 목록."""
    out: list[str] = []
    rest = max(1.0, float(tempo))
    while rest > ATEMPO_STEP + 1e-9:
        out.append(f"atempo={_num(ATEMPO_STEP)}")
        rest /= ATEMPO_STEP
    if abs(rest - 1.0) > 1e-9:
        out.append(f"atempo={_n6(rest)}")
    return out


def plan_fast_audio(audio_plan: Mapping[str, Any] | None) -> set[str]:
    """`audio_plan`에서 배속 구간인데 원본 소리를 남길 구간 id(항목에 `transit_voice_db`가 있는 것: BGM 없는
    2배 이상 배속 구간, `stages.sound.finalize`가 적는다)."""
    return {sid for sid, e in _plan_entries(audio_plan).items() if e.get("transit_voice_db") is not None}


def _workspace_audio_plan(render_dir: Path) -> dict[str, Any] | None:
    """작업 폴더(`render_dir`의 위)의 `audio_plan.json`. 없거나 읽을 수 없으면 None."""
    import json

    path = Path(render_dir).parent / "audio_plan.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def build_segment_graph(
    seg: Segment,
    clip_path: str | os.PathLike[str],
    *,
    width: int,
    height: int,
    fps: float,
    has_audio: bool,
    overlays: Sequence[Overlay] = (),
    pix: str = "yuv420p",
    regions: Sequence[RegionCover] = (),
    fast_audio: bool = False,
    src_size: Sequence[int] | None = None,
    hdr: bool = False,
    color: Mapping[str, Any] | None = None,
    planar: str = "",
) -> SegmentGraph:
    """구간 하나의 ffmpeg 입력·필터(순수 함수). `src_size`(원본 표시 크기)의 화면 비율이 출력과 다르면 흐리게
    키운 같은 영상으로 배경을 채운다(`fit.fit_filter`). 모르거나 비율이 같으면 예전과 같은 축소·여백 필터다.
    `color`(색·밝기 보정, `color_correction`)는 화면 맞춤·확대 뒤에 걸고, 그다음 `regions`(픽셀화·흐림 가림)를
    적용하고, overlays는 앞에서부터 차례로 위에 얹는다. `fast_audio`면 2배 이상 배속(램프 포함) 구간도 원본 소리를
    빼지 않고 같은 배속으로 남긴다(BGM이 없는 배속 구간. 감쇠는 믹스가 건다). 램프가 있으면 출력 길이에 맞춘 평균
    배속을 쓴다. `hdr`면 HDR 원본을 표준 범위로 바꾸는 사슬(`fit.hdr_chain`)을 맞춤 필터 앞에 넣는다(넣을지는 부르는
    쪽이 `fit.hdr_tonemap`으로 정한다). `planar`는 맨 앞에 붙일 글이다(하드웨어로 푸는 원본, `media.planar_prefix`)."""
    span = float(seg.src_out) - float(seg.src_in)
    if span <= 0:
        raise RenderError(f"구간 {seg.id}: 원본 범위가 비었음({seg.src_in}~{seg.src_out})")
    speed = float(seg.speed)  # 필터(setpts·atempo)에 쓰는 배속. 시간 환산은 Segment가 한다
    dur = seg.out_at(seg.src_out)  # 출력 길이는 Segment가 잰다(반올림 없는 값이라 필터 문자열이 그대로다)
    d = _num(dur)
    ramp = seg.has_ramp
    args = ["-ss", _num(seg.src_in), "-t", _num(span), "-i", str(clip_path)]
    # 램프가 없으면 예전과 같은 문자열(캐시·테스트가 기대), 있으면 `out_at`과 같은 조각별 식(가변 배속)
    pts = f"'{ramp_pts_expr(seg)}'" if ramp else f"(PTS-STARTPTS)/{_num(speed)}"
    tone = f"{fit.hdr_chain(pix)}," if hdr else ""
    # 가운데를 잘라 키운다(점프컷 숨기기). 가림·말풍선 좌표는 render_segment가 같은 배율로 옮긴다
    zoom = f"{punch_in_filter(width, height)}," if seg.punch_in else ""
    chains = [
        f"[0:v]{planar}setpts={pts},{tone}"
        f"{fit.fit_filter(width, height, src_size)},{zoom}setsar=1,fps={rate_str(fps)},format={pix},"
        f"{BT709}{color_filter(color, pix)}[v0]"
    ]
    label = "v0"
    for k, rc in enumerate(regions):
        chains += rc.chain(label, f"r{k}", k)
        label = f"r{k}"
    for k, ov in enumerate(overlays, start=1):
        if ov.sequence:
            args += ["-framerate", rate_str(fps), "-start_number", "0", "-i", str(ov.png)]
        else:
            args += ["-loop", "1", "-framerate", rate_str(fps), "-t", d, "-i", str(ov.png)]
        src = f"[{k}:v]format=rgba"
        if ov.fade_in:
            st, fd = ov.fade_in
            src += f",fade=t=in:st={_num(st)}:d={_num(fd)}:alpha=1"
        if ov.fade_out:
            st, fd = ov.fade_out
            src += f",fade=t=out:st={_num(st)}:d={_num(fd)}:alpha=1"
        chains.append(f"{src}[o{k}]")
        opts = f"x='{ov.x}':y='{ov.y}':eof_action=pass:format=auto"
        if ov.enable:
            opts += f":enable='{ov.enable}'"
        chains.append(f"[{label}][o{k}]overlay={opts}[v{k}]")
        label = f"v{k}"
    chains.append(f"[{label}]trim=duration={d},setpts=PTS-STARTPTS[vout]")

    notes: list[str] = []
    audio_label: str | None = None
    audio_input: int | None = None
    if has_audio and speed < MAX_ATEMPO_SPEED - 1e-9 and not ramp:
        a = "[0:a]asetpts=PTS-STARTPTS"
        if abs(speed - 1.0) > 1e-9:
            a += f",atempo={_num(speed)}"
        a += (f",aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,"
              f"apad,atrim=0:{d},asetpts=PTS-STARTPTS[aout]")
        chains.append(a)
        audio_label = "aout"
    elif has_audio and fast_audio:
        tempo = ",".join(fast_tempo_filters(span / dur if ramp else speed))
        chains.append(f"[0:a]asetpts=PTS-STARTPTS{',' + tempo if tempo else ''},aresample={SAMPLE_RATE},"
                      f"aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=0:{d},asetpts=PTS-STARTPTS[aout]")
        audio_label = "aout"
        notes.append(f"{_num(speed)}배속{'(램프)' if ramp else ''}이지만 BGM이 없어 원본 소리를 같은 배속으로 남김")
    else:
        notes.append("무음" if not has_audio else
                     f"{_num(speed)}배속{'(램프)' if ramp else ''}이라 원본 소리를 뺌")
        audio_input = len(overlays) + 1
        args += ["-f", "lavfi", "-t", d, "-i", f"anullsrc=channel_layout=stereo:sample_rate={SAMPLE_RATE}"]
    return SegmentGraph(input_args=args, filter_complex=";".join(chains), video_label="vout",
                        audio_label=audio_label, duration_s=dur, audio_input=audio_input, notes=notes)


def _auto_codec(settings: Mapping[str, Any] | None) -> str:
    """설정 `output.codec`. 비었거나 `auto`면(기기별 값을 채우지 않은 설정) 탐지 결과."""
    codec = str(((settings or {}).get("output") or {}).get("codec") or "").strip()
    if not codec or codec.lower() == "auto":
        return platform_codec()
    return codec


def default_encoders(settings: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """구간·단계 합치기 인코더: 설정 `output.codec`(auto면 탐지 결과) → libx264. Mac에서 그 인코더가
    `hevc_videotoolbox`면 ProRes를 맨 앞에 둔다."""
    codec = _auto_codec(settings)
    first = (PRORES,) if PRORES_FIRST and codec == "hevc_videotoolbox" else ()
    return tuple(dict.fromkeys((*first, codec, SEGMENT_FALLBACK)))


def parallel_segments(encoders: Sequence[str]) -> int:
    """동시에 압축할 구간 수: 쓸 인코더(실패가 확인된 것은 뺀 첫 번째)가 하드웨어면 `PARALLEL_SEGMENTS`, CPU면 1."""
    usable = [e for e in encoders if e not in _FAILED_ENCODERS] or list(encoders)
    return PARALLEL_SEGMENTS if usable and usable[0] in HW_ENCODERS else 1


def default_final_encoders(settings: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """최종 인코더: 설정 `output.codec`(auto면 탐지 결과) → `output.fallback_codec`."""
    fallback = ((settings or {}).get("output") or {}).get("fallback_codec") or FINAL_FALLBACK
    return tuple(dict.fromkeys((_auto_codec(settings), fallback)))


def _encoders(settings: Mapping[str, Any] | None, encoders: Sequence[str] | None) -> list[str]:
    if encoders is None:
        encoders = (settings or {}).get("render", {}).get("segment_encoders") or default_encoders(settings)
    return [e for e in encoders]


def videotoolbox_rate_args(tier: str = "final", size: Sequence[int] | None = None) -> list[str]:
    """`hevc_videotoolbox`와 `hevc_amf` 최종의 비트레이트 인자. 출력 `size`(가로, 세로)의 화소 수가
    4K의 몇 배인지에 비례한다:
    `-b:v`는 기준 값 × 비율을 올림한 정수 Mbps(하한 있음), `-maxrate`는 그 4/3을 올림, `-bufsize`는 2배.
    `size`가 없으면 4K 값이다."""
    base = VT_BASE_MBPS[tier]
    if size is None:
        rate = base
    else:
        pixels = max(0, int(size[0])) * max(0, int(size[1]))
        full = VT_BASE_SIZE[0] * VT_BASE_SIZE[1]
        rate = max(VT_MIN_MBPS[tier], -(-base * pixels // full))  # 정수 올림
    return ["-b:v", f"{rate}M", "-maxrate", f"{-(-rate * 4 // 3)}M", "-bufsize", f"{rate * 2}M"]


def encoder_args(name: str, depth: int = 8, tier: str = "final", size: Sequence[int] | None = None) -> list[str]:
    """인코더 인자: 품질(`tier` = mid·final), 색 깊이(8·10), HEVC 태그, BT.709 색 정보.
    `size`는 출력 (가로, 세로)다. `hevc_videotoolbox`와 `hevc_amf` 최종만 이 크기에 맞춰
    비트레이트를 정한다(없으면 4K 값)."""
    if name == "hevc_videotoolbox" and tier in VT_BASE_MBPS:
        quality = videotoolbox_rate_args(tier, size)
    elif name == "hevc_amf" and tier == "final":
        quality = ["-rc", "vbr_peak", *videotoolbox_rate_args(tier, size)]
    else:
        quality = QUALITY_ARGS.get(name, {}).get(tier, [])
    args = [*ENCODER_BASE.get(name, ["-c:v", name]), *quality]
    if depth == 10:
        args += ["-pix_fmt", "p010le" if name in HW_ENCODERS else "yuv420p10le"]
        if name not in ("libx264", PRORES):
            args += ["-profile:v", "main10"]
    else:
        args += ["-pix_fmt", "yuv420p"]
    if name.startswith("hevc") or name == "libx265":
        args += ["-tag:v", "hvc1"]
    return [*args, *COLOR_ARGS]


def pix_fmt(depth: int) -> str:
    """필터 그래프 안의 픽셀 형식."""
    return "yuv420p10le" if depth == 10 else "yuv420p"


_TEN_BIT: dict[str, bool] = {}


def supports_10bit(name: str) -> bool:
    """이 기기에서 하드웨어 인코더 `name`이 10비트를 낼 수 있는가(작게 한 번 시험해 기억한다). CPU 인코더는
    4K가 너무 느려 `auto`에서는 쓰지 않는다."""
    if name not in HW_ENCODERS:
        return False
    if name not in _TEN_BIT:
        try:
            run_ffmpeg(["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=0.2", *encoder_args(name, 10),
                        "-f", "null", "-"], timeout=60)
            _TEN_BIT[name] = True
        except MediaError:  # 예: 일부 AMD 내장 그래픽은 드라이버가 10비트 HEVC를 거부했다
            _TEN_BIT[name] = False
    return _TEN_BIT[name]


def bit_depth(settings: Mapping[str, Any] | None) -> int:
    """설정 `output.bit_depth`(8·10·auto). auto면 최종 인코더(하드웨어)가 10비트를 낼 수 있을 때 10."""
    v = str(((settings or {}).get("output") or {}).get("bit_depth", "auto")).strip().lower()
    if v in ("8", "10"):
        return int(v)
    return 10 if supports_10bit(_final_encoders(settings, None)[0]) else 8


def encode(graph: SegmentGraph, out_path: str | os.PathLike[str], *, fps: float,
           encoders: Sequence[str] | None = None, timeout: float | None = None, depth: int = 8,
           size: Sequence[int] | None = None) -> str:
    """그래프를 인코딩한다. 앞 인코더가 실패하면 다음 인코더로. 쓴 인코더 이름을 돌려준다.
    `size`는 출력 (가로, 세로)로, 비트레이트 방식 인코더가 값을 정하는 데 쓴다."""
    out = Path(out_path)
    amap = f"[{graph.audio_label}]" if graph.audio_label else f"{graph.audio_input}:a:0"
    base = [*graph.input_args, "-filter_complex", graph.filter_complex,
            "-map", f"[{graph.video_label}]", "-map", amap, "-r", rate_str(fps)]
    tail = [*AUDIO_ARGS, "-t", _num(graph.duration_s), "-movflags", "+faststart", str(out)]
    return _encode_with(base, tail, out, _encoders(None, encoders), "구간", timeout, depth=depth, tier="mid",
                        size=size)


def _encode_with(base: Sequence[str], tail: Sequence[str], out: Path, encoders: Sequence[str], what: str,
                 timeout: float | None, *, depth: int = 8, tier: str = "final",
                 size: Sequence[int] | None = None) -> str:
    """`base + 인코더 인자 + tail`을 인코더 차례로 실행한다. 쓴 인코더 이름을 돌려준다."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tried = [e for e in encoders if e not in _FAILED_ENCODERS] or list(encoders)
    errors: list[str] = []
    for i, enc in enumerate(tried):
        try:
            # CPU 인코더는 한 번에 하나만 돈다(동시에 만들다 하드웨어가 실패해 넘어온 구간도)
            with nullcontext() if enc in HW_ENCODERS else _SOFTWARE_LOCK:
                run_ffmpeg([*hw_decode(base), *encoder_args(enc, depth, tier, size), *tail], timeout=timeout)
        except MediaError as e:
            errors.append(f"{enc}: {e}")
            continue
        _FAILED_ENCODERS.update(tried[:i])
        return enc
    raise RenderError(f"{what} 인코딩 실패(모든 인코더)\n" + "\n".join(errors))


# ---- 색·밝기 맞추기 ----
# 구간마다 원본에서 작은 프레임 3장(처음·가운데·끝 근처)을 뽑아 중간톤 평균 밝기와 회색에 가까운 화소의 Cb·Cr을 잰다
# (`color_stats`, 값은 `video_signals.color_values`). 촬영일마다 아이 구간(D-Day 있음) 값의 가운데 값을 목표로, 그날의
# 구간을 보수적인 폭 안에서만 옮긴다(`color_correction`). 설정 `[render] match_color`(기본 켬). 보정은 HDR 변환
# 뒤에 걸리므로 변환하는 원본은 같은 사슬(`fit.hdr_chain`)로 바꾼 프레임을 잰다.
COLOR_SAMPLE_FRACS = (0.1, 0.5, 0.9)  # 구간 원본 범위에서 프레임을 뽑는 자리
COLOR_SAMPLE_EDGE_S = 0.5  # 처음·끝 프레임은 가장자리에서 이만큼(구간이 짧으면 위 비율) 안쪽
COLOR_SAMPLE_WIDTH = 160  # 재는 프레임 너비
COLOR_SAMPLE_TIMEOUT_S = 60.0  # HDR 원본에서 프레임 하나를 뽑는 제한 시간
MAX_STOPS = 0.3  # 밝기 보정 폭(±stop, 빛 세기 기준)
MIN_STOPS = 0.05  # 이보다 작은 밝기 차는 보정하지 않는다
DISPLAY_GAMMA = 2.4  # 부호값 ↔ 빛 세기 환산(BT.1886). stop은 빛 세기의 2배
NEUTRAL_K = 6500  # colortemperature 기본값(보정 없음의 기준)
MAX_KELVIN = 500  # 색온도 보정 폭(±K)
KELVIN_STEP = 10
MIN_CHROMA_GAIN = 0.003  # 색온도 보정이 회색 화소의 Cb·Cr 거리를 이만큼도 줄이지 못하면 걸지 않는다
COLOR_RECORD = "color_match.json"  # render 폴더 안 기록(구간별 잰 값·보정값, 잰 값 캐시)


def match_color_enabled(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[render] match_color`(기본 true)."""
    return bool(((settings or {}).get("render") or {}).get("match_color", True))


def _read_small_frames(clip_path: str | os.PathLike[str], times: Sequence[float]) -> list[Any]:
    """원본의 `times` 시각 프레임을 너비 `COLOR_SAMPLE_WIDTH`로 줄여 읽는다(BGR, 못 읽은 프레임은 뺀다)."""
    cap = cv2.VideoCapture(str(clip_path))
    frames: list[Any] = []
    try:
        if not cap.isOpened():
            return []
        for t in times:
            data = grab_bmp(str(clip_path), t) if sys.platform == "darwin" else b""
            frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
            if frame is None:
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
            h = max(1, round(frame.shape[0] * COLOR_SAMPLE_WIDTH / frame.shape[1]))
            frames.append(cv2.resize(frame, (COLOR_SAMPLE_WIDTH, h), interpolation=cv2.INTER_AREA))
    finally:
        cap.release()
    return frames


def _read_small_frames_sdr(clip_path: str | os.PathLike[str], times: Sequence[float]) -> list[Any]:
    """`_read_small_frames`와 같되 HDR 원본을 구간 렌더와 같은 사슬로 표준 범위로 바꾼 프레임을 읽는다."""
    vf = f"{planar_prefix(clip_path)}{fit.hdr_chain()},scale={COLOR_SAMPLE_WIDTH}:-2:flags=area,format=bgr24"
    frames: list[Any] = []
    with tempfile.TemporaryDirectory(prefix="jianepd-color-") as tmp:
        for k, t in enumerate(times):
            png = Path(tmp) / f"{k}.png"
            try:
                run_ffmpeg([*hw_decode(["-ss", _num(t), "-i", str(clip_path)]), "-an", "-frames:v", "1", "-vf", vf, str(png)],
                           timeout=COLOR_SAMPLE_TIMEOUT_S)
                data = np.frombuffer(png.read_bytes(), np.uint8)
            except (MediaError, OSError):
                continue
            frame = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
            if frame is not None:
                frames.append(frame)
    return frames


def color_stats(clip_path: str | os.PathLike[str], src_in: float, src_out: float, *,
                hdr: bool = False) -> dict[str, Any] | None:
    """원본 `[src_in, src_out]`의 처음·가운데·끝 근처 작은 프레임 3장으로 `{y, cb, cr}`(3장 평균). 프레임을 못 읽거나
    중간톤이 없으면 None, 회색에 가까운 화소가 없으면 `cb`·`cr`이 None. `hdr`(구간 렌더가 HDR 변환을 하는 원본)면
    표준 범위로 바꾼 뒤의 화면을 잰다."""
    from .video_signals import color_values

    span = float(src_out) - float(src_in)
    if span <= 0 or not Path(clip_path).is_file():
        return None
    edge = min(COLOR_SAMPLE_EDGE_S, span * COLOR_SAMPLE_FRACS[0])
    times = [float(src_in) + edge, float(src_in) + span * COLOR_SAMPLE_FRACS[1], float(src_out) - edge]
    frames = _read_small_frames_sdr(clip_path, times) if hdr else _read_small_frames(clip_path, times)
    vals = [v for v in map(color_values, frames) if v is not None]
    if not vals:
        return None
    chroma = [v for v in vals if v["cb"] is not None]
    return {"y": round(sum(v["y"] for v in vals) / len(vals), 5),
            "cb": round(sum(v["cb"] for v in chroma) / len(chroma), 5) if chroma else None,
            "cr": round(sum(v["cr"] for v in chroma) / len(chroma), 5) if chroma else None}


def _median(xs: Sequence[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _kelvin_rgb(k: float) -> tuple[float, float, float]:
    """FFmpeg `colortemperature`의 색온도 → RGB 배율(같은 근사식)."""
    kv = k / 100.0
    sat = lambda x: min(1.0, max(0.0, x))  # noqa: E731
    if kv <= 66.0:
        r, g = 1.0, sat(0.39008157876901960784 * math.log(kv) - 0.63184144378862745098)
    else:
        t = max(kv - 60.0, 0.0)
        r, g = sat(1.29293618606274509804 * t ** -0.1332047592), sat(1.12989086089529411765 * t ** -0.0755148492)
    if kv >= 66.0:
        b = 1.0
    elif kv <= 19.0:
        b = 0.0
    else:
        b = sat(0.54320678911019607843 * math.log(kv - 10.0) - 1.19625408914)
    return r, g, b


def temperature_shift(k: float) -> tuple[float, float]:
    """`colortemperature=temperature=k:pl=1`이 회색(0.5) 화소의 Cb·Cr을 옮기는 양(BT.709, 밝기 보존)."""
    c = _kelvin_rgb(k)
    keep = 1.0 / ((max(c) + min(c)) or 1e-9)  # pl=1: 0.5·c의 HSL 밝기((최대+최소)/2)를 0.5로 되돌린다
    r, g, b = (x * keep for x in c)
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return (b - y) / 1.8556, (r - y) / 1.5748


def _limited(y: float) -> float:
    """전체 범위 밝기(0~1) → 제한 범위(16~235) 부호값의 0~1 비율(`eq`가 보는 값)."""
    return (16.0 + 219.0 * min(1.0, max(0.0, y))) / 255.0


def color_correction(stat: Mapping[str, Any] | None, target: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """구간 하나의 보정값(순수 함수): `{gamma}`(eq)와 `{temperature}`(colortemperature) 중 필요한 것만, 둘 다 필요
    없으면 None. 밝기는 빛 세기 기준 ±`MAX_STOPS`, 색온도는 `NEUTRAL_K` ±`MAX_KELVIN` 안으로 묶는다. eq의
    brightness는 검은색을 들뜨게 하므로 쓰지 않고(0) gamma로 중간톤만 옮긴다."""
    if not stat or not target:
        return None
    out: dict[str, Any] = {}
    y, ty = float(stat["y"]), float(target.get("y") or 0.0)
    if y > 0 and ty > 0:
        stops = max(-MAX_STOPS, min(MAX_STOPS, DISPLAY_GAMMA * math.log2(ty / y)))
        if abs(stops) >= MIN_STOPS:
            v = _limited(y)
            v2 = _limited(y * 2 ** (stops / DISPLAY_GAMMA))
            if 0 < v < 1 and 0 < v2 < 1 and abs(math.log(v2)) > 1e-9:
                out["gamma"] = round(math.log(v) / math.log(v2), 3)
                out["stops"] = round(stops, 3)
    if stat.get("cb") is not None and target.get("cb") is not None:
        dcb, dcr = float(target["cb"]) - float(stat["cb"]), float(target["cr"]) - float(stat["cr"])
        before = math.hypot(dcb, dcr)
        best_k, best = None, before
        for k in range(NEUTRAL_K - MAX_KELVIN, NEUTRAL_K + MAX_KELVIN + 1, KELVIN_STEP):
            scb, scr = temperature_shift(k)
            d = math.hypot(dcb - scb, dcr - scr)
            if d < best - 1e-12:
                best_k, best = k, d
        if best_k is not None and before - best >= MIN_CHROMA_GAIN:
            out["temperature"] = int(best_k)
    return out or None


def color_day(seg: Segment, clips: Mapping[str, Mapping[str, Any]]) -> str | None:
    """구간의 촬영일(manifest `date` 앞 10자). 없으면 아이 구간은 D-Day로 묶고, 어른 구간은 None."""
    day = (clips.get(seg.clip) or {}).get("date")
    if day:
        return str(day).strip()[:10]
    return f"D+{seg.dday}" if seg.dday is not None else None


def color_targets(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]],
                  stats: Sequence[Mapping[str, Any] | None]) -> dict[str, dict[str, Any]]:
    """촬영일 → 목표 `{y, cb, cr}`: 그날 아이 구간(D-Day 있음) 값의 가운데 값. 아이 구간을 잰 값이 없는 날은 없다."""
    days: dict[str, list[Mapping[str, Any]]] = {}
    for seg, st in zip(segments, stats):
        day = color_day(seg, clips)
        if seg.dday is not None and st and day is not None:
            days.setdefault(day, []).append(st)
    out: dict[str, dict[str, Any]] = {}
    for day, sts in days.items():
        chroma = [s for s in sts if s.get("cb") is not None]
        out[day] = {"y": _median([float(s["y"]) for s in sts]),
                    "cb": _median([float(s["cb"]) for s in chroma]) if chroma else None,
                    "cr": _median([float(s["cr"]) for s in chroma]) if chroma else None}
    return out


def color_corrections(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]],
                      stats: Sequence[Mapping[str, Any] | None]) -> list[dict[str, Any] | None]:
    """구간마다 보정값(`color_correction`) 또는 None. 그날의 목표로 그날의 모든 구간(어른 구간도)을 맞춘다."""
    targets = color_targets(segments, clips, stats)
    return [color_correction(st, targets.get(color_day(seg, clips) or ""))
            for seg, st in zip(segments, stats)]


def color_filter(color: Mapping[str, Any] | None, pix: str) -> str:
    """구간 보정 필터(앞에 붙는 쉼표 포함). 보정이 없으면 빈 문자열. eq는 8비트 YUV에서, colortemperature는 16비트
    RGB에서 돌고 끝에 구간 픽셀 형식·BT.709 표시로 되돌린다."""
    if not color or not (color.get("gamma") or color.get("temperature")):
        return ""
    parts = []
    if color.get("gamma"):
        parts.append(f"eq=gamma={_num(float(color['gamma']))}")
    if color.get("temperature"):
        parts.append(f"format=gbrp16le,colortemperature=temperature={int(color['temperature'])}:pl=1")
    return "," + ",".join(parts) + f",format={pix},{BT709}"


def _color_stat_key(clip_path: str | os.PathLike[str], seg: Segment) -> str:
    try:
        st = Path(clip_path).stat()
    except OSError:
        return ""
    return f"{Path(clip_path).name}|{st.st_size}|{st.st_mtime_ns}|{float(seg.src_in):.3f}|{float(seg.src_out):.3f}"


def match_colors(render_dir: Path, segments: Sequence[Segment],
                 clips: Mapping[str, Mapping[str, Any]], workers: int = 1) -> list[dict[str, Any] | None]:
    """구간마다 잰 값(이전 기록에 같은 원본·범위가 있으면 다시 재지 않는다)으로 보정값을 구하고
    `render/color_match.json`에 남긴다. `workers`개씩 동시에 잰다."""
    import json

    path = render_dir / COLOR_RECORD
    try:
        old = json.loads(path.read_text(encoding="utf-8")).get("stats") or {} if path.is_file() else {}
    except (OSError, ValueError, AttributeError):
        old = {}
    known: dict[str, Any] = {}
    stats: list[dict[str, Any] | None] = []
    keys: list[tuple[int, str]] = []
    todo: dict[str, tuple[Any, Segment, dict[str, bool]]] = {}
    for seg in segments:
        clip = clips.get(seg.clip)
        key = _color_stat_key(clip["path"], seg) if clip else ""
        if not key:
            stats.append(None)
            continue
        hdr = fit.hdr_tonemap(clip.get("hdr"))
        if hdr:  # 변환 전후의 값이 섞이지 않게 열쇠도 나눈다
            key += "|sdr"
        known[key] = old.get(key)
        stats.append(None)
        keys.append((len(stats) - 1, key))
        if key not in old:
            todo[key] = (clip["path"], seg, {"hdr": True} if hdr else {})
    with ThreadPoolExecutor(workers) as pool:
        measured = pool.map(lambda x: color_stats(x[0], x[1].src_in, x[1].src_out, **x[2]), todo.values())
        known.update(zip(todo, measured))
    for i, key in keys:
        stats[i] = known[key]
    colors = color_corrections(segments, clips, stats)
    rows = [{"id": s.id, "clip": s.clip, "day": color_day(s, clips), "stats": st, "correction": c}
            for s, st, c in zip(segments, stats, colors)]
    render_dir.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"stats": known, "segments": rows}, f, ensure_ascii=False, indent=1)
    return colors


# ---- 실행 ----
def render_segment(
    seg: Segment | Mapping[str, Any],
    clip_path: str | os.PathLike[str],
    out_path: str | os.PathLike[str],
    *,
    settings: Mapping[str, Any] | None = None,
    first: bool = False,
    work_dir: str | os.PathLike[str] | None = None,
    has_audio: bool | None = None,
    encoders: Sequence[str] | None = None,
    timeout: float | None = None,
    detector: Any = None,
    place_fade: bool = True,
    place_fade_in: tuple[float, float] | None = None,
    place_fade_out: tuple[float, float] | None = None,
    prev_dday: int | None = None,
    date_label: str | None = None,
    age_line: str | None = None,
    cache: bool = False,
    stats: dict[str, int] | None = None,
    heads: Sequence[Any] | None = None,
    fast_audio: bool = False,
    src_size: Sequence[int] | None = None,
    hdr: bool | None = None,
    hdr_ok: bool | None = None,
    overlap_in: float = 0.0,
    color: Mapping[str, Any] | None = None,
    submit: Callable[[Callable[[], None]], Any] | None = None,
) -> Path:
    """EDL 구간 하나를 `out_path`로 렌더한다. `first`면 D-Day를 0.8초 뒤 0.5초 페이드인한다.
    `src_size`(원본 표시 크기, manifest clip의 `display_width`·`display_height`)를 안 주면 원본을 읽어 구한다.
    화면 비율이 출력과 다르면 흐린 배경을 채운다(`fit`).
    `hdr`(manifest clip의 `hdr`)를 안 주면 원본을 읽어 구한다. HDR 원본은 ffmpeg에 필터가 있으면 표준 범위로
    바꾸고, 없으면 그대로 만들고 경고를 한 번 남긴다(`fit.hdr_tonemap`. `hdr_ok`는 필터 유무, 안 주면 확인한다).
    `fast_audio`면 2배 이상 배속 구간도 원본 소리를 같은 배속으로 남긴다(`build_segment_graph`).

    `overlap_in`은 앞 구간과 겹치는 길이(`edl.overlap_in`)다. 날짜가 바뀌는 애니메이션과 날짜 꼬리표는 겹침이
    끝난 뒤 시작한다(`change_delay`). `seg.punch_in`이면 화면 가운데를 `PUNCH_IN_ZOOM`배 키우고 가림·얼굴 좌표도
    같은 배율로 옮긴다.

    `cache`면 내용 열쇠(`segment_key_parts`)가 `out_path` 옆 열쇠 파일과 같고 파일 길이가 맞을 때 인코딩을
    건너뛴다(말풍선 계획 파일은 언제나 다시 쓴다). 다시 쓴 경우 `stats["reused"]`를 1 올린다. 새로 만들면 열쇠
    파일을 새로 쓴다(캐시를 끄고 만들어도 다음 실행이 쓸 수 있게).

    `detector`(얼굴 검출기)를 주면 말풍선을 말하는 사람 머리 옆에 붙이고 얼굴을 피한다(`bubble_heads`).
    `heads`(말풍선마다 `bubble_overlays`의 `heads` 칸, 보통 `bubble_speakers.resolve` 결과)를 주면 그것을 쓴다.
    `seg.place`가 있으면 좌측 상단 장소 카드를 구간 내내 얹는다. 앞 구간과 글자가 같으면 `place_fade=False`로
    페이드 없이 이어 보이게 한다. 카드가 바뀌는 경계는 `place_fade_in`·`place_fade_out`(`place_fades`)으로
    겹침을 피해 페이드한다. `prev_dday`(앞 구간 D+N)와 이 구간 D+N이 다르면 날짜가 바뀌는 애니메이션을 넣는다.
    `date_label`(`11.23 월요일`)을 주면 D-Day가 있는 구간에서 D-Day 바로 아래에 날짜 꼬리표를 `DATE_LABEL_S`초
    띄우고 말풍선이 그동안 그 자리를 피한다(`render_segments`가 날이 바뀌는 첫 아이 구간과 영상의 첫 아이 구간에 준다).
    `age_line`(`20개월 18일`)을 주면 D-Day가 있는 구간에서 D-Day 아래에 그린다(D-Day와 함께 페이드, 날짜가 바뀌는
    구간은 새 날짜의 글). 꼬리표가 있으면 그동안 숨었다가 꼬리표가 사라지면서 페이드인한다. 설정
    `[style] age_line = false`면 그리지 않는다.
    `color`(`color_corrections`가 구한 이 구간의 보정값)가 있으면 구간 화면에 색·밝기 보정을 건다.
    `submit`을 주면 그림까지만 그리고 압축은 `submit(할 일)`로 넘긴다(여러 구간을 동시에 압축할 때. 그림 파일이
    겹치지 않게 구간마다 `work_dir`이 달라야 한다).
    """
    seg = seg if isinstance(seg, Segment) else Segment.model_validate(dict(seg))
    clip_path = Path(clip_path)
    if not clip_path.is_file():
        raise RenderError(f"원본이 없음: {clip_path}")
    out = Path(out_path)
    work = Path(work_dir) if work_dir is not None else out.parent / "tmp"
    width, height = graphics.output_size(settings)
    fps = float(((settings or {}).get("output") or {}).get("fps", 30) or 30)
    info = None
    if has_audio is None:
        info = probe(clip_path)
        has_audio = info.has_audio
    if src_size is None:
        try:
            src_size = fit.info_display_size(info if info is not None else probe(clip_path))
        except MediaError:  # 크기를 못 읽으면 예전 방식(비율 유지와 검은 여백)으로 만든다
            src_size = None
    if hdr is None:
        try:
            info = info if info is not None else probe(clip_path)
            hdr = bool(getattr(info, "hdr", False))
        except MediaError:
            hdr = False
    tonemap = fit.hdr_tonemap(hdr, hdr_ok)
    dur = seg.out_at(seg.src_out)
    prefix = out.stem
    delay = change_delay(overlap_in)
    if seg.punch_in:
        seg = seg.model_copy(update={"covers": [c.model_copy(update=dict(zip("xywh", zoom_box(
            [c.x, c.y, c.w, c.h])))) for c in seg.covers]})
        if heads is not None:
            heads = [zoom_head(h) for h in heads]
    # 가림(스티커)은 맨 뒤 층: D-Day·장소 카드가 그 위에, 자막·말풍선은 최종 단계에서 더 위에 입힌다
    # (가림을 나중에 그리면 말풍선이 스티커에 가린다)
    # 픽셀화·흐림 가림(`regions`)도 같은 맨 뒤 층이다(build_segment_graph가 PNG 층보다 먼저 적용한다)
    overlays: list[Overlay] = cover_overlays(seg.covers, width, height, work, prefix, dur)
    regions = cover_regions(seg.covers, width, height, dur)
    label_avoid: list[tuple[float, float, tuple[int, int, int, int]]] = []
    if seg.dday is not None:
        changing = prev_dday is not None and prev_dday != seg.dday and not first
        if changing:
            overlays += dday_change_overlays(prev_dday, seg.dday, width, height, work, fps, delay)
        else:
            overlays.append(dday_overlay(seg.dday, width, height, work, fade=first))
        label_ov = None
        if date_label:
            start = date_label_start(first, changing, delay)
            if start < dur:
                label_ov, avoid = date_label_overlay(date_label, width, height, work, start, dur)
                label_avoid.append(avoid)
        if bool(age_line) and graphics.age_line_enabled(settings):
            # 꼬리표가 떠 있는 동안은 숨고, 꼬리표가 사라지기 시작할 때 같은 자리에 나타난다
            after = max(0.0, label_avoid[0][1] - graphics.DATE_LABEL_FADE_S) if label_ov else None
            overlays.append(age_line_overlay(str(age_line), width, height, work, fade=first, after=after))
        if label_ov is not None:
            overlays.append(label_ov)
    card_box: list[tuple[int, int, int, int]] = []
    if seg.place:
        overlays.append(place_overlay(seg.place, width, height, work, fade=place_fade,
                                      fade_in=place_fade_in, fade_out=place_fade_out))
        card_box.append(graphics.place_card_box(seg.place, width, height))
    if heads is None and detector is not None and seg.bubbles:
        heads = bubble_heads(seg, clip_path, detector, (width, height))
        if seg.punch_in:
            heads = [zoom_head(h) for h in heads]
    # 말풍선은 자막보다 위라 여기서 얹지 않고 최종 합치기에 넘긴다(구간 기준 시각). 뺀 것은 이유와 함께 남긴다
    dropped: list[dict[str, Any]] = []
    write_bubble_plan(bubble_plan_path(out), bubble_overlays(seg.bubbles, width, height, work, prefix, dur, heads,
                                                             card_box, seg.captions, label_avoid, dropped),
                      dropped)
    depth = bit_depth(settings)
    encs = _encoders(settings, encoders)
    parts = segment_key_parts(seg, clip_path, settings=settings, first=first, has_audio=bool(has_audio),
                              place_fade=place_fade, place_fade_in=place_fade_in, place_fade_out=place_fade_out,
                              prev_dday=prev_dday, date_label=date_label,
                              age_line=age_line if (seg.dday is not None and graphics.age_line_enabled(settings))
                              else None,
                              encoders=encs, depth=depth, fast_audio=fast_audio)
    if src_size is not None and fit.needs_fill(src_size[0], src_size[1], width, height):
        # 흐린 배경을 채운 구간만 칸을 넣는다(비율이 같은 원본은 예전 열쇠 그대로, 검은 여백으로 만든 옛 구간은 다시 만든다)
        parts["fit"] = {"src": [int(src_size[0]), int(src_size[1])], "rect": list(fit.fit_rect(*src_size, width, height))}
    if tonemap:  # 변환한 구간만 칸을 넣는다(HDR이 아닌 원본은 예전 열쇠 그대로, 변환 없이 만든 옛 구간은 다시 만든다)
        parts["hdr"] = "bt709"
    if seg.punch_in:  # 새 칸은 쓸 때만 넣어 예전 구간의 열쇠가 그대로다
        parts["punch_in"] = PUNCH_IN_ZOOM
    if color_filter(color, "x"):  # 보정이 있을 때만(보정 없음·설정 끔이면 예전 열쇠 그대로)
        parts["color"] = {k: color[k] for k in ("gamma", "temperature") if color.get(k)}  # type: ignore[union-attr]
    if abs(delay - graphics.DDAY_CHANGE_DELAY_S) > 1e-9 and seg.dday is not None and not first:
        parts["change_delay"] = round(delay, 3)
    key = content_key(parts)
    if cache and cache_hit(out, key, dur):
        if stats is not None:
            stats["reused"] = stats.get("reused", 0) + 1
        return out
    drop_key(out)  # 만드는 도중 끊기면 낡은 열쇠가 남지 않게
    graph = build_segment_graph(seg, clip_path, width=width, height=height, fps=fps,
                                has_audio=bool(has_audio), overlays=overlays, pix=pix_fmt(depth), regions=regions,
                                fast_audio=fast_audio, src_size=src_size, hdr=tonemap, color=color,
                                planar=planar_prefix(clip_path))

    def make() -> None:
        encode(graph, out, fps=fps, encoders=encs, timeout=timeout, depth=depth, size=(width, height))
        write_key(out, key, parts)

    if submit is not None:
        submit(make)
    else:
        make()
    return out


def segment_key_parts(seg: Segment, clip_path: str | os.PathLike[str], *, settings: Mapping[str, Any] | None,
                      first: bool, has_audio: bool, place_fade: bool,
                      place_fade_in: tuple[float, float] | None, place_fade_out: tuple[float, float] | None,
                      prev_dday: int | None, date_label: str | None, age_line: str | None,
                      encoders: Sequence[str], depth: int, fast_audio: bool = False) -> dict[str, Any]:
    """구간 화면·소리를 정하는 재료: 원본 파일 크기·수정 시각, 원본 범위·배속(램프가 있으면 램프 칸), D-Day와 앞 구간 D-Day, 날짜
    꼬리표, 개월·일 글, 장소 카드와 교체 방식, 가림 트랙, 출력 설정, 인코더·색 깊이. 자막·말풍선은 넣지 않는다.
    `fast_audio`(배속 구간에 원본 소리를 남김)는 실제로 소리가 달라질 때만 칸을 넣어 예전 열쇠가 그대로다."""
    st = Path(clip_path).stat()
    ramp: dict[str, Any] = {}
    if fast_audio and has_audio and (seg.has_ramp or float(seg.speed) >= MAX_ATEMPO_SPEED - 1e-9):
        ramp["fast_audio"] = True
    if seg.has_ramp:  # 램프 칸. 램프가 없으면 칸을 넣지 않아 예전 열쇠가 그대로다
        ri, fi, ro, fo = seg.ramps()
        ramp = {"ramp": [round(ri, 4), round(fi, 4), round(ro, 4), round(fo, 4)]}
    return {
        **ramp,
        "source": {"name": Path(clip_path).name, "size": st.st_size, "mtime_ns": st.st_mtime_ns},
        "src_in": round(float(seg.src_in), 3), "src_out": round(float(seg.src_out), 3),
        "speed": round(float(seg.speed), 4),
        "dday": seg.dday, "prev_dday": prev_dday, "first": bool(first),
        "date_label": date_label, "age_line": age_line,
        "place": seg.place or "", "place_fade": bool(place_fade),
        "place_fade_in": list(place_fade_in) if place_fade_in else None,
        "place_fade_out": list(place_fade_out) if place_fade_out else None,
        "covers": [c.model_dump() for c in seg.covers],
        "has_audio": bool(has_audio),
        "settings": _cache_settings(settings),
        "encoders": list(encoders), "depth": int(depth),
    }


def bubble_plan_path(seg_file: str | os.PathLike[str]) -> Path:
    return Path(seg_file).with_suffix(".bubbles.json")


def write_bubble_plan(path: Path, overlays: Sequence[Overlay], dropped: Sequence[Mapping[str, Any]] = ()) -> Path:
    """구간 말풍선 overlay(구간 기준 시각)를 최종 합치기용 JSON `{bubbles: [행], dropped: [{index, text, t, reason}]}`
    으로 남긴다. `index`는 구간 `bubbles` 안 순서다(검수가 이것으로 실제 렌더된 말풍선과 빠진 말풍선을 나눈다).
    `dropped`는 렌더가 뺀 말풍선과 이유(기록이 없으면 왜 빠졌는지 알 수 없다)."""
    rows = []
    for ov in overlays:
        start, end = (float(v) for v in ov.enable[len("between(t,"):-1].split(","))  # type: ignore[index]
        row: dict[str, Any] = {"png": str(ov.png), "x": ov.x, "y": ov.y, "t": start, "end": end}
        if ov.index is not None:
            row["index"] = ov.index
        rows.append(row)
    return _save_bubble_plan(path, rows, [dict(d) for d in dropped])


def _save_bubble_plan(path: Path, rows: Sequence[Mapping[str, Any]], dropped: Sequence[Mapping[str, Any]]) -> Path:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"bubbles": list(rows), "dropped": list(dropped)}, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    return path


def read_bubble_plan(path: str | os.PathLike[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """말풍선 계획 파일의 `(행들, 뺀 말풍선들)`. 예전 꼴(행 목록)도 읽는다. 없거나 깨졌으면 None."""
    import json

    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, Mapping):
        rows, dropped = data.get("bubbles") or [], data.get("dropped") or []
    else:
        rows, dropped = data, []
    if not isinstance(rows, list):
        rows = []
    return ([dict(r) for r in rows if isinstance(r, Mapping)],
            [dict(d) for d in dropped if isinstance(d, Mapping)] if isinstance(dropped, list) else [])


def final_bubbles(segment_files: Sequence[str | os.PathLike[str]], seg_starts: Sequence[float],
                  seg_ends: Sequence[float], *, record: bool = False) -> list[Overlay]:
    """구간 말풍선을 최종 시각으로 옮긴 overlay(자막 위 맨 위 층). 다음 구간이 시작되면(겹침 포함) 내린다.

    `record`면 다음 장면에 덮여 `BUBBLE_MIN_SHOWN_S`초 미만만 보여 뺀 말풍선을 계획 파일 `dropped`에
    "구간 끝"으로 덧붙인다(같은 순서가 이미 있으면 다시 적지 않는다)."""
    out: list[Overlay] = []
    for f, s0, cut in zip(segment_files, seg_starts, seg_ends):
        path = bubble_plan_path(f)
        plan = read_bubble_plan(path)
        if plan is None:
            continue
        rows, dropped = plan
        known = {d.get("index") for d in dropped}
        added = False
        for r in rows:
            t, end = s0 + float(r["t"]), min(s0 + float(r["end"]), cut)
            if end - t < BUBBLE_MIN_SHOWN_S:
                if record and r.get("index") not in known:
                    dropped.append({"index": r.get("index"), "t": float(r["t"]), "reason": DROP_TAIL})
                    added = True
                continue
            out.append(Overlay(png=Path(r["png"]), x=str(r["x"]), y=str(r["y"]),
                               enable=f"between(t,{_num(t)},{_num(end)})", fade_in=(t, BUBBLE_FADE_S),
                               index=r.get("index")))
        if added:
            _save_bubble_plan(path, rows, dropped)
    return out


def bubble_note(total: int, dropped: int) -> str:
    """렌더 결과 요약·`qa.json`에 적는 글: "말풍선 N개 중 M개 빠짐"."""
    return f"말풍선 {total}개 중 {dropped}개 빠짐"


def overlay_chain(overlays: Sequence[Overlay], first_input: int, in_label: str, fps: float
                  ) -> tuple[list[str], list[str], str]:
    """긴 영상 위에 짧게 보이는 PNG들: 입력마다 보이는 시간만큼만 읽고 시각을 옮겨 얹는다."""
    args: list[str] = []
    chains: list[str] = []
    label = in_label
    for k, ov in enumerate(overlays):
        start, end = (float(v) for v in ov.enable[len("between(t,"):-1].split(","))  # type: ignore[index]
        idx = first_input + k
        args += ["-loop", "1", "-framerate", rate_str(fps), "-t", _num(end - start), "-i", str(ov.png)]
        src = f"[{idx}:v]format=rgba"
        if ov.fade_in:
            src += f",fade=t=in:st=0:d={_num(ov.fade_in[1])}:alpha=1"
        chains.append(f"{src},setpts=PTS-STARTPTS+{_num(start)}/TB[b{k}]")
        chains.append(f"[{label}][b{k}]overlay=x='{ov.x}':y='{ov.y}':eof_action=pass:format=auto[bv{k}]")
        label = f"bv{k}"
    return args, chains, label


def render_segments(
    render_dir: str | os.PathLike[str],
    edl: Any,
    manifest: Mapping[str, Any],
    *,
    settings: Mapping[str, Any] | None = None,
    encoders: Sequence[str] | None = None,
    detector: Any = None,
    cache: bool | None = None,
    heads: Mapping[int, Sequence[Any]] | None = None,
    audio_plan: Mapping[str, Any] | None = None,
) -> RenderedSegments:
    """EDL의 모든 구간을 `render_dir/seg_<n>.mp4`(n은 1부터)로 렌더하고 경로 목록을 돌려준다.

    `cache`(None이면 설정 `[render] cache`)면 열쇠가 같은 구간은 다시 만들지 않는다. 돌려주는 목록의 `reused`가
    그대로 다시 쓴 구간 수다. 설정 `[render] match_color`(기본 켬)면 촬영일별 색·밝기 맞추기 보정값(`match_colors`)을
    구간에 넘기고, 보정한 구간 수를 `colored`에 남긴다. `heads`(구간 번호 0부터 → 말풍선 머리 칸,
    `bubble_speakers.resolve`)가 있으면 그 구간의 말풍선 자리에 쓴다. `audio_plan`(없으면 `render_dir` 위의
    `audio_plan.json`을 읽는다)에서 BGM이 없는 2배 이상 배속 구간(`plan_fast_audio`)은 원본 소리를 같은 배속으로
    남긴다."""
    from .edl import as_edl, overlap_in

    edl = as_edl(edl)
    clips = {c["id"]: c for c in manifest.get("clips", [])}
    render_dir = Path(render_dir)
    keep_audio = plan_fast_audio(audio_plan if audio_plan is not None else _workspace_audio_plan(render_dir))
    use_cache = cache_enabled(settings, cache)
    stats: dict[str, int] = {"reused": 0}
    outs = RenderedSegments()
    labels = date_labels(edl.segments, clips)
    ages = age_lines(edl.segments, clips)
    xfade = float(((settings or {}).get("edit") or {}).get("transition_s", 0.75))
    places = [s.place for s in edl.segments]
    durs = [s.out_at(s.src_out) for s in edl.segments]
    overlaps = [overlap_in(edl.segments, k, xfade) for k in range(len(edl.segments))]
    workers = parallel_segments(_encoders(settings, encoders))
    colors: list[dict[str, Any] | None] = (match_colors(render_dir, edl.segments, clips, workers)
                                           if match_color_enabled(settings)
                                           else [None] * len(edl.segments))

    def _render_one(i: int) -> Path:
        seg = edl.segments[i]
        fade_in, fade_out = place_fades(i, places, durs, overlaps)
        clip = clips.get(seg.clip)
        if clip is None:
            raise RenderError(f"구간 {seg.id}: manifest에 없는 clip {seg.clip}")
        out = render_dir / f"seg_{i + 1}.mp4"
        render_segment(seg, clip["path"], out, settings=settings, first=(i == 0),
                       work_dir=render_dir / "tmp" / f"seg_{i + 1}", has_audio=clip.get("has_audio"), encoders=encoders,
                       detector=detector, place_fade=(i == 0 or edl.segments[i - 1].place != seg.place),
                       place_fade_in=fade_in, place_fade_out=fade_out,
                       prev_dday=(edl.segments[i - 1].dday if i > 0 else None), date_label=labels[i], age_line=ages[i],
                       cache=use_cache, stats=stats, heads=(heads or {}).get(i), fast_audio=seg.id in keep_audio,
                       src_size=fit.clip_display_size(clip), hdr=bool(clip.get("hdr")), overlap_in=overlaps[i],
                       color=colors[i], submit=lambda job: jobs.append(pool.submit(job)))
        return out

    jobs: list[Future[None]] = []
    pool = ThreadPoolExecutor(workers)
    try:
        outs += [_render_one(i) for i in range(len(edl.segments))]
        for job in as_completed(jobs):
            job.result()
    finally:
        pool.shutdown(cancel_futures=True)  # 하나가 실패하면 기다리던 구간은 시작하지 않는다
    outs.reused = stats["reused"]
    outs.colored = sum(1 for c in colors if c)
    return outs


class RenderedSegments(list):
    """`render_segments` 결과: 구간 파일 경로 목록과 캐시에서 그대로 다시 쓴 수(`reused`)."""

    reused: int = 0
    colored: int = 0  # 색·밝기 맞추기로 보정한 구간 수

    @property
    def note(self) -> str:
        return cache_note(len(self), self.reused)

    @property
    def color_note(self) -> str:
        return f"색·밝기 맞춤: 구간 {len(self)}개 중 {self.colored}개 보정"


def age_lines(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]]) -> list[str | None]:
    """구간마다 D-Day 아래 개월·일 글(`20개월 18일`, 생일 날짜 당일은 `만 20개월`) 또는 None(어른 구간, 촬영일 없음).

    출생일은 그 구간 clip의 촬영일(manifest `date`)과 D+N에서 거꾸로 구한다(D+1이 출생일 당일).
    """
    import datetime as _dt

    from .ingest import age_text

    out: list[str | None] = []
    for seg in segments:
        text = None
        day = (clips.get(seg.clip) or {}).get("date") if seg.dday is not None else None
        if day:
            try:
                d = _dt.date.fromisoformat(str(day).strip()[:10])
                text = age_text(d - _dt.timedelta(days=int(seg.dday) - 1), d)
            except ValueError:
                text = None
        out.append(text)
    return out


def date_labels(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]]) -> list[str | None]:
    """구간마다 날짜 꼬리표 글(`11.23 월요일`) 또는 None.

    D-Day가 있는 구간(아이 구간) 중 영상의 첫 아이 구간과, 앞의 마지막 아이 구간과 D-Day가 다른(날이 바뀐) 구간에만
    준다. 사이에 어른 구간이 끼어도 아이 구간끼리 비교한다. 글은 그 구간 clip의 촬영일(manifest `date`, 설정 시간대)이고
    촬영일이 없으면 None.
    """
    out: list[str | None] = []
    last: int | None = None
    for seg in segments:
        label = None
        if seg.dday is not None:
            if last is None or last != seg.dday:
                day = (clips.get(seg.clip) or {}).get("date")
                label = graphics.date_label_text(day) if day else None
            last = seg.dday
        out.append(label)
    return out


# ==== 합치기·최종 인코딩 ====
GROUP_SIZE = 10  # 한 번의 ffmpeg 합치기에 넣는 조각 수(4K 메모리 때문에 단계적으로 합친다)
MAX_GROUP_SIZE = 16  # 구간이 많을 때 묶음 하나에 넣는 최대 조각 수


def group_size_for(count: int) -> int:
    """묶음 단계가 한 번으로 끝나는 묶음 크기. 구간이 100개를 조금 넘을 때 영상 전체를 한 번 더 압축하지 않게
    묶음을 `MAX_GROUP_SIZE`까지 키운다(그래도 안 되면 `GROUP_SIZE`로 두 번 묶는다)."""
    need = max(GROUP_SIZE, math.ceil(count / GROUP_SIZE))
    return need if need <= MAX_GROUP_SIZE else GROUP_SIZE


CONCAT_AUDIO_FADE_S = 0.008  # 겹침 없이 이을 때(하드컷·none) 딸깍 소리를 막는 짧은 페이드. 이어지는 BGM이 끊겨 들리지 않게 짧게
FINAL_TIMEOUT_S = 6 * 3600


@dataclass
class Piece:
    """합칠 조각 하나. `overlap_s`는 앞 조각과의 겹침(crossfade·slide) 길이(0이면 바로 이음),
    `fade_in_s`는 검은 화면에서 페이드인하는 길이. 영상·소리는 `duration_s`로 맞춘다(모자라면 늘림)."""

    video: Path
    duration_s: float
    audio: Path | None = None  # None이면 video 파일의 소리
    overlap_s: float = 0.0
    fade_in_s: float = 0.0
    name: str = ""
    key: str | None = None  # 구간·묶음 파일의 내용 열쇠. None이면 이 조각이 든 묶음은 캐시하지 않는다
    audio_key: str | None = None  # `audio` 믹스의 열쇠(`mix_key`). 없으면 묶음 열쇠에 `audio` 파일 내용 해시를 쓴다
    # 앞 조각과 겹칠 때의 ffmpeg xfade 전환 이름(날 경계 slide는 `slideleft`). 소리는 언제나
    # acrossfade(qsin)
    transition: str = DEFAULT_XFADE


@dataclass
class JoinGraph:
    input_args: list[str]
    filter_complex: str
    video_label: str
    audio_label: str
    duration_s: float


@dataclass
class FinalResult:
    path: Path
    subs: Path
    duration_s: float  # 계획 길이(인트로+구간들+아웃트로 − 겹침)
    encoder: str
    loudness: dict[str, Any]
    segment_starts: list[float]  # 최종 영상에서 각 구간이 시작하는 초
    stages: int  # 구간 단계 합치기 횟수(0이면 최종에서 한 번에)
    bubbles_total: int = 0  # EDL의 말풍선 수
    bubbles_dropped: int = 0  # 그중 완성본에 얹지 못한 수(이유는 계획 파일 `dropped`)
    segments_total: int = 0  # 구간 수
    segments_reused: int = 0  # 그중 캐시에서 그대로 다시 쓴 구간 수
    stages_total: int = 0  # 단계 합치기 묶음 파일 수
    stages_reused: int = 0  # 그중 캐시에서 그대로 다시 쓴 묶음 수
    bgm_track: Path | None = None  # 섞은 BGM 한 트랙(`tmp/bgm_track.wav`), BGM이 없으면 None
    duck_spans: list[tuple[float, float]] = field(default_factory=list)  # BGM을 줄인 본문 말소리 구간(본문 시각)
    duck_warnings: list[str] = field(default_factory=list)  # 말소리 구간을 몰라 덕킹하지 않은 clip
    intro_warnings: list[str] = field(default_factory=list)  # 작가 인트로 장면을 쓰지 못해 대신 고른 경고(`intro_warnings`)
    audio_check: dict[str, Any] = field(default_factory=dict)  # 완성본 소리 검사(`final_audio_check`)

    @property
    def cache_note(self) -> str:
        """렌더 결과 요약: "구간 N개 중 M개 다시 씀"(묶음이 있으면 묶음 수도 붙인다)."""
        text = cache_note(self.segments_total, self.segments_reused)
        if self.stages_total:
            text += f", 묶음 {self.stages_total}개 중 {self.stages_reused}개 다시 씀"
        return text

    @property
    def bubble_note(self) -> str:
        """렌더 결과 요약: "말풍선 N개 중 M개 빠짐"."""
        return bubble_note(self.bubbles_total, self.bubbles_dropped)


def timeline(pieces: Sequence[Piece]) -> tuple[list[float], float]:
    """조각마다 시작 초와 전체 길이(겹침을 뺀 값)."""
    starts: list[float] = []
    t = 0.0
    for i, p in enumerate(pieces):
        if i > 0:
            t -= p.overlap_s
        starts.append(t)
        t += p.duration_s
    return starts, t


def build_join_graph(pieces: Sequence[Piece], *, width: int, height: int, fps: float,
                     pix: str = "yuv420p") -> JoinGraph:
    """조각들을 xfade/acrossfade(겹침) 또는 concat(겹침 없음)으로 잇는 그래프(순수 함수)."""
    if not pieces:
        raise RenderError("합칠 조각이 없음")
    for i, p in enumerate(pieces):
        if p.duration_s <= 0:
            raise RenderError(f"조각 {p.name or i}: 길이가 0 이하")
        if i > 0 and p.overlap_s > 0 and (p.overlap_s >= p.duration_s or p.overlap_s >= pieces[i - 1].duration_s):
            raise RenderError(f"조각 {p.name or i}: 겹침 {p.overlap_s}초가 조각보다 김")
    args: list[str] = []
    chains: list[str] = []
    idx = 0
    vlabels: list[str] = []
    alabels: list[str] = []
    for i, p in enumerate(pieces):
        args += ["-i", str(p.video)]
        vin = idx
        idx += 1
        if p.audio is not None:
            args += ["-i", str(p.audio)]
            ain = idx
            idx += 1
        else:
            ain = vin
        d = _num(p.duration_s)
        v = (f"[{vin}:v]{fit.pad_filter(width, height)},setsar=1,fps={rate_str(fps)},format={pix},{BT709},"
             f"setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={d},trim=duration={d},"
             f"setpts=PTS-STARTPTS,settb=AVTB")
        a = (f"[{ain}:a]aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:"
             f"channel_layouts=stereo,asetpts=PTS-STARTPTS,apad,atrim=0:{d},asetpts=PTS-STARTPTS")
        if p.fade_in_s > 0:
            v += f",fade=t=in:st=0:d={_num(p.fade_in_s)}"
            a += f",afade=t=in:st=0:d={_num(p.fade_in_s)}"
        elif i > 0 and p.overlap_s <= 0:
            a += f",afade=t=in:st=0:d={_num(CONCAT_AUDIO_FADE_S)}"
        if i + 1 < len(pieces) and pieces[i + 1].overlap_s <= 0:
            a += (f",afade=t=out:st={_num(max(0.0, p.duration_s - CONCAT_AUDIO_FADE_S))}"
                  f":d={_num(CONCAT_AUDIO_FADE_S)}")
        chains.append(f"{v}[pv{i}]")
        chains.append(f"{a}[pa{i}]")
        vlabels.append(f"pv{i}")
        alabels.append(f"pa{i}")

    cur_v, cur_a = vlabels[0], alabels[0]
    acc = pieces[0].duration_s
    for i in range(1, len(pieces)):
        p = pieces[i]
        nv, na = f"jv{i}", f"ja{i}"
        if p.overlap_s > 0:
            chains.append(f"[{cur_v}][{vlabels[i]}]xfade=transition={p.transition or DEFAULT_XFADE}:"
                          f"duration={_num(p.overlap_s)}:offset={_num(acc - p.overlap_s)}[{nv}]")
            chains.append(f"[{cur_a}][{alabels[i]}]acrossfade=d={_num(p.overlap_s)}:c1={XFADE_CURVE}:"
                          f"c2={XFADE_CURVE}[{na}]")
            acc += p.duration_s - p.overlap_s
        else:
            chains.append(f"[{cur_v}][{vlabels[i]}]concat=n=2:v=1:a=0[{nv}]")
            chains.append(f"[{cur_a}][{alabels[i]}]concat=n=2:v=0:a=1[{na}]")
            acc += p.duration_s
        cur_v, cur_a = nv, na
    return JoinGraph(input_args=args, filter_complex=";".join(chains), video_label=cur_v, audio_label=cur_a,
                     duration_s=acc)


def merge_pieces(pieces: Sequence[Piece], out_path: str | os.PathLike[str], *, width: int, height: int,
                 fps: float, encoders: Sequence[str] | None = None, video_filter: str | None = None,
                 timeout: float | None = None, top_overlays: Sequence[Overlay] = (), depth: int = 8,
                 tier: str = "final", audio_bed: tuple[Any, ...] | None = None) -> str:
    """조각들을 한 파일로 합쳐 인코딩한다. `video_filter`는 합친 영상 끝에 거는 필터(자막 등),
    `top_overlays`(최종 시각)는 그 위 맨 위 층(말풍선). `audio_bed`(`(wav, 시작 초[, 말소리 구간])`)는 합친 소리 위에
    섞는 BGM 트랙과 덕킹할 말소리 구간(트랙 시각, `bgm_bed_chains`)."""
    g = build_join_graph(pieces, width=width, height=height, fps=fps, pix=pix_fmt(depth))
    fc, vlabel, alabel = g.filter_complex, g.video_label, g.audio_label
    if video_filter:
        fc += f";[{vlabel}]{video_filter}[vfinal]"
        vlabel = "vfinal"
    extra: list[str] = []
    if top_overlays:
        extra, chains, vlabel = overlay_chain(top_overlays, g.input_args.count("-i"), vlabel, fps)
        fc += ";" + ";".join(chains)
    if audio_bed is not None:
        idx = [*g.input_args, *extra].count("-i")
        extra = [*extra, "-i", str(audio_bed[0])]
        spans = audio_bed[2] if len(audio_bed) > 2 else ()
        chains, alabel = bgm_bed_chains(alabel, idx, audio_bed[1], g.duration_s, spans)
        fc += ";" + ";".join(chains)
    out = Path(out_path)
    base = [*g.input_args, *extra, "-filter_complex", fc, "-map", f"[{vlabel}]", "-map", f"[{alabel}]",
            "-r", rate_str(fps)]
    tail = [*merge_audio_args(out), "-t", _num(g.duration_s), "-movflags", "+faststart", str(out)]
    return _encode_with(base, tail, out, _encoders(None, encoders), "합치기", timeout, depth=depth, tier=tier,
                        size=(width, height))


def merge_audio_args(out: str | os.PathLike[str]) -> list[str]:
    """합친 파일의 소리 인자: 중간 파일(mov·mkv)은 PCM(`PCM_AUDIO_ARGS`), 그 밖(mp4)은 AAC."""
    return list(PCM_AUDIO_ARGS if Path(out).suffix.lower() in PCM_EXTS else AUDIO_ARGS)


def bgm_bed_chains(audio_label: str, input_index: int, start_s: float, total_s: float,
                   speech_spans: Sequence[Sequence[float]] = ()) -> tuple[list[str], str]:
    """합친 소리(`audio_label`) 위에 BGM 트랙(입력 `input_index`)을 `start_s`초(인트로 뒤 본문 시작)부터 섞는 필터들.

    덕킹: 사이드체인 압축 대신 `speech_spans`(트랙 시각 = 본문 시각의 말소리 구간,
    `body_speech_spans`)로 만든 이득 곡선(`audio_mix.duck_filter`)을 트랙을 본문 시작으로 미루기 전에 건다.
    말소리 구간이 없으면 덕킹하지 않는다. 돌려주는 값: (필터 목록, 섞은 소리 라벨)."""
    from . import audio_mix

    fmt = f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts=stereo"
    delay = int(round(max(0.0, start_s) * 1000))
    bed = f"[{input_index}:a]{fmt},asetpts=N/SR/TB"
    duck = audio_mix.duck_filter(speech_spans)
    if duck:
        bed += f",{duck}"
    if delay > 0:
        bed += f",adelay={delay}:all=1,asetpts=N/SR/TB"
    bed += f",apad=whole_dur={_num(total_s)},atrim=0:{_num(total_s)}[bed]"
    return [bed, f"[{audio_label}][bed]amix=inputs=2:duration=first:normalize=0:dropout_transition=0[abed]"], "abed"


DUCK_UNKNOWN_WARNING = "말소리 구간을 몰라 BGM 덕킹을 하지 않음"


def body_speech_spans(segments: Sequence[Segment], starts: Sequence[float],
                      spans_of: Callable[[str], Sequence[Sequence[float]] | None]) -> tuple[list[tuple[float, float]],
                                                                                         list[str]]:
    """구간마다 원본 말소리 구간(`spans_of(clip)`, 원본 초)을 구간 범위로 자르고 구간 출력 시각(`Segment.out_at`,
    배속 반영)으로 바꿔 `starts`(구간 시작, 본문 시각)만큼 옮긴 본문 말소리 구간들과 경고.

    원본 소리를 빼는 구간(배속 `MAX_ATEMPO_SPEED` 이상, 속도 램프)은 말소리가 없다. `spans_of`가 None을 주는
    clip(말소리 구간을 모름)은 덕킹하지 않고 clip마다 경고 한 줄을 남긴다."""
    out: list[tuple[float, float]] = []
    warnings: list[str] = []
    cache: dict[str, Sequence[Sequence[float]] | None] = {}
    for seg, t0 in zip(segments, starts):
        if float(seg.speed) >= MAX_ATEMPO_SPEED - 1e-9 or seg.has_ramp:
            continue
        if seg.clip not in cache:
            cache[seg.clip] = spans_of(seg.clip)
            if cache[seg.clip] is None:
                warnings.append(f"{seg.clip}: {DUCK_UNKNOWN_WARNING}")
        spans = cache[seg.clip]
        if not spans:
            continue
        a, b = float(seg.src_in), float(seg.src_out)
        for s, e in spans:
            s, e = max(a, float(s)), min(b, float(e))
            if e <= s:
                continue
            out.append((round(t0 + seg.out_at(s), 3), round(t0 + seg.out_at(e), 3)))
    return sorted(out), warnings


def merge_in_stages(pieces: Sequence[Piece], work_dir: str | os.PathLike[str], *, width: int, height: int,
                    fps: float, encoders: Sequence[str] | None = None, group_size: int = GROUP_SIZE,
                    timeout: float | None = None, depth: int = 8, cache: bool = False,
                    stats: dict[str, int] | None = None) -> tuple[list[Piece], int]:
    """조각이 `group_size`보다 많으면 `group_size`개씩 묶어 중간 파일(`stageK_M.mov`, 소리는 PCM)로 합치기를 되풀이한다.

    묶음 첫 조각의 겹침·전환 이름은 묶음 파일이 이어받고, 페이드인은 묶음 안에서 이미 입혀진다.
    `cache`면 묶음 파일 옆 열쇠(구성 조각의 열쇠·겹침·페이드·길이·소리 믹스 파일 해시, 크기·인코더)가 같고 길이가
    맞는 묶음은 다시 만들지 않는다(조각 하나라도 열쇠가 없으면 언제나 만든다). `stats`에 `stages`(만든·다시 쓴
    묶음 수)와 `stages_reused`를 더한다. 돌려주는 값: (남은 조각들, 단계 수).
    """
    if group_size < 2:
        raise RenderError("group_size는 2 이상")
    encoders = _encoders(None, encoders)
    work = Path(work_dir)
    cur = list(pieces)
    stage = 0
    while len(cur) > group_size:
        stage += 1
        nxt: list[Piece] = []
        for k in range(0, len(cur), group_size):
            chunk = cur[k:k + group_size]
            if len(chunk) == 1:
                nxt.append(chunk[0])
                continue
            out = work / f"stage{stage}_{k // group_size + 1}{PCM_EXT}"
            out.with_suffix(".mp4").unlink(missing_ok=True)  # 예전(AAC를 담은 mp4) 묶음 파일
            inner = [Piece(video=p.video, duration_s=p.duration_s, audio=p.audio,
                           overlap_s=(p.overlap_s if j else 0.0), fade_in_s=p.fade_in_s, name=p.name, key=p.key,
                           audio_key=p.audio_key, transition=p.transition)
                     for j, p in enumerate(chunk)]
            _, total = timeline(inner)
            parts = stage_key_parts(inner, width=width, height=height, fps=fps, encoders=encoders, depth=depth)
            key = content_key(parts) if parts is not None else None
            if stats is not None:
                stats["stages"] = stats.get("stages", 0) + 1
            if cache and key is not None and cache_hit(out, key, total):
                if stats is not None:
                    stats["stages_reused"] = stats.get("stages_reused", 0) + 1
            else:
                drop_key(out)
                merge_pieces(inner, out, width=width, height=height, fps=fps, encoders=encoders, timeout=timeout,
                             depth=depth, tier="mid")
                if key is not None and parts is not None:
                    write_key(out, key, parts)
            nxt.append(Piece(video=out, duration_s=total, overlap_s=chunk[0].overlap_s, name=out.stem, key=key,
                             transition=chunk[0].transition))
        cur = nxt
    return cur, stage


def stage_key_parts(pieces: Sequence[Piece], *, width: int, height: int, fps: float, encoders: Sequence[str],
                    depth: int) -> dict[str, Any] | None:
    """묶음 파일의 열쇠 재료: 조각마다 열쇠·겹침·페이드인·길이·소리 믹스 해시(`audio_key`, 없으면 믹스 파일
    내용 해시), 전환 이름(기본 `fade`가 아니고 겹칠 때만 넣어 예전 열쇠를 유지한다). 열쇠 없는 조각이 있으면 None."""
    rows = []
    for j, p in enumerate(pieces):
        if not p.key:
            return None
        audio = None
        if p.audio is not None:
            audio = p.audio_key or file_hash(p.audio)
        row = {"key": p.key, "overlap_s": round(p.overlap_s, 4), "fade_in_s": round(p.fade_in_s, 4),
               "duration_s": round(p.duration_s, 4), "audio": audio}
        if j and p.overlap_s > 0 and (p.transition or DEFAULT_XFADE) != DEFAULT_XFADE:
            row["transition"] = p.transition
        rows.append(row)
    return {"pieces": rows, "size": [width, height], "fps": fps, "encoders": list(encoders), "depth": int(depth)}


def _repo_path(p: str | os.PathLike[str]) -> Path:
    from .config import ASSETS_DIR

    path = Path(p)
    return path if path.is_absolute() else ASSETS_DIR.parent / path


INTRO_CLIP_LEAD_S = 2.0  # 작가가 고른 인트로 순간보다 이만큼 앞에서 액자 재생을 시작한다
OUTRO_CLIP_LEAD_S = 3.0  # 아웃트로 장면의 순간보다 이만큼 앞에서 재생을 시작한다(액자 셋이 다 나온 뒤 순간이 보이게)


def intro_choice(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]],
                 moment: Mapping[str, Any] | None = None) -> tuple[tuple[Path, float, float] | None, str]:
    """인트로 액자 장면(`intro_clip`)과 고른 경로 `moment`(작가 인트로 장면)·`fallback`(대신 고름)·`none`(고를 구간 없음).

    완성본에 들어간 가림 없는 구간 안에서만 고른다(뺀 장면·가린 장면이 인트로에 나오지 않게). 작가의
    `intro_moment`(`{clip, t}`)가 그런 구간 안이면 그 순간 `INTRO_CLIP_LEAD_S`초 앞부터, 아니면 1배속 아이 구간
    (D-Day 있음, 없으면 아무 구간) 중 점수가 가장 높고 긴 구간의 가운데를 쓴다. 길이는 카드 길이까지이고 구간
    끝을 넘지 않는다. 원본 파일이 있는 구간만 본다."""
    card = intro_mod.INTRO_S

    def usable(seg: Segment) -> bool:
        path = (clips.get(seg.clip) or {}).get("path")
        return not seg.covers and bool(path) and Path(str(path)).is_file()

    def window(seg: Segment, start: float) -> tuple[Path, float, float]:
        start = max(float(seg.src_in), min(start, float(seg.src_out) - card))
        return Path(str(clips[seg.clip]["path"])), round(start, 3), round(min(card, float(seg.src_out) - start), 3)

    pool = [s for s in segments if usable(s)]
    if moment and moment.get("clip") is not None:
        t = float(moment.get("t", -1))
        for seg in pool:
            if seg.clip == moment["clip"] and seg.src_in - 1e-6 <= t <= seg.src_out + 1e-6:
                return window(seg, t - INTRO_CLIP_LEAD_S), "moment"
    plain = [s for s in pool if s.dday is not None and abs(s.speed - 1.0) < 1e-9 and not s.has_ramp]
    pick = plain or pool
    if not pick:
        return None, "none"
    best = max(pick, key=lambda s: (s.score or 0, s.src_out - s.src_in))
    return window(best, (best.src_in + best.src_out) / 2 - card / 2), "fallback"


def intro_clip(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]],
               moment: Mapping[str, Any] | None = None) -> tuple[Path, float, float] | None:
    """인트로 액자에 소리 없이 재생할 `(원본 경로, 시작 초, 길이 초)` 또는 None(고르는 법은 `intro_choice`)."""
    return intro_choice(segments, clips, moment)[0]


def outro_clips(segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]], scenes: Any,
                intro: tuple[Path, float, float] | None = None, card_s: float = intro_mod.OUTRO_S,
                count: int = intro_mod.OUTRO_FRAMES) -> list[tuple[Path, float, float]]:
    """아웃트로 액자들에 소리 없이 재생할 `(원본 경로, 시작 초, 길이 초)`를 촬영 순으로 `count`개까지.

    완성본에 든 1배속·가림 없는 아이 구간(D-Day 있음) 안에서만 고른다. 프리뷰어 창(`scenes.json`) 가운데 아이가
    주인공인 창을 점수·웃음 순으로 보고, 재생할 범위가 목욕·탈의나 제외 판정 창과 겹치면 뺀다. 날마다 하나씩 먼저
    고르고, 모자라면 같은 날의 다른 원본으로 채운다. 인트로 액자에 쓴 원본(`intro`)은 쓰지 않는다. 카드 길이를
    채우지 못하는 장면(액자가 멈춘다)은 맨 나중에 보고, 재생할 범위가 친구와 붙어 있는 창(`friends_close`)과 겹치는
    장면은 그 앞에 본다(작은 액자에서 친구가 더 크게 나오거나 아이가 가려진다). 점수와 웃음이 같으면
    엄마·아빠 없이(`people`이 빔) 아이만 나오는 창이 먼저다."""
    from .stages.plan import bath_overlap, bath_windows, is_child, is_excluded, scene_rows

    rows = list(scene_rows(scenes or {}))
    bad = bath_windows(rows)
    for w in rows:
        if is_excluded(w):
            bad.setdefault(str(w["clip"]), []).append((float(w["start"]), float(w["end"])))
    friends: dict[str, list[tuple[float, float]]] = {}
    for w in rows:
        if w.get("friends_close"):
            friends.setdefault(str(w["clip"]), []).append((float(w["start"]), float(w["end"])))
    skip = None if intro is None else Path(intro[0])
    order = {s.id: i for i, s in enumerate(segments)}
    found: list[tuple[tuple[float, ...], str, str, tuple[Path, float, float]]] = []
    for seg in segments:
        path = Path(str((clips.get(seg.clip) or {}).get("path") or ""))
        if (seg.covers or seg.dday is None or seg.has_ramp or abs(seg.speed - 1.0) > 1e-9
                or not path.is_file() or path == skip):
            continue
        lo, hi = float(seg.src_in), float(seg.src_out)
        day = str(clips[seg.clip].get("date") or seg.dday)
        for w in rows:
            if str(w["clip"]) != seg.clip or not is_child(w) or w.get("transit"):
                continue
            a = max(lo, float(w["start"]) + float(w.get("dead_head_s") or 0))
            b = min(hi, float(w["end"]) - float(w.get("dead_tail_s") or 0))
            if b - a < 1.0:
                continue
            times = [float(m["t"]) for m in w.get("moments") or [] if m.get("t") is not None and a <= float(m["t"]) <= b]
            start = max(lo, min((times[0] if times else (a + b) / 2) - OUTRO_CLIP_LEAD_S, hi - card_s))
            dur = min(card_s, hi - start)
            if bath_overlap(bad, seg.clip, start, start + dur):
                continue
            alone = not bath_overlap(friends, seg.clip, start, start + dur)
            rank = (float(dur >= card_s - 0.05), float(alone), float(w.get("highlight") or 0), float(bool(w.get("laughter"))),
                    float(not w.get("people")), b - a)
            found.append((rank, day, seg.clip, (path, round(start, 3), round(dur, 3))))
    found.sort(key=lambda f: f[0], reverse=True)
    picked: list[tuple[tuple[float, ...], str, str, tuple[Path, float, float]]] = []
    for new_day in (True, False):
        for f in found:
            if len(picked) < count and f[2] not in {p[2] for p in picked} \
                    and not (new_day and f[1] in {p[1] for p in picked}):
                picked.append(f)
    first = {s.clip: order[s.id] for s in reversed(segments)}
    return [f[3] for f in sorted(picked, key=lambda f: first[f[2]])]


def intro_warnings(moment: Mapping[str, Any] | None, via: str) -> list[str]:
    """작가 인트로 장면(`moment`)이 있는데 렌더가 그 장면을 쓰지 못했으면(`via`가 `moment`가 아님) 경고 한 줄."""
    if not isinstance(moment, Mapping) or moment.get("clip") is None or via == "moment":
        return []
    where = f"{moment['clip']} {moment.get('t')}초"
    tail = "대신 고름" if via == "fallback" else "인트로 장면 없이 만듦"
    return [f"{INTRO_FALLBACK_WARNING}({where}, {tail})"]


def _week_file(render_dir: Path, name: str) -> dict[str, Any]:
    """작업 폴더(`render_dir`의 위)의 JSON 파일. 없거나 읽을 수 없으면 빈 dict."""
    import json

    try:
        data = json.loads((Path(render_dir).parent / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dict(data) if isinstance(data, Mapping) else {}


def _manifest_week(render_dir: Path) -> dict[str, Any]:
    """작업 폴더(`render_dir`의 위)의 manifest 주 정보. 없거나 읽을 수 없으면 빈 dict."""
    week = _week_file(render_dir, "manifest.json").get("week")
    return dict(week) if isinstance(week, Mapping) else {}


def _filter_path(p: str | os.PathLike[str]) -> str:
    """필터 옵션 값으로 쓸 경로(Windows 드라이브 콜론·따옴표 이스케이프)."""
    s = str(Path(p).resolve()).replace("\\", "/").replace("'", "\\'").replace(":", "\\:")
    return "'" + s + "'"


def subtitles_filter(ass_path: str | os.PathLike[str], fonts: str | os.PathLike[str] | None = None) -> str:
    """ASS 자막을 입히는 `subtitles` 필터(글꼴 폴더 지정)."""
    f = "subtitles=filename=" + _filter_path(ass_path)
    if fonts:
        f += ":fontsdir=" + _filter_path(fonts)
    return f


def _final_encoders(settings: Mapping[str, Any] | None, encoders: Sequence[str] | None) -> list[str]:
    if encoders is not None:
        return list(encoders)
    return list(default_final_encoders(settings))


def _plan_entries(audio_plan: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    return {str(e.get("segment")): e for e in ((audio_plan or {}).get("segments") or [])}


def render_final(
    render_dir: str | os.PathLike[str],
    edl: Any,
    segment_files: Sequence[str | os.PathLike[str]],
    *,
    audio_plan: Mapping[str, Any] | None = None,
    settings: Mapping[str, Any] | None = None,
    encoders: Sequence[str] | None = None,
    final_encoders: Sequence[str] | None = None,
    group_size: int | None = None,
    timeout: float | None = FINAL_TIMEOUT_S,
    week: Mapping[str, Any] | None = None,
    final_path: str | os.PathLike[str] | None = None,
    cache: bool | None = None,
    speech_spans: Callable[[str], Sequence[Sequence[float]] | None] | None = None,
) -> FinalResult:
    """구간 파일들을 인트로·아웃트로와 이어 `render_dir/final.mp4`를 만든다.

    1. `audio_plan`의 구간 항목대로 구간 소리(현장음·효과음, BGM 없음)를 믹스(`audio_mix.mix_segment`)
       → `tmp/seg_<n>_mix.wav`
    2. 구간들을 EDL 전환(crossfade·slide는 `edl.overlap_in` 겹침, slide 그림은 slideleft, 하드컷·none은 바로
       이음)으로 `group_size`개씩(안 주면 `group_size_for`) 단계적으로 합침
       BGM은 구간별 `bgm` 계획을 본문 시간표에 놓아 본문 길이 한 트랙으로(`audio_mix.build_bgm_track`) → `tmp/bgm_track.wav`
    3. 인트로(끝이 검은 화면) → 첫 구간 0.4초 페이드인(겹침 없음) → … → 아웃트로 0.5초 crossfade,
       ASS 자막(`subs.ass`)을 입히고 그 위에 말풍선(`seg_<n>.bubbles.json`)을 얹어 최종 HEVC로 인코딩 → `assembled.mov`
       (소리는 PCM. 묶음 파일 `tmp/stageK_M.mov`도 PCM이라 여기까지 AAC로 압축하지 않는다).
       합친 소리 위에 BGM 트랙을 본문 시작부터 섞는다(`bgm_bed_chains`). 덕킹은 구간마다 원본 말소리 구간
       (`speech_spans(clip)`, 없으면 작업 폴더의 `speech_align.known_spans`)을 본문 시각으로 옮겨(`body_speech_spans`)
       만든 이득 곡선이다. 말소리 구간을 모르는 clip은 덕킹하지 않고 경고(`FinalResult.duck_warnings`,
       `render/bgm_duck.json`)를 남긴다.
    4. loudnorm 2패스(−14 LUFS, −1 dBTP)로 소리만 맞춰 `final.mp4`(영상 복사, 소리는 여기서 한 번만 AAC).
       `normalize`가 완성본의 소리 스트림이 AAC 하나이고 길이가 영상과 한 프레임 안인지 확인한다
       (`audio_mix.final_stream_check`, 어기면 AudioMixError. 결과는 `FinalResult.audio_check`)

    `week`는 manifest의 주 정보(`title`, `number`)로 만든 인트로에 쓴다. 없으면 `render_dir` 위의
    `manifest.json`을 읽는다. 인트로 액자 장면은 `intro_choice`로 고르고, 작가 인트로 장면(`story.json`의
    `intro_moment`)을 쓰지 못해 대신 골랐으면 경고(`FinalResult.intro_warnings`, `render/intro_pick.json`)를 남긴다.
    아웃트로 액자 장면은 `outro_clips`로 고른다(`render/outro_pick.json`).
    `final_path`를 주면 4의 결과를 그 경로에 쓴다(하네스는 주차 폴더의 완성본).
    `cache`(None이면 설정 `[render] cache`)면 2의 묶음 파일을 열쇠가 같을 때 다시 쓴다. `segment_files`가
    `render_segments`의 결과면 다시 쓴 구간 수를 결과에 옮긴다.
    """
    from . import audio_mix
    from .edl import FIRST_FADE_S, OUTRO_XFADE_S, XFADE_NAMES, as_edl, overlap_in

    edl = as_edl(edl)
    if not edl.segments:
        raise RenderError("EDL에 구간이 없음")
    if len(segment_files) != len(edl.segments):
        raise RenderError(f"구간 파일 수({len(segment_files)})가 EDL 구간 수({len(edl.segments)})와 다름")
    render_dir = Path(render_dir)
    work = render_dir / "tmp"
    width, height = graphics.output_size(settings)
    out_cfg = (settings or {}).get("output") or {}
    fps = float(out_cfg.get("fps", 30) or 30)
    xfade = float(((settings or {}).get("edit") or {}).get("transition_s", 0.75))
    target_lufs = float((audio_plan or {}).get("loudness_lufs")
                        or out_cfg.get("loudness_lufs", audio_mix.TARGET_LUFS))
    true_peak = float(out_cfg.get("true_peak_db", audio_mix.TRUE_PEAK_DB))
    entries = _plan_entries(audio_plan)

    # 1. 구간 조각과 소리 믹스
    body: list[Piece] = []
    for i, (seg, f) in enumerate(zip(edl.segments, segment_files)):
        f = Path(f)
        if not f.is_file():
            raise RenderError(f"구간 파일이 없음: {f}")
        dur = seg.out_at(seg.src_out)
        audio = None
        audio_key = None
        entry = entries.get(seg.id)
        if entry is not None:
            audio = audio_mix.mix_segment(f, entry, dur, work / f"{f.stem}_mix.wav")
            audio_key = mix_key(entry, dur)
        first = i == 0
        overlap = overlap_in(edl.segments, i, xfade)
        fade = FIRST_FADE_S if (first or seg.transition_in == "fade_black") else 0.0
        body.append(Piece(video=f, duration_s=dur, audio=audio, overlap_s=overlap, fade_in_s=fade, name=seg.id,
                          key=read_key(f), audio_key=audio_key,
                          transition=XFADE_NAMES.get(seg.transition_in, DEFAULT_XFADE)))

    # 계획 시간표(자막 시각): 인트로 → 구간들 → 아웃트로
    head: list[Piece] = []
    tail: list[Piece] = []
    intro_warns: list[str] = []
    clip: tuple[Path, float, float] | None = None
    manifest = _week_file(render_dir, "manifest.json")
    sources = {c["id"]: c for c in manifest.get("clips") or [] if "id" in c}
    card_settings = intro_mod.settings_for_edl(settings, edl)
    if edl.intro:
        wk = dict(week) if week is not None else _manifest_week(render_dir)
        moment = _week_file(render_dir, "story.json").get("intro_moment")
        clip, via = intro_choice(edl.segments, sources, moment)
        intro_warns = intro_warnings(moment, via)
        _write_intro_record(render_dir / INTRO_RECORD, moment, via, clip, intro_warns)
        intro = intro_mod.resolve_card("intro", card_settings, render_dir, title=str(wk.get("title") or ""),
                                       number=int(wk.get("number") or 0), week=wk, clip=clip)
        head.append(Piece(video=intro, duration_s=probe(intro).duration_s, name="intro"))
    if edl.outro:
        outro_s = intro_mod.card_duration(card_settings, "outro")
        photos: list[tuple[Path, float, float]] = []
        # 인사가 늦게 나오는 액자 배치는 긴 카드에서만 쓴다(예전 주차의 5초 카드는 인사만)
        if intro_mod.configured_file(card_settings, "outro") is None and outro_s > intro_mod.OLD_OUTRO_S + 0.05:
            photos = outro_clips(edl.segments, sources, _week_file(render_dir, "scenes.json"), clip, outro_s)
        _write_outro_record(render_dir / OUTRO_RECORD, photos)
        outro = intro_mod.resolve_card("outro", card_settings, render_dir, clips=photos)
        tail.append(Piece(video=outro, duration_s=probe(outro).duration_s, overlap_s=OUTRO_XFADE_S, name="outro"))
    starts, total = timeline([*head, *body, *tail])
    seg_starts = starts[len(head):len(head) + len(body)]

    # 구간이 화면에 있는 끝(다음 구간이 시작하는 시각): 자막·말풍선이 다음 장면으로 넘어가지 않게
    later = [*seg_starts[1:], *(starts[len(head) + len(body):] or [total])]
    seg_ends = [min(s + p.duration_s, nxt) for s, p, nxt in zip(seg_starts, body, later)]

    # 자막
    captions = [{"t": s0 + float(c.t), "text": c.text, "kind": c.kind, "until": s1, "dur": c.dur, "who": c.who}
                for s0, s1, seg in zip(seg_starts, seg_ends, edl.segments) for c in seg.captions]
    subs = graphics.write_ass(render_dir / "subs.ass", graphics.caption_events(captions, total), width, height)

    # 2. 구간 단계 합치기
    depth = bit_depth(settings)
    stage_stats: dict[str, int] = {"stages": 0, "stages_reused": 0}
    merged, stages = merge_in_stages(body, work, width=width, height=height, fps=fps,
                                     encoders=_encoders(settings, encoders),
                                     group_size=group_size or group_size_for(len(body)), timeout=timeout,
                                     depth=depth, cache=cache_enabled(settings, cache), stats=stage_stats)

    # BGM 한 트랙: 구간별 bgm 계획을 본문 시간표(첫 구간 시작이 0)에 놓아 본문 길이 wav 하나
    body_t0 = seg_starts[0]
    slots = [{"segment": seg.id, "start": s - body_t0, "duration": p.duration_s}
             for seg, s, p in zip(edl.segments, seg_starts, body)]
    bgm_track = audio_mix.build_bgm_track(audio_plan, slots, work / "bgm_track.wav",
                                          file_lufs=_bgm_loudness(render_dir), timeout=timeout)
    duck_spans: list[tuple[float, float]] = []
    duck_warnings: list[str] = []
    if bgm_track is None:
        (work / "bgm_track.wav").unlink(missing_ok=True)
        (render_dir / DUCK_RECORD).unlink(missing_ok=True)
    else:
        # 덕킹: 구간마다 원본 말소리 구간을 본문 시각으로 옮긴다(배속 2배 이상·램프 구간은 없음)
        duck_spans, duck_warnings = body_speech_spans(edl.segments, [s - body_t0 for s in seg_starts],
                                                      speech_spans or _speech_spans_of(render_dir))
        _write_duck_record(render_dir / DUCK_RECORD, duck_spans, duck_warnings)

    # 3. 인트로·아웃트로와 이어 최종 영상(자막 포함, HEVC), 합친 소리 위에 BGM 트랙(소리는 PCM 그대로)
    assembled = render_dir / f"assembled{PCM_EXT}"
    (render_dir / "assembled.mp4").unlink(missing_ok=True)  # 예전(AAC를 담은) 최종 합치기 파일
    bubbles = final_bubbles(segment_files, seg_starts, seg_ends, record=True)
    bubbles_total = sum(len(seg.bubbles) for seg in edl.segments)
    enc = merge_pieces([*head, *merged, *tail], assembled, width=width, height=height, fps=fps,
                       encoders=_final_encoders(settings, final_encoders),
                       video_filter=subtitles_filter(subs, graphics.fonts_dir()), timeout=timeout,
                       top_overlays=bubbles, depth=depth, tier="final",
                       audio_bed=None if bgm_track is None else (bgm_track, body_t0, duck_spans))

    # 4. 음량 맞춤(영상은 복사)
    final = Path(final_path) if final_path else render_dir / "final.mp4"
    final.parent.mkdir(parents=True, exist_ok=True)
    loud = audio_mix.normalize(assembled, final, target_lufs, true_peak, timeout=timeout)
    audio_check = dict(loud.get("audio_check") or {})  # 소리 AAC 하나·길이 한 프레임 안(어기면 normalize가 멈춤)
    return FinalResult(path=final, subs=subs, duration_s=round(total, 3), encoder=enc, loudness=loud,
                       segment_starts=[round(s, 3) for s in seg_starts], stages=stages,
                       bubbles_total=bubbles_total, bubbles_dropped=max(0, bubbles_total - len(bubbles)),
                       segments_total=len(segment_files), segments_reused=int(getattr(segment_files, "reused", 0)),
                       stages_total=stage_stats["stages"], stages_reused=stage_stats["stages_reused"],
                       bgm_track=bgm_track, duck_spans=duck_spans, duck_warnings=duck_warnings,
                       intro_warnings=intro_warns, audio_check=audio_check)


def final_audio_check(path: str | os.PathLike[str], fps: float | None = None) -> dict[str, Any]:
    """완성본의 소리 검사(`audio_mix.final_stream_check`): 소리 스트림이 AAC 하나이고 길이가 영상과 한 프레임 안인지."""
    from . import audio_mix

    return audio_mix.final_stream_check(path, fps)


DUCK_RECORD = "bgm_duck.json"  # render 폴더 안 덕킹 기록(본문 말소리 구간·경고)
INTRO_RECORD = "intro_pick.json"  # render 폴더 안 인트로 액자 장면 기록(작가 장면·고른 경로·경고)
OUTRO_RECORD = "outro_pick.json"  # render 폴더 안 아웃트로 액자 장면 기록
INTRO_FALLBACK_WARNING = "작가 인트로 장면이 완성본에 없어 대신 고름"


def _write_intro_record(path: Path, moment: Any, via: str, clip: tuple[Path, float, float] | None,
                        warnings: Sequence[str]) -> None:
    import json

    record = {"moment": dict(moment) if isinstance(moment, Mapping) else None, "via": via,
              "clip": None if clip is None else {"path": str(clip[0]), "start": clip[1], "duration": clip[2]},
              "warnings": list(warnings)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def _write_outro_record(path: Path, clips: Sequence[tuple[Path, float, float]]) -> None:
    import json

    record = {"clips": [{"path": str(p), "start": start, "duration": dur} for p, start, dur in clips]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def _speech_spans_of(render_dir: Path) -> Callable[[str], Sequence[Sequence[float]] | None]:
    """clip ID → 원본 말소리 구간(`speech_align.known_spans`, 모르면 None). 작업 폴더는 `render_dir`의 위."""
    from . import speech_align
    from .workspace import Workspace

    ws = Workspace(Path(render_dir).parent.parent)
    ws.root = Path(render_dir).parent  # 작업 폴더 이름이 달라도(시험 폴더) render 폴더 위를 쓴다
    return lambda clip: speech_align.known_spans(ws, clip)


def _write_duck_record(path: Path, spans: Sequence[Sequence[float]], warnings: Sequence[str]) -> None:
    import json

    from . import audio_mix

    record = {"duck_db": audio_mix.DUCK_DB, "attack_s": audio_mix.DUCK_ATTACK_S, "hold_s": audio_mix.DUCK_HOLD_S,
              "release_s": audio_mix.DUCK_RELEASE_S, "speech_spans": [list(s) for s in spans],
              "warnings": list(warnings)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def _bgm_loudness(render_dir: Path) -> Any:
    """곡 경로 → 통합 음량. 음향 단계가 남긴 작업 폴더의 기록(`bgm_loudness.json`)을 같이 쓴다(곡 끝에서 다음 곡으로
    넘어갈 때 이득 맞춤)."""
    from .stages import sound

    return sound.bgm_loudness_meter(Path(render_dir).parent / sound.BGM_LOUDNESS_FILE)

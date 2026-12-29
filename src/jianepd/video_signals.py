"""영상 신호(signals 단계의 영상 부분): 카메라 이동·움직임·흐림·밝기·장면 전환.

분석용 사본(`proxy/<clip>.mp4`, 없으면 만든다)을 `SAMPLE_FPS`(2fps)로 읽어 초마다 다음을 구한다.
- `motion`(0~1): Farneback 광학 흐름의 평균 속도. 화면 너비 대비 초당 이동 비율을 `MOTION_FULL`로 나눈다.
- `pan`(0~1): 화면 전체가 같은 방향으로 움직이는 정도. 흐름 벡터 평균의 크기 ÷ 벡터 크기 평균(방향 일치도)에
  속도 가중(`PAN_MIN_SPEED`보다 느리면 비례해서 줄임)을 곱한다. 흔들림이 아니라
  "일정 방향으로 계속 흐르는 화면"을 이동으로 본다.
- `blur`(0~1, 1이 흐림): 라플라시안 분산을 로그 척도로 `SHARP_VAR`에 맞춰 뒤집은 값.
- `brightness`(0~1): 회색조 평균 밝기 ÷ 255.
흐름은 표본 시각의 프레임과 바로 다음 프레임 사이에서 구해 초당 값으로 바꾼다(큰 이동에서도 안정적).

clip 전체로는 다음을 구한다.
- `scene_cuts: [초]`: PySceneDetect `ContentDetector`로 찾은 장면 전환 시각.
- `transit_candidates: [[시작, 끝]]`: `pan > PAN_THRESHOLD`인 초가 `TRANSIT_MIN_S`초 이상 이어진 구간(이동 후보).

결과는 `signals/<clip>.json`에 겹쳐 쓴다. 같은 파일의 오디오 항목(`loudness_lufs` 등, `utterances`,
`silences`)은 건드리지 않는다.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from . import proxy as proxy_mod
from .media import MediaError
from .workspace import Workspace

SAMPLE_FPS = 2  # 초당 표본 수
FLOW_WIDTH = 320  # 광학 흐름을 계산할 회색조 프레임 너비(높이는 비율대로)
MOTION_FULL = 0.25  # 화면 너비의 25%/초 이상 움직이면 motion = 1
PAN_MIN_SPEED = 0.03  # 화면 너비의 3%/초보다 느린 흐름은 pan을 비례해서 낮춘다(정지 화면의 잡음 억제)
MIN_FLOW_PX = 0.05  # 프레임 사이 평균 이동이 이 픽셀보다 작으면 흐름이 없는 것으로 본다
SHARP_VAR = 500.0  # 라플라시안 분산이 이 이상이면 blur = 0(선명)
PAN_THRESHOLD = 0.6  # 이 값을 넘는 pan을 "이동 중"으로 본다
TRANSIT_MIN_S = 3  # 이동 중인 초가 이만큼 이어지면 이동 후보
SCENE_THRESHOLD = 27.0  # ContentDetector 기본값
VIDEO_KEYS: tuple[str, ...] = ("motion", "pan", "blur", "brightness")

_FARNEBACK = dict(pyr_scale=0.5, levels=3, winsize=15, iterations=3, poly_n=5, poly_sigma=1.2, flags=0)


class VideoSignalError(RuntimeError):
    """영상 신호 단계 실패."""


def _clip01(x: float) -> float:
    return round(min(1.0, max(0.0, float(x))), 3)


# ---- 프레임 하나·두 장의 값 ----
def to_gray(frame: np.ndarray, width: int | None = None) -> np.ndarray:
    """BGR(또는 회색조) 프레임을 회색조로, `width`를 주면 그 너비로 줄인다."""
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if width and gray.shape[1] != width:
        h = max(1, round(gray.shape[0] * width / gray.shape[1]))
        gray = cv2.resize(gray, (width, h), interpolation=cv2.INTER_AREA)
    return gray


def blur_score(gray: np.ndarray) -> float:
    """라플라시안 분산으로 흐림 정도(0 선명 ~ 1 흐림)."""
    var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return _clip01(1.0 - math.log1p(var) / math.log1p(SHARP_VAR))


def brightness_score(gray: np.ndarray) -> float:
    return _clip01(float(gray.mean()) / 255.0)


# 색·밝기 맞추기(render의 구간 보정)가 재는 값. BT.709 계수, 0~1 값(Cb·Cr은 −0.5~0.5)
MIDTONE_LO, MIDTONE_HI = 0.1, 0.9  # 이 밝기 안의 화소만 "중간톤"으로 본다(검은 여백·하늘 날림 빼기)
GRAY_CHROMA = 0.06  # Cb·Cr 크기가 이보다 작은 중간톤 화소를 "회색에 가까운 화소"로 본다(색 틀어짐을 잰다)
MIN_MIDTONE_FRAC = 0.01  # 중간톤 화소가 이 비율보다 적으면 밝기를 재지 않는다
MIN_GRAY_FRAC = 0.005  # 회색에 가까운 화소가 이 비율보다 적으면 색을 재지 않는다


def color_values(frame: np.ndarray) -> dict[str, float | None] | None:
    """BGR 프레임 하나의 `{y, cb, cr}`: 중간톤 평균 밝기(Y)와 회색에 가까운 화소의 Cb·Cr 평균.

    중간톤이 너무 적으면 None, 회색에 가까운 화소가 적으면 `cb`·`cr`이 None."""
    rgb = frame[..., ::-1].astype(np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cb, cr = (b - y) / 1.8556, (r - y) / 1.5748
    mid = (y >= MIDTONE_LO) & (y <= MIDTONE_HI)
    n = y.size
    if mid.sum() < max(1, MIN_MIDTONE_FRAC * n):
        return None
    out: dict[str, float | None] = {"y": float(y[mid].mean()), "cb": None, "cr": None}
    gray = mid & (np.hypot(cb, cr) < GRAY_CHROMA)
    if gray.sum() >= max(1, MIN_GRAY_FRAC * n):
        out["cb"], out["cr"] = float(cb[gray].mean()), float(cr[gray].mean())
    return out


SCENE_CHANGE_SIZE = (64, 36)  # 화면 변화율을 잴 회색조 크기(너비, 높이)
SCENE_CHANGE_PIXEL_DIFF = 40  # 화소 밝기 차(0~255)가 이 값을 넘으면 "바뀐 화소"(설정 `[edit] scene_change_pixel_diff`)


def scene_change_ratio(frame_a: np.ndarray, frame_b: np.ndarray, pixel_diff: float = SCENE_CHANGE_PIXEL_DIFF) -> float:
    """두 프레임(BGR 또는 회색조 배열) 사이 화면 변화율(0~1).

    각각 64×36 회색조로 줄이고 3×3 가우시안 흐림을 건 뒤, 밝기 차가 `pixel_diff`를 넘는 화소의 비율이다.
    구간 경계의 디졸브 판정(`edl.boundary_kind`)이 `[edit] scene_change_ratio`와 비교한다."""
    def prep(frame: np.ndarray) -> np.ndarray:
        gray = to_gray(np.asarray(frame, dtype=np.uint8))
        gray = cv2.resize(gray, SCENE_CHANGE_SIZE, interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(gray, (3, 3), 0).astype(np.int16)

    diff = np.abs(prep(frame_a) - prep(frame_b))
    return round(float((diff > pixel_diff).mean()), 3)


def flow_scores(prev_gray: np.ndarray, next_gray: np.ndarray, dt: float) -> tuple[float, float]:
    """두 회색조 프레임(같은 크기, `dt`초 간격) 사이의 `(motion, pan)`."""
    flow = cv2.calcOpticalFlowFarneback(prev_gray, next_gray, None, **_FARNEBACK)
    fx, fy = flow[..., 0], flow[..., 1]
    mag = np.hypot(fx, fy)
    mean_mag = float(mag.mean())
    if mean_mag < MIN_FLOW_PX or dt <= 0:
        return 0.0, 0.0
    width = prev_gray.shape[1]
    speed = mean_mag / width / dt  # 화면 너비 대비 초당 이동
    coherence = math.hypot(float(fx.mean()), float(fy.mean())) / mean_mag
    motion = _clip01(speed / MOTION_FULL)
    pan = _clip01(coherence * min(1.0, speed / PAN_MIN_SPEED))
    return motion, pan


# ---- 초별로 묶기 ----
def per_second(samples: Sequence[Mapping[str, float]], n_seconds: int) -> list[dict[str, Any]]:
    """표본 `[{t, motion, pan, blur, brightness}]`을 초별 평균으로 묶는다.

    초 k에는 `k ≤ t < k+1`인 표본을 쓴다. 표본이 없는 초는 바로 앞 초의 값(처음이면 뒤 첫 표본,
    표본이 하나도 없으면 motion·pan 0, blur 1, brightness 0)을 쓴다.
    """
    buckets: list[list[Mapping[str, float]]] = [[] for _ in range(n_seconds)]
    for s in samples:
        k = math.floor(round(float(s["t"]), 3))
        if 0 <= k < n_seconds:
            buckets[k].append(s)
    default = {"motion": 0.0, "pan": 0.0, "blur": 1.0, "brightness": 0.0}
    first = next((b for b in buckets if b), None)
    prev = {key: float(np.mean([s[key] for s in first])) for key in VIDEO_KEYS} if first else default
    out = []
    for k, b in enumerate(buckets):
        if b:
            prev = {key: float(np.mean([s[key] for s in b])) for key in VIDEO_KEYS}
        out.append({"t": k, **{key: _clip01(prev[key]) for key in VIDEO_KEYS}})
    return out


def transit_ranges(pan: Sequence[float], threshold: float = PAN_THRESHOLD, min_s: int = TRANSIT_MIN_S) -> list[list[float]]:
    """`pan > threshold`인 초가 `min_s`초 이상 이어진 구간 `[[시작, 끝]]`(이동 후보)."""
    out: list[list[float]] = []
    start = None
    for i, v in enumerate([*pan, 0.0]):
        moving = i < len(pan) and v > threshold
        if moving and start is None:
            start = i
        elif not moving and start is not None:
            if i - start >= min_s:
                out.append([float(start), float(i)])
            start = None
    return out


# ---- 영상 읽기 ----
def sample_video(path: str | os.PathLike[str], sample_fps: float = SAMPLE_FPS) -> list[dict[str, float]]:
    """영상을 `sample_fps`로 훑어 표본마다 `{t, motion, pan, blur, brightness}`를 구한다.

    표본 시각의 프레임과 그다음 프레임으로 흐름을 계산한다(마지막 프레임이면 흐름 0).
    """
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise VideoSignalError(f"영상을 열 수 없습니다: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not math.isfinite(fps) or fps <= 0:
        fps = 30.0
    step = 1.0 / sample_fps
    samples: list[dict[str, float]] = []
    pending: dict[str, float] | None = None  # 다음 프레임을 기다리는 표본
    pending_gray: np.ndarray | None = None
    next_t = 0.0
    idx = 0
    try:
        while True:
            if not cap.grab():
                break
            t = idx / fps
            idx += 1
            need_sample = t + 0.5 / fps >= next_t
            if pending is None and not need_sample:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                continue
            small = to_gray(frame, FLOW_WIDTH)
            if pending is not None:
                pending["motion"], pending["pan"] = flow_scores(pending_gray, small, 1.0 / fps)
                samples.append(pending)
                pending = None
            if need_sample:
                gray = to_gray(frame)
                pending = {"t": round(next_t, 3), "blur": blur_score(gray), "brightness": brightness_score(gray)}
                pending_gray = small
                next_t += step
    finally:
        cap.release()
    if pending is not None:
        pending["motion"], pending["pan"] = 0.0, 0.0
        samples.append(pending)
    return samples


def detect_scene_cuts(path: str | os.PathLike[str], threshold: float = SCENE_THRESHOLD) -> list[float]:
    """PySceneDetect ContentDetector로 장면 전환 시각(초, 0초 제외) 목록."""
    from scenedetect import ContentDetector, detect

    scenes = detect(str(path), ContentDetector(threshold=threshold))
    def seconds(tc: Any) -> float:
        value = getattr(type(tc), "seconds", None)
        return float(tc.seconds) if isinstance(value, property) else float(tc.get_seconds())

    return [round(seconds(start), 3) for start, _ in scenes[1:]]


# ---- 파일 ----
def n_seconds(clip: Mapping[str, Any]) -> int:
    return max(0, math.ceil(round(float(clip.get("duration_s") or 0.0), 3)))


def analyze_clip(ws: Workspace, clip: Mapping[str, Any]) -> dict[str, Any]:
    """clip 하나의 영상 부분을 계산한다(쓰지는 않는다). 사본이 없으면 만든다."""
    try:
        path = proxy_mod.make_proxy(ws, clip)
    except proxy_mod.ProxyError as e:
        raise VideoSignalError(str(e)) from e
    n = n_seconds(clip)
    rows = per_second(sample_video(path), n)
    return {
        "per_second": rows,
        "scene_cuts": detect_scene_cuts(path),
        "transit_candidates": transit_ranges([r["pan"] for r in rows]),
    }


def merge_into_signals(existing: Mapping[str, Any] | None, video: Mapping[str, Any]) -> dict[str, Any]:
    """기존 signals(오디오 항목이 있을 수 있음)에 영상 부분을 겹친다. 초별 항목은 `t`로 맞춘다."""
    out = dict(existing or {})
    old = {int(p["t"]): dict(p) for p in out.get("per_second", [])}
    merged = []
    for p in video["per_second"]:
        row = old.pop(int(p["t"]), {})
        row.update(p)
        merged.append(row)
    merged.extend(old[t] for t in sorted(old))
    merged.sort(key=lambda p: p["t"])
    out["per_second"] = merged
    out["scene_cuts"] = list(video["scene_cuts"])
    out["transit_candidates"] = list(video["transit_candidates"])
    return out


def has_video_part(data: Mapping[str, Any]) -> bool:
    return (
        "scene_cuts" in data
        and "transit_candidates" in data
        and all(all(k in p for k in VIDEO_KEYS) for p in data.get("per_second", []))
    )


def write_signals(ws: Workspace, clip_id: str, video: Mapping[str, Any]) -> Path:
    path = ws.signals(clip_id)
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    data = merge_into_signals(existing, video)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def process_clip(ws: Workspace, clip: Mapping[str, Any]) -> Path:
    """영상 부분을 계산해 `signals/<clip>.json`에 쓴다. 이미 있으면 건너뛴다."""
    path = ws.signals(clip["id"])
    if path.is_file() and has_video_part(json.loads(path.read_text(encoding="utf-8"))):
        return path
    try:
        video = analyze_clip(ws, clip)
    except MediaError as e:
        raise VideoSignalError(f"{clip.get('id')} 영상 분석 실패: {e}") from e
    return write_signals(ws, clip["id"], video)


def run(input_dir: str | os.PathLike[str], manifest: Mapping[str, Any] | None = None) -> list[Path]:
    """모든 clip의 영상 신호를 쓴다. manifest를 안 주면 `_jianepd/manifest.json`을 읽는다."""
    ws = Workspace(input_dir)
    if manifest is None:
        if not ws.manifest.is_file():
            raise VideoSignalError(f"manifest.json이 없습니다(ingest 먼저): {ws.manifest}")
        manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    return [process_clip(ws, clip) for clip in manifest.get("clips", [])]

"""대상을 따라가는 가림: 사용자가 몇 초 간격으로 찍은 상자 사이를 광학 흐름으로 메운다.

한 번 찍고 따라가기만으로는 오래 못 가고(55/162), 1초마다 위치를 다시 맞추면 148/162였다. 그래서 `가림.txt`의
범위 줄 아래에 적은 상자(`@<원본 초> x,y,w,h`, 화면 비율)를 기준점으로 삼고 그 사이만 따라간다.

`fill(path, boxes, start, end)`
- 분석용 사본(`proxy/<clip>.mp4`, 원본과 같은 시간축)을 읽는다.
- 이웃한 두 상자 A(ta)·B(tb) 사이마다 A에서 앞으로, B에서 거꾸로 따라간다. 한 걸음은 상자 안 특징점
  (`cv2.goodFeaturesToTrack`)을 `cv2.calcOpticalFlowPyrLK`로 다음 프레임에 옮긴 이동의 중앙값만큼 상자를 옮긴다
  (크기는 그대로). 시각 t의 값은 앞쪽 값과 뒤쪽 값을 `(t-ta)/(tb-ta)` 비율로 섞는다(크기는 A→B로 직선 변화).
- 특징점이 `MIN_POINTS`개보다 모자라 놓친 뒤의 값은 A·B를 직선으로 이은 값으로 대신한다. 사본을 못 읽으면 전부 직선.
- 첫 상자 앞과 마지막 상자 뒤는 가장 가까운 상자를 그대로 쓴다.
- `STEP_S`(0.2초) 간격(`start`·`end` 포함)의 `[{t, x, y, w, h}]`를 돌려주며 상자는 가운데를 두고 `GROW`(1.4)배로
  키워 화면 안으로 자른다.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

STEP_S = 0.2  # 결과 상자 간격(초)
GROW = 1.4  # 결과 상자 확대 배율(가운데 기준)
MIN_POINTS = 4  # 이보다 적은 특징점이 남으면 놓친 것으로 본다
MAX_TRACK_FPS = 15.0  # 이보다 촘촘한 사본은 프레임을 건너뛰어 읽는다
ANALYSIS_W = 480  # 따라가기용 회색 프레임 폭(더 크면 줄인다)
KEYS = ("x", "y", "w", "h")

Box = dict[str, float]


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def norm_boxes(boxes: Sequence[Mapping[str, Any]]) -> list[Box]:
    """상자를 시각 순으로(같은 시각이면 나중 것)."""
    by_t: dict[float, Box] = {}
    for b in boxes:
        by_t[float(b["t"])] = {"t": float(b["t"]), **{k: float(b[k]) for k in KEYS}}
    return [by_t[t] for t in sorted(by_t)]


def grid_times(start: float, end: float, step: float = STEP_S) -> list[float]:
    """`start`부터 `step` 간격, 마지막은 `end`."""
    start, end = float(start), max(float(start), float(end))
    n = int(math.floor((end - start) / step + 1e-6))
    out = [_r(start + i * step) for i in range(n + 1)]
    if end - out[-1] > 1e-3:
        out.append(_r(end))
    return out


def grow(box: Mapping[str, float], factor: float = GROW) -> Box:
    """가운데를 두고 `factor`배로 키워 화면(0~1) 안으로 자른다."""
    cx, cy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
    w, h = min(1.0, box["w"] * factor), min(1.0, box["h"] * factor)
    x = min(max(0.0, cx - w / 2), 1.0 - w)
    y = min(max(0.0, cy - h / 2), 1.0 - h)
    return {"x": x, "y": y, "w": w, "h": h}


def _lerp(a: Mapping[str, float], b: Mapping[str, float], k: float) -> Box:
    return {key: a[key] + (b[key] - a[key]) * k for key in KEYS}


# ---- 프레임 ----
def read_gray(path: str | os.PathLike[str], t0: float, t1: float) -> tuple[list[float], list[np.ndarray]]:
    """사본의 `t0~t1` 프레임(회색, 폭 `ANALYSIS_W` 이하)과 시각. 못 읽으면 빈 목록."""
    import cv2

    if not Path(path).is_file():
        return [], []
    cap = cv2.VideoCapture(str(path))
    times: list[float] = []
    frames: list[np.ndarray] = []
    try:
        if not cap.isOpened():
            return [], []
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if fps <= 0 or not math.isfinite(fps):
            fps = 30.0
        stride = max(1, int(round(fps / MAX_TRACK_FPS)))
        idx = max(0, int(math.floor(t0 * fps + 1e-6)))
        last = int(math.ceil(t1 * fps - 1e-6))
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        while idx <= last:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if (idx - last) % stride == 0 or idx == last:  # 끝 프레임이 꼭 들어가게 끝에서부터 건너뛴다
                g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                if g.shape[1] > ANALYSIS_W:
                    g = cv2.resize(g, (ANALYSIS_W, round(g.shape[0] * ANALYSIS_W / g.shape[1])),
                                   interpolation=cv2.INTER_AREA)
                times.append(idx / fps)
                frames.append(g)
            idx += 1
    finally:
        cap.release()
    return times, frames


def _step(prev: np.ndarray, nxt: np.ndarray, box: Box) -> Box | None:
    """상자(픽셀) 안 특징점을 다음 프레임으로 옮긴 이동의 중앙값만큼 옮긴 상자. 특징점이 모자라면 None."""
    import cv2

    H, W = prev.shape[:2]
    x0, y0 = max(0, int(math.floor(box["x"]))), max(0, int(math.floor(box["y"])))
    x1, y1 = min(W, int(math.ceil(box["x"] + box["w"]))), min(H, int(math.ceil(box["y"] + box["h"])))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    mask = np.zeros_like(prev)
    mask[y0:y1, x0:x1] = 255
    pts = cv2.goodFeaturesToTrack(prev, maxCorners=80, qualityLevel=0.01, minDistance=3, mask=mask, blockSize=5)
    if pts is None or len(pts) < MIN_POINTS:
        return None
    moved, status, _err = cv2.calcOpticalFlowPyrLK(prev, nxt, pts, None, winSize=(21, 21), maxLevel=3)
    if moved is None or status is None:
        return None
    good = status.reshape(-1) == 1
    if int(good.sum()) < MIN_POINTS:
        return None
    d = (moved.reshape(-1, 2) - pts.reshape(-1, 2))[good]
    dx, dy = float(np.median(d[:, 0])), float(np.median(d[:, 1]))
    return {"x": box["x"] + dx, "y": box["y"] + dy, "w": box["w"], "h": box["h"]}


def follow(frames: Sequence[np.ndarray], start_box: Box) -> list[Box | None]:
    """`frames[0]`의 상자(화면 비율)를 끝까지 따라간다. 놓친 뒤는 None."""
    if not frames:
        return []
    H, W = frames[0].shape[:2]
    cur: Box | None = {"x": start_box["x"] * W, "y": start_box["y"] * H, "w": start_box["w"] * W,
                       "h": start_box["h"] * H}
    out: list[Box | None] = [dict(start_box)]
    for prev, nxt in zip(frames, frames[1:]):
        cur = _step(prev, nxt, cur) if cur is not None else None
        out.append(None if cur is None else {"x": cur["x"] / W, "y": cur["y"] / H, "w": cur["w"] / W,
                                             "h": cur["h"] / H})
    return out


def _at(times: Sequence[float], boxes: Sequence[Box | None], t: float) -> Box | None:
    """프레임 시각의 상자를 시각 t로 보간(가까운 두 프레임 중 하나라도 놓쳤으면 None)."""
    if not times:
        return None
    i = int(np.searchsorted(np.asarray(times), t))
    if i <= 0:
        return boxes[0]
    if i >= len(times):
        return boxes[-1]
    a, b = boxes[i - 1], boxes[i]
    if a is None or b is None:
        return None
    ta, tb = times[i - 1], times[i]
    return _lerp(a, b, 0.0 if tb - ta <= 1e-9 else (t - ta) / (tb - ta))


def _pair(path: str | os.PathLike[str] | None, a: Box, b: Box, ts: Sequence[float]) -> list[Box]:
    """두 상자 사이 시각들의 상자(앞으로·거꾸로 따라간 값을 시각 비율로 섞는다)."""
    ta, tb = a["t"], b["t"]
    times, frames = read_gray(path, ta, tb) if path is not None else ([], [])
    fwd = follow(frames, a)
    bwd_rev = follow(frames[::-1], b)
    bwd = bwd_rev[::-1]
    out: list[Box] = []
    for t in ts:
        k = 0.0 if tb - ta <= 1e-9 else min(1.0, max(0.0, (t - ta) / (tb - ta)))
        line = _lerp(a, b, k)
        f = _at(times, fwd, t) or line
        g = _at(times, bwd, t) or line
        f = {**f, "w": line["w"], "h": line["h"]}  # 크기는 A→B 직선
        g = {**g, "w": line["w"], "h": line["h"]}
        out.append(_lerp(f, g, k))
    return out


def fill(path: str | os.PathLike[str] | None, boxes: Sequence[Mapping[str, Any]], start: float, end: float, *,
         step: float = STEP_S, factor: float = GROW) -> list[dict[str, float]]:
    """`start~end`(원본 초)의 `step` 간격 상자 `[{t, x, y, w, h}]`(화면 비율, `factor`배로 키움). 상자가 없으면 빈 목록."""
    keys = norm_boxes(boxes)
    if not keys:
        return []
    ts = grid_times(start, end, step)
    raw: dict[float, Box] = {}
    for t in ts:
        if t <= keys[0]["t"] + 1e-9:
            raw[t] = {k: keys[0][k] for k in KEYS}
        elif t >= keys[-1]["t"] - 1e-9:
            raw[t] = {k: keys[-1][k] for k in KEYS}
    for a, b in zip(keys, keys[1:]):
        inside = [t for t in ts if a["t"] - 1e-9 <= t < b["t"] and t not in raw]
        if inside:
            raw.update(zip(inside, _pair(path, a, b, inside)))
    return [{"t": t, **{k: _r(v) for k, v in grow(raw[t], factor).items()}} for t in ts]


def at(path_boxes: Sequence[Mapping[str, float]], t: float) -> Box | None:
    """`fill` 결과의 시각 t 상자(선형 보간, 범위 밖은 끝 상자). 비었으면 None."""
    if not path_boxes:
        return None
    pts = sorted(path_boxes, key=lambda p: float(p["t"]))
    times = [float(p["t"]) for p in pts]
    if t <= times[0]:
        return {k: float(pts[0][k]) for k in KEYS}
    if t >= times[-1]:
        return {k: float(pts[-1][k]) for k in KEYS}
    i = int(np.searchsorted(np.asarray(times), t))
    a, b = pts[i - 1], pts[i]
    ta, tb = times[i - 1], times[i]
    k = 0.0 if tb - ta <= 1e-9 else (t - ta) / (tb - ta)
    return {key: float(a[key]) + (float(b[key]) - float(a[key])) * k for key in KEYS}

"""민감 부위 검출과 가림 트랙(sensitive 단계).

민감 장면 규칙을 코드로 옮긴다.
- 검출기는 `Detector` 인터페이스 뒤에 둔다. 진짜 구현은 NudeNet(`NudeNetDetector`)이고, 라벨
  `LABELS` 중 점수 `MIN_SCORE`(0.3) 이상만 쓴다. 단위 테스트는 가짜 검출기를 쓴다.
- 1fps 프레임(`frames/<clip>/<초>.jpg`)을 먼저 훑고, 검출이 나온 초의 앞뒤 `RESCAN_PAD_S`초 구간은
  분석용 사본을 `RESCAN_FPS`(5fps)로 다시 본다.
- 검출 상자를 시간에 따라 묶어 트랙을 만들고(`build_tracks`), 트랙 안은 `TRACK_STEP`초 간격으로
  선형 보간, 상자는 중심 기준 `SCALE`(1.5)배 확대, 처음·끝은 `HOLD_S`(0.5)초씩 같은 상자로 연장한다.
  트랙 하나는 `[{t, x, y, w, h}]`이고 좌표는 프레임 크기에 대한 0~1 비율(해상도와 무관)이다.
  `t`는 원본 안의 초다.
- 정중앙 재검출(`detect_with_center`): 화면 전체에서 생식기를 못 찾으면 같은 검출 결과의 몸 부위
  (`BODY_LABELS`, `filter_body`)로 몸의 정중앙 부위(`body_center`)를 구해, 그 영역을 잘라 키워 다시
  찾는다. 거기서도 없으면 노출이 없는 것으로 본다(짐작한 자리를 가리거나 구간을 빼지 않는다).
  프리뷰 단계의 민감 창 재검출과 검수 단계의 최종 렌더 재검출이 쓴다.
- `resolve(tracks, flagged_windows)`: 프리뷰어가 민감하다고 한 창마다 트랙이 덮는 비율(`ratio`)과
  생식기를 찾았는지(`found`)를 남긴다. 창을 빼지 않으므로 `exclude`는 늘 빈 목록이다.

결과는 `sensitive/<clip>.json`에 `{clip, detections, tracks}`로 쓴다. 프리뷰 단계가 정중앙 재검출과
`resolve` 결과(`covers`, `exclude`, `flagged`, `center_scan`)를 같은 파일에 더한다.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Protocol, Sequence

import cv2
import numpy as np

from . import proxy as proxy_mod
from .media import MediaError
from .workspace import Workspace

LABELS: tuple[str, ...] = ("FEMALE_GENITALIA_EXPOSED", "MALE_GENITALIA_EXPOSED", "ANUS_EXPOSED")
MIN_SCORE = 0.3
SCAN_FPS = 1  # 처음 훑는 간격(proxy 단계의 1fps 프레임)
RESCAN_FPS = 5  # 검출이 있는 구간을 다시 보는 간격
RESCAN_PAD_S = 1.0  # 검출된 초의 앞뒤로 이만큼을 다시 본다(1fps 표본 사이를 메운다)
MAX_GAP_S = 1.0  # 같은 트랙에서 검출 사이가 이보다 벌어지면 트랙을 끊는다(그 사이는 보간하지 않음)
MATCH_DIST = 1.0  # 직전 상자 중심과의 거리가 (상자 크기 × 이 값) 이내면 같은 트랙
TRACK_STEP = 1.0 / RESCAN_FPS  # 트랙 점 간격(초)
SCALE = 1.5  # 상자 확대 배율(중심 기준)
HOLD_S = 0.5  # 트랙 앞뒤 연장(초)
# 정중앙 부위를 정하는 몸 부위 라벨(생식기 라벨 `LABELS` 밖)
BELLY_LABELS: tuple[str, ...] = ("BELLY_EXPOSED", "BELLY_COVERED")
HIP_LABELS: tuple[str, ...] = ("BUTTOCKS_EXPOSED", "BUTTOCKS_COVERED", "FEMALE_GENITALIA_COVERED", "ANUS_COVERED")
FACE_LABELS: tuple[str, ...] = ("FACE_FEMALE", "FACE_MALE")
FEET_LABELS: tuple[str, ...] = ("FEET_EXPOSED", "FEET_COVERED")
BODY_LABELS: tuple[str, ...] = (
    *BELLY_LABELS, *HIP_LABELS, *FACE_LABELS, *FEET_LABELS,
    "ARMPITS_EXPOSED", "ARMPITS_COVERED",
    "FEMALE_BREAST_EXPOSED", "FEMALE_BREAST_COVERED", "MALE_BREAST_EXPOSED",
)
CENTER_SIZE = 0.6  # 정중앙 영역 한 변 = 몸 크기(몸 부위 전체 상자의 긴 변) × 이 값
CENTER_MIN = 0.2  # 정중앙 영역 한 변의 하한(화면 짧은 변 × 이 값)
CENTER_INPUT_PX = 640  # 잘라 낸 영역을 긴 변이 이 이상이 되게 키워 다시 검출한다
_EPS = 1e-6


class SensitiveError(RuntimeError):
    """sensitive 단계 실패."""


class Detector(Protocol):
    def detect(self, image: np.ndarray) -> list[Mapping[str, Any]]:
        """BGR 프레임 하나의 검출 목록 `[{class, score, box: [x, y, w, h] (픽셀)}]`(NudeNet 형식)."""
        ...


def _r(x: float) -> float:
    return round(float(x), 3)


# ---- 검출 거르기 ----
def filter_detections(dets: Iterable[Mapping[str, Any]], width: int, height: int,
                      labels: Sequence[str] = LABELS, min_score: float = MIN_SCORE) -> list[dict[str, Any]]:
    """검출기 출력에서 민감 라벨·기준 점수 이상만 남기고 상자를 0~1 비율 `{x, y, w, h, label, score}`로 바꾼다."""
    out = []
    for d in dets:
        label = d.get("class", d.get("label"))
        score = float(d.get("score", 0.0))
        if label not in labels or score < min_score:
            continue
        x, y, w, h = (float(v) for v in d["box"])
        if w <= 0 or h <= 0 or width <= 0 or height <= 0:
            continue
        out.append({"x": _r(x / width), "y": _r(y / height), "w": _r(w / width), "h": _r(h / height),
                    "label": label, "score": round(score, 3)})
    return out


def detect_frame(detector: Detector, image: np.ndarray) -> list[dict[str, Any]]:
    h, w = image.shape[:2]
    return filter_detections(detector.detect(image), w, h)


def filter_body(dets: Iterable[Mapping[str, Any]], width: int, height: int,
                min_score: float = MIN_SCORE) -> list[dict[str, Any]]:
    """검출기 출력에서 몸 부위 라벨(`BODY_LABELS`, 생식기 밖)만 0~1 비율 상자로 돌려준다."""
    return filter_detections(dets, width, height, labels=BODY_LABELS, min_score=min_score)


# ---- 정중앙 부위 ----
def _union(boxes: Sequence[Mapping[str, float]]) -> tuple[float, float, float, float]:
    """상자들을 감싸는 `(x0, y0, x1, y1)`."""
    return (min(b["x"] for b in boxes), min(b["y"] for b in boxes),
            max(b["x"] + b["w"] for b in boxes), max(b["y"] + b["h"] for b in boxes))


def _best(boxes: Sequence[Mapping[str, Any]], labels: Sequence[str]) -> list[Mapping[str, Any]]:
    return sorted((b for b in boxes if b.get("label") in labels), key=lambda b: -float(b.get("score", 0.0)))


def body_center(body_boxes: Sequence[Mapping[str, Any]], width: float = 1.0, height: float = 1.0) -> dict[str, float] | None:
    """몸 부위 상자들로 생식기를 찾아볼 몸의 정중앙 부위 `{x, y, w, h}`(0~1 비율). 몸 부위가 없으면 None.

    가림 상자가 아니라 다시 찾아볼 영역이다. 중심점은 배가 있으면 (점수가 가장 높은) 배 상자 아래쪽 가장자리의
    가운데, 없으면 엉덩이·가린 생식기·가린 항문 상자들의 가운데, 없으면 얼굴과 발이 모두 있을 때 그 중점,
    그 밖에는 몸 부위 전체를 감싸는 상자의 가운데. 영역은 그 점을 중심으로 한 (픽셀 기준) 정사각형이고 한 변은
    몸 크기(전체 상자의 긴 변)의 `CENTER_SIZE`배, 단 화면 짧은 변의 `CENTER_MIN` 이상이며 화면 안으로 자른다.
    `width`·`height`는 프레임 픽셀 크기(정사각형을 맞추는 데만 쓴다).
    """
    boxes = [b for b in body_boxes if float(b.get("w", 0)) > 0 and float(b.get("h", 0)) > 0]
    if not boxes:
        return None
    W, H = float(width), float(height)
    belly, hips = _best(boxes, BELLY_LABELS), [b for b in boxes if b.get("label") in HIP_LABELS]
    faces, feet = _best(boxes, FACE_LABELS), [b for b in boxes if b.get("label") in FEET_LABELS]
    if belly:
        b = belly[0]
        cx, cy = b["x"] + b["w"] / 2, b["y"] + b["h"]
    elif hips:
        x0, y0, x1, y1 = _union(hips)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    elif faces and feet:
        (fx, fy), (x0, y0, x1, y1) = _center(faces[0]), _union(feet)
        cx, cy = (fx + (x0 + x1) / 2) / 2, (fy + (y0 + y1) / 2) / 2
    else:
        x0, y0, x1, y1 = _union(boxes)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    x0, y0, x1, y1 = _union(boxes)
    side = max(CENTER_SIZE * max((x1 - x0) * W, (y1 - y0) * H), CENTER_MIN * min(W, H))  # 픽셀
    hw, hh = side / W / 2, side / H / 2
    ax0, ay0 = max(0.0, cx - hw), max(0.0, cy - hh)
    ax1, ay1 = min(1.0, cx + hw), min(1.0, cy + hh)
    if ax1 - ax0 <= _EPS or ay1 - ay0 <= _EPS:
        return None
    return {"x": _r(ax0), "y": _r(ay0), "w": _r(ax1 - ax0), "h": _r(ay1 - ay0)}


def detect_with_center(detector: Detector, image: np.ndarray) -> list[dict[str, Any]]:
    """화면 전체를 검출하고, 생식기가 없으면 몸의 정중앙 부위를 잘라 키워 다시 찾는다.

    화면 전체에서 찾으면 그 상자들을, 정중앙에서 찾으면 원래 프레임 비율 좌표로 되돌린 상자에
    `"via": "center"`를 붙여 돌려준다. 몸 부위가 없거나 잘라 본 곳에서도 없으면 빈 목록.
    """
    h, w = image.shape[:2]
    raw = list(detector.detect(image))
    found = filter_detections(raw, w, h)
    if found:
        return found
    area = body_center(filter_body(raw, w, h), w, h)
    if area is None:
        return []
    px0, py0 = int(math.floor(area["x"] * w)), int(math.floor(area["y"] * h))
    px1 = min(w, int(math.ceil((area["x"] + area["w"]) * w)))
    py1 = min(h, int(math.ceil((area["y"] + area["h"]) * h)))
    cw, ch = px1 - px0, py1 - py0
    if cw < 2 or ch < 2:
        return []
    crop = image[py0:py1, px0:px1]
    k = max(1.0, CENTER_INPUT_PX / max(cw, ch))
    if k > 1.0:
        crop = cv2.resize(crop, (max(1, round(cw * k)), max(1, round(ch * k))), interpolation=cv2.INTER_LINEAR)
    sh, sw = crop.shape[:2]
    out = []
    for b in filter_detections(detector.detect(crop), sw, sh):
        x, y = (px0 + b["x"] * cw) / w, (py0 + b["y"] * ch) / h
        out.append({**b, "x": _r(x), "y": _r(y), "w": _r(b["w"] * cw / w), "h": _r(b["h"] * ch / h), "via": "center"})
    return out


# ---- 프레임 읽기·훑기 ----
SEEK_GAP_S = 2.0  # 다음에 읽을 시각이 이만큼 넘게 떨어져 있으면 사이를 풀지 않고 건너뛴다


def read_frames(path: str | os.PathLike[str], times: Sequence[float]) -> Iterator[tuple[float, np.ndarray]]:
    """영상에서 `times`(초) 각각에 가장 가까운 프레임을 `(t, frame)`으로 순서대로 내보낸다.

    멀리 떨어진 시각은 건너뛰어 읽는다(4K를 처음부터 다 풀면 몇 분이 걸린다). 건너뛴 자리가 바라던 프레임이 아니면
    처음부터 다시 열어 차례로 푼다."""
    wanted = sorted({_r(t) for t in times if t >= 0})
    if not wanted:
        return
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise SensitiveError(f"영상을 열 수 없습니다: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not math.isfinite(fps) or fps <= 0:
        fps = 30.0
    try:
        i = 0
        idx = 0
        can_seek = True
        while i < len(wanted):
            target = round(wanted[i] * fps)
            if can_seek and target - idx > SEEK_GAP_S * fps:
                if cap.set(cv2.CAP_PROP_POS_FRAMES, target) and round(cap.get(cv2.CAP_PROP_POS_FRAMES)) == target:
                    idx = target
                else:
                    can_seek, idx = False, 0
                    cap.release()
                    cap = cv2.VideoCapture(str(path))
            if not cap.grab():
                break
            if idx >= target:
                ok, frame = cap.retrieve()
                while ok and i < len(wanted) and round(wanted[i] * fps) <= idx:
                    yield wanted[i], frame
                    i += 1
            idx += 1
    finally:
        cap.release()


def scan_video(path: str | os.PathLike[str], detector: Detector, times: Sequence[float],
               center: bool = False) -> list[dict[str, Any]]:
    """영상의 `times`마다 검출해 `[{t, boxes}]`(모든 표본, 빈 boxes 포함)을 돌려준다.

    `center`면 정중앙 재검출(`detect_with_center`)을 쓴다(프리뷰의 민감 창 재검출, 검수의 재검출).
    """
    find = detect_with_center if center else detect_frame
    return [{"t": t, "boxes": find(detector, frame)} for t, frame in read_frames(path, times)]


def read_image(path: str | os.PathLike[str]) -> np.ndarray | None:
    """그림 파일을 읽는다. 못 읽으면 None.

    Windows의 `cv2.imread`는 경로에 한글(예: `12주차`)이 있으면 열지 못하므로 바이트로 읽어 디코드한다.
    """
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def write_image(path: str | os.PathLike[str], img: np.ndarray) -> None:
    """그림을 확장자 형식으로 저장한다. 한글 경로 때문에 `cv2.imwrite` 대신 인코드한 바이트를 쓴다."""
    ok, buf = cv2.imencode(Path(path).suffix or ".jpg", img)
    if not ok:
        raise SensitiveError(f"그림을 인코드할 수 없습니다: {path}")
    buf.tofile(str(path))


def scan_frames(frame_paths: Iterable[tuple[float, Path]], detector: Detector) -> list[dict[str, Any]]:
    """`(t, jpg 경로)` 목록을 검출한다."""
    out = []
    for t, p in frame_paths:
        img = read_image(p)
        if img is None:
            raise SensitiveError(f"프레임을 읽을 수 없습니다: {p}")
        out.append({"t": _r(t), "boxes": detect_frame(detector, img)})
    return out


def merge_ranges(ranges: Iterable[Sequence[float]]) -> list[list[float]]:
    """겹치거나 맞닿은 구간을 합친다."""
    out: list[list[float]] = []
    for s, e in sorted((float(a), float(b)) for a, b in ranges):
        if e <= s:
            continue
        if out and s <= out[-1][1] + _EPS:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [[_r(s), _r(e)] for s, e in out]


def rescan_times(hit_seconds: Iterable[float], duration: float,
                 pad: float = RESCAN_PAD_S, fps: float = RESCAN_FPS, skip: Iterable[float] = ()) -> list[float]:
    """검출된 초의 앞뒤 `pad`초 구간을 `fps`로 다시 볼 시각들(`skip`에 있는 시각은 뺀다)."""
    ranges = merge_ranges([[max(0.0, t - pad), min(duration, t + pad)] for t in hit_seconds])
    done = {_r(t) for t in skip}
    out: list[float] = []
    for s, e in ranges:
        k0, k1 = math.ceil(s * fps - _EPS), math.floor(e * fps + _EPS)
        for k in range(k0, k1 + 1):
            t = _r(k / fps)
            if t < duration and t not in done:
                out.append(t)
    return out


# ---- 트랙 ----
def _center(b: Mapping[str, float]) -> tuple[float, float]:
    return b["x"] + b["w"] / 2, b["y"] + b["h"] / 2


def _same_object(a: Mapping[str, float], b: Mapping[str, float], dist: float = MATCH_DIST) -> bool:
    (ax, ay), (bx, by) = _center(a), _center(b)
    size = max(a["w"], a["h"], b["w"], b["h"])
    return math.hypot(ax - bx, ay - by) <= size * dist + _EPS


def link_detections(samples: Iterable[Mapping[str, Any]], max_gap: float = MAX_GAP_S) -> list[list[tuple[float, dict[str, float]]]]:
    """표본 `[{t, boxes}]`의 상자를 같은 대상끼리 시간순 `[(t, box)]` 목록으로 묶는다.

    각 상자는 마지막 검출이 `max_gap`초 이내이고 중심이 가까운 트랙 중 가장 가까운 것에 붙는다(한 시각에
    트랙 하나에 상자 하나). 붙을 곳이 없으면 새 트랙.
    """
    tracks: list[list[tuple[float, dict[str, float]]]] = []
    for s in sorted(samples, key=lambda s: float(s["t"])):
        t = float(s["t"])
        used: set[int] = set()
        for box in s.get("boxes", []):
            b = {k: float(box[k]) for k in ("x", "y", "w", "h")}
            best, best_d = None, math.inf
            for i, tr in enumerate(tracks):
                lt, lb = tr[-1]
                if i in used or t - lt > max_gap + _EPS or lt >= t or not _same_object(lb, b):
                    continue
                d = math.hypot(*(np.subtract(_center(lb), _center(b))))
                if d < best_d:
                    best, best_d = i, d
            if best is None:
                tracks.append([(t, b)])
                used.add(len(tracks) - 1)
            else:
                tracks[best].append((t, b))
                used.add(best)
    return tracks


def box_at(points: Sequence[tuple[float, Mapping[str, float]]], t: float) -> dict[str, float]:
    """검출 `[(t, box)]` 사이를 선형 보간한 시각 `t`의 상자. 범위 밖이면 가장 가까운 끝 상자."""
    if t <= points[0][0]:
        return dict(points[0][1])
    if t >= points[-1][0]:
        return dict(points[-1][1])
    for (t0, b0), (t1, b1) in zip(points, points[1:]):
        if t0 <= t <= t1:
            a = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return {k: b0[k] + (b1[k] - b0[k]) * a for k in ("x", "y", "w", "h")}
    return dict(points[-1][1])


def enlarge(box: Mapping[str, float], scale: float = SCALE) -> dict[str, float]:
    """중심 기준으로 `scale`배 키우고 화면(0~1) 안으로 자른다."""
    cx, cy = _center(box)
    w, h = box["w"] * scale, box["h"] * scale
    x0, y0 = max(0.0, cx - w / 2), max(0.0, cy - h / 2)
    x1, y1 = min(1.0, cx + w / 2), min(1.0, cy + h / 2)
    return {"x": _r(x0), "y": _r(y0), "w": _r(x1 - x0), "h": _r(y1 - y0)}


def make_track(points: Sequence[tuple[float, Mapping[str, float]]], duration: float | None = None,
               step: float = TRACK_STEP, scale: float = SCALE, hold: float = HOLD_S) -> list[dict[str, float]]:
    """검출 `[(t, box)]` 하나를 가림 트랙 `[{t, x, y, w, h}]`으로: 보간·확대·앞뒤 연장."""
    t0, t1 = points[0][0], points[-1][0]
    start = max(0.0, t0 - hold)
    end = t1 + hold if duration is None else min(float(duration), t1 + hold)
    times = {_r(start), _r(end), *(_r(t) for t, _ in points)}
    n = int(math.floor((t1 - t0) / step + _EPS))
    times.update(_r(t0 + k * step) for k in range(n + 1))
    return [{"t": t, **enlarge(box_at(points, t), scale)} for t in sorted(x for x in times if start - _EPS <= x <= end + _EPS)]


def build_tracks(samples: Iterable[Mapping[str, Any]], duration: float | None = None, **kw: Any) -> list[list[dict[str, float]]]:
    """표본 `[{t, boxes}]`에서 가림 트랙 목록을 만든다(시작 시각 순)."""
    max_gap = kw.pop("max_gap", MAX_GAP_S)
    tracks = [make_track(p, duration, **kw) for p in link_detections(samples, max_gap)]
    return sorted(tracks, key=lambda tr: tr[0]["t"])


# ---- 민감 창 확정 ----
def coverage(tracks: Sequence[Sequence[Mapping[str, float]]], start: float, end: float, step: float = TRACK_STEP) -> float:
    """구간 `[start, end)`을 `step` 간격으로 보아, 어떤 트랙의 시간 범위(첫 점~끝 점) 안에 든 시각의 비율."""
    if end <= start:
        return 0.0
    n = max(1, int(math.ceil((end - start) / step - _EPS)))
    spans = [(tr[0]["t"], tr[-1]["t"]) for tr in tracks if tr]
    hit = 0
    for k in range(n):
        t = start + k * step
        if any(a - _EPS <= t <= b + _EPS for a, b in spans):
            hit += 1
    return hit / n


def uncovered_times(tracks: Sequence[Sequence[Mapping[str, float]]], windows: Iterable[Sequence[float]],
                    duration: float | None = None, fps: float = RESCAN_FPS) -> list[float]:
    """창 `[(start, end)]`들 안의 `fps` 간격 시각 중 어떤 트랙의 시간 범위에도 들지 않는 시각(정중앙 재검출 대상)."""
    spans = [(tr[0]["t"], tr[-1]["t"]) for tr in tracks if tr]
    out: set[float] = set()
    for s, e in windows:
        s, e = float(s), float(e)
        if duration:
            e = min(e, float(duration))
        for k in range(math.ceil(s * fps - _EPS), math.ceil(e * fps - _EPS)):
            t = _r(k / fps)
            if s - _EPS <= t < e - _EPS and not any(a - _EPS <= t <= b + _EPS for a, b in spans):
                out.add(t)
    return sorted(out)


def resolve(tracks: Sequence[Sequence[Mapping[str, float]]], flagged_windows: Iterable[Sequence[float]]) -> dict[str, Any]:
    """가림을 확정한다.

    `flagged_windows`는 프리뷰어가 목욕·탈의(민감)라고 한 창 `[(start, end)]`. 창마다 트랙이 덮는 비율
    (`coverage`)과 창에서 생식기를 찾았는지(`found`, 덮는 시각이 하나라도 있으면 참)를 남긴다. 못 찾은 창은
    노출이 없는 것으로 보므로 빼지 않는다(`exclude`는 늘 빈 목록). 트랙은 모두 `covers`로 그대로 쓴다.
    결과: `{covers: [트랙], exclude: [], windows: [{start, end, ratio, found}]}`.
    """
    windows = []
    for s, e in flagged_windows:
        s, e = float(s), float(e)
        ratio = coverage(tracks, s, e)
        windows.append({"start": _r(s), "end": _r(e), "ratio": round(ratio, 3), "found": ratio > 0})
    return {"covers": [list(map(dict, tr)) for tr in tracks], "exclude": [], "windows": windows}


# ---- clip·파일 ----
def analyze_clip(ws: Workspace, clip: Mapping[str, Any], detector: Detector) -> dict[str, Any]:
    """clip 하나를 1fps로 훑고 검출 구간을 5fps로 다시 본 뒤 트랙을 만든다(쓰지는 않는다)."""
    cid = clip["id"]
    try:
        proxy_mod.extract_frames(ws, clip)
        proxy_path = proxy_mod.make_proxy(ws, clip)
    except proxy_mod.ProxyError as e:
        raise SensitiveError(str(e)) from e
    duration = float(clip.get("duration_s") or 0.0)
    secs = proxy_mod.frame_seconds(ws, cid)
    coarse = scan_frames(((float(s), proxy_mod.frame_path(ws, cid, s)) for s in secs), detector)
    hits = [s["t"] for s in coarse if s["boxes"]]
    fine = scan_video(proxy_path, detector, rescan_times(hits, duration, skip=[s["t"] for s in coarse])) if hits else []
    samples = sorted(coarse + fine, key=lambda s: s["t"])
    return {
        "clip": cid,
        "detections": [s for s in samples if s["boxes"]],
        "scanned": {"fps": SCAN_FPS, "frames": len(coarse), "rescan_fps": RESCAN_FPS, "rescan_frames": len(fine)},
        "tracks": build_tracks(samples, duration or None),
    }


def write_result(ws: Workspace, clip_id: str, data: Mapping[str, Any]) -> Path:
    path = ws.sensitive(clip_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def process_clip(ws: Workspace, clip: Mapping[str, Any], detector: Detector) -> Path:
    """`sensitive/<clip>.json`을 쓴다. 이미 트랙이 있으면 건너뛴다."""
    path = ws.sensitive(clip["id"])
    if path.is_file() and "tracks" in json.loads(path.read_text(encoding="utf-8")):
        return path
    try:
        data = analyze_clip(ws, clip, detector)
    except MediaError as e:
        raise SensitiveError(f"{clip.get('id')} 민감 부위 검출 실패: {e}") from e
    return write_result(ws, clip["id"], data)


def run(input_dir: str | os.PathLike[str], manifest: Mapping[str, Any] | None = None,
        detector: Detector | None = None) -> list[Path]:
    """모든 clip을 검출한다. manifest를 안 주면 `_jianepd/manifest.json`, 검출기를 안 주면 NudeNet."""
    ws = Workspace(input_dir)
    if manifest is None:
        if not ws.manifest.is_file():
            raise SensitiveError(f"manifest.json이 없습니다(ingest 먼저): {ws.manifest}")
        manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    detector = detector or NudeNetDetector()
    return [process_clip(ws, clip, detector) for clip in manifest.get("clips", [])]


# ---- 진짜 검출기 ----
class NudeNetDetector:
    """NudeNet(`nudenet.NudeDetector`, 패키지에 든 320n ONNX 모델, CPU). 처음 쓸 때 불러온다."""

    def __init__(self) -> None:
        self._model = None

    def _load(self):
        if self._model is None:
            from nudenet import NudeDetector

            self._model = NudeDetector()
        return self._model

    def detect(self, image: np.ndarray) -> list[Mapping[str, Any]]:
        return list(self._load().detect(image))

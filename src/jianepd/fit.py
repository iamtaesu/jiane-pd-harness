"""화면 맞춤: 원본을 출력 화면에 놓을 자리와 그 좌표 변환, ffmpeg 필터 글.

원본의 표시 크기(회전을 반영한 가로·세로)와 출력 크기로 원본이 놓일 자리(`fit_rect`)를 구한다. 화면 비율이
출력과 `RATIO_TOLERANCE`(1%) 넘게 다르면(세로 영상, 4:3) 흐리게 키운 같은 영상으로 배경을 채우고 그 위에 원본을
비율대로 올린다(`needs_fill`). 그보다 가까우면 예전과 같은 축소·여백 필터를 쓰고 좌표도 바꾸지 않는다.

- 분석용 사본(`proxy`), 구간 렌더(`render`), 검수가 원본에서 뽑는 비교 프레임(`stages.qa`)이 `fit_filter`를 쓴다.
- 원본 프레임에서 얻은 비율 좌표(얼굴 상자)는 `to_output_box`·`faces_to_output`으로 출력 화면 비율 좌표로 바꾼다.
- 그림 한 장(썸네일)은 `fit_image`로 같은 모양을 만든다.

ffmpeg는 회전 메타데이터를 필터 앞에서 반영하므로 필터가 받는 크기가 표시 크기다.

HDR 원본(manifest clip의 `hdr`)은 ffmpeg에 `zscale`·`tonemap` 필터가 있으면 표준 범위(BT.709)로 바꾸는 사슬
(`hdr_chain`)을 맞춤 필터 앞에 넣는다. 없으면 바꾸지 않고 경고를 한 번 남긴다. 분석용 사본과 구간 렌더가 같은
판단(`hdr_tonemap`)을 쓴다.
"""

from __future__ import annotations

import logging
import subprocess
from typing import Any, Callable, Mapping, Sequence

log = logging.getLogger(__name__)

RATIO_TOLERANCE = 0.01  # 화면 비율이 출력과 이보다 더 다르면 흐린 배경을 채운다
BLUR_SHRINK = 8  # 배경은 출력의 1/8 크기에서 흐리게 한 뒤 키운다(4K에서도 빠르다)
BLUR_MIN_SIDE = 16  # 줄인 배경의 가장 짧은 변 하한(픽셀)
BLUR_RADIUS_DIV = 12  # 흐림 반경 = 줄인 배경의 짧은 변 / 이 값
BLUR_PASSES = 2  # 상자 흐림을 겹치는 횟수

HDR_FILTERS = ("zscale", "tonemap")  # HDR 원본을 표준 범위로 바꾸는 데 필요한 ffmpeg 필터
HDR_WARNING = ("HDR 원본을 표준 범위로 바꾸지 못해 그대로 씁니다(ffmpeg에 {missing} 필터 없음). 색이 바래 보일 수 "
               "있습니다. `jiane-pd doctor`의 \"HDR 변환\" 항목을 보세요.")

Size = tuple[int, int]

_HDR_MEMO: dict[str, tuple[str, ...]] = {}  # ffmpeg 경로 → 없는 필터 이름(실행 동안 기억)
_HDR_WARNED: list[bool] = []  # 경고를 남겼으면 값이 하나 든다(실행 동안 한 번만)


def list_filters(ffmpeg: str) -> set[str]:
    """`ffmpeg -filters`가 보여 주는 필터 이름들. 실행하지 못하면 빈 집합."""
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {parts[1] for line in (r.stdout or "").splitlines() if len(parts := line.split()) >= 2}


def missing_hdr_filters(ffmpeg: str | None = None, *, lister: Callable[[str], set[str]] | None = None
                        ) -> tuple[str, ...]:
    """`HDR_FILTERS` 가운데 이 ffmpeg에 없는 것. 필터 목록은 ffmpeg 경로마다 한 번만 읽는다(실행 동안 기억).

    `ffmpeg`를 안 주면 설정·PATH에서 찾는다(못 찾으면 모두 없는 것으로 본다). `lister`는 필터 이름을 돌려주는
    함수(테스트용)."""
    if ffmpeg is None:
        from .media import MediaError, tool_path

        try:
            ffmpeg = tool_path("ffmpeg")
        except MediaError:
            return HDR_FILTERS
    key = str(ffmpeg)
    if key not in _HDR_MEMO:
        names = (lister or list_filters)(key)
        _HDR_MEMO[key] = tuple(f for f in HDR_FILTERS if f not in names)
    return _HDR_MEMO[key]


def hdr_available(ffmpeg: str | None = None) -> bool:
    """이 ffmpeg로 HDR 원본을 표준 범위로 바꿀 수 있는가(`zscale`·`tonemap`이 모두 있는가)."""
    return not missing_hdr_filters(ffmpeg)


def hdr_chain(pix: str = "yuv420p") -> str:
    """HDR(PQ·HLG, BT.2020)을 표준 범위(BT.709)로 바꾸는 필터 사슬. 끝의 픽셀 형식은 `pix`다."""
    return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
            f"zscale=t=bt709:m=bt709:r=tv,format={pix}")


def hdr_tonemap(hdr: Any, available: bool | None = None) -> bool:
    """이 clip에 HDR 변환 사슬을 넣는가. `hdr`가 참이고 필터가 있을 때만 참이다.

    HDR인데 필터가 없으면 경고를 실행 동안 한 번 남기고 False(지금처럼 처리한다). `available`(필터 유무)을 안
    주면 이 기기의 ffmpeg를 확인한다(`hdr_available`)."""
    if not hdr:
        return False
    missing: Sequence[str] = HDR_FILTERS
    if available is None:
        missing = missing_hdr_filters()
        available = not missing
    if available:
        return True
    if not _HDR_WARNED:
        _HDR_WARNED.append(True)
        log.warning(HDR_WARNING.format(missing="·".join(missing)))
    return False


def hdr_prefix(hdr: Any, available: bool | None = None, *, pix: str = "yuv420p") -> str:
    """맞춤 필터 앞에 붙일 글: HDR 변환을 하면 `hdr_chain(pix)`와 쉼표, 아니면 빈 글(`hdr_tonemap`의 판단)."""
    return f"{hdr_chain(pix)}," if hdr_tonemap(hdr, available) else ""


def _even(v: float, limit: int) -> int:
    """가장 가까운 짝수(2 이상, `limit` 이하)."""
    return max(2, min(int(limit), int(round(v / 2)) * 2))


def _valid(size: Sequence[Any] | None) -> Size | None:
    if not size:
        return None
    try:
        w, h = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError):
        return None
    return (w, h) if w > 0 and h > 0 else None


def clip_display_size(clip: Mapping[str, Any] | None) -> Size | None:
    """manifest clip의 표시 크기(`display_width`·`display_height`, 없으면 `width`·`height`). 모르면 None."""
    if not clip:
        return None
    return (_valid((clip.get("display_width"), clip.get("display_height")))
            or _valid((clip.get("width"), clip.get("height"))))


def info_display_size(info: Any) -> Size | None:
    """`media.probe` 결과의 표시 크기. 모르면 None."""
    return (_valid((getattr(info, "display_width", None), getattr(info, "display_height", None)))
            or _valid((getattr(info, "width", None), getattr(info, "height", None))))


def needs_fill(src_w: float, src_h: float, out_w: float, out_h: float) -> bool:
    """화면 비율이 출력과 1% 넘게 달라 흐린 배경을 채워야 하는가."""
    if min(src_w, src_h, out_w, out_h) <= 0:
        return False
    return abs((src_w / src_h) / (out_w / out_h) - 1.0) > RATIO_TOLERANCE


def fit_rect(src_w: float, src_h: float, out_w: int, out_h: int) -> tuple[int, int, int, int]:
    """원본이 출력 화면에서 놓일 자리 `(x, y, w, h)`(픽셀). 비율이 같으면(1% 안) 화면 전체다.

    비율이 다르면 원본을 비율대로 줄이거나 키워 가운데 놓는다. 가로·세로는 짝수다.
    """
    out_w, out_h = int(out_w), int(out_h)
    if not needs_fill(src_w, src_h, out_w, out_h):
        return (0, 0, out_w, out_h)
    k = min(out_w / src_w, out_h / src_h)
    w, h = _even(src_w * k, out_w), _even(src_h * k, out_h)
    return ((out_w - w) // 2, (out_h - h) // 2, w, h)


def fit_fractions(src_size: Sequence[Any] | None, out_size: Sequence[Any]) -> tuple[float, float, float, float]:
    """`fit_rect`를 출력 화면 비율로(`(x, y, w, h)`, 0~1). 원본 크기를 모르면 화면 전체."""
    src, out = _valid(src_size), _valid(out_size)
    if src is None or out is None:
        return (0.0, 0.0, 1.0, 1.0)
    x, y, w, h = fit_rect(src[0], src[1], out[0], out[1])
    return (x / out[0], y / out[1], w / out[0], h / out[1])


def to_output_point(point: Sequence[float], src_size: Sequence[Any] | None, out_size: Sequence[Any]
                    ) -> tuple[float, float]:
    """원본 비율 좌표의 점을 출력 화면 비율 좌표로."""
    fx, fy, fw, fh = fit_fractions(src_size, out_size)
    return (fx + float(point[0]) * fw, fy + float(point[1]) * fh)


def to_output_box(box: Sequence[float], src_size: Sequence[Any] | None, out_size: Sequence[Any]) -> list[float]:
    """원본 비율 좌표의 상자 `[x, y, w, h]`를 출력 화면 비율 좌표로. 화면 전체에 놓이면 값이 그대로다."""
    fx, fy, fw, fh = fit_fractions(src_size, out_size)
    x, y, w, h = (float(v) for v in box[:4])
    if (fx, fy, fw, fh) == (0.0, 0.0, 1.0, 1.0):
        return [x, y, w, h]
    return [fx + x * fw, fy + y * fh, w * fw, h * fh]


def faces_to_output(faces: Sequence[Mapping[str, float]], src_size: Sequence[Any] | None,
                    out_size: Sequence[Any]) -> list[dict[str, float]]:
    """얼굴 목록(`x, y, w, h` 비율과 `score` 등)을 출력 화면 좌표로. 다른 칸은 그대로 둔다."""
    out = []
    for f in faces:
        x, y, w, h = to_output_box([f["x"], f["y"], f["w"], f["h"]], src_size, out_size)
        out.append({**f, "x": x, "y": y, "w": w, "h": h})
    return out


def blur_size(out_w: int, out_h: int) -> Size:
    """흐린 배경을 만들 때 줄이는 크기(짝수, 출력의 1/`BLUR_SHRINK`, 짧은 변 `BLUR_MIN_SIDE` 이상)."""
    k = max(1.0 / BLUR_SHRINK, BLUR_MIN_SIDE / max(1, min(out_w, out_h)))
    return _even(out_w * k, out_w), _even(out_h * k, out_h)


def blur_radius(out_w: int, out_h: int) -> int:
    """줄인 배경에 거는 흐림 반경(픽셀)."""
    return max(1, min(blur_size(out_w, out_h)) // BLUR_RADIUS_DIV)


def pad_filter(out_w: int, out_h: int, pad_color: str | None = "black") -> str:
    """비율을 지켜 줄이고 남는 곳에 여백을 붙이는 필터(예전 방식. 비율이 같은 원본과 이미 출력 크기인 조각에 쓴다)."""
    color = f":color={pad_color}" if pad_color else ""
    return (f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
            f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2{color}")


def fit_filter(out_w: int, out_h: int, src_size: Sequence[Any] | None = None, *, pad_color: str | None = "black",
               tag: str = "fit") -> str:
    """원본을 출력 크기에 맞추는 필터 글. 입력 하나를 받아 출력 하나를 내므로 `-vf`에도, 필터 그래프의 사슬
    가운데(`[0:v]앞 필터,<이 글>,뒤 필터[v0]`)에도 넣을 수 있다.

    `src_size`(표시 크기)를 모르거나 비율이 출력과 같으면(1% 안) `pad_filter`와 같은 글이다. 다르면 같은 영상을
    화면에 꽉 차게 키워 흐리게 한 배경 위에 원본을 `fit_rect` 자리에 올린다. `tag`는 그래프 안 이름표 앞말이다
    (한 그래프에 두 번 넣으면 서로 다르게 준다).
    """
    src = _valid(src_size)
    if src is None or not needs_fill(src[0], src[1], out_w, out_h):
        return pad_filter(out_w, out_h, pad_color)
    x, y, w, h = fit_rect(src[0], src[1], out_w, out_h)
    bw, bh = blur_size(out_w, out_h)
    r = blur_radius(out_w, out_h)
    cr = max(1, r // 2)
    return (
        f"split[{tag}a][{tag}b];"
        f"[{tag}a]scale={bw}:{bh}:force_original_aspect_ratio=increase:flags=bilinear,crop={bw}:{bh},"
        f"boxblur=lr={r}:lp={BLUR_PASSES}:cr={cr}:cp={BLUR_PASSES},scale={out_w}:{out_h}:flags=bilinear[{tag}bg];"
        f"[{tag}b]scale={w}:{h}[{tag}fg];"
        f"[{tag}bg][{tag}fg]overlay={x}:{y}:format=auto"
    )


def fit_image(img: Any, out_w: int, out_h: int) -> Any:
    """그림 한 장(PIL)을 `out_w×out_h` RGB로 맞춘다(썸네일).

    비율이 출력과 1% 넘게 다르면 영상과 같은 모양(흐리게 키운 배경 위에 비율대로 올린 원본)으로 만든다.
    그보다 가까우면 예전처럼 가운데를 출력 비율로 잘라 줄인다.
    """
    from PIL import Image, ImageFilter

    img = img.convert("RGB")
    w, h = img.size
    target = out_w / out_h
    if not needs_fill(w, h, out_w, out_h):
        if w / h > target:
            nw = round(h * target)
            img = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
        elif w / h < target:
            nh = round(w / target)
            img = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
        return img.resize((out_w, out_h), Image.LANCZOS)
    if w / h > target:  # 배경: 화면에 꽉 차게 가운데를 자른다
        nw = max(1, round(h * target))
        back = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = max(1, round(w / target))
        back = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    small = blur_size(out_w, out_h)
    back = back.resize(small, Image.BILINEAR).filter(ImageFilter.GaussianBlur(blur_radius(out_w, out_h)))
    canvas = back.resize((out_w, out_h), Image.BILINEAR)
    x, y, fw, fh = fit_rect(w, h, out_w, out_h)
    canvas.paste(img.resize((fw, fh), Image.LANCZOS), (x, y))
    return canvas

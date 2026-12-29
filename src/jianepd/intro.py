"""하네스가 직접 만드는 인트로·아웃트로 카드(`_jianepd/render/intro.mp4`·`outro.mp4`).

규칙:
- 인트로 5.0초: 테마 배경 위에 큰 글씨 `<앞말> <이름>`(Jua, 앞말은 설정 `[style] title_prefix`)가 통통 튀며 나타나고,
  그 아래 알약 배지 `N주차 일상`과 날짜 범위(제목의 대괄호 안과 같은 글)가 이어서 나온다. 글은 제목을 다시 읽지 않고
  이름·주차·앞말·날짜를 값으로 받아 만든다(`intro_lines`). 가장자리 스티커(`assets/stickers/`)가 차례로 튀어나와 둥실거리고
  테마 입자(반짝이·비눗방울·색종이)가 움직인다. 처음 0.3초 페이드인, 마지막 0.5초는 검은 화면으로 페이드아웃
  (렌더의 "인트로 끝 검은 화면 → 첫 컷 0.4초 페이드인"과 맞물림).
- 인트로 영상 액자: 이번 주 대표 장면(`clip`, 렌더가 작가의 `intro_moment`나 점수 높은 아이 구간에서 고른다)이
  있으면 테마 배경은 그대로 두고 왼쪽에 살짝 기운 흰 액자가 튀어나와 그 안에서 원본이 소리 없이 재생되고, 글(제목은
  조금 작게)은 오른쪽에 쌓는다. 액자에 가리는 스티커는 바깥 모서리로 옮겨 액자 위에 얹는다. 원본이 5초보다 짧으면
  마지막 화면에서 멈춘다. 세로 원본은 흐린 배경을 채우고 HDR 원본은 표준 범위로 바꾼다(`fit`). 카드 소리는 그대로다.
- 아웃트로 8.0초: 같은 테마 위에 이번 주 아이 장면(`clips`, 렌더의 `outro_clips`가 고른다) 세 개까지가 나란한 흰 액자에서
  소리 없이 재생되고, 아래쪽에 인사 문구(설정 `[style] outro_greeting`)가 튀어나온다(앞 0.5초는 마지막 컷과 crossfade).
  고를 장면이 없으면 인사만 가운데에 나온다. 편집 목록에 카드 길이(`outro_s`)가 없는 예전 주차는 인사만 나오는 5.0초
  카드를 그대로 쓴다(`settings_for_edl`).
- 테마(`THEMES`, 설정 `[style] card_theme`): pastel(파스텔 하트·오르골), sky(하늘 비눗방울·마림바),
  lemon(레몬 컨페티·행복 BGM, 기본). 소리는 테마 기본값이고 `[style] card_sound`로 바꿀 수 있다.
- 소리(`CARD_SOUNDS`): musicbox(오르골로 "반짝반짝 작은 별" 첫 소절, 아웃트로는 다음 소절)·marimba(통통 튀는
  마림바)는 ffmpeg `aevalsrc`로 합성하고, bgm은 좋아하는 분위기(`sound.favorite_moods`) 첫 곡의 앞부분을 쓴다
  (곡이 없으면 musicbox). AAC 48kHz 스테레오, 통합 음량 약 −20 LUFS(최종 노멀라이즈 전에 튀지 않게).
- 프레임은 Pillow로 그려 ffmpeg(libx264)로 인코딩한다. 같은 내용·해상도·테마면 다시 만들지 않는다(옆의 `.json` 기록).

설정 `[style] intro`·`outro`: `"generated"`(기본)면 이 모듈로 만든 파일, 파일 경로면 그 파일(저장소 기준 상대
경로 또는 절대 경로)을 쓴다. EDL의 `intro`·`outro` 값은 카드를 넣을지(null이면 뺌)만 뜻한다.
"""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import fit, graphics, profile
from .config import ASSETS_DIR, rate_str
from .ingest import DEFAULT_TITLE_PREFIX, title_prefix, week_date_range
from .media import MediaError, _tail, probe, run_ffmpeg, tool_path

GENERATED = "generated"
INTRO_S = 5.0
OUTRO_S = 8.0  # 장면 액자와 인사가 차례로 나오는 길이
OLD_OUTRO_S = 5.0  # 편집 목록에 카드 길이가 없는 예전 주차(인사만)
FADE_IN_S = 0.3  # 인트로 처음 페이드인
FADE_OUT_S = 0.5  # 끝 검은 화면 페이드아웃
CARD_LUFS = -20.0  # 카드 소리 통합 음량(최종 노멀라이즈 전)
CARD_PEAK_DB = -3.0  # 카드 소리 최대 피크
SAMPLE_RATE = 48000
# 그리는 방식이 바뀌면 올려 캐시를 무효로 한다. 3: 글꼴에 없는 글자(`·`·`…`·`♪` 등)를 대체 글꼴로 그린다.
VERSION = 3

FONTS_DIR = ASSETS_DIR / "fonts"
STICKERS_DIR = ASSETS_DIR / "stickers"
FONT_CUTE = FONTS_DIR / "Jua-Regular.ttf"  # 제목·배지·인사(둥글고 귀여운 글꼴, OFL)
FONT_DATES = FONTS_DIR / "Pretendard-SemiBold.otf"
COLOR_STROKE = (255, 255, 255)

OUTRO_GREETING = "다음 주에 또 만나요~"  # 설정 `[style] outro_greeting`이 없을 때의 인사
OUTRO_TEXT_AT = 0.35  # 인사가 나타나기 시작하는 초(앞 0.5초는 마지막 컷과 crossfade)

STICKER_SPOTS = ((0.11, 0.20, 0.17), (0.89, 0.19, 0.15), (0.08, 0.76, 0.14),
                 (0.91, 0.78, 0.16), (0.30, 0.90, 0.10), (0.68, 0.10, 0.10))
# 인트로 영상 액자 배치(화면 비율). 액자 안 영상은 16:9
FRAME_CX, FRAME_CY = 0.29, 0.5
FRAME_W = 0.46  # 액자 안 영상 폭
FRAME_TILT = -4.0  # 도(시계 방향으로 살짝)
FRAME_POP_AT, FRAME_POP_S = 0.05, 0.55  # 액자가 튀어나오는 시작·길이
FRAME_TEXT_CX = 0.745  # 글 가운데 x
FRAME_TITLE_SCALE = 0.15  # 제목 글자 크기(화면 높이 비율, 액자가 없으면 0.2)
FRAME_STICKER_SPOTS = ((0.06, 0.12, 0.13), (0.89, 0.19, 0.15), (0.06, 0.88, 0.12),
                       (0.91, 0.78, 0.16), (0.50, 0.89, 0.09), (0.68, 0.10, 0.10))
# 아웃트로 영상 액자: 이번 주 아이 장면을 나란히 재생하고, 액자가 다 나온 뒤 아래쪽에 인사가 나온다
OUTRO_FRAMES = 3
OUTRO_FRAME_W = 0.285  # 액자 안 영상 폭
OUTRO_FRAME_POPS = (0.35, 1.2, 2.0)  # 액자가 하나씩 튀어나오는 초
OUTRO_FRAME_BOB = 0.006
# 액자 수마다 (가운데 x, 가운데 y, 기울기 도)
OUTRO_FRAME_SPOTS = {1: ((0.5, 0.375, -2.5),), 2: ((0.33, 0.375, 4.0), (0.67, 0.375, -4.0)),
                     3: ((0.185, 0.385, 4.0), (0.5, 0.35, -2.5), (0.815, 0.385, -5.0))}
OUTRO_FRAME_TEXT_AT = 3.5  # 인사가 나타나기 시작하는 초
OUTRO_FRAME_TEXT_CY = 0.80
OUTRO_FRAME_TEXT_SCALE = 0.14
OUTRO_FRAME_STICKER_SPOTS = ((0.05, 0.09, 0.13), (0.95, 0.10, 0.13), (0.07, 0.86, 0.15), (0.93, 0.86, 0.15),
                             (0.33, 0.07, 0.09), (0.67, 0.07, 0.09))
BOB = 0.012  # 둥실거림 폭(화면 높이 비율)
BOB_HZ = 0.55

DEFAULT_THEME = "lemon"  # 레몬 컨페티(행복 BGM)
THEMES: dict[str, dict[str, Any]] = {
    "pastel": {
        "label": "파스텔 하트",
        "bg": ((255, 222, 210), (252, 226, 236), (255, 243, 212)),  # 복숭아 → 연분홍 → 버터
        "pattern": "bokeh", "particle": "sparkle",
        "title": (122, 78, 64), "shadow": (246, 160, 178), "badge": (255, 122, 162), "dates": (150, 112, 100),
        "intro_stickers": ("star", "sparkling_heart", "teddy_bear", "blossom", "rainbow", "chick"),
        "outro_stickers": ("glowing_star", "ribbon", "bear", "strawberry", "sparkling_heart", "star"),
        "sound": "musicbox",
    },
    "sky": {
        "label": "하늘 비눗방울",
        "bg": ((190, 229, 255), (214, 238, 255), (210, 247, 233)),  # 하늘 → 연하늘 → 민트
        "pattern": "bokeh", "particle": "bubble",
        "title": (52, 102, 176), "shadow": (140, 196, 240), "badge": (72, 172, 250), "dates": (80, 118, 160),
        "intro_stickers": ("rainbow", "chick", "glowing_star", "teddy_bear", "blossom", "star"),
        "outro_stickers": ("rainbow", "bear", "chick", "glowing_star", "star", "blossom"),
        "sound": "marimba",
    },
    "lemon": {
        "label": "레몬 컨페티",
        "bg": ((255, 247, 214), (255, 239, 204), (255, 230, 234)),  # 크림 → 레몬 → 딸기우유
        "pattern": "dots", "particle": "confetti",
        "title": (230, 84, 122), "shadow": (250, 196, 120), "badge": (255, 152, 64), "dates": (160, 110, 90),
        "intro_stickers": ("strawberry", "ribbon", "bear", "sparkling_heart", "star", "blossom"),
        "outro_stickers": ("ribbon", "strawberry", "teddy_bear", "sparkling_heart", "glowing_star", "blossom"),
        "sound": "bgm",
    },
}
CARD_SOUNDS = ("musicbox", "marimba", "bgm")

# 음 높이(Hz)
_C5, _E5, _G5 = 523.25, 659.25, 783.99
_C6, _D6, _E6, _F6, _G6, _A6 = 1046.50, 1174.66, 1318.51, 1396.91, 1567.98, 1760.00


class IntroError(RuntimeError):
    """인트로·아웃트로 만들기 실패."""


# ---- 카드 글 ----
def intro_lines(name: str, number: int | None = None, prefix: str = DEFAULT_TITLE_PREFIX,
                dates: str = "") -> tuple[str, str, str]:
    """인트로 카드의 세 줄: (큰 글씨, 배지, 날짜 범위). 제목 글을 다시 읽지 않고 값으로 받는다.

    `("하늘", 12, "우리", "'25.5.26~6.1")` → (`우리 하늘`, `12주차 일상`, `'25.5.26~6.1`).
    앞말이 빈 값이면 이름만 쓰고, 이름이 빈 값이면 `아이`, 주차가 없으면 배지는 `이번 주 일상`이다."""
    head = " ".join(p for p in (str(prefix or "").strip(), str(name or "").strip() or "아이") if p)
    n = int(number or 0)
    sub = f"{n}주차 일상" if n else "이번 주 일상"
    return head, sub, str(dates or "").strip()


def week_dates(week: Mapping[str, Any] | None) -> str:
    """manifest 주 정보(`start`·`end`)로 만든 날짜 범위 글 `'25.5.26~6.1`(제목의 대괄호 안과 같다). 없으면 빈 글."""
    import datetime as dt

    try:
        start = dt.date.fromisoformat(str((week or {})["start"]))
        end = dt.date.fromisoformat(str((week or {})["end"]))
    except (KeyError, TypeError, ValueError):
        return ""
    return week_date_range(start, end).strip("[]")


def outro_greeting(settings: Mapping[str, Any] | None) -> str:
    """아웃트로 인사 문구(설정 `[style] outro_greeting`). 없거나 빈 값이면 기본 문구."""
    style = (settings or {}).get("style") or {}
    value = style.get("outro_greeting") if isinstance(style, Mapping) else None
    return str(value or "").strip() or OUTRO_GREETING


def theme(name: str | None) -> dict[str, Any]:
    """테마 설정. 모르는 이름이면 기본(pastel)."""
    return THEMES.get(str(name or ""), THEMES[DEFAULT_THEME])


# ---- 그리기 도구 ----
def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(path), max(1, int(size)))
    except OSError as e:
        raise IntroError(f"글꼴을 열 수 없음: {path} ({e})") from e


def _crop(img: Image.Image) -> Image.Image:
    box = img.getbbox()
    return img.crop(box) if box else img


def _text_image(text: str, font_path: Path, size: int, fill: tuple[int, int, int], stroke: int,
                shadow: tuple[int, int, int] | None = None, shadow_dy: int = 0) -> Image.Image:
    """흰 테두리 글자 RGBA(잉크 영역으로 자름). `shadow`면 아래로 `shadow_dy`만큼 흐린 색 그림자를 깐다."""
    size = max(1, int(size))
    _font(font_path, size)  # 글꼴 파일이 없으면 IntroError
    runs = graphics.text_runs(text, font_path)  # 글꼴에 없는 글자는 대체 글꼴로
    l, t, r, b = graphics.runs_bbox(runs, size, stroke)
    pad = stroke + 4 + abs(shadow_dy) * 2
    img = Image.new("RGBA", (r - l + pad * 2, b - t + pad * 2), (0, 0, 0, 0))
    if shadow is not None:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        graphics.draw_runs(ImageDraw.Draw(sh), (pad - l, pad - t + shadow_dy), runs, size, (*shadow, 255),
                           stroke, (*shadow, 255))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(max(1, shadow_dy // 3))))
    graphics.draw_runs(ImageDraw.Draw(img), (pad - l, pad - t), runs, size, (*fill, 255),
                       stroke, (*COLOR_STROKE, 255))
    return _crop(img)


def _badge_image(text: str, height: int, color: tuple[int, int, int]) -> Image.Image:
    """알약 모양 배지(테마 색 바탕·흰 테두리·흰 글자, 아래 옅은 그림자)."""
    size = max(1, round(height * 0.075))
    _font(FONT_CUTE, size)  # 글꼴 파일이 없으면 IntroError
    runs = graphics.text_runs(text, FONT_CUTE)
    l, t, r, b = graphics.runs_bbox(runs, size)
    tw, th = r - l, b - t
    px, py = round(height * 0.045), round(height * 0.022)
    border = max(2, round(height * 0.006))
    w, h = tw + px * 2, th + py * 2
    m = border + round(height * 0.012)
    img = Image.new("RGBA", (w + m * 2, h + m * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((m, m + border * 2, m + w, m + h + border * 2), radius=h // 2,
                                         fill=(*[max(0, c - 70) for c in color], 90))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(max(1, border))))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((m - border, m - border, m + w + border, m + h + border), radius=h // 2 + border,
                        fill=(*COLOR_STROKE, 255))
    d.rounded_rectangle((m, m, m + w, m + h), radius=h // 2, fill=(*color, 255))
    graphics.draw_runs(d, (m + px - l, m + py - t), runs, size, (255, 255, 255, 255))
    return img


def background(width: int, height: int, name: str | None = DEFAULT_THEME) -> Image.Image:
    """테마의 대각선 그라데이션 + 무늬(흐린 동그라미 또는 물방울무늬)."""
    th = theme(name)
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    u = (x * 0.6 + y * 0.4)  # 0(좌상) → 1(우하)
    a, m, b = (np.array(c, dtype=np.float32) for c in th["bg"])
    w1 = np.clip(1.0 - u * 2.0, 0, 1)[..., None]
    w3 = np.clip(u * 2.0 - 1.0, 0, 1)[..., None]
    w2 = 1.0 - w1 - w3
    arr = a * w1 + m * w2 + b * w3
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    if th["pattern"] == "dots":
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        step = height / 7.0
        r = height * 0.018
        for j in range(9):
            for i in range(int(width / step) + 2):
                cx = i * step + (step / 2 if j % 2 else 0)
                cy = j * step * 0.866 * 1.15
                d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 120))
        img.alpha_composite(layer)
    # 흐린 동그라미(작게 그려 흐리게 한 뒤 키운다)
    sw, sh = max(8, width // 8), max(8, height // 8)
    layer = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    d = ImageDraw.Draw(layer)
    for cx, cy, rr, alpha in ((0.2, 0.35, 0.18, 70), (0.78, 0.62, 0.22, 60), (0.55, 0.15, 0.10, 50),
                              (0.35, 0.8, 0.12, 50), (0.92, 0.35, 0.09, 45)):
        rr *= sh
        d.ellipse((cx * sw - rr, cy * sh - rr, cx * sw + rr, cy * sh + rr), fill=(255, 255, 255, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(max(1, sh // 30))).resize((width, height), Image.BILINEAR)
    img.alpha_composite(layer)
    return img.convert("RGB")


def _sticker_images(names: Sequence[str], height: int,
                    spots: Sequence[tuple[float, float, float]] = STICKER_SPOTS) -> list[tuple[Image.Image, float, float]]:
    """(스티커 RGBA, 가운데 x 비율, 가운데 y 비율). 없는 이름은 있는 스티커로 채운다."""
    have = sorted(p.stem for p in STICKERS_DIR.glob("*.png"))
    if not have:
        return []
    picked = [n for n in names if n in have] + [n for n in have if n not in names]
    out = []
    for (cx, cy, size), name in zip(spots, picked):
        im = _crop(Image.open(STICKERS_DIR / f"{name}.png").convert("RGBA"))
        px = max(4, int(round(size * height)))
        scale = px / max(im.width, im.height)
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        out.append((im, cx, cy))
    return out


# ---- 움직임 ----
def _back_out(x: float) -> float:
    """끝에서 살짝 넘쳤다 돌아오는 튀기(0→1, 중간에 1을 조금 넘는다)."""
    x = min(1.0, max(0.0, x))
    c1 = 1.9
    return 1 + (c1 + 1) * (x - 1) ** 3 + c1 * (x - 1) ** 2


def _pop(t: float, start: float, dur: float) -> tuple[float, float]:
    """(크기 배율, 불투명도): `start`부터 `dur`초 동안 튀어나온다."""
    x = (t - start) / dur
    if x <= 0:
        return 0.0, 0.0
    return max(0.0, _back_out(x)), min(1.0, x * 3.0)


def _fade(t: float, duration: float, frame_s: float, fade_in: float) -> float:
    """화면 밝기 배율: 처음 `fade_in`초 페이드인, 마지막 0.5초 검은 화면으로(마지막 프레임은 0)."""
    k = 1.0
    if fade_in > 0:
        k = min(k, t / fade_in)
    last = duration - frame_s
    start = last - (FADE_OUT_S - frame_s)
    if t > start:
        k = min(k, max(0.0, (last - t) / max(1e-6, last - start)))
    return max(0.0, min(1.0, k))


def _paste_scaled(img: Image.Image, im: Image.Image, cx: float, cy: float, scale: float, alpha: float) -> None:
    """`im`을 (cx, cy) 가운데에 `scale` 배율, `alpha` 불투명도로 얹는다."""
    if scale <= 0.01 or alpha <= 0.0:
        return
    if abs(scale - 1.0) > 1e-3:
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.BILINEAR)
    if alpha < 1.0:
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda a: int(a * alpha)))
    img.paste(im, (int(round(cx - im.width / 2)), int(round(cy - im.height / 2))), im)


# ---- 입자 ----
def _sparkle_sprite(size: int, color: tuple[int, int, int]) -> Image.Image:
    """네 갈래 반짝이."""
    s = max(6, size)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c, r, w = s / 2, s / 2, s * 0.13
    d.polygon([(c, 0), (c + w, c - w), (s, c), (c + w, c + w), (c, s), (c - w, c + w), (0, c), (c - w, c - w)],
              fill=(*color, 235))
    d.ellipse((c - w * 1.2, c - w * 1.2, c + w * 1.2, c + w * 1.2), fill=(255, 255, 255, 255))
    return img


def _bubble_sprite(size: int) -> Image.Image:
    """비눗방울: 옅은 속, 흰 테두리, 반짝 하이라이트."""
    s = max(8, size)
    k = 4  # 크게 그려 줄여 부드럽게
    big = Image.new("RGBA", (s * k, s * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    S = s * k
    d.ellipse((0, 0, S - 1, S - 1), fill=(255, 255, 255, 60), outline=(255, 255, 255, 210), width=max(2, S // 22))
    d.ellipse((S * 0.2, S * 0.16, S * 0.42, S * 0.34), fill=(255, 255, 255, 230))
    d.ellipse((S * 0.62, S * 0.66, S * 0.72, S * 0.76), fill=(255, 255, 255, 150))
    return big.resize((s, s), Image.LANCZOS)


def _confetti_sprite(w: int, h: int, color: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (max(2, w), max(2, h)), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=max(1, min(w, h) // 3),
                                          fill=(*color, 240))
    return img


class _Particles:
    """테마 입자. 위치는 시드로 정해 같은 카드는 늘 같게 그린다."""

    def __init__(self, kind: str, width: int, height: int, seed: int) -> None:
        self.kind, self.w, self.h = kind, width, height
        rnd = random.Random(seed)
        self.items: list[dict[str, Any]] = []
        if kind == "sparkle":
            colors = ((255, 214, 90), (255, 160, 190), (255, 255, 255), (190, 160, 255))
            for _ in range(22):
                size = int(height * rnd.uniform(0.025, 0.055))
                self.items.append({"x": rnd.uniform(0.03, 0.97), "y": rnd.uniform(0.04, 0.96),
                                   "sprite": _sparkle_sprite(size, rnd.choice(colors)),
                                   "hz": rnd.uniform(0.7, 1.5), "ph": rnd.uniform(0, 1)})
        elif kind == "bubble":
            for _ in range(16):
                size = int(height * rnd.uniform(0.045, 0.13))
                self.items.append({"x": rnd.uniform(0.03, 0.97), "y0": rnd.uniform(0.0, 1.3),
                                   "speed": rnd.uniform(0.16, 0.34), "sway": rnd.uniform(0.006, 0.02),
                                   "hz": rnd.uniform(0.4, 0.9), "ph": rnd.uniform(0, 6.3),
                                   "sprite": _bubble_sprite(size)})
        elif kind == "confetti":
            colors = ((255, 120, 160), (90, 180, 255), (120, 220, 170), (255, 200, 70), (190, 140, 255))
            for _ in range(46):
                w = int(height * rnd.uniform(0.014, 0.022))
                self.items.append({"x": rnd.uniform(0.0, 1.0), "y0": rnd.uniform(-1.2, 0.9),
                                   "speed": rnd.uniform(0.22, 0.42), "sway": rnd.uniform(0.008, 0.025),
                                   "hz": rnd.uniform(0.5, 1.2), "ph": rnd.uniform(0, 6.3),
                                   "spin": rnd.uniform(-260, 260), "rot0": rnd.uniform(0, 360),
                                   "sprite": _confetti_sprite(w, int(w * rnd.uniform(1.6, 2.4)),
                                                              rnd.choice(colors))})

    def draw(self, img: Image.Image, t: float) -> None:
        W, H = self.w, self.h
        for it in self.items:
            if self.kind == "sparkle":
                k = 0.5 + 0.5 * math.sin(2 * math.pi * (it["hz"] * t + it["ph"]))
                _paste_scaled(img, it["sprite"], it["x"] * W, it["y"] * H, 0.35 + 0.75 * k, 0.35 + 0.65 * k)
            elif self.kind == "bubble":
                y = (it["y0"] - it["speed"] * t) % 1.3 - 0.15
                x = it["x"] + it["sway"] * math.sin(2 * math.pi * it["hz"] * t + it["ph"])
                _paste_scaled(img, it["sprite"], x * W, y * H, 1.0, 1.0)
            else:  # confetti
                y = (it["y0"] + it["speed"] * t) % 2.1 - 0.1
                if y < -0.08 or y > 1.08:
                    continue
                x = it["x"] + it["sway"] * math.sin(2 * math.pi * it["hz"] * t + it["ph"])
                sp = it["sprite"].rotate(it["rot0"] + it["spin"] * t, expand=True, resample=Image.BILINEAR)
                img.paste(sp, (int(x * W - sp.width / 2), int(y * H - sp.height / 2)), sp)


# ---- 프레임 ----
def _frames(width: int, height: int, fps: float, duration: float, theme_name: str,
            texts: Sequence[tuple[Image.Image, float, float, float, float]],
            stickers: Sequence[tuple[Image.Image, float, float]], sticker_start: float, fade_in: float,
            seed: int, photos: Sequence[tuple[Any, float, float, float, float]] = ()) -> Any:
    """프레임 RGB 바이트를 차례로 낸다.

    `texts`: (글자 RGBA, 가운데 x, 가운데 y(px), 튀어나오는 시작초, 튀는 길이). 배경 → 입자 → 영상 액자 → 스티커 →
    글자 순서. `photos`: (프레임마다 액자 RGBA를 내는 반복자, 가운데 x, 가운데 y(비율), 튀어나오는 시작초, 둥실거림 폭).
    """
    bg = background(width, height, theme_name)
    particles = _Particles(theme(theme_name)["particle"], width, height, seed)
    n = int(round(duration * fps))
    frame_s = 1.0 / fps
    for k in range(n):
        t = k * frame_s
        img = bg.copy()
        particles.draw(img, t)
        for i, (cards, cx, cy, start, sway) in enumerate(photos):
            card = next(cards)
            s, a = _pop(t, start, FRAME_POP_S)
            bob = sway * height * math.sin(2 * math.pi * (0.4 * t + i * 0.3))
            _paste_scaled(img, card, cx * width, cy * height + bob, s, a)
        for i, (im, cx, cy) in enumerate(stickers):
            s, a = _pop(t, sticker_start + 0.08 * i, 0.45)
            bob = BOB * height * math.sin(2 * math.pi * (BOB_HZ * t + i * 0.23))
            _paste_scaled(img, im, cx * width, cy * height + bob, s, a)
        for im, cx, cy, start, dur in texts:
            s, a = _pop(t, start, dur)
            _paste_scaled(img, im, cx, cy, s, a)
        f = _fade(t, duration, frame_s, fade_in)
        arr = np.asarray(img, dtype=np.uint8)
        if f < 1.0:
            arr = (arr.astype(np.float32) * f).astype(np.uint8)
        yield arr.tobytes()


# ---- 소리 ----
# (시작초, 주파수, 세기). 인트로는 0.25초에 시작, 아웃트로는 인사(0.35초)에 맞춘다.
_MUSICBOX_INTRO = tuple((0.25 + 0.2 * i, f, 1.0) for i, f in enumerate((_C6, _C6, _G6, _G6, _A6, _A6, _G6)))
_MUSICBOX_OUTRO = tuple((0.40 + 0.2 * i, f, 1.0) for i, f in enumerate((_F6, _F6, _E6, _E6, _D6, _D6, _C6)))
_MARIMBA_INTRO = ((0.20, _C5, 1.0), (0.32, _E5, 0.9), (0.44, _G5, 0.9), (0.56, _C6, 1.0),
                  (0.86, _G5, 0.8), (1.00, _C6, 1.0), (1.00, _E6, 0.7))
_MARIMBA_OUTRO = ((0.40, _C6, 1.0), (0.52, _G5, 0.9), (0.64, _E5, 0.9), (0.76, _C5, 1.0),
                  (1.05, _C5, 0.8), (1.05, _G5, 0.7), (1.05, _C6, 0.9))
_TIMBRES = {
    # (배음 배수, 세기) 목록, 감쇠, 울림(aecho)
    "musicbox": (((1.0, 1.0), (2.0, 0.22), (3.0, 0.08), (5.4, 0.05)), 3.2, "aecho=0.8:0.6:70|140:0.3|0.18"),
    "marimba": (((1.0, 1.0), (4.0, 0.28), (9.9, 0.05)), 7.5, "aecho=0.8:0.5:50:0.15"),
}
_NOTES = {("musicbox", "intro"): _MUSICBOX_INTRO, ("musicbox", "outro"): _MUSICBOX_OUTRO,
          ("marimba", "intro"): _MARIMBA_INTRO, ("marimba", "outro"): _MARIMBA_OUTRO}


def _card_notes(timbre: str, kind: str, duration: float) -> tuple[tuple[float, float, float], ...]:
    """합성 소리의 음. 긴 아웃트로는 액자가 나오는 동안 인트로 소절을, 인사가 나올 때 아웃트로 소절을 낸다."""
    notes = _NOTES[(timbre, kind)]
    if kind != "outro" or duration <= OLD_OUTRO_S + 0.05:
        return notes
    late = OUTRO_FRAME_TEXT_AT - OUTRO_TEXT_AT
    return (*((t + 0.6, f, a) for t, f, a in _NOTES[(timbre, "intro")]), *((t + late, f, a) for t, f, a in notes))


def chime_expr(notes: Sequence[Sequence[float]], partials: Sequence[tuple[float, float]] = _TIMBRES["musicbox"][0],
               decay: float = 3.2) -> str:
    """`aevalsrc` 식: 음마다 배음들, 짧은 어택, 지수 감쇠. `notes`는 (시작초, 주파수[, 세기])."""
    parts = []
    for note in notes:
        t0, f = float(note[0]), float(note[1])
        amp = float(note[2]) if len(note) > 2 else 1.0
        d = f"(t-{t0:.3f})"
        tone = "+".join(f"{w:.3f}*sin({2 * k:.3f}*PI*{f:.2f}*{d})" for k, w in partials)
        parts.append(f"if(gte(t,{t0:.3f}),{amp:.2f}*({tone})*exp(-{decay:.2f}*{d})*min(1,{d}*200),0)")
    return "0.2*(" + "+".join(parts) + ")"


def _normalize_card_audio(raw: Path, path: Path) -> Path:
    """약 −20 LUFS(피크 −3 dB 이하) 48kHz 스테레오 WAV로 맞춘다."""
    from .audio_mix import measure_ebur128

    lo = measure_ebur128(raw)
    gain = 0.0
    if math.isfinite(lo.integrated_lufs):
        gain = CARD_LUFS - lo.integrated_lufs
    if math.isfinite(lo.true_peak_db):
        gain = min(gain, CARD_PEAK_DB - lo.true_peak_db)
    run_ffmpeg(["-v", "error", "-y", "-i", str(raw), "-af", f"volume={gain:.2f}dB",
                "-ac", "2", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(path)])
    raw.unlink(missing_ok=True)
    return path


def write_card_audio(path: Path, sound: str, kind: str, duration: float, bgm: Path | None = None) -> Path:
    """카드 소리 WAV를 쓴다. bgm은 `bgm` 곡 앞부분(없으면 musicbox), 나머지는 합성."""
    raw = path.with_name(path.stem + "_raw.wav")
    fade_st = max(0.0, duration - FADE_OUT_S)
    if sound == "bgm" and bgm is not None and Path(bgm).is_file():
        start = 0.0 if kind == "intro" else OUTRO_TEXT_AT
        run_ffmpeg(["-v", "error", "-y", "-t", f"{duration - start:.3f}", "-i", str(bgm),
                    "-af", f"afade=t=in:d=0.12,adelay={int(start * 1000)}:all=1,apad,atrim=0:{duration:.3f},"
                           f"afade=t=out:st={fade_st - 0.2:.3f}:d={FADE_OUT_S + 0.2:.3f}",
                    "-ac", "2", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(raw)])
        return _normalize_card_audio(raw, path)
    timbre = sound if sound in _TIMBRES else "musicbox"
    partials, decay, reverb = _TIMBRES[timbre]
    notes = _card_notes(timbre, kind, duration)
    run_ffmpeg(["-v", "error", "-y", "-f", "lavfi", "-i",
                f"aevalsrc='{chime_expr(notes, partials, decay)}':s={SAMPLE_RATE}:d={duration:.3f}",
                "-af", f"{reverb},afade=t=out:st={fade_st:.3f}:d={FADE_OUT_S:.3f}",
                "-ac", "2", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(raw)])
    return _normalize_card_audio(raw, path)


# ---- 인코딩 ----
def _encode(path: Path, frames, width: int, height: int, fps: float, duration: float, audio: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.mp4")
    cmd = [tool_path("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", rate_str(fps), "-i", "pipe:0",
           "-i", str(audio),
           "-map", "0:v", "-map", "1:a", "-af", f"apad,atrim=0:{duration:.3f}",
           "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "256k", "-ar", str(SAMPLE_RATE), "-ac", "2",
           "-t", f"{duration:.3f}", "-movflags", "+faststart", str(tmp)]
    with tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
        except OSError as e:
            raise MediaError(f"ffmpeg 실행 실패: {e}", cmd=cmd) from e
        try:
            for buf in frames:
                proc.stdin.write(buf)
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
        code = proc.wait()
        if code != 0:
            err.seek(0)
            raise MediaError(f"ffmpeg 종료 코드 {code}(카드 인코딩)", cmd=cmd, returncode=code,
                             stderr_tail=_tail(err.read().decode("utf-8", "replace")))
    os.replace(tmp, path)


def _meta_path(path: Path) -> Path:
    return path.with_suffix(".json")


def _cached(path: Path, meta: Mapping[str, Any]) -> bool:
    mp = _meta_path(path)
    if not (path.is_file() and mp.is_file()):
        return False
    try:
        return json.loads(mp.read_text(encoding="utf-8")) == dict(meta)
    except (OSError, ValueError):
        return False


def _check_size(width: int, height: int, fps: float) -> None:
    if width <= 0 or height <= 0 or fps <= 0:
        raise IntroError(f"크기·fps가 잘못됨: {width}x{height}@{fps}")


def _render_card(path: Path, meta: dict[str, Any], kind: str, width: int, height: int, fps: float,
                 duration: float, texts, stickers, sticker_start: float, fade_in: float, sound: str,
                 bgm: Path | None, photos: Sequence[tuple[Any, float, float, float, float]] = ()) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    audio = path.with_name(path.stem + "_sound.wav")
    write_card_audio(audio, sound, kind, duration, bgm)
    try:
        _encode(path, _frames(width, height, fps, duration, meta["theme"], texts, stickers, sticker_start,
                              fade_in, seed=7 if kind == "intro" else 11, photos=photos),
                width, height, fps, duration, audio)
    finally:
        audio.unlink(missing_ok=True)
    _meta_path(path).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return path


def _sound_for(theme_name: str, sound: str | None, bgm: Path | None) -> tuple[str, Path | None]:
    s = sound if sound in CARD_SOUNDS else theme(theme_name)["sound"]
    if s == "bgm" and (bgm is None or not Path(bgm).is_file()):
        return "musicbox", None
    return s, (Path(bgm) if s == "bgm" else None)


def make_intro(path: str | os.PathLike[str], name: str, number: int, width: int, height: int,
               fps: float, *, prefix: str = DEFAULT_TITLE_PREFIX, dates: str = "",
               theme_name: str = DEFAULT_THEME, sound: str | None = None,
               bgm: str | os.PathLike[str] | None = None,
               clip: tuple[str | os.PathLike[str], float, float] | None = None) -> Path:
    """5.0초 인트로 카드를 `path`에 만든다(같은 글·해상도·테마·소리·액자 장면이면 다시 만들지 않는다).

    글은 값으로 받는다: 아이 이름 `name`, 주차 `number`, 제목 앞말 `prefix`, 날짜 범위 `dates`(`intro_lines`).
    `clip`(원본 경로, 시작 초, 길이 초)을 주면 왼쪽 액자 안에서 그 원본을 소리 없이 재생한다(영상 액자 배치)."""
    path = Path(path)
    width, height, fps = int(width), int(height), float(fps)
    _check_size(width, height, fps)
    theme_name = theme_name if theme_name in THEMES else DEFAULT_THEME
    snd, bgm_path = _sound_for(theme_name, sound, Path(bgm) if bgm else None)
    head, sub, dates = intro_lines(name, number, prefix, dates)
    meta = {"kind": "intro", "head": head, "sub": sub, "dates": dates, "width": width, "height": height,
            "fps": fps, "version": VERSION, "theme": theme_name, "sound": snd, "bgm": str(bgm_path or ""),
            "duration": INTRO_S}
    src_size, tonemap = None, False
    if clip is not None:
        meta["clip"], src_size, tonemap = _clip_info(clip)
    if _cached(path, meta):
        return path
    th = theme(theme_name)
    scale = FRAME_TITLE_SCALE if clip is not None else 0.2
    title_img = _text_image(head, FONT_CUTE, round(height * scale), th["title"], max(3, round(height * 0.016)),
                            th["shadow"], round(height * 0.014))
    badge = _badge_image(sub, height, th["badge"])
    lines: list[tuple[Image.Image, float]] = [(title_img, 0.15), (badge, 0.55)]
    if dates:
        lines.append((_text_image(dates, FONT_DATES, round(height * 0.05), th["dates"],
                                  max(2, round(height * 0.006))), 0.8))
    gap = round(height * 0.03)
    total = sum(im.height for im, _ in lines) + gap * (len(lines) - 1)
    y = (height - total) / 2
    cx = width * FRAME_TEXT_CX if clip is not None else width / 2
    texts = []
    for im, start in lines:
        texts.append((im, cx, y + im.height / 2, start, 0.5))
        y += im.height + gap
    if clip is None:
        return _render_card(path, meta, "intro", width, height, fps, INTRO_S, texts,
                            _sticker_images(th["intro_stickers"], height), 0.1, FADE_IN_S, snd, bgm_path)
    photo = _frame_cards(Path(clip[0]), float(clip[1]), float(clip[2]), width, height, fps,
                         int(round(INTRO_S * fps)), src_size, tonemap)
    try:
        return _render_card(path, meta, "intro", width, height, fps, INTRO_S, texts,
                            _sticker_images(th["intro_stickers"], height, FRAME_STICKER_SPOTS), 0.1, FADE_IN_S,
                            snd, bgm_path, photos=[(photo, FRAME_CX, FRAME_CY, FRAME_POP_AT, 0.0)])
    finally:
        photo.close()


def _clip_info(clip: tuple[str | os.PathLike[str], float, float]) -> tuple[dict[str, Any], tuple[int, int] | None, bool]:
    """액자 원본의 (카드 기록, 보이는 크기, 표준 범위로 바꿀지). 원본이나 구간이 바뀌면 기록이 달라져 카드를 다시 만든다."""
    src = Path(clip[0])
    info = probe(src)
    tonemap = fit.hdr_tonemap(getattr(info, "hdr", False))
    st = src.stat()
    meta = {"name": src.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
            "start": round(float(clip[1]), 3), "dur": round(float(clip[2]), 3)}
    if tonemap:  # 변환 필터가 나중에 생기면 다시 만든다
        meta["hdr"] = "bt709"
    return meta, fit.info_display_size(info), tonemap


def frame_filter(pw: int, ph: int, fps: float, src_size: Sequence[int] | None = None, tonemap: bool = False) -> str:
    """원본을 액자 안 크기 `pw×ph`로 맞추는 필터 글. HDR 원본은 표준 범위로 바꾸고, 화면 비율이 액자와 다른
    원본(세로·4:3)은 구간 렌더처럼 흐린 배경 위에 통째로 올린다(`fit.fit_filter`. 꽉 채워 자르면 얼굴이 잘린다)."""
    tone = f"{fit.hdr_chain()}," if tonemap else ""
    if src_size is not None and fit.needs_fill(src_size[0], src_size[1], pw, ph):
        size = fit.fit_filter(pw, ph, src_size)
    else:
        size = f"scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=lanczos,crop={pw}:{ph}"
    return f"fps={rate_str(fps)},{tone}{size},format=rgb24"


def _frame_cards(src: Path, start: float, dur: float, width: int, height: int, fps: float, n: int,
                 src_size: Sequence[int] | None = None, tonemap: bool = False,
                 frame_w: float = FRAME_W, tilt: float = FRAME_TILT) -> Any:
    """영상 액자 RGBA를 `n`장 낸다: 원본 `start`부터 `dur`초를 소리 없이 액자 안 크기로 읽어(ffmpeg) 흰 둥근
    액자·그림자에 넣고 `tilt`도 기울인다. 원본 프레임이 모자라면 마지막 화면을 되풀이한다."""
    pw = 2 * round(width * frame_w / 2)
    ph = 2 * round(pw * 9 / 16 / 2)
    border, rad = round(height * 0.018), round(height * 0.03)
    pad, drop = max(4, round(height * 0.028)), round(height * 0.011)
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=round(height * 0.02), fill=255)
    fw, fh = pw + border * 2, ph + border * 2
    base = Image.new("RGBA", (fw + pad * 2, fh + pad * 2), (0, 0, 0, 0))
    ImageDraw.Draw(base).rounded_rectangle((pad, pad + drop, pad + fw, pad + fh + drop), radius=rad,
                                           fill=(180, 120, 40, 110))
    base = base.filter(ImageFilter.GaussianBlur(max(1, round(height * 0.013))))
    ImageDraw.Draw(base).rounded_rectangle((pad, pad, pad + fw - 1, pad + fh - 1), radius=rad,
                                           fill=(255, 255, 255, 255))
    cmd = [tool_path("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{max(0.0, start):.3f}",
           "-t", f"{max(0.04, dur):.3f}", "-i", str(src), "-an",
           "-vf", frame_filter(pw, ph, fps, src_size, tonemap), "-f", "rawvideo", "-"]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise IntroError(f"카드 액자 원본을 읽지 못함: {e}") from e
    size = pw * ph * 3
    last: Image.Image | None = None
    try:
        for _ in range(n):
            buf = proc.stdout.read(size) if proc.stdout is not None else b""
            if len(buf) == size:
                last = Image.frombytes("RGB", (pw, ph), buf)
            elif last is None:
                raise IntroError(f"카드 액자 원본에서 화면을 읽지 못함: {src}")
            card = base.copy()
            card.paste(last, (pad + border, pad + border), mask)
            yield card.rotate(tilt, expand=True, resample=Image.BICUBIC)
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        proc.kill()
        proc.wait()


def make_outro(path: str | os.PathLike[str], width: int, height: int, fps: float, *,
               theme_name: str = DEFAULT_THEME, sound: str | None = None,
               bgm: str | os.PathLike[str] | None = None, greeting: str = OUTRO_GREETING,
               duration: float = OUTRO_S,
               clips: Sequence[tuple[str | os.PathLike[str], float, float]] = ()) -> Path:
    """`duration`초 아웃트로 카드를 `path`에 만든다(같은 인사·해상도·테마·소리·액자 장면이면 다시 만들지 않는다).

    `greeting`은 인사 문구(`outro_greeting`: 설정 `[style] outro_greeting`). 빈 값이면 기본 문구.
    `clips`(원본 경로, 시작 초, 길이 초를 `OUTRO_FRAMES`개까지)를 주면 나란한 액자 안에서 소리 없이 재생하고, 인사는
    `OUTRO_FRAME_TEXT_AT`에 아래쪽에 나온다. 없으면 인사만 가운데에 나온다."""
    path = Path(path)
    greeting = str(greeting or "").strip() or OUTRO_GREETING
    width, height, fps = int(width), int(height), float(fps)
    _check_size(width, height, fps)
    theme_name = theme_name if theme_name in THEMES else DEFAULT_THEME
    snd, bgm_path = _sound_for(theme_name, sound, Path(bgm) if bgm else None)
    meta = {"kind": "outro", "width": width, "height": height, "fps": fps, "version": VERSION,
            "theme": theme_name, "sound": snd, "bgm": str(bgm_path or ""), "text": greeting,
            "duration": duration}
    clips = list(clips)[:OUTRO_FRAMES]
    infos = [_clip_info(c) for c in clips]
    if clips:
        meta["clips"] = [m for m, _, _ in infos]
    if _cached(path, meta):
        return path
    th = theme(theme_name)
    greet = _text_image(greeting, FONT_CUTE, round(height * (OUTRO_FRAME_TEXT_SCALE if clips else 0.15)), th["title"],
                        max(3, round(height * 0.014)), th["shadow"], round(height * 0.012))
    if greet.width > width * 0.92:  # 긴 인사는 화면 너비에 맞춰 줄인다
        k = width * 0.92 / greet.width
        greet = greet.resize((max(1, round(greet.width * k)), max(1, round(greet.height * k))), Image.LANCZOS)
    if not clips:
        texts = [(greet, width / 2, height / 2, OUTRO_TEXT_AT, 0.55)]
        return _render_card(path, meta, "outro", width, height, fps, duration, texts,
                            _sticker_images(th["outro_stickers"], height), 0.3, 0.0, snd, bgm_path)
    texts = [(greet, width / 2, height * OUTRO_FRAME_TEXT_CY, OUTRO_FRAME_TEXT_AT, 0.55)]
    n = int(round(duration * fps))
    photos = [(_frame_cards(Path(src), float(start), float(dur), width, height, fps, n, size, tonemap,
                            OUTRO_FRAME_W, tilt), cx, cy, at, OUTRO_FRAME_BOB)
              for (src, start, dur), (_, size, tonemap), (cx, cy, tilt), at
              in zip(clips, infos, OUTRO_FRAME_SPOTS[len(clips)], OUTRO_FRAME_POPS)]
    try:
        return _render_card(path, meta, "outro", width, height, fps, duration, texts,
                            _sticker_images(th["outro_stickers"], height, OUTRO_FRAME_STICKER_SPOTS), 0.3, 0.0,
                            snd, bgm_path, photos=photos)
    finally:
        for p in photos:
            p[0].close()


# ---- 설정 연결 ----
def card_setting(settings: Mapping[str, Any] | None, kind: str) -> str:
    """설정 `style.<kind>` 값(없으면 `generated`)."""
    if kind not in ("intro", "outro"):
        raise ValueError(f"kind는 intro|outro: {kind}")
    value = ((settings or {}).get("style") or {}).get(kind)
    return str(value).strip() if value not in (None, "") else GENERATED


def _repo_path(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else ASSETS_DIR.parent / path


def configured_file(settings: Mapping[str, Any] | None, kind: str) -> Path | None:
    """설정이 파일 경로면 그 경로, `generated`면 None."""
    value = card_setting(settings, kind)
    return None if value == GENERATED else _repo_path(value)


def card_duration(settings: Mapping[str, Any] | None, kind: str) -> float:
    """카드 길이: 설정 파일이 있으면 그 길이, 아니면 만들 카드 길이(인트로 5.0초, 아웃트로 8.0초나 편집 목록에 적힌 길이)."""
    f = configured_file(settings, kind)
    if f is not None and f.is_file():
        return probe(f).duration_s
    if kind == "intro":
        return INTRO_S
    return float(((settings or {}).get("style") or {}).get(_EDL_OUTRO_S) or OUTRO_S)


_EDL_OUTRO_S = "_edl_outro_s"  # `settings_for_edl`이 넣는 안쪽 값(사용자 설정이 아니다)


def settings_for_edl(settings: Mapping[str, Any] | None, edl: Any) -> dict[str, Any]:
    """이 편집 목록(모델 또는 dict)의 카드에 쓸 설정. 아웃트로를 편집할 때 적은 길이(`outro_s`)로, 기록이 없으면(예전 주차)
    `OLD_OUTRO_S`로 만든다. 이미 만든 영상의 길이와 시각이 달라지지 않게 렌더·시간표가 모두 이 설정을 쓴다."""
    settings = dict(settings or {})
    made = edl.get("outro_s") if isinstance(edl, Mapping) else getattr(edl, "outro_s", None)
    return {**settings, "style": {**(settings.get("style") or {}), _EDL_OUTRO_S: float(made or OLD_OUTRO_S)}}


def card_style(settings: Mapping[str, Any] | None) -> tuple[str, str | None]:
    """설정 `[style] card_theme`·`card_sound`(소리가 비면 테마 기본)."""
    style = (settings or {}).get("style") or {}
    name = str(style.get("card_theme") or DEFAULT_THEME)
    sound = str(style.get("card_sound") or "") or None
    return (name if name in THEMES else DEFAULT_THEME), (sound if sound in CARD_SOUNDS else None)


def favorite_bgm(settings: Mapping[str, Any] | None) -> Path | None:
    """좋아하는 분위기(`sound.favorite_moods`) 폴더의 첫 곡(이름순). 없으면 None."""
    settings = settings or {}
    lib = settings.get("library_dir")
    moods = (settings.get("sound") or {}).get("favorite_moods") or []
    if isinstance(moods, str):
        moods = [moods]
    if not lib:
        return None
    for mood in moods:
        d = Path(lib) / "bgm" / str(mood)
        if d.is_dir():
            files = sorted(p for p in d.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a"))
            if files:
                return files[0]
    return None


def resolve_card(kind: str, settings: Mapping[str, Any] | None, render_dir: str | os.PathLike[str], *,
                 title: str = "", number: int = 0, week: Mapping[str, Any] | None = None,
                 clip: tuple[str | os.PathLike[str], float, float] | None = None,
                 clips: Sequence[tuple[str | os.PathLike[str], float, float]] = ()) -> Path:
    """렌더가 실제로 쓸 인트로·아웃트로 파일. `generated`면 `render_dir/<kind>.mp4`를 (필요하면) 만든다.

    인트로 글은 제목 글(`title`, 호환을 위해 받지만 쓰지 않는다)을 다시 읽지 않고 값으로 만든다: 아이 이름은 프로필,
    앞말은 설정 `[style] title_prefix`, 주차는 `number`(없으면 `week["number"]`), 날짜 범위는 manifest 주 정보
    `week`의 `start`·`end`. 아웃트로 인사는 설정 `[style] outro_greeting`.
    `clip`은 인트로 액자, `clips`는 아웃트로 액자들에 재생할 원본(`make_intro`, `make_outro`)."""
    f = configured_file(settings, kind)
    if f is not None:
        if not f.is_file():
            raise IntroError(f"설정 style.{kind}의 파일이 없음: {f}")
        return f
    from .graphics import output_size

    width, height = output_size(settings)
    fps = float(((settings or {}).get("output") or {}).get("fps", 30) or 30)
    out = Path(render_dir) / f"{kind}.mp4"
    name, sound = card_style(settings)
    bgm = favorite_bgm(settings)
    if kind == "intro":
        try:
            n = int(number or (week or {}).get("number") or 0)
        except (TypeError, ValueError):
            n = 0
        return make_intro(out, profile.child_name(settings), n, width, height, fps,
                          prefix=title_prefix(settings), dates=week_dates(week),
                          theme_name=name, sound=sound, bgm=bgm, clip=clip)
    return make_outro(out, width, height, fps, theme_name=name, sound=sound, bgm=bgm,
                      greeting=outro_greeting(settings), duration=card_duration(settings, "outro"), clips=clips)

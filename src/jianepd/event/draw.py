"""이벤트 영상의 그림 조각: 글자, 알약 상자, 스티커, 반짝이, 물방울 바탕.

제목·날짜·마무리 화면의 크기·위치 숫자는 1280×720 기준으로 적고 `px()`가 출력 크기에 맞춘다. 출력 크기는 화면을
그리는 프로세스가 시작할 때 `set_width`로 정한다.

Jua에 없는 글자(`…`, `·`, `♪` 등)는 `graphics.text_runs`로 나눠 Pretendard로 이어 그린다. 글을 그리거나 폭을 잴 때는
`draw.text`·`getlength` 대신 `write`·`length`·`bbox`를 쓴다.
"""

from __future__ import annotations

import math
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .. import graphics as G

COCOA = (59, 42, 34)
CREAM = (255, 246, 228)
DOT = (255, 231, 184)
WHITE = (255, 255, 255)
MINT = (138, 219, 184)
GOLD = (255, 206, 74)
CORAL = (255, 107, 94)
PINK = (255, 159, 176)

W, H = 3840, 2160
_cache: dict[Any, Image.Image] = {}


def set_width(width: int) -> None:
    global W, H
    if width != W:
        _cache.clear()
    W, H = int(width), int(width) * 9 // 16


def px(v: float) -> int:
    return int(round(v * W / 1280))


# ---------- 글자 ----------

def length(text: str, size: int) -> float:
    return G.runs_length(G.text_runs(text), size)


def bbox(text: str, size: int, stroke: int = 0) -> tuple[int, int, int, int]:
    return G.runs_bbox(G.text_runs(text), size, stroke)


def write(d: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, size: int, fill: Any, anchor: str = "la",
          stroke: int = 0, stroke_fill: Any = None) -> None:
    """글 한 줄. `anchor`는 la(왼쪽 위), lm(왼쪽 가운데), mm(한가운데)이다."""
    x, y = xy
    if anchor != "la":
        y -= sum(ImageFont.truetype(str(G.BUBBLE_FONT), size).getmetrics()) / 2
        x -= length(text, size) / 2 if anchor == "mm" else 0
    G.draw_runs(d, (x, y), G.text_runs(text), size, fill, stroke, stroke_fill)


# ---------- 움직임 ----------

def ease_back(t: float) -> float:
    """0→1로 가며 살짝 넘쳤다가 돌아온다"""
    t = max(0.0, min(1.0, t)) - 1
    return 1 + 2.70158 * t ** 3 + 1.70158 * t ** 2


# ---------- 조각 ----------

def sticker(name: str, size: float) -> Image.Image:
    k = ("st", name, size)
    if k not in _cache:
        _cache[k] = Image.open(G.STICKERS_DIR / f"{name}.png").convert("RGBA").resize((px(size),) * 2, Image.LANCZOS)
    return _cache[k]


def deco(text: str, size: float, fill: Any) -> Image.Image:
    """예능 제목 글자: 채움색 + 코코아 외곽선 + 흰 외곽선 + 아래 코코아 그림자"""
    k = ("deco", text, size, fill)
    if k not in _cache:
        fs, so, si, sh = px(size), px(size * 0.075), px(size * 0.035), px(max(4, size * 0.05))
        b, pad = bbox(text, fs, so), px(10)
        img = Image.new("RGBA", (b[2] - b[0] + pad * 2, b[3] - b[1] + pad * 2 + sh), (0, 0, 0, 0))
        d, x, y = ImageDraw.Draw(img), pad - b[0], pad - b[1]
        write(d, (x, y + sh), text, fs, COCOA, stroke=so, stroke_fill=COCOA)
        write(d, (x, y), text, fs, WHITE, stroke=so, stroke_fill=WHITE)
        write(d, (x, y), text, fs, fill, stroke=si, stroke_fill=COCOA)
        _cache[k] = img
    return _cache[k]


def deco_width(text: str, size: float) -> float:
    return length(text, px(size)) + px(size * 0.14) * (len(text) - 1)


def deco_chars(text: str, size: float, fill: Any) -> list[tuple[Image.Image, float]]:
    """글자마다 따로 움직이도록 글자 조각과 줄 안의 가운데 x(1280 기준, 줄 가운데가 0)"""
    fs, track, total = px(size), px(size * 0.14), deco_width(text, size)
    out = []
    for i, ch in enumerate(text):
        if ch != " ":
            x0 = (length(text[:i], fs) if i else 0) + track * i
            out.append((deco(ch, size, fill), (x0 + length(ch, fs) / 2 - total / 2) / (W / 1280)))
    return out


def line(text: str, size: float, color: Any, maxw: float = 1040) -> list[tuple[Image.Image, float]]:
    """화면 폭에 맞게 줄인 제목 글자 한 줄"""
    while deco_width(text, size) > px(maxw):
        size -= 2
    return deco_chars(text, size, color)


def pill(text: str, size: float, bg: Any, maxw: float = 1100) -> Image.Image:
    """알약 모양 상자 안의 한 줄"""
    k = ("pill", text, size, bg)
    if k not in _cache:
        while length(text, px(size)) + px(size * 1.4) > px(maxw):
            size -= 2
        b, h, sh = bbox(text, px(size)), px(size * 1.65), px(6)
        w = b[2] - b[0] + px(size * 1.4)
        img = Image.new("RGBA", (w + px(4), h + sh + px(4)), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, sh, w, h + sh), h // 2, fill=COCOA)
        d.rounded_rectangle((0, 0, w, h), h // 2, fill=bg, outline=COCOA, width=px(4))
        write(d, (w / 2, h / 2), text, px(size), COCOA, "mm")
        _cache[k] = img
    return _cache[k]


def sparkle(size: float, color: Any) -> Image.Image:
    """네 갈래 반짝이(코코아 테두리)"""
    k = ("spk", size, color)
    if k not in _cache:
        img = Image.new("RGBA", (px(size),) * 2, (0, 0, 0, 0))
        c = px(size) / 2
        for r, w, col in ((c * 0.98, 0.32, COCOA), (c * 0.78, 0.30, color)):
            pts = [(c + (r if i % 2 == 0 else r * w) * math.cos(math.pi / 4 * i - math.pi / 2),
                    c + (r if i % 2 == 0 else r * w) * math.sin(math.pi / 4 * i - math.pi / 2)) for i in range(8)]
            ImageDraw.Draw(img).polygon(pts, fill=col)
        _cache[k] = img
    return _cache[k]


def put(canvas: Image.Image, im: Image.Image, cx: float, cy: float, scale: float = 1.0, rot: float = 0.0) -> None:
    """조각을 (cx, cy)(1280×720 기준) 가운데에 크기·회전을 바꿔 붙인다"""
    if scale <= 0.02:
        return
    if abs(scale - 1) > 1e-3:
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.BICUBIC)
    if abs(rot) > 0.05:
        im = im.rotate(rot, resample=Image.BICUBIC, expand=True)
    x, y = int(px(cx) - im.width / 2), int(px(cy) - im.height / 2)
    if x + im.width <= 0 or y + im.height <= 0 or x >= canvas.width or y >= canvas.height:
        return
    canvas.alpha_composite(im, (max(0, x), max(0, y)), (max(0, -x), max(0, -y)))


def title_line(canvas: Image.Image, chars: list[tuple[Image.Image, float]], cx: float, cy: float, t0: float, t: float,
               step: float = 0.06) -> None:
    """글자를 하나씩 튀어나오게 하고, 나온 뒤에는 살짝 일렁이게 한다"""
    for i, (img, dx) in enumerate(chars):
        p = t - t0 - i * step
        if p > 0:
            wave = math.sin(t * 5.0 + i * 0.7) * 4 if p > 0.6 else 0
            put(canvas, img, cx + dx, cy + wave, ease_back(p / 0.35), 0 if p > 0.35 else (1 - p / 0.35) * 15)


# ---------- 바탕과 장식 ----------

def dots_bg(t: float) -> Image.Image:
    """크림 바탕에 물방울 무늬가 비스듬히 흘러간다"""
    g = px(60)
    if "dots" not in _cache:
        big = Image.new("RGBA", (W + 2 * g, H + 2 * g), CREAM + (255,))
        d, r = ImageDraw.Draw(big), px(10)
        for j, y in enumerate(range(0, H + 2 * g + 1, g)):
            for x in range(g // 2 if j % 2 else 0, W + 3 * g, g):
                d.ellipse((x - r, y - r, x + r, y + r), fill=DOT)
        _cache["dots"] = big
    o = int(px(25) * t) % (2 * g)
    return _cache["dots"].crop((o, o, o + W, o + H))


STICKERS = (  # 이름, x, y, 크기, 등장 초
    ("star", 140, 130, 120, 0.10), ("sparkling_heart", 1135, 135, 115, 0.18), ("strawberry", 150, 590, 120, 0.26),
    ("chick", 1120, 585, 140, 0.34), ("blossom", 330, 70, 80, 0.42), ("teddy_bear", 960, 650, 95, 0.50),
    ("ribbon", 950, 70, 80, 0.58), ("rainbow", 330, 655, 95, 0.66),
)


def stickers(img: Image.Image, t: float, t0: float = 0.0) -> None:
    for i, (name, x, y, s, a) in enumerate(STICKERS):
        p = t - t0 - a
        if p > 0:
            put(img, sticker(name, s), x, y + math.sin(t * 3 + i) * 6, ease_back(p / 0.4), math.sin(t * 2.2 + i * 1.3) * 8)


def sparkles(img: Image.Image, t: float, t0: float) -> None:
    for i, (x, y, s) in enumerate(((215, 215, 46), (1070, 220, 38), (170, 470, 34), (1105, 470, 50), (640, 120, 30))):
        p = t - t0 - i * 0.15
        if p > 0:
            put(img, sparkle(s, GOLD if i % 2 else WHITE), x, y, ease_back(p / 0.3) * (0.6 + 0.4 * math.sin(t * 7 + i * 2)), t * 40)

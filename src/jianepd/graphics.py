"""그래픽: D-Day·말풍선·스티커 PNG와 ASS 자막 파일.

글자는 ffmpeg `drawtext` 대신 Pillow로 PNG를 만들어 `overlay`로 얹거나(D-Day·말풍선·스티커),
ASS 자막(`fontsdir=`)으로 입힌다(Windows ffmpeg에는 fontconfig가 없다).

크기 기준:
- D-Day: 우측 상단, Pretendard ExtraBold(설정 `[style] dday_font`로 다른 글꼴을 쓸 수 있고, 그 파일이 없으면 Pretendard ExtraBold), 밝은 회색 #DCDAD5, 레이어 불투명도 50%, 옅은 그림자.
  1080p 기준 글자 높이 108px(화면 높이의 10%), 오른쪽 여백 40px, 위 여백 50px. 다른 해상도는 화면 높이에 비례.
  글꼴마다 글자 높이 비율이 달라서 글꼴 크기는 실제 그린 `D+000`의 잉크 높이로 맞춘다.
  한글은 정해진 글꼴로 쓴다: 포인트 자막·말풍선·장소 카드·날짜 꼬리표는 Jua,
  대사 자막·개월·일 줄은 Pretendard. Jua에 없는 글자(`·`·`…`·`♪` 등)는 그 글자만 Pretendard로 그린다(`text_runs`).
- 개월·일 줄: D-Day 아래 8px에 `20개월 18일`(생일 날짜 당일은 `만 20개월`)(Pretendard SemiBold, 숫자 높이 32px), D-Day와 같은 색·불투명도·그림자,
  오른쪽 맞춤. 설정 `[style] age_line`(기본 true). 말풍선이 피하는 D-Day 상자는 이 줄까지다(`dday_box(age_line=True)`).
  날짜 꼬리표가 뜨는 구간에서는 꼬리표가 이 자리에 있다가 사라지면서 개월·일 줄이 나타난다(render가 시각을 정한다).
- 출력 크기는 `output.width/height × render.scale`(`output_size`). 모든 크기·좌표는 이 크기에 비례한다.
- 말풍선: 알약 모양 크림 몸통·분홍 테두리 + 꼬리, Jua. 말하는 사람 머리가 있는 9칸 위치(1 좌상 … 9 우하).
- 자막: 포인트 자막(Jua, 화면 아래 가운데, 색 글자·이중 테두리)과 대사 자막(Pretendard, 화면 아래 반투명 띠),
  아이 대사 자막(`DialogueChild`: Jua, 코코아 글자, 레몬 띠) 세 스타일.

좌표는 모두 픽셀(정수), 시간은 초.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import logging
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import ASSETS_DIR

FONTS_DIR = ASSETS_DIR / "fonts"
STICKERS_DIR = ASSETS_DIR / "stickers"
DDAY_FALLBACK_FONT = FONTS_DIR / "Pretendard-ExtraBold.otf"  # D-Day 글꼴 파일이 없을 때
DDAY_FONT = DDAY_FALLBACK_FONT  # 기본 D-Day 글꼴(설정 `[style] dday_font`가 빈 값일 때)
BUBBLE_FONT = FONTS_DIR / "Jua-Regular.ttf"

log = logging.getLogger(__name__)

BASE_H = 1080  # 측정값의 기준 화면 높이

# ---- D-Day 측정값(1080p 기준) ----
DDAY_TEXT_H = 108  # 글자(대문자·숫자) 높이
DDAY_RIGHT = 40  # 오른쪽 여백
DDAY_TOP = 50  # 위 여백
DDAY_COLOR = (0xDC, 0xDA, 0xD5)
DDAY_OPACITY = 0.5  # 레이어 전체(그림자 포함) 불투명도
DDAY_SHADOW_OFFSET = 3  # 그림자 오른쪽·아래 이동
DDAY_SHADOW_BLUR = 4  # 그림자 흐림 반경
DDAY_SHADOW_ALPHA = 0.45  # 그림자 진하기(레이어 불투명도 적용 전)
DDAY_SAMPLE_TEXT = "D+000"  # 숫자를 모를 때 배치 계산용(세 자리)
DDAY_FADE_START_S = 0.8  # 영상 시작 후 0.8초 뒤
DDAY_FADE_S = 0.5  # 0.5초 페이드인
# 날짜가 바뀌는 구간의 D-Day 애니메이션(날짜가 바뀐 게 잘 보이게)
DDAY_CHANGE_DELAY_S = 0.6  # 구간 시작(장면 전환 겹침) 동안은 앞 날짜를 그대로 보여 준다
DDAY_CHANGE_S = 2.2  # 바뀌는 동작 길이: 앞 숫자가 위로 빠지고 새 숫자가 튀어 올라와 빛난 뒤 평소 모습으로
DDAY_CHANGE_COLOR = (255, 214, 72)  # 새 숫자 레몬색
DDAY_CHANGE_GLOW = (255, 170, 60)  # 숫자 뒤 빛
# 날짜 꼬리표(날이 바뀔 때 그날 날짜와 요일을 표시). D-Day 바로 아래 오른쪽에 붙는 분홍 알약.
# 떠 있는 동안 개월·일 줄은 숨고, 꼬리표가 사라지면서 나타난다.
DATE_LABEL_PX = 40  # 글자 크기(1080p 기준)
DATE_LABEL_GAP = 22  # D-Day 글자 아래와의 틈
DATE_LABEL_FILL = (255, 98, 140, 240)
DATE_LABEL_S = 3.5  # 화면에 머무는 시간(페이드 포함)
DATE_LABEL_FADE_S = 0.3  # 페이드인·페이드아웃 길이
DATE_LABEL_AFTER_CHANGE_S = 0.35  # 날짜가 바뀌는 구간: 숫자가 바뀌기 시작하고 이만큼 뒤에 뜬다
WEEKDAYS_KO = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일")
# 개월·일 줄(D-Day 아래에 작은 글씨로 "N개월 N일"을 항상 표기, 설정 `[style] age_line`).
# D-Day와 같은 색·불투명도·그림자, 오른쪽 맞춤. Pretendard SemiBold로 그린다.
AGE_LINE_FONT = FONTS_DIR / "Pretendard-SemiBold.otf"
AGE_LINE_TEXT_H = 32  # 숫자 높이(1080p 기준, D-Day 108px의 약 30%)
AGE_LINE_GAP = 8  # D-Day 글자 아래와의 틈
AGE_LINE_SAMPLE_TEXT = "00개월 00일"  # 글을 모를 때 배치 계산용(상자 높이·폭)

# ---- 말풍선(1080p 기준) ----
# 아기자기한 디자인, 말하는 사람 머리의 오른쪽 위나 왼쪽 위에 붙인다.
BUBBLE_FONT_PX = 60
BUBBLE_PAD_X = 40
BUBBLE_PAD_Y = 20
BUBBLE_BORDER = 6
BUBBLE_TAIL_W = 50  # 꼬리 밑변
BUBBLE_TAIL_LEN = 20  # 꼬리 길이
BUBBLE_FILL = (255, 252, 246, 255)  # 크림
BUBBLE_STROKE = (255, 133, 170, 255)  # 분홍
BUBBLE_TEXT = (92, 60, 52, 255)  # 코코아
BUBBLE_SHADOW = (214, 120, 150, 110)
BUBBLE_SHADOW_DY = 6
BUBBLE_SHADOW_BLUR = 6
BUBBLE_DECO = "sparkling_heart"  # 꼬리 반대쪽 위 모서리에 얹는 스티커
BUBBLE_DECO_RATIO = 0.62  # 몸통 높이 대비 스티커 크기
BUBBLE_MARGIN = 40  # 화면 가장자리 여백
BUBBLE_HEAD_GAP = 4  # 꼬리 끝과 머리 사이
HEAD_GUESS_H = 0.16  # 얼굴을 못 찾았을 때 머리 크기(화면 높이 비율)
# 얼굴 검출 상자는 이마~턱만 잡는다. 머리카락·볼까지 가리지 않게 넓혀서 피한다(위로 45%, 옆으로 각 15%, 아래 10%).
FACE_PAD_TOP, FACE_PAD_SIDE, FACE_PAD_BOTTOM = 0.45, 0.15, 0.10
BUBBLE_BELOW_FACE_Y = 0.40  # 얼굴 가운데가 화면 위에서 이 비율보다 위면 말풍선을 얼굴 아래에 둔다
# 꼬리는 말풍선을 놓은 뒤 말하는 사람 얼굴 가운데를 향해 그린다(꼬리가 엉뚱한 곳을 가리켰다).
# 짧고 넓은 볼록한 화살촉 모양이고 방향만 얼굴을 가리킨다(짧아야 덜 가리고 덜 틀린다).
BUBBLE_TAIL_MIN_RATIO = 0.6  # 얼굴이 바로 앞이면 꼬리를 이 비율까지 줄인다
BUBBLE_TAIL_BULGE = 0.45  # 꼬리 옆선이 밖으로 볼록한 정도(밑변 절반 대비)
BUBBLE_TAIL_FACE_GAP = 10  # 꼬리 끝과 얼굴 상자 사이
# 말풍선 몸통과 얼굴(머리카락까지 넓힌 상자) 사이를 이 간격들(1080p 기준) 순서로 벌려 보며 빈자리를 찾는다
BUBBLE_RINGS = (8, 40, 80, 130, 190, 260)
BUBBLE_PREFER_RINGS = 3  # 먼저 고르는 위·아래 쪽은 이만큼의 가까운 간격에서 먼저 본다
BUBBLE_DIAG_DEGREES = (35, 62)  # 대각선 자리의 각도(가로에서)

# ---- 장소 카드(1080p 기준, 좌측 상단) ----
PLACE_FONT_PX = 44
PLACE_LEFT = 40
PLACE_TOP = 44
PLACE_PAD_X = 26
PLACE_PAD_Y = 14
PLACE_BORDER = 5
PLACE_FILL = (255, 251, 240, 238)  # 크림
PLACE_STROKE = (255, 160, 70, 255)  # 레몬 테마 주황
PLACE_PIN = (255, 98, 140, 255)  # 핀 분홍
PLACE_TEXT = (92, 60, 52, 255)
BUBBLE_ANCHORS = (1, 2, 3, 4, 5, 6, 7, 8, 9)  # 말하는 사람 머리가 있는 9칸 위치

# ---- 자막(1080p 기준) ----
ASS_FONT_POINT = "Jua"  # 예능 자막(둥근 글꼴, assets/fonts/Jua-Regular.ttf)
ASS_FONT_DIALOGUE = "Pretendard SemiBold"
POINT_FONT_PX = 88
POINT_OUTLINE = 8  # 안쪽 색 테두리
POINT_OUTER = 18  # 바깥 흰 테두리(아래 층)
POINT_SHADOW = 5
# 예능 자막 색(ASS &HBBGGRR&): (글자, 안쪽 테두리). 자막마다 차례로 돌린다.
POINT_PALETTE = (("&H6BF3FF&", "&H8A5CFF&"), ("&HFFFFFF&", "&H3D8AFF&"), ("&HFFFFFF&", "&HF5A735&"),
                 ("&HE7D6FF&", "&H3C4B8A&"), ("&HFFFFFF&", "&H73B522&"), ("&HFFFFFF&", "&HFF6CA6&"))
POINT_TILT = (-2, 2, 0)  # 살짝 기울기(도)
POINT_MARGIN_V = 150  # 대사 띠와 겹치지 않게 조금 위
DIALOGUE_FONT_PX = 50
DIALOGUE_BOX_PAD = 14  # BorderStyle 3의 띠 여백(Outline 값)
DIALOGUE_MARGIN_V = 48
DIALOGUE_BAND_ALPHA = 0x60  # ASS 알파(00 불투명 ~ FF 투명): 약 62% 불투명한 검은 띠
# 아이 대사 자막(`who == "child"`): Jua, 코코아 #5C3C34 글자(불투명), 레몬 #FFD648 띠(알파 0x26, 약 85% 불투명).
# 글자 크기·띠 여백·위치·두 줄 나누기·페이드는 Dialogue와 같다. 이름표는 붙이지 않는다.
ASS_FONT_DIALOGUE_CHILD = "Jua"
DIALOGUE_CHILD_TEXT = "&H00343C5C"
DIALOGUE_CHILD_BAND = "&H2648D6FF"
DIALOGUE_SOLID_BAND = r"\3a&H00&"  # 띠(BorderStyle 3)를 불투명하게 하는 태그
POINT_DURATION_S = 2.5
DIALOGUE_MIN_S = 1.5
DIALOGUE_MAX_S = 4.0
DIALOGUE_PER_CHAR_S = 0.22
DIALOGUE_DUR_EXTRA_S = 0.3  # 말한 길이(`dur`)가 있으면 말이 끝나고 이만큼 더 보여 준다
DIALOGUE_DUR_MAX_S = 6.0  # `dur`로 늘린 표시 시간의 상한
DIALOGUE_FADE = r"\fad(60,120)"  # 대사 자막의 짧은 페이드(밀리초: 들어올 때, 나갈 때)
DIALOGUE_LINE_RATIO = 0.9  # 대사 한 줄 폭(화면 폭 비율). 넘으면 가운데 가까운 띄어쓰기에서 두 줄로 나눈다
CAPTION_GAP_S = 0.05  # 같은 스타일의 다음 자막과 띄우는 틈


class GraphicsError(RuntimeError):
    """그래픽 생성 실패(글꼴·스티커 없음, 잘못된 위치 등)."""


# ---- 공통 ----
def output_size(settings: Mapping[str, Any] | None = None) -> tuple[int, int]:
    """출력 해상도 × `render.scale`. 짝수로 맞춘다(인코더 요구)."""
    settings = settings or {}
    out = settings.get("output") or {}
    scale = float((settings.get("render") or {}).get("scale", 1.0) or 1.0)
    w = int(out.get("width", 3840)) * scale
    h = int(out.get("height", 2160)) * scale
    return max(2, int(round(w / 2)) * 2), max(2, int(round(h / 2)) * 2)


def _px(value_1080: float, height: int) -> int:
    """1080p 기준 값을 화면 높이 `height`에 맞춘 정수 픽셀로."""
    return int(round(value_1080 * height / BASE_H))


@lru_cache(maxsize=64)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, max(1, int(size)))
    except OSError as e:  # 글꼴 파일 없음
        raise GraphicsError(f"글꼴을 열 수 없음: {path} ({e})") from e


@lru_cache(maxsize=8)
def _text_ratio(path: str, text: str = DDAY_SAMPLE_TEXT) -> float:
    """글꼴 크기 대비 실제 그린 `text`의 잉크 높이 비율(글꼴마다 다르다)."""
    _, top, _, bottom = _ink_bbox(path, 1000, text)
    return (bottom - top) / 1000.0


@lru_cache(maxsize=256)
def _ink_bbox(path: str, size: int, text: str) -> tuple[int, int, int, int]:
    """기준점(앵커 la) 대비 실제 잉크 영역 (l, t, r, b). `getbbox`는 왼쪽 여백(베어링)을 포함해 렌더해서 잰다."""
    font = _font(path, size)
    l, t, r, b = font.getbbox(text)
    pad = max(4, size // 4)
    mask = Image.new("L", (r - min(l, 0) + pad * 2, b - min(t, 0) + pad * 2), 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=font, fill=255)
    box = mask.point(lambda a: 255 if a >= 128 else 0).getbbox()
    if not box:
        return l, t, r, b
    return box[0] - pad, box[1] - pad, box[2] - pad, box[3] - pad


# ---- 글꼴에 없는 글자 ----
# Jua에는 `·`·`…`·`‘ ’`·`♪`·`→` 같은 글자가 없어 Pillow가 네모(.notdef)로 그린다. 그런 글자만 대체 글꼴로
# 같은 크기, 같은 기준선에 이어 그린다. 없는 글자가 없는 글은 조각이 하나라 예전과 픽셀까지 같다.
GLYPH_FALLBACK_FONT = FONTS_DIR / "Pretendard-Bold.otf"  # 카드 글꼴에 없는 글자를 그리는 글꼴
NOTDEF_CHAR = chr(0xFFFF)  # 어느 글꼴에도 없는 글자(.notdef 그림을 얻는 데 쓴다)
GLYPH_ALIASES = {chr(0x2219): chr(0x00B7)}  # `∙`는 두 글꼴에 모두 없어 `·`로 바꿔 그린다
_GLYPH_PROBE_PX = 48  # 글자가 있는지 볼 때 그려 보는 크기

TextRuns = tuple[tuple[str, str], ...]  # (글꼴 파일 경로, 그 글꼴로 그릴 글 조각)들


def _glyph_picture(path: str, ch: str) -> tuple[tuple[int, int], bytes]:
    mask = _font(path, _GLYPH_PROBE_PX).getmask(ch)
    return tuple(mask.size), bytes(mask)


@lru_cache(maxsize=16)
def _notdef_picture(path: str) -> tuple[tuple[int, int], bytes]:
    return _glyph_picture(path, NOTDEF_CHAR)


@lru_cache(maxsize=8192)
def _has_glyph(path: str, ch: str) -> bool:
    return _glyph_picture(path, ch) != _notdef_picture(path)


def has_glyph(path: str | Path, ch: str) -> bool:
    """글꼴 `path`에 글자 `ch`가 있는지. 그 글자의 그림이 `.notdef` 그림과 같으면 없는 것이다(결과는 기억해 둔다).
    공백은 있는 글자로 본다."""
    if not ch or ch.isspace():
        return True
    return _has_glyph(str(path), ch)


@lru_cache(maxsize=1024)
def _text_runs(text: str, main: str, alt: str) -> TextRuns:
    runs: list[list[str]] = []
    for ch in text:
        ch = GLYPH_ALIASES.get(ch, ch)
        if has_glyph(main, ch):
            path = main
        elif has_glyph(alt, ch):
            path = alt
        else:
            continue
        if runs and runs[-1][0] == path:
            runs[-1][1] += ch
        else:
            runs.append([path, ch])
    if not "".join(piece for _, piece in runs).strip():
        return ((main, text),)
    return tuple((path, piece) for path, piece in runs)


def text_runs(text: str, font: str | Path = BUBBLE_FONT, fallback: str | Path | None = None) -> TextRuns:
    """글을 글꼴별 조각 `(글꼴 경로, 글)`들로 나눈다.

    `font`에 있는 글자는 `font`로, 없는 글자는 `fallback`(기본 `GLYPH_FALLBACK_FONT`)으로 그린다. 두 글꼴에 모두
    없는 글자(이모지 등)는 뺀다. 빼고 나서 남는 글자가 없으면(공백만 남아도) 원래 글을 `font` 한 조각으로
    돌려준다(빈 글 오류로 렌더가 멈추지 않게). 없는 글자가 없는 글은 `((font, text),)` 한 조각이다.
    """
    return _text_runs(str(text), str(font), str(fallback or GLYPH_FALLBACK_FONT))


def _runs_layout(runs: TextRuns, size: int) -> list[tuple[ImageFont.FreeTypeFont, str, int, int]]:
    """조각마다 (글꼴, 글, 기준점에서 오른쪽으로 x, 아래로 dy). 기준선은 첫 조각의 글꼴에 맞춘다."""
    out = []
    x = 0.0
    base = _font(runs[0][0], size).getmetrics()[0]
    for path, piece in runs:
        font = _font(path, size)
        out.append((font, piece, int(round(x)), base - font.getmetrics()[0]))
        x += font.getlength(piece)
    return out


def runs_length(runs: TextRuns, size: int) -> float:
    """조각들을 이어 그린 글의 진행 폭(`getlength`의 합)."""
    return float(sum(_font(path, size).getlength(piece) for path, piece in runs))


def runs_bbox(runs: TextRuns, size: int, stroke: int = 0) -> tuple[int, int, int, int]:
    """조각들을 이어 그렸을 때 기준점(앵커 la) 대비 글자 영역 (l, t, r, b). `stroke`는 테두리 두께.

    조각이 하나면 `font.getbbox(text, stroke_width=stroke)`와 같다."""
    lay = _runs_layout(runs, size)
    inked = [it for it in lay if it[1].strip()] or lay  # 공백뿐인 조각은 높이가 없어 위·아래를 흐린다
    boxes = []
    for font, piece, x, dy in inked:
        l, t, r, b = font.getbbox(piece, stroke_width=stroke)
        boxes.append((x + l, dy + t, x + r, dy + b))
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def draw_runs(draw: ImageDraw.ImageDraw, xy: tuple[float, float], runs: TextRuns, size: int, fill: Any,
              stroke_width: int = 0, stroke_fill: Any = None) -> None:
    """조각들을 기준점 `xy`(앵커 la)부터 같은 기준선에 이어 그린다.

    조각이 하나면 `draw.text` 한 번이다(예전과 같은 그림). 테두리가 있고 조각이 여럿이면 뒤 조각의 테두리가
    앞 조각의 글자를 덮지 않게 테두리를 모두 먼저 그리고 글자를 그 위에 그린다."""
    lay = _runs_layout(runs, size)
    if len(lay) == 1 or not stroke_width:
        for font, piece, x, dy in lay:
            draw.text((xy[0] + x, xy[1] + dy), piece, font=font, fill=fill,
                      stroke_width=stroke_width, stroke_fill=stroke_fill)
        return
    edge = stroke_fill if stroke_fill is not None else fill
    for font, piece, x, dy in lay:
        draw.text((xy[0] + x, xy[1] + dy), piece, font=font, fill=edge, stroke_width=stroke_width, stroke_fill=edge)
    for font, piece, x, dy in lay:
        draw.text((xy[0] + x, xy[1] + dy), piece, font=font, fill=fill)


def dday_text(n: int) -> str:
    return f"D+{int(n)}"


def _repo_path(p: str | Path) -> Path:
    path = Path(p)
    return path if path.is_absolute() else ASSETS_DIR.parent / path


@lru_cache(maxsize=16)
def _usable_dday_font(path: str) -> str:
    """`path`를 열 수 있으면 그대로, 없거나 못 열면 경고를 남기고 Pretendard ExtraBold."""
    try:
        ImageFont.truetype(path, 10)
        return path
    except OSError as e:
        log.warning("D-Day 글꼴을 열 수 없어 Pretendard ExtraBold로 대신 그림: %s (%s)", path, e)
        return str(DDAY_FALLBACK_FONT)


def dday_font(settings: Mapping[str, Any] | str | Path | None = None) -> Path:
    """D-Day 글꼴 경로. 설정 `style.dday_font`(저장소 기준 상대 경로 또는 절대 경로, 빈 값이면 Pretendard ExtraBold)를 쓰고,
    그 파일이 없으면 경고를 남기고 Pretendard ExtraBold로 대신한다. 경로(문자열·Path)를 직접 줘도 된다."""
    if isinstance(settings, (str, Path)):
        value: Any = settings
    else:
        value = ((settings or {}).get("style") or {}).get("dday_font")
    path = _repo_path(str(value).strip()) if value not in (None, "") else DDAY_FONT
    return Path(_usable_dday_font(str(path)))


# ---- D-Day ----
@dataclass(frozen=True)
class DDayLayout:
    """D-Day 글자 배치. `box`는 화면 안 글자 잉크 영역 (x, y, w, h)."""

    text: str
    font_size: int
    box: tuple[int, int, int, int]
    origin: tuple[int, int]  # Pillow `draw.text`의 기준점(화면 좌표, 기본 앵커 la)
    font: str = str(DDAY_FONT)  # 실제로 쓴 글꼴 파일


def dday_layout(width: int, height: int, text: str = DDAY_SAMPLE_TEXT,
                font: Mapping[str, Any] | str | Path | None = None) -> DDayLayout:
    """화면 `width×height`에서 D-Day 글자의 배치를 구한다(높이에 비례, 오른쪽·위 여백 고정 비율).

    `font`는 설정(`style.dday_font`) 또는 글꼴 경로. 없으면 기본 Pretendard ExtraBold(준 파일이 없을 때도 같다).
    글꼴 크기는 `D+000`을 실제로 그린 높이가 `DDAY_TEXT_H`(1080p 기준)가 되게 정한다(숫자와 관계없이 같은 크기).
    """
    if width <= 0 or height <= 0:
        raise GraphicsError(f"잘못된 화면 크기: {width}x{height}")
    path = str(dday_font(font))
    target_h = DDAY_TEXT_H * height / BASE_H
    size = max(1, int(round(target_h / _text_ratio(path))))
    left, top, right, bottom = _ink_bbox(path, size, text)
    w, h = right - left, bottom - top
    x = width - _px(DDAY_RIGHT, height) - w
    y = _px(DDAY_TOP, height)
    return DDayLayout(text=text, font_size=size, box=(x, y, w, h), origin=(x - left, y - top), font=path)


def dday_box(width: int, height: int, text: str = DDAY_SAMPLE_TEXT,
             font: Mapping[str, Any] | str | Path | None = None,
             age_line: bool = False) -> tuple[int, int, int, int]:
    """화면 `width×height`에서 D-Day 글자 영역 (x, y, w, h).

    `age_line`이면 아래의 개월·일 줄(`AGE_LINE_SAMPLE_TEXT` 기준)까지 넣은 영역이다(말풍선이 피하는 상자).
    """
    box = dday_layout(width, height, text, font).box
    if not age_line:
        return box
    ax, ay, aw, ah = age_line_layout(AGE_LINE_SAMPLE_TEXT, width, height, font).box
    x0, y0 = min(box[0], ax), min(box[1], ay)
    x1, y1 = max(box[0] + box[2], ax + aw), max(box[1] + box[3], ay + ah)
    return x0, y0, x1 - x0, y1 - y0


def age_line_layout(text: str, width: int, height: int,
                    font: Mapping[str, Any] | str | Path | None = None) -> DDayLayout:
    """D-Day 아래 개월·일 줄의 배치. 오른쪽 끝을 D-Day 글자에 맞추고 D-Day 아래 `AGE_LINE_GAP`(1080p 기준)에 둔다.

    `font`는 D-Day 글꼴(위치 계산용, `dday_layout`과 같다). 글꼴 크기는 숫자 높이가 `AGE_LINE_TEXT_H`가 되게 정한다.
    글줄의 기준선은 `AGE_LINE_SAMPLE_TEXT`로 정해서 글이 달라도 높이가 흔들리지 않는다.
    """
    if not str(text).strip():
        raise GraphicsError("개월·일 글이 비었음")
    bx, by, bw, bh = dday_box(width, height, DDAY_SAMPLE_TEXT, font)
    path = str(AGE_LINE_FONT)
    size = max(1, int(round(AGE_LINE_TEXT_H * height / BASE_H / _text_ratio(path, "0123456789"))))
    _, st, _, sb = _ink_bbox(path, size, AGE_LINE_SAMPLE_TEXT)
    left, top, right, bottom = _ink_bbox(path, size, text)
    ox = bx + bw - right
    oy = by + bh + _px(AGE_LINE_GAP, height) - st
    y0, y1 = oy + min(st, top), oy + max(sb, bottom)
    return DDayLayout(text=text, font_size=size, box=(ox + left, y0, right - left, y1 - y0), origin=(ox, oy),
                      font=path)


def _soft_text_image(lay: DDayLayout, height: int) -> tuple[Image.Image, tuple[int, int]]:
    """D-Day 모양(밝은 회색, 옅은 그림자, 레이어 불투명도 50%)으로 `lay`의 글을 그린 이미지와 화면 위치 (x, y)."""
    font = _font(lay.font, lay.font_size)
    off = max(1, _px(DDAY_SHADOW_OFFSET, height))
    blur = max(1, _px(DDAY_SHADOW_BLUR, height))
    pad = off + blur * 3
    bx, by, bw, bh = lay.box
    W, H = bw + pad * 2, bh + pad * 2
    # 이미지 안에서 글자 영역이 (pad, pad)에 오도록 기준점을 옮긴다.
    ox, oy = lay.origin[0] - bx + pad, lay.origin[1] - by + pad

    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).text((ox + off, oy + off), lay.text, font=font, fill=int(255 * DDAY_SHADOW_ALPHA))
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.putalpha(shadow)
    text = Image.new("RGBA", (W, H), (*DDAY_COLOR, 0))
    ImageDraw.Draw(text).text((ox, oy), lay.text, font=font, fill=(*DDAY_COLOR, 255))
    layer = Image.alpha_composite(layer, text)
    alpha = layer.getchannel("A").point(lambda a: int(round(a * DDAY_OPACITY)))
    layer.putalpha(alpha)
    return layer, (bx - pad, by - pad)


def dday_image(n: int, width: int, height: int,
               font: Mapping[str, Any] | str | Path | None = None) -> tuple[Image.Image, tuple[int, int]]:
    """D+N 투명 PNG 이미지와 화면에 얹을 위치 (x, y).

    이미지는 글자 영역에 그림자 여유를 더한 크기다. 레이어 전체(글자+그림자)에 불투명도 50%를 적용한다.
    개월·일 줄은 들어 있지 않다(`age_line_image`, 검수의 D-Day 표시 검사는 이 숫자 부분만 본다).
    """
    return _soft_text_image(dday_layout(width, height, dday_text(n), font), height)


def age_line_image(text: str, width: int, height: int,
                   font: Mapping[str, Any] | str | Path | None = None) -> tuple[Image.Image, tuple[int, int]]:
    """D-Day 아래 개월·일 줄(`20개월 18일`, `만 20개월`) 투명 PNG 이미지와 화면 위치 (x, y). 모양은 D-Day와 같다."""
    return _soft_text_image(age_line_layout(text, width, height, font), height)


def write_age_line_png(text: str, path: Path | str, width: int, height: int,
                       font: Mapping[str, Any] | str | Path | None = None) -> tuple[int, int]:
    """개월·일 줄 PNG를 `path`에 쓰고 overlay 위치 (x, y)를 돌려준다."""
    img, pos = age_line_image(text, width, height, font)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return pos


def age_line_enabled(settings: Mapping[str, Any] | None = None) -> bool:
    """설정 `[style] age_line`(기본 true)."""
    value = ((settings or {}).get("style") or {}).get("age_line", True)
    return value if isinstance(value, bool) else str(value).strip().lower() not in ("false", "0", "no", "off", "")


def _ease_back(x: float, s: float = 1.9) -> float:
    x = min(1.0, max(0.0, x)) - 1
    return x * x * ((s + 1) * x + s) + 1


def _ramp(t: float, a: float, b: float) -> float:
    return min(1.0, max(0.0, (t - a) / (b - a))) if b > a else float(t >= a)


def dday_change_frames(prev: int, n: int, width: int, height: int, fps: float = 30,
                       font: Mapping[str, Any] | str | Path | None = None,
                       delay: float = DDAY_CHANGE_DELAY_S) -> tuple[list[Image.Image], tuple[int, int]]:
    """D+prev → D+n으로 바뀌는 애니메이션 프레임(투명 RGBA)과 화면 위치 (x, y).

    `delay`(기본 `DDAY_CHANGE_DELAY_S`, 날이 바뀌는 디졸브가 길면 그 겹침) 동안 앞 숫자를 평소 모습으로 보여 주고, 앞 숫자가 위로 빠지며 사라지는 사이 새 숫자가
    레몬색으로 아래에서 튀어 올라온다(되튐). 숫자 뒤로 빛이 번지고 반짝이가 터진다. 끝(`DDAY_CHANGE_S`)에는 새 숫자가
    평소 모습(`dday_image`)과 같아진다. 날짜 꼬리표는 이 동작보다 오래 머물러서 따로 얹는다(`date_label_image`).
    """
    old_img, (ox0, oy0) = dday_image(prev, width, height, font)
    new_img, (nx0, ny0) = dday_image(n, width, height, font)
    lay = dday_layout(width, height, dday_text(n), font)
    bx, by, bw, bh = lay.box
    W = min(width, int(bw * 2.4))
    x0 = width - W
    H = min(height, by + int(bh * 2.8))
    y0 = 0
    fnt = _font(lay.font, lay.font_size)
    # 빛나는 새 숫자(불투명, 레몬색, 주황 테두리)
    bright = Image.new("RGBA", new_img.size, (0, 0, 0, 0))
    pad_x, pad_y = bx - nx0, by - ny0
    ImageDraw.Draw(bright).text((lay.origin[0] - nx0, lay.origin[1] - ny0), lay.text, font=fnt,
                                fill=(*DDAY_CHANGE_COLOR, 255), stroke_width=max(2, _px(5, height)),
                                stroke_fill=(*DDAY_CHANGE_GLOW, 255))
    glow = Image.new("L", (W, H), 0)
    gx, gy = bx - x0 + bw / 2, by - y0 + bh / 2
    ImageDraw.Draw(glow).ellipse((gx - bw * 0.75, gy - bh * 1.0, gx + bw * 0.75, gy + bh * 1.0), fill=200)
    glow = glow.filter(ImageFilter.GaussianBlur(max(2, _px(26, height))))
    rng = __import__("random").Random(n)
    sparks = [(rng.uniform(0, 6.283), rng.uniform(0.7, 1.25), rng.uniform(0.6, 1.0)) for _ in range(9)]

    def place(canvas: Image.Image, img: Image.Image, x: float, y: float, alpha: float, scale: float = 1.0) -> None:
        if alpha <= 0.01:
            return
        if abs(scale - 1) > 0.01:
            img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
        if alpha < 0.999:
            img = img.copy()
            img.putalpha(img.getchannel("A").point(lambda a: int(a * alpha)))
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        layer.paste(img, (int(round(x)), int(round(y))))
        canvas.alpha_composite(layer)

    frames = []
    total = delay + DDAY_CHANGE_S
    for i in range(int(round(total * fps))):
        t = i / fps - delay
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if t < 0:
            place(c, old_img, ox0 - x0, oy0 - y0, 1.0)
            frames.append(c)
            continue
        # 빛
        g = _ramp(t, 0.1, 0.4) * (1 - _ramp(t, 1.3, 2.0))
        if g > 0:
            gl = Image.new("RGBA", (W, H), (*DDAY_CHANGE_GLOW, 0))
            gl.putalpha(glow.point(lambda a: int(a * g)))
            c.alpha_composite(gl)
        # 앞 숫자: 위로 빠지며 사라짐
        k = _ramp(t, 0.0, 0.35)
        place(c, old_img, ox0 - x0, oy0 - y0 - bh * 0.9 * k, 1 - k)
        # 새 숫자: 아래에서 되튀며 올라옴 → 빛나다가 평소 모습으로
        u = _ease_back(_ramp(t, 0.12, 0.55))
        sc = 0.6 + 0.4 * u
        if t >= 0.12:
            cx, cy = nx0 - x0 + new_img.width / 2, ny0 - y0 + new_img.height / 2 + bh * 0.9 * (1 - u)
            settle = _ramp(t, 1.4, DDAY_CHANGE_S - 0.2)  # 끝 0.2초는 평소 모습 그대로
            place(c, bright, cx - bright.width * sc / 2, cy - bright.height * sc / 2,
                  min(1.0, _ramp(t, 0.12, 0.3)) * (1 - settle), sc)
            place(c, new_img, cx - new_img.width * sc / 2, cy - new_img.height * sc / 2, settle, sc)
        # 반짝이
        s = _ramp(t, 0.35, 1.2)
        if 0 < s < 1:
            d = ImageDraw.Draw(c)
            for ang, dist, size in sparks:
                r = bw * 0.55 * dist * (0.4 + 0.6 * s)
                px, py = gx + r * __import__("math").cos(ang), gy + r * 0.7 * __import__("math").sin(ang)
                rr = _px(12, height) * size * (1 - s)
                a = int(255 * (1 - s))
                d.polygon([(px, py - rr * 2), (px + rr * 0.5, py - rr * 0.5), (px + rr * 2, py), (px + rr * 0.5, py + rr * 0.5),
                           (px, py + rr * 2), (px - rr * 0.5, py + rr * 0.5), (px - rr * 2, py), (px - rr * 0.5, py - rr * 0.5)],
                          fill=(255, 250, 200, a))
        frames.append(c)
    return frames, (x0, y0)


def write_dday_png(n: int, path: Path | str, width: int, height: int,
                   font: Mapping[str, Any] | str | Path | None = None) -> tuple[int, int]:
    """D+N PNG를 `path`에 쓰고 overlay 위치 (x, y)를 돌려준다."""
    img, pos = dday_image(n, width, height, font)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return pos


def dday_png_for_settings(n: int, path: Path | str, settings: Mapping[str, Any] | None = None) -> tuple[int, int]:
    """설정의 출력 크기(4K × `render.scale`)와 D-Day 글꼴(`style.dday_font`)로 D-Day PNG를 만든다."""
    w, h = output_size(settings)
    return write_dday_png(n, path, w, h, settings)


# ---- 날짜 꼬리표 ----
def date_label_text(day: Any) -> str:
    """촬영일(`date`, `datetime` 또는 ISO 글 `2026-11-23`)을 꼬리표 글 `11.23 월요일`로. 일은 두 자리(`12.05`)."""
    import datetime as _dt

    if isinstance(day, _dt.datetime):
        day = day.date()
    elif not isinstance(day, _dt.date):
        try:
            day = _dt.date.fromisoformat(str(day).strip()[:10])
        except ValueError as e:
            raise GraphicsError(f"날짜를 읽을 수 없음: {day!r}") from e
    return f"{day.month}.{day.day:02d} {WEEKDAYS_KO[day.weekday()]}"


def date_label_image(text: str, width: int, height: int,
                     font: Mapping[str, Any] | str | Path | None = None) -> tuple[Image.Image, tuple[int, int]]:
    """날짜 꼬리표(분홍 알약, 흰 글자 Jua) 이미지와 화면 위치 (x, y). D-Day 글자 바로 아래에 오른쪽 끝을 맞춘다.

    `font`는 D-Day 글꼴(위치 계산용, `dday_layout`과 같다). 꼬리표가 떠 있는 동안 개월·일 줄은 숨으므로
    (꼬리표가 사라지며 나타난다) 개월·일 줄 자리에 둔다.
    """
    if not str(text).strip():
        raise GraphicsError("날짜 꼬리표 글이 비었음")
    size = _px(DATE_LABEL_PX, height)
    runs = text_runs(text)
    ll, lt, lr, lb = runs_bbox(runs, size)
    px, py = _px(20, height), _px(11, height)
    label = Image.new("RGBA", (lr - ll + px * 2, lb - lt + py * 2), (0, 0, 0, 0))
    ld = ImageDraw.Draw(label)
    ld.rounded_rectangle((0, 0, label.width - 1, label.height - 1), radius=label.height // 2, fill=DATE_LABEL_FILL)
    draw_runs(ld, (px - ll, py - lt), runs, size, (255, 255, 255, 255))
    bx, by, bw, bh = dday_box(width, height, DDAY_SAMPLE_TEXT, font)
    return label, (bx + bw - label.width, by + bh + _px(DATE_LABEL_GAP, height))


def date_label_box(text: str, width: int, height: int,
                   font: Mapping[str, Any] | str | Path | None = None) -> tuple[int, int, int, int]:
    """날짜 꼬리표가 차지하는 화면 영역 (x, y, w, h). 말풍선이 꼬리표가 떠 있는 동안 피한다."""
    img, (x, y) = date_label_image(text, width, height, font)
    return x, y, img.width, img.height


def write_date_label_png(text: str, path: Path | str, width: int, height: int,
                         font: Mapping[str, Any] | str | Path | None = None) -> tuple[int, int]:
    """날짜 꼬리표 PNG를 `path`에 쓰고 overlay 위치 (x, y)를 돌려준다."""
    img, pos = date_label_image(text, width, height, font)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return pos


# ---- 말풍선 ----
def _bezier(p0, p1, p2, n: int = 8) -> list[tuple[float, float]]:
    return [((1 - u) ** 2 * p0[0] + 2 * (1 - u) * u * p1[0] + u * u * p2[0],
             (1 - u) ** 2 * p0[1] + 2 * (1 - u) * u * p1[1] + u * u * p2[1]) for u in (i / n for i in range(n + 1))]


def head_guess(anchor: int, width: int, height: int) -> tuple[float, float, float, float]:
    """얼굴을 못 찾았을 때 9칸 위치(1 좌상 … 9 우하)의 가운데를 머리로 본 (x, y, w, h) 비율."""
    if anchor not in BUBBLE_ANCHORS:
        raise GraphicsError(f"말풍선 위치 {anchor}는 1~9여야 함")
    col, row = (anchor - 1) % 3, (anchor - 1) // 3
    hh = HEAD_GUESS_H
    hw = hh * height / max(1, width)
    return ((col + 0.5) / 3 - hw / 2, (row + 0.5) / 3 - hh / 2, hw, hh)


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def face_zone(face: Sequence[float], width: int, height: int) -> tuple[float, float, float, float]:
    """얼굴 상자(비율)를 머리카락·볼까지 넓힌 픽셀 상자."""
    x, y, w, h = (float(v) for v in face)
    x0, x1 = (x - w * FACE_PAD_SIDE) * width, (x + w * (1 + FACE_PAD_SIDE)) * width
    y0, y1 = (y - h * FACE_PAD_TOP) * height, (y + h * (1 + FACE_PAD_BOTTOM)) * height
    return (x0, y0, x1 - x0, y1 - y0)


def _overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def place_card_image(text: str, height: int) -> Image.Image:
    """좌측 상단 장소·상황 카드: 크림 둥근 상자, 주황 테두리, 분홍 핀, Jua 코코아색 글자, 옅은 그림자."""
    text = (text or "").strip()
    if not text:
        raise GraphicsError("장소 카드 글자가 비었음")
    size = _px(PLACE_FONT_PX, height)
    runs = text_runs(text)
    l, t, r, b = runs_bbox(runs, size)
    tw, th = r - l, b - t
    pad_x, pad_y = _px(PLACE_PAD_X, height), _px(PLACE_PAD_Y, height)
    border = max(1, _px(PLACE_BORDER, height))
    pin = int(th * 1.15)
    gap = _px(12, height)
    iw, ih = pad_x * 2 + pin + gap + tw, pad_y * 2 + max(th, pin)
    radius = ih // 2
    m = border + _px(8, height)
    img = Image.new("RGBA", (iw + m * 2, ih + m * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((m, m + _px(4, height), m + iw, m + ih + _px(4, height)), radius=radius,
                                         fill=(180, 110, 60, 90))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(max(1, _px(4, height)))))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((m - border, m - border, m + iw + border, m + ih + border), radius=radius + border,
                        fill=PLACE_STROKE)
    d.rounded_rectangle((m, m, m + iw, m + ih), radius=radius, fill=PLACE_FILL)
    # 지도 핀: 동그라미 + 아래로 뾰족, 가운데 흰 점
    px0, py0 = m + pad_x, m + (ih - pin) // 2
    r_ = pin * 0.36
    cx, cy = px0 + pin / 2, py0 + r_ + pin * 0.04
    d.polygon([(cx - r_ * 0.82, cy + r_ * 0.45), (cx + r_ * 0.82, cy + r_ * 0.45), (cx, py0 + pin)], fill=PLACE_PIN)
    d.ellipse((cx - r_, cy - r_, cx + r_, cy + r_), fill=PLACE_PIN)
    d.ellipse((cx - r_ * 0.42, cy - r_ * 0.42, cx + r_ * 0.42, cy + r_ * 0.42), fill=(255, 255, 255, 255))
    draw_runs(d, (px0 + pin + gap - l, m + (ih - th) // 2 - t), runs, size, PLACE_TEXT)
    return img


def place_card_box(text: str, width: int, height: int) -> tuple[int, int, int, int]:
    """장소 카드가 화면에서 차지하는 (x, y, w, h)."""
    img = place_card_image(text, height)
    return (_px(PLACE_LEFT, height), _px(PLACE_TOP, height), img.width, img.height)


def write_place_card_png(text: str, path: Path | str, width: int, height: int) -> tuple[int, int]:
    """장소 카드 PNG를 쓰고 화면 위치 (x, y)를 돌려준다."""
    img = place_card_image(text, height)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return _px(PLACE_LEFT, height), _px(PLACE_TOP, height)


def _capsule_point(body: tuple[float, float, float, float], target: tuple[float, float]) -> tuple[float, float]:
    """알약 몸통(x, y, w, h) 테두리에서 `target`에 가장 가까운 점."""
    bx, by, bw, bh = body
    r = bh / 2
    cy = by + r
    qx = min(max(target[0], bx + r), bx + bw - r)  # 두 반원 중심을 잇는 선분 위 가장 가까운 점
    dx, dy = target[0] - qx, target[1] - cy
    n = math.hypot(dx, dy)
    if n < 1e-6:
        return qx, by + bh
    return qx + dx / n * r, cy + dy / n * r


def _ray_box_entry(p: tuple[float, float], q: tuple[float, float], box: tuple[float, float, float, float]) -> float:
    """p에서 q로 가는 선분이 상자에 처음 들어가는 비율(0~1). 들어가지 않으면 1, p가 안에 있으면 0."""
    x0, y0, x1, y1 = box[0], box[1], box[0] + box[2], box[1] + box[3]
    t0, t1 = 0.0, 1.0
    for d, lo, hi, a in ((q[0] - p[0], x0, x1, p[0]), (q[1] - p[1], y0, y1, p[1])):
        if abs(d) < 1e-9:
            if a < lo or a > hi:
                return 1.0
            continue
        ta, tb = (lo - a) / d, (hi - a) / d
        t0, t1 = max(t0, min(ta, tb)), min(t1, max(ta, tb))
        if t0 > t1:
            return 1.0
    return t0


def bubble_tail(body: tuple[float, float, float, float], head: Sequence[float], height: int
                ) -> tuple[tuple[float, float], tuple[float, float]]:
    """말풍선 몸통(x, y, w, h 픽셀)에서 머리 상자(x, y, w, h 픽셀)의 가운데를 향하는 꼬리의 (밑동 점, 끝 점).

    밑동은 몸통 테두리에서 얼굴 가운데에 가장 가까운 점이다. 길이는 `BUBBLE_TAIL_LEN`으로 짧게 고정하고 방향만
    얼굴 가운데를 가리킨다. 얼굴 상자가 그보다 가까우면 얼굴 바로 앞(`BUBBLE_TAIL_FACE_GAP`)까지,
    `BUBBLE_TAIL_MIN_RATIO`까지만 줄인다."""
    hx, hy, hw, hh = (float(v) for v in head)
    target = (hx + hw / 2, hy + hh / 2)
    base = _capsule_point(body, target)
    full = _px(BUBBLE_TAIL_LEN, height)
    dx, dy = target[0] - base[0], target[1] - base[1]
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return base, (base[0], base[1] + full)
    ux, uy = dx / dist, dy / dist
    reach = dist * _ray_box_entry(base, target, (hx, hy, hw, hh)) - _px(BUBBLE_TAIL_FACE_GAP, height)
    length = max(full * BUBBLE_TAIL_MIN_RATIO, min(full, reach))
    return base, (base[0] + ux * length, base[1] + uy * length)


def _bubble_body_size(text: str, height: int) -> tuple[TextRuns, int, int, int, int, tuple[int, int, int, int]]:
    """(글꼴별 조각, 몸통 폭, 몸통 높이, 글자 폭, 글자 높이, 글자 bbox)."""
    text = (text or "").strip()
    if not text:
        raise GraphicsError("말풍선 글자가 비었음")
    runs = text_runs(text)
    left, top, right, bottom = runs_bbox(runs, _px(BUBBLE_FONT_PX, height))
    tw, th = right - left, bottom - top
    return runs, tw + _px(BUBBLE_PAD_X, height) * 2, th + _px(BUBBLE_PAD_Y, height) * 2, tw, th, (left, top, right, bottom)


def draw_bubble(text: str, height: int, body_xy: tuple[float, float], head: Sequence[float]
                ) -> tuple[Image.Image, tuple[int, int]]:
    """몸통 왼쪽 위가 화면 `body_xy`인 말풍선을, 머리 상자 `head`(픽셀)를 향한 꼬리와 함께 그린 PNG와 화면 위치."""
    runs, iw, ih, tw, th, (left, top, _, _) = _bubble_body_size(text, height)
    border = max(1, _px(BUBBLE_BORDER, height))
    sdy, sblur = _px(BUBBLE_SHADOW_DY, height), max(1, _px(BUBBLE_SHADOW_BLUR, height))
    radius = ih // 2
    deco = max(4, int(ih * BUBBLE_DECO_RATIO))
    body = (float(body_xy[0]), float(body_xy[1]), float(iw), float(ih))
    base, tip = bubble_tail(body, head, height)
    ux, uy = tip[0] - base[0], tip[1] - base[1]
    n = math.hypot(ux, uy) or 1.0
    ux, uy = ux / n, uy / n
    px_, py_ = -uy, ux  # 꼬리에 수직
    half = _px(BUBBLE_TAIL_W, height) / 2
    inset = radius * 0.55  # 밑동을 몸통 안으로 넣어 이음매를 몸통으로 덮는다
    b1 = (base[0] - ux * inset + px_ * half, base[1] - uy * inset + py_ * half)
    b2 = (base[0] - ux * inset - px_ * half, base[1] - uy * inset - py_ * half)
    k = half * BUBBLE_TAIL_BULGE  # 옆선을 밖으로 볼록하게: 넓직한 화살촉
    c1 = ((b1[0] + tip[0]) / 2 + (px_ + ux * 0.4) * k, (b1[1] + tip[1]) / 2 + (py_ + uy * 0.4) * k)
    c2 = ((b2[0] + tip[0]) / 2 + (-px_ + ux * 0.4) * k, (b2[1] + tip[1]) / 2 + (-py_ + uy * 0.4) * k)
    tail_pts = _bezier(b1, c1, tip) + _bezier(tip, c2, b2)[1:]
    # 그림판: 몸통(하트 포함)과 꼬리를 모두 담는 상자 + 그림자 여백
    m = border + sblur * 2 + sdy
    xs = [body[0] - deco / 2, body[0] + iw + deco / 2, *(x for x, _ in tail_pts)]
    ys = [body[1] - deco, body[1] + ih, *(y for _, y in tail_pts)]
    ox, oy = int(math.floor(min(xs))) - m, int(math.floor(min(ys))) - m
    W, H = int(math.ceil(max(xs))) - ox + m, int(math.ceil(max(ys))) - oy + m

    def loc(pt: tuple[float, float]) -> tuple[float, float]:
        return pt[0] - ox, pt[1] - oy

    rect = (body[0] - ox, body[1] - oy, body[0] - ox + iw - 1, body[1] - oy + ih - 1)
    tail = [loc(pt) for pt in tail_pts]
    tip_l = loc(tip)
    shape = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shape).rounded_rectangle(rect, radius=radius, fill=BUBBLE_SHADOW)
    ImageDraw.Draw(shape).polygon(tail, fill=BUBBLE_SHADOW)
    form = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(form)
    d.rounded_rectangle((rect[0] - border, rect[1] - border, rect[2] + border, rect[3] + border),
                        radius=radius + border, fill=BUBBLE_STROKE)
    d.line([*tail], fill=BUBBLE_STROKE, width=border * 2, joint="curve")
    d.polygon(tail, fill=BUBBLE_STROKE)
    d.ellipse((tip_l[0] - border, tip_l[1] - border, tip_l[0] + border, tip_l[1] + border), fill=BUBBLE_STROKE)
    d.rounded_rectangle(rect, radius=radius, fill=BUBBLE_FILL)
    d.polygon(tail, fill=BUBBLE_FILL)
    d.rounded_rectangle(rect, radius=radius, fill=BUBBLE_FILL)  # 꼬리 밑동 경계를 몸통으로 덮는다
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    img.alpha_composite(shape.filter(ImageFilter.GaussianBlur(sblur)), (0, sdy))
    img.alpha_composite(form)
    d = ImageDraw.Draw(img)
    draw_runs(d, (rect[0] + (iw - tw) // 2 - left, rect[1] + (ih - th) // 2 - top), runs,
              _px(BUBBLE_FONT_PX, height), BUBBLE_TEXT)
    try:  # 꼬리 반대쪽 위 모서리에 하트
        st = Image.open(sticker_path(BUBBLE_DECO)).convert("RGBA")
        box = st.getbbox()
        st = (st.crop(box) if box else st).resize((deco, deco), Image.LANCZOS)
        tail_left = base[0] < body[0] + iw / 2
        st = st.rotate(12 if not tail_left else -12, expand=True, resample=Image.BICUBIC)
        cx = rect[0] + (iw - radius * 0.35 if tail_left else radius * 0.35)
        img.alpha_composite(st, (int(cx - st.width / 2), int(rect[1] - st.height * 0.42)))
    except (GraphicsError, OSError):
        pass
    return img, (ox, oy)


def bubble_geometry(text: str, width: int, height: int, head: Sequence[float] | None = None,
                    anchor: int = 5, avoid: Sequence[Sequence[float]] = (),
                    avoid_px: Sequence[tuple[int, int, int, int]] = ()
                    ) -> tuple[tuple[int, int, int, int], tuple[float, float, float, float],
                               tuple[tuple[float, float], tuple[float, float]]]:
    """`bubble_layout`이 고른 (차지 상자: 몸통·테두리·하트, 몸통 상자, 꼬리 (밑동, 끝)) 픽셀."""
    occupied, body_xy, head_px = _bubble_place(text, width, height, head, anchor, avoid, avoid_px)
    _, iw, ih, _, _, _ = _bubble_body_size(text, height)
    body = (float(body_xy[0]), float(body_xy[1]), float(iw), float(ih))
    return occupied, body, bubble_tail(body, head_px, height)


def _bubble_place(text: str, width: int, height: int, head: Sequence[float] | None, anchor: int,
                  avoid: Sequence[Sequence[float]], avoid_px: Sequence[tuple[int, int, int, int]]
                  ) -> tuple[tuple[int, int, int, int], tuple[int, int], tuple[float, float, float, float]]:
    """(차지 상자, 몸통 왼쪽 위, 머리 상자 픽셀)."""
    hx, hy, hw, hh = (float(v) for v in (head if head is not None else head_guess(anchor, width, height)))
    head_px = (hx * width, hy * height, hw * width, hh * height)
    hx, hy, hw, hh = head_px
    _, iw, ih, _, _, _ = _bubble_body_size(text, height)
    border = max(1, _px(BUBBLE_BORDER, height))
    deco = max(4, int(ih * BUBBLE_DECO_RATIO))
    # 차지 상자: 몸통 + 테두리 + 위 모서리 하트
    pad_l = pad_r = border + deco // 2
    pad_t, pad_b = deco // 2 + border, border
    ow, oh = iw + pad_l + pad_r, ih + pad_t + pad_b
    margin = _px(BUBBLE_MARGIN, height)
    dd = dday_box(width, height, age_line=True)  # 개월·일 줄까지(설정으로 꺼도 조금 더 넓게 피할 뿐이다)
    dd = (dd[0] - margin, 0, dd[2] + margin * 2, dd[1] + dd[3] + margin)
    blocks = [dd, *[tuple(b) for b in avoid_px]]
    speaker = face_zone((hx / width, hy / height, hw / width, hh / height), width, height)
    others = [face_zone(f, width, height) for f in avoid]
    zx, zy, zw, zh = speaker
    cx, cy = hx + hw / 2, hy + hh / 2
    want_below = cy / height < BUBBLE_BELOW_FACE_Y  # 얼굴이 화면 위쪽이면 얼굴 아래
    vp = 1 if want_below else -1
    sp = 1 if cx < width / 2 else -1  # 머리가 왼쪽 반이면 오른쪽 먼저
    diag = [(s * math.cos(math.radians(a)), v * math.sin(math.radians(a)))
            for v in (vp, -vp) for s in (sp, -sp) for a in BUBBLE_DIAG_DEGREES]
    dirs = [*diag, (sp, 0.0), (-sp, 0.0), (0.0, vp), (0.0, -vp)]
    preferred = diag[:4]
    rings = [_px(r, height) for r in BUBBLE_RINGS]

    def spot(u: tuple[float, float], gap: float) -> tuple[int, int]:
        """머리 가운데에서 `u` 쪽으로, 차지 상자가 머리 상자에서 `gap`만큼 떨어지는 가장 가까운 자리(왼쪽 위)."""
        a, b = ow / 2, oh / 2
        ts = []
        if u[0] > 1e-6:
            ts.append((zx + zw + gap + a - cx) / u[0])
        if u[0] < -1e-6:
            ts.append((cx - (zx - gap - a)) / -u[0])
        if u[1] > 1e-6:
            ts.append((zy + zh + gap + b - cy) / u[1])
        if u[1] < -1e-6:
            ts.append((cy - (zy - gap - b)) / -u[1])
        t = max(0.0, min(ts))
        x = int(round(cx + u[0] * t - a))
        y = int(round(cy + u[1] * t - b))
        x = min(max(margin, x), max(margin, width - ow - margin))
        y = min(max(margin, y), max(margin, height - oh - margin))
        return x, y

    order = [(u, g) for g in rings[:BUBBLE_PREFER_RINGS] for u in preferred] + [(u, g) for g in rings for u in dirs]
    tries = []
    for k, (u, g) in enumerate(order):
        x, y = spot(u, g)
        rect = (x, y, ow, oh)
        block_hit = any(_overlaps(rect, bl) for bl in blocks)
        own = _overlap_area(rect, speaker)
        other = sum(_overlap_area(rect, f) for f in others)
        if not block_hit and not own and not other:
            break
        tries.append((block_hit, own, other, k, x, y))
    else:
        block_hit, _, _, _, x, y = min(tries)
        if _overlaps((x, y, ow, oh), dd):
            y = max(y, dd[1] + dd[3])
    return (x, y, ow, oh), (x + pad_l, y + pad_t), head_px


def bubble_layout(text: str, width: int, height: int, head: Sequence[float] | None = None,
                  anchor: int = 5, avoid: Sequence[Sequence[float]] = (),
                  avoid_px: Sequence[tuple[int, int, int, int]] = ()) -> tuple[Image.Image, tuple[int, int]]:
    """말풍선 그림과 화면 위치 (x, y).

    머리 상자 `head`(x, y, w, h 비율, 없으면 `anchor` 칸 가운데) 둘레에서 몸통 자리를 고르고, 꼬리는 그 자리에서
    머리 가운데를 향해 그린다(`bubble_tail`). 얼굴 가운데가 화면 위에서 `BUBBLE_BELOW_FACE_Y`(40%)보다 위면 얼굴
    아래, 아니면 얼굴 위 대각선을 먼저 보고, 머리가 화면 왼쪽 반이면 오른쪽, 오른쪽 반이면
    왼쪽을 먼저 쓴다.

    자리는 머리(머리카락까지 넓힌 `face_zone`)에서 가까운 간격(`BUBBLE_RINGS`)부터 본다: 먼저 고른 위·아래 대각선을
    가까운 `BUBBLE_PREFER_RINGS`개 간격에서 보고, 그다음 간격마다 대각선·옆·바로 위아래를 본다. `avoid`(떠 있는
    동안 여러 프레임의 얼굴 상자들, 비율)·`avoid_px`(장소 카드·자막 등, 픽셀)·D-Day 자리와 겹치지 않는 첫 자리를
    쓴다. 모두 겹치면 D-Day·장소 카드·자막을 덜 가리고, 그다음 말하는 사람 얼굴, 다른 얼굴을 덜 가리는 자리를 쓴다.
    """
    _, body_xy, head_px = _bubble_place(text, width, height, head, anchor, avoid, avoid_px)
    return draw_bubble(text, height, body_xy, head_px)


def write_bubble_png(text: str, path: Path | str, width: int, height: int, anchor: int = 5,
                     head: Sequence[float] | None = None, avoid: Sequence[Sequence[float]] = (),
                     avoid_px: Sequence[tuple[int, int, int, int]] = ()) -> tuple[int, int]:
    """말풍선 PNG를 `path`에 쓰고 화면 위치 (x, y)를 돌려준다."""
    img, pos = bubble_layout(text, width, height, head, anchor, avoid, avoid_px)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return pos


# ---- 스티커 ----
def sticker_names() -> list[str]:
    """`assets/stickers`의 스티커 이름(확장자 뺀 파일 이름) 목록."""
    return sorted(p.stem for p in STICKERS_DIR.glob("*.png"))


def sticker_path(name: str = "") -> Path:
    """스티커 파일 경로. 이름이 없거나 모르는 이름이면 목록의 첫 스티커."""
    names = sticker_names()
    if not names:
        raise GraphicsError(f"스티커가 없음: {STICKERS_DIR}")
    stem = Path(name).stem if name else ""
    return STICKERS_DIR / f"{stem if stem in names else names[0]}.png"


def fit_sticker(src: Path | str | Image.Image, w: int, h: int) -> tuple[Image.Image, tuple[int, int]]:
    """스티커를 `w×h` 가림 상자를 완전히 덮는 크기로 맞춘다.

    투명 여백을 잘라 낸 뒤 비율을 지키며 상자의 긴 변 이상으로 키운다(정사각형 이모지라도 상자가 다 덮이게
    대각선 여유 10%를 더한다). 돌려주는 (dx, dy)는 상자 좌상단 기준 이미지 좌상단 위치(대개 음수, 가운데 맞춤).
    """
    if w <= 0 or h <= 0:
        raise GraphicsError(f"잘못된 가림 상자 크기: {w}x{h}")
    img = src.convert("RGBA") if isinstance(src, Image.Image) else Image.open(src).convert("RGBA")
    bbox = img.getchannel("A").getbbox()
    if bbox:
        img = img.crop(bbox)
    sw, sh = img.size
    k = max(w / sw, h / sh) * 1.1
    nw, nh = max(1, int(round(sw * k))), max(1, int(round(sh * k)))
    img = img.resize((nw, nh), Image.LANCZOS)
    return img, ((w - nw) // 2, (h - nh) // 2)


@lru_cache(maxsize=256)
def sticker_coverage(name: str, w: int, h: int) -> float:
    """스티커를 `w×h` 상자에 맞췄을 때 상자 안에서 불투명한(알파 > 128) 픽셀의 비율(0~1).

    별·리본처럼 모양에 빈틈이 있는 스티커는 상자를 다 덮지 못한다(가림.txt가 90% 미만이면 bear로 바꾼다).
    """
    img, (dx, dy) = fit_sticker(sticker_path(name), max(1, int(w)), max(1, int(h)))
    alpha = img.getchannel("A").crop((-dx, -dy, -dx + int(w), -dy + int(h)))
    hist = alpha.histogram()
    return sum(hist[129:]) / max(1, int(w) * int(h))


def write_sticker_png(name: str, path: Path | str, w: int, h: int) -> tuple[int, int]:
    """크기를 맞춘 스티커 PNG를 쓰고 상자 기준 위치 (dx, dy)를 돌려준다."""
    img, off = fit_sticker(sticker_path(name), w, h)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return off


# ---- ASS 자막 ----
@dataclass(frozen=True)
class SubEvent:
    start: float
    end: float
    text: str
    kind: str = "point"  # point | dialogue
    who: str | None = None  # 대사를 말한 사람: child면 아이 대사 스타일, 그 밖에는 흰 대사 스타일


STYLE_NAMES = {"point": "Point", "dialogue": "Dialogue"}
CHILD_DIALOGUE_STYLE = "DialogueChild"


def dialogue_style(kind: str, who: str | None = None) -> str:
    """자막 줄의 ASS 스타일 이름: 아이의 대사(`dialogue`, `who == "child"`)는 `DialogueChild`."""
    if kind == "dialogue" and who == "child":
        return CHILD_DIALOGUE_STYLE
    return STYLE_NAMES.get(kind, STYLE_NAMES["point"])


def ass_time(t: float) -> str:
    """ASS 시간 형식 `H:MM:SS.cc`(센티초)."""
    cs = max(0, int(round(float(t) * 100)))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_escape(text: str) -> str:
    """ASS 본문용: 줄바꿈은 `\\N`, 중괄호(오버라이드 태그)와 역슬래시는 글자로."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").strip()
    text = text.replace("\\", "＼").replace("{", "(").replace("}", ")")
    return text.replace("\n", "\\N")


def caption_duration(text: str, kind: str, dur: float | None = None) -> float:
    """자막 표시 시간. 포인트 2.5초. 대사는 글자 수 × 0.22초(1.5~4초)이고, 말한 길이 `dur`이 있으면
    `max(글자 수 기준, dur + 0.3)`(상한 6초)라 긴 말이 끝나기 전에 자막이 사라지지 않는다."""
    if kind == "dialogue":
        by_chars = min(DIALOGUE_MAX_S, max(DIALOGUE_MIN_S, DIALOGUE_PER_CHAR_S * len(text)))
        if dur is None:
            return by_chars
        return min(DIALOGUE_DUR_MAX_S, max(by_chars, float(dur) + DIALOGUE_DUR_EXTRA_S))
    return POINT_DURATION_S


def caption_events(captions: Iterable[Mapping[str, Any]], total_s: float | None = None) -> list[SubEvent]:
    """`{t, text, kind, dur?, who?}`(t는 최종 영상 기준 초) 목록을 표시 구간이 있는 자막으로 바꾼다.
    대사 자막의 `who`(말한 사람)는 그대로 옮긴다(아이·어른 대사는 같은 자리라 같은 종류로 본다).

    길이: `caption_duration`(포인트 2.5초, 대사는 글자 수 기준 또는 말한 길이 `dur` + 0.3초, 상한 6초).
    같은 스타일의 다음 자막이 나오기 전에 끝내고,
    `total_s`를 주면 그 안으로 자른다. 자막에 `until`(그 구간이 끝나는 최종 시각)이 있으면 그때 끝낸다
    (장면 끝 가까이 뜬 자막이 다음 장면까지 이어지지 않게). 빈 글자와 길이가 0 이하가 되는 자막은 뺀다.
    """
    items = sorted(
        ({"t": float(c["t"]), "text": str(c.get("text", "")).strip(), "kind": c.get("kind") or "point",
          "until": c.get("until"), "dur": c.get("dur"), "who": c.get("who")}
         for c in captions),
        key=lambda c: c["t"],
    )
    out: list[SubEvent] = []
    for i, c in enumerate(items):
        if not c["text"]:
            continue
        kind = c["kind"] if c["kind"] in STYLE_NAMES else "point"
        end = c["t"] + caption_duration(c["text"], kind, c["dur"])
        nxt = next((n["t"] for n in items[i + 1:] if (n["kind"] if n["kind"] in STYLE_NAMES else "point") == kind
                    and n["text"]), None)
        if nxt is not None:
            end = min(end, nxt - CAPTION_GAP_S)
        if total_s is not None:
            end = min(end, float(total_s))
        if c["until"] is not None:
            end = min(end, float(c["until"]))
        if end - c["t"] > 0.01:
            who = c["who"] if kind == "dialogue" and c["who"] in ("child", "adult") else None
            out.append(SubEvent(round(c["t"], 3), round(end, 3), c["text"], kind, who))
    return out


def _style_line(name: str, font: str, size: int, primary: str, outline_c: str, back: str, bold: int,
                border_style: int, outline: int, shadow: int, margin_v: int, margin_lr: int) -> str:
    return (f"Style: {name},{font},{size},{primary},&H000000FF,{outline_c},{back},{bold},0,0,0,100,100,0,0,"
            f"{border_style},{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1")


CAPTION_ASS_SCALE = 0.84  # libass 글자 폭 / Pillow 같은 크기 글자 폭(1080p·4K 실측)
CAPTION_BOX_MARGIN = 8  # 말풍선이 자막에서 띄울 여유(1080p 기준 픽셀)
DIALOGUE_FONT_FILE = FONTS_DIR / "Pretendard-SemiBold.otf"


def dialogue_font_file(who: str | None = None) -> Path:
    """대사 자막 글꼴 파일: 아이 대사(`child`)는 Jua(`BUBBLE_FONT`, fontsdir에 있는 파일), 그 밖에는 Pretendard."""
    return BUBBLE_FONT if who == "child" else DIALOGUE_FONT_FILE


def _dialogue_width(text: str, height: int, who: str | None = None) -> float:
    """대사 자막 글자의 화면 폭(libass 기준 픽셀). 말한 사람(`who`)의 스타일 글꼴로 잰다."""
    size = int(round(DIALOGUE_FONT_PX * height / BASE_H))
    if who == "child":  # Jua에 없는 글자는 그 글자만 대사 글꼴로 그린다(`ass_point_text`)
        return runs_length(text_runs(str(text), dialogue_font_file(who)), size) * CAPTION_ASS_SCALE
    return _font(str(dialogue_font_file(who)), size).getlength(str(text)) * CAPTION_ASS_SCALE


def dialogue_lines(text: str, width: int, height: int, who: str | None = None) -> list[str]:
    """대사 자막 줄들. 한 줄 폭(화면 폭의 `DIALOGUE_LINE_RATIO`)을 넘으면 글자 가운데에 가장 가까운
    띄어쓰기에서 두 줄로 나눈다. 띄어쓰기가 없으면 한 줄 그대로(libass가 감싼다). 폭은 `who`의 글꼴로 잰다."""
    text = str(text).strip()
    if _dialogue_width(text, height, who) <= DIALOGUE_LINE_RATIO * width:
        return [text]
    spaces = [i for i, ch in enumerate(text) if ch == " "]
    if not spaces:
        return [text]
    mid = len(text) / 2
    k = min(spaces, key=lambda i: (abs(i - mid), i))
    first, second = text[:k].rstrip(), text[k + 1:].lstrip()
    return [first, second] if first and second else [text]


def _dialogue_margin_lr(width: int) -> int:
    return int(round(width * (1 - DIALOGUE_LINE_RATIO) / 2))


def caption_box(text: str, kind: str, width: int, height: int, who: str | None = None) -> tuple[int, int, int, int]:
    """자막이 화면에 차지하는 상자(x, y, w, h 픽셀). 말풍선이 자막을 피할 때 쓴다(겹치지 않는 게 가장 좋고, 겹치면 층 순서가 막는다).

    ASS 스타일(가운데 아래 정렬, 글자 크기, 아래 여백, 좌우 여백)과 같은 값으로 글자 폭을 재고 줄바꿈을 센다.
    계수는 실제 ASS 렌더(1080p·4K)를 재서 맞췄다: 대사 띠는 글자 폭×0.84+띠 여백, 높이는 줄×글자 크기+띠 여백,
    바닥은 아래 여백−띠 여백. 아이 대사(`who == "child"`)는 같은 계산을 Jua 글꼴 폭으로 한다. 예능 자막은 커졌다 돌아오는 움직임·테두리·기울기를 넣어 폭 ≈ 1.02×글자 폭+28,
    높이 ≈ 111+0.033×폭, 바닥 ≈ 아래 여백−(5+0.0165×폭)(1080p 기준).
    """
    def px(v: float) -> float:
        return v * height / BASE_H

    if kind == "dialogue":
        size, room = px(DIALOGUE_FONT_PX), width - 2 * _dialogue_margin_lr(width)
        parts = dialogue_lines(str(text), width, height, who)
        widths = [_dialogue_width(p, height, who) for p in parts]
        text_w = max(widths)
        lines = sum(max(1, math.ceil(w_ / max(1.0, room))) for w_ in widths)
        pad = px(DIALOGUE_BOX_PAD)
        w = min(room, text_w) + 2 * pad
        h = lines * size + 2 * pad
        bottom = height - px(DIALOGUE_MARGIN_V) + pad
    else:
        size, room = px(POINT_FONT_PX), width - 2 * px(60)
        text_w = runs_length(text_runs(str(text)), int(round(size)))
        lines = max(1, math.ceil(text_w / max(1.0, room)))
        line_w = min(room, text_w)
        w = 1.02 * line_w + px(28)
        h = px(111) * lines + 0.033 * w
        bottom = height - px(POINT_MARGIN_V) + px(5) + 0.0165 * w
    m = px(CAPTION_BOX_MARGIN)
    x0, y0 = (width - w) / 2 - m, bottom - h - m
    return int(x0), int(y0), int(math.ceil(w + 2 * m)), int(math.ceil(min(height, bottom + m) - y0))


def ass_point_text(text: str) -> str:
    r"""포인트 자막과 아이 대사 자막(둘 다 Jua)의 ASS 본문. `ass_escape`를 거친 글에서 포인트 글꼴(Jua)에 없고 대사 글꼴에 있는 글자 부분만
    `{\fn대사 글꼴}`…`{\fn포인트 글꼴}`으로 감싼다(`{\r}`은 애니메이션 태그를 지우므로 쓰지 않는다).

    `∙`는 `·`로 바꾼다. 두 글꼴에 모두 없는 글자는 그대로 둔다. 없는 글자가 없는 글은 `ass_escape(text)`와 같다."""
    main, alt = str(BUBBLE_FONT), str(DIALOGUE_FONT_FILE)
    lines = []
    for line in ass_escape(text).split("\\N"):
        line = "".join(GLYPH_ALIASES.get(ch, ch) for ch in line)
        flags = [not has_glyph(main, ch) and has_glyph(alt, ch) for ch in line]
        nxt = False  # 공백은 없는 글자 둘 사이에 있을 때만 함께 감싼다
        for i in range(len(line) - 1, -1, -1):
            if line[i].isspace():
                flags[i] = nxt
            else:
                nxt = flags[i]
        out, swapped = [], False
        for ch, swap in zip(line, flags):
            if ch.isspace():
                swap = swap and swapped
            if swap != swapped:
                out.append(f"{{\\fn{ASS_FONT_DIALOGUE if swap else ASS_FONT_POINT}}}")
                swapped = swap
            out.append(ch)
        if swapped:
            out.append(f"{{\\fn{ASS_FONT_POINT}}}")
        lines.append("".join(out))
    return "\\N".join(lines)


def point_tags(k: int, height: int) -> list[tuple[int, str]]:
    """k번째 지문 자막의 (층, ASS 태그) 두 줄: 아래 층은 굵은 흰 테두리와 그림자, 위 층은 색 테두리.

    예능 자막처럼 0.22초 동안 작게 시작해 살짝 커졌다 돌아오며, 색과 기울기는 자막마다 돌린다.
    """
    fill, line = POINT_PALETTE[k % len(POINT_PALETTE)]
    tilt = POINT_TILT[k % len(POINT_TILT)]
    anim = (r"\fad(80,160)\fscx65\fscy65\t(0,120,\fscx112\fscy112)\t(120,220,\fscx100\fscy100)"
            f"\\frz{tilt}")
    outer, inner, shadow = (max(1, _px(v, height)) for v in (POINT_OUTER, POINT_OUTLINE, POINT_SHADOW))
    back = f"{anim}\\1c{fill}\\3c&HFFFFFF&\\bord{outer}\\shad{shadow}\\4c&H5A3E36&\\4a&H70&"
    front = f"{anim}\\1c{fill}\\3c{line}\\bord{inner}\\shad0"
    return [(1, back), (2, front)]


def ass_document(events: Iterable[SubEvent], width: int, height: int) -> str:
    """세 스타일(Point, Dialogue, DialogueChild)을 담은 ASS 문서 문자열. 아이의 대사(`who == "child"`)는
    `DialogueChild`(Jua, 코코아 글자, 레몬 띠), 어른·모르는 사람의 대사는 흰 글자 `Dialogue`.

    대사 자막은 짧은 페이드(`DIALOGUE_FADE`)를 넣고, 한 줄 폭을 넘으면 두 줄로 나눈다(`dialogue_lines`).
    두 줄 대사가 떠 있는 동안 시작하는 포인트 자막은 대사 한 줄 높이만큼 위로 올린다(줄의 MarginV).
    """
    point = _style_line(
        STYLE_NAMES["point"], ASS_FONT_POINT, _px(POINT_FONT_PX, height),
        "&H00FFFFFF", "&H00000000", "&H80000000", 0, 1,
        max(1, _px(POINT_OUTLINE, height)), _px(POINT_SHADOW, height),
        _px(POINT_MARGIN_V, height), _px(60, height),
    )
    dialogue = _style_line(
        STYLE_NAMES["dialogue"], ASS_FONT_DIALOGUE, _px(DIALOGUE_FONT_PX, height),
        "&H00FFFFFF", f"&H{DIALOGUE_BAND_ALPHA:02X}000000", f"&H{DIALOGUE_BAND_ALPHA:02X}000000", 0, 3,
        max(1, _px(DIALOGUE_BOX_PAD, height)), 0,
        _px(DIALOGUE_MARGIN_V, height), _dialogue_margin_lr(width),
    )
    child = _style_line(  # 크기·띠 여백·위치는 Dialogue와 같다
        CHILD_DIALOGUE_STYLE, ASS_FONT_DIALOGUE_CHILD, _px(DIALOGUE_FONT_PX, height),
        DIALOGUE_CHILD_TEXT, DIALOGUE_CHILD_BAND, DIALOGUE_CHILD_BAND, 0, 3,
        max(1, _px(DIALOGUE_BOX_PAD, height)), 0,
        _px(DIALOGUE_MARGIN_V, height), _dialogue_margin_lr(width),
    )
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        point,
        dialogue,
        child,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = sorted(events, key=lambda e: (e.start, e.kind))
    split = {id(ev): dialogue_lines(ev.text, width, height, ev.who) for ev in events if ev.kind == "dialogue"}
    two_line = [(ev.start, ev.end) for ev in events if len(split.get(id(ev), ())) > 1]
    raised_v = _px(POINT_MARGIN_V + DIALOGUE_FONT_PX, height)  # 두 줄 대사 위로 대사 한 줄 높이만큼
    k = 0
    for ev in events:
        style = dialogue_style(ev.kind, ev.who)
        times = f"{ass_time(ev.start)},{ass_time(ev.end)}"
        if style != STYLE_NAMES["point"]:
            # 아이 대사는 Jua라 포인트 자막처럼 글꼴에 없는 글자만 대사 글꼴로 바꾼다
            to_ass = ass_point_text if style == CHILD_DIALOGUE_STYLE else ass_escape
            body = "\\N".join(to_ass(p) for p in split[id(ev)])
            # 글꼴이 바뀌는 줄은 libass가 띠를 조각마다 그려 겹친 곳이 진해진다: 그 줄만 띠를 불투명하게 한다
            solid = DIALOGUE_SOLID_BAND if "\\fn" in body else ""
            lines.append(f"Dialogue: 0,{times},{style},,0,0,0,,{{{DIALOGUE_FADE}{solid}}}{body}")
            continue
        margin_v = raised_v if any(s - 1e-6 <= ev.start < e for s, e in two_line) else 0
        body = ass_point_text(ev.text)  # 두 층(테두리 층과 글자 층)이 같은 글
        for layer, tags in point_tags(k, height):
            lines.append(f"Dialogue: {layer},{times},{style},,0,0,{margin_v},,{{{tags}}}{body}")
        k += 1
    return "\n".join(lines) + "\n"


def write_ass(path: Path | str, events: Iterable[SubEvent], width: int, height: int) -> Path:
    """ASS 파일을 UTF-8(BOM 포함, libass·편집 앱 호환)로 쓴다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ass_document(events, width, height), encoding="utf-8-sig")
    return path


def fonts_dir() -> Path:
    """ffmpeg `subtitles=...:fontsdir=` 에 줄 글꼴 폴더."""
    return FONTS_DIR


__all__: Sequence[str] = (
    "GraphicsError", "output_size", "dday_text", "dday_font", "DDayLayout", "dday_layout", "dday_box", "dday_image",
    "write_dday_png", "dday_png_for_settings", "age_line_layout", "age_line_image", "write_age_line_png",
    "age_line_enabled", "date_label_text", "date_label_image", "date_label_box",
    "write_date_label_png", "head_guess", "bubble_tail", "draw_bubble", "bubble_geometry", "bubble_layout",
    "write_bubble_png",
    "place_card_image", "place_card_box", "write_place_card_png",
    "sticker_names", "sticker_path", "fit_sticker", "write_sticker_png", "SubEvent", "ass_time", "ass_escape",
    "caption_duration", "caption_events", "dialogue_lines", "dialogue_style", "ass_document", "write_ass", "fonts_dir",
    "has_glyph", "text_runs", "runs_length", "runs_bbox", "draw_runs", "ass_point_text",
)

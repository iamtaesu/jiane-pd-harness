"""편집 준비: 원본별 소리(wav)와 장면 시트를 만든다. 원본 여러 개를 동시에 처리한다.

장면 시트는 분석용 사본(`proxy` 단계, 출력 화면 비율로 맞춘 960×540)에서 뽑는다. 그래서 눈금 시트에서 읽은
좌표(0~1)는 완성 화면의 좌표와 같다(세로로 찍은 원본도 같다).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from ..graphics import FONTS_DIR
from ..media import run_ffmpeg
from .plan import EventError, EventFolder

FONT = str(FONTS_DIR / "Pretendard-Bold.otf")
STEP = 2  # 전체 장면 시트의 간격(초)


def extract(w: EventFolder, cid: str) -> None:
    c = w.clips[cid]
    wav = w.edit / "wav" / f"{cid}.wav"
    if c.get("has_audio", True) and not wav.exists():
        tmp = wav.with_suffix(".part.wav")
        run_ffmpeg(["-v", "error", "-i", c["path"], "-vn", "-ac", "2", "-ar", "48000", str(tmp)])
        tmp.replace(wav)
    d = w.edit / "fr" / cid
    if not d.exists():
        tmp = d.with_name(cid + ".part")
        tmp.mkdir(parents=True, exist_ok=True)
        run_ffmpeg(["-v", "error", "-i", str(w.ws.proxy(cid)), "-vf", "fps=1:round=up,scale=640:-2", "-q:v", "3",
                    "-start_number", "0", str(tmp / "%d.jpg")])
        tmp.replace(d)


def sheet(w: EventFolder, items: Sequence[tuple[str, int]], out: Path, cols: int = 4, cw: int = 480, grid: bool = False) -> None:
    ch = cw * 9 // 16
    f, g = ImageFont.truetype(FONT, 24), ImageFont.truetype(FONT, 13)
    im = Image.new("RGB", (cols * cw, -(-len(items) // cols) * ch))
    for i, (c, t) in enumerate(items):
        s = Image.open(w.edit / f"fr/{c}/{t}.jpg").convert("RGB").resize((cw, ch))
        d = ImageDraw.Draw(s, "RGBA")
        for j in range(1, 10) if grid else ():
            d.line((j * cw / 10, 0, j * cw / 10, ch), fill=(255, 255, 255, 90))
            d.line((0, j * ch / 10, cw, j * ch / 10), fill=(255, 255, 255, 90))
            d.text((j * cw / 10 + 1, ch - 15), f".{j}", font=g, fill="cyan")
            d.text((cw - 15, j * ch / 10 - 8), f".{j}", font=g, fill="cyan")
        d.rectangle((0, 0, 104, 28), fill="black")
        d.text((4, 2), f"{c} {t}s", font=f, fill="yellow")
        im.paste(s, (i % cols * cw, i // cols * ch))
    im.save(out, quality=85)
    print(out)


def parse_grid(spec: str) -> tuple[str, int, int]:
    """`c012:0-20` → ("c012", 0, 20)"""
    try:
        cid, r = spec.split(":")
        a, b = map(int, r.split("-"))
    except ValueError:
        raise EventError(f"눈금 시트 범위는 c012:0-20처럼 적습니다: {spec}") from None
    return cid, a, b


def run(w: EventFolder, grid: Sequence[str] = ()) -> None:
    missing = [c for c in w.clips if not w.ws.proxy(c).is_file()]
    if missing:
        raise EventError(f'분석용 사본이 없습니다({len(missing)}개). 먼저 `uv run jiane-pd stage proxy "{w.dir}"`를 실행하세요')
    for n in ("wav", "fr", "sheets"):
        (w.edit / n).mkdir(exist_ok=True)
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda c: extract(w, c), w.clips))
    count = lambda c: len(list((w.edit / "fr" / c).glob("*.jpg")))
    for spec in grid:
        c, a, b = parse_grid(spec)
        if c not in w.clips:
            raise EventError(f"원본에 없는 clip입니다: {c}")
        ts = [(c, t) for t in range(a, min(b, count(c) - 1) + 1)]
        for p in range(0, len(ts), 12):
            sheet(w, ts[p:p + 12], w.edit / f"sheets/grid_{c}_{ts[p][1]:03d}.jpg", grid=True)
    if grid:
        return
    items = [(c, t) for c in w.clips for t in range(0, count(c), STEP)]
    for p in range(0, len(items), 20):
        sheet(w, items[p:p + 20], w.edit / f"sheets/all_{p // 20:02d}.jpg")

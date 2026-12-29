"""제목(TITLE)·날짜(DAY1, DAY2 …)·마무리(END) 화면을 출력 크기로 그린다.

내용이 바뀌지 않은 화면은 다시 만들지 않는다(`<화면>.key`). 화면마다 프로세스를 나눠 동시에 만든다.
"""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import math
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw

from .. import fit
from ..media import run_ffmpeg, tool_path
from . import draw as I
from .plan import EventError, EventFolder, is_card


def photo(w: EventFolder, clip: str, t: float) -> Image.Image:
    """원본의 한 순간을 완성 화면과 같은 모양(세로 원본은 흐린 배경 위)으로 뽑는다."""
    c, (W, H) = w.clips[clip], w.size
    vf = fit.hdr_prefix(c.get("hdr")) + fit.fit_filter(W, H, fit.clip_display_size(c))
    out = w.edit / f"photo_{clip}_{t:g}.png"
    run_ffmpeg(["-v", "error", "-ss", str(t), "-i", c["path"], "-frames:v", "1", "-vf", vf, str(out)])
    im = Image.open(io.BytesIO(out.read_bytes())).convert("RGB")
    out.unlink()
    return im


def polaroids(w: EventFolder, meta: Mapping[str, Any]) -> list[Image.Image]:
    out = []
    P = lambda v: I.px(v / 3)  # 숫자는 4K(3840) 기준
    for name, clip, t, x, y, cw in meta["pola"]:
        im = photo(w, clip, t)
        pw = 1120 if cw == "wide" else 700  # wide: 단체사진용 가로 폴라로이드(화면 폭의 90%)
        bw = im.width * 0.9 if cw == "wide" else im.height * cw
        bh = bw * 700 / pw
        x0, y0 = min(im.width * x, im.width - bw), min(im.height * y, im.height - bh)
        im = im.crop(tuple(int(v) for v in (x0, y0, x0 + bw, y0 + bh))).resize((P(pw), P(700)), Image.LANCZOS)
        c = Image.new("RGBA", (P(pw + 80), P(920)), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        d.rounded_rectangle((0, 0, c.width - 1, c.height - 1), P(18), fill="white", outline=I.COCOA, width=P(6))
        c.paste(im, (P(40), P(40)))
        size = 120
        while I.length(name, P(size)) > P(pw - 20):
            size -= 4
        I.write(d, (c.width / 2, P(828)), name, P(size), I.COCOA, "mm")
        out.append(c)
    return out


def rise(im: Image.Image, piece: Image.Image, y: float, t: float, t0: float) -> None:
    if t > t0:
        I.put(im, piece, 640, y + 200 * (1 - I.ease_back((t - t0) / 0.45)))


def title(t: float, meta: Mapping[str, Any]) -> Image.Image:
    im = I.dots_bg(t)
    I.stickers(im, t)
    if t > 0.15:
        I.put(im, I.pill(meta["title_date"], 42, I.MINT), 640, 165 - 200 * (1 - I.ease_back((t - 0.15) / 0.45)))
    a, b = meta["title"]
    I.title_line(im, I.line(a, 112, I.PINK, 760), 640, 295, 0.3, t)
    I.title_line(im, I.line(b, 146, I.CORAL, 780), 640, 440, 0.75, t)
    rise(im, I.pill(meta["sub"], 44, I.GOLD, 700), 590, t, 1.5)
    I.sparkles(im, t, 1.2)
    return im


def day(t: float, big: str, small: str) -> Image.Image:
    im = I.dots_bg(t)
    I.stickers(im, t, -0.3)
    I.title_line(im, I.line(big, 150, I.CORAL), 640, 320, 0.25, t)
    rise(im, I.pill(small, 50, I.MINT), 480, t, 0.6)
    return im


def end(t: float, meta: Mapping[str, Any], pola: Sequence[Image.Image]) -> Image.Image:
    im = I.dots_bg(t)
    n = len(pola)
    cols = min(4, n)
    rows = -(-n // cols)
    unit = I.W / 1280
    total = sum(c.width for c in pola[:cols]) / unit
    scale = 0.73 if rows > 1 else min(1.2, (1180 - 24 * (n - 1)) / total)
    for i, c in enumerate(pola):
        p = t - 0.35 - i * (0.2 if n > 4 else 0.45)
        if p <= 0:
            continue
        row = pola[i // cols * cols:i // cols * cols + cols]
        widths = [q.width / unit * scale + 24 for q in row]
        x = 640 - sum(widths) / 2 + sum(widths[:i % cols]) + widths[i % cols] / 2
        y = (165 + 275 * (i // cols)) if rows > 1 else 300
        I.put(im, c, x, y, scale * I.ease_back(p / 0.35), (-5, 4, -3, 6, 4, -5, 5, -4)[i % 8] + math.sin(t * 2 + i) * 1.2)
    I.title_line(im, I.line(meta["end_text"], 62, I.CORAL, 1120), 640, 650 if rows > 1 else 605, 2.4, t, step=0.04)
    a = max(0, min(1, (t - 6.2) / 0.75))
    if a:
        im.alpha_composite(Image.new("RGBA", im.size, (0, 0, 0, int(255 * a))))
    return im


def make(folder: str, settings: Mapping[str, Any], name: str, length: float) -> str:
    w = EventFolder(folder, settings)
    I.set_width(w.size[0])
    meta, _ = w.plan()
    parts = [rise, {"TITLE": title, "END": end}.get(name, day)] + ([polaroids, photo] if name == "END" else [])
    code = "".join(inspect.getsource(f) for f in parts) + inspect.getsource(I)
    if name == "TITLE":
        at, content = 2.8, [meta["title"], meta["sub"], meta["title_date"]]
    elif name == "END":
        sources = [[w.clips[r[1]]["path"], w.clips[r[1]].get("hdr")] for r in meta["pola"]]
        at, content = 5.0, [meta["pola"], meta["end_text"], sources]
    else:
        at, content = 1.4, list(meta["days"][name])
    key = hashlib.sha1((json.dumps([content, length, w.size, w.rate], ensure_ascii=False) + code).encode()).hexdigest()
    out, kf, still = w.edit / f"{name}.mov", w.edit / f"{name}.key", w.edit / f"{name.lower()}.jpg"
    if out.exists() and still.exists() and kf.exists() and kf.read_text() == key:
        return name
    if name == "TITLE":
        fn = lambda t: title(t, meta)
    elif name == "END":
        pola = polaroids(w, meta)
        fn = lambda t: end(t, meta, pola)
    else:
        fn = lambda t: day(t, *content)
    fn(at).convert("RGB").resize((1280, 720)).save(still, quality=92)
    kf.unlink(missing_ok=True)
    p = subprocess.Popen([tool_path("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{I.W}x{I.H}",
                          "-r", w.rate, "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "prores_ks",
                          "-profile:v", "2", "-pix_fmt", "yuv422p10le", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-colorspace", "bt709", str(out)], stdin=subprocess.PIPE)
    try:
        for i in range(w.frames(length) + 2):
            p.stdin.write(fn(i / w.fps).convert("RGB").tobytes())
        p.stdin.close()
    except OSError:  # ffmpeg가 먼저 끝났다: 아래 종료 코드로 알린다
        pass
    if p.wait():
        raise EventError(f"{name} 화면을 만들지 못했습니다")
    kf.write_text(key)
    return name


def make_all(folder: Path, settings: Mapping[str, Any], segs: Sequence[Mapping[str, Any]]) -> None:
    jobs = {g["clip"]: g["b"] for g in segs if is_card(g["clip"])}
    if not jobs:
        return
    with ProcessPoolExecutor(min(4, len(jobs))) as ex:
        for r in [ex.submit(make, str(folder), dict(settings), k, v) for k, v in jobs.items()]:
            print("화면:", r.result(), flush=True)

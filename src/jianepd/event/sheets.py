"""만든 영상에서 자막·말풍선·전환이 뜬 순간을 뽑아 확인 시트(`sheets/p*.jpg`)를 만든다."""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import Collection

from PIL import Image, ImageDraw, ImageFont

from ..graphics import BUBBLE_FONT
from ..media import tool_path
from .build import Builder
from .plan import EventError, is_card


def run(b: Builder, only: Collection[int] = ()) -> int:
    """확인 시트를 만들고 장면 수를 돌려준다. `only`는 볼 구간 번호(비우면 모두)."""
    video = b.out / "video.mp4"
    if not video.is_file():
        raise EventError(f"만든 영상이 없습니다: {video}")
    FR, pts = b.fps, []
    for g in b.S:
        t0, i = g["t0"] / FR, g["i"]
        T = lambda t: t0 + (t - g["a"]) / g.get("sp", 1)
        if is_card(g["clip"]):
            pts.append((t0 + g["n"] / FR * 0.7, i))
            continue
        for x in g.get("bubs", []):
            pts += [(T(x[0]) + 0.45, i), (T(x[1]) - 0.25, i)]
        pts += [((T(x[0]) + T(x[1])) / 2, i) for x in g.get("caps", [])]
        if g.get("fz"):
            pts.append((t0 + g["n"] / FR - 0.5, i))
        if g.get("wipe"):
            pts += [(t0 - 0.2, i - 1), (t0 + 0.12, i)]
    if only:
        pts = [p for p in pts if p[1] in only]
    pts.sort()
    f = ImageFont.truetype(str(BUBBLE_FONT), 20)

    def grab(t):
        r = subprocess.run([tool_path("ffmpeg"), "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=640:360", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
        return Image.frombytes("RGB", (640, 360), r.stdout)
    with ThreadPoolExecutor(6) as ex:
        ims = list(ex.map(lambda p: grab(p[0]), pts))
    for old in (b.w.edit / "sheets").glob("p[0-9]*.jpg"):
        old.unlink()
    (b.w.edit / "sheets").mkdir(exist_ok=True)
    for p in range(0, len(pts), 12):
        s = Image.new("RGB", (1920, 1440))
        for j, ((t, i), im) in enumerate(zip(pts[p:p + 12], ims[p:p + 12])):
            d = ImageDraw.Draw(im)
            d.rectangle((0, 338, 120, 360), fill="black")
            d.text((3, 338), f"#{i} {t:.1f}s", font=f, fill="yellow")
            s.paste(im, (j % 3 * 640, j // 3 * 360))
        s.save(b.w.edit / f"sheets/p{p // 12:02d}.jpg", quality=85)
    print(f"{len(pts)}장면, 시트 {-(-len(pts) // 12)}장: {b.w.edit / 'sheets'}")
    return len(pts)

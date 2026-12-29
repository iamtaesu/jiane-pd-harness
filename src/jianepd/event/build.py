"""이벤트 영상 만들기: 편집표대로 구간을 만들고 이어 붙인 뒤 소리를 입힌다.

- 미리보기는 960×540(`_jianepd/event/pre/`), 완성본은 설정한 화질(`_jianepd/event/full/`)이다.
- 바뀌지 않은 구간은 다시 만들지 않는다(구간별 `.key`).
- 만든 화면·완성본·내보낸 파일마다 편집표 지문(`video.key`·`final.key`·`export.key`)을 남긴다. 편집표를 고친 뒤 완성본을
  다시 만들지 않았으면 내보내기와 업로드가 멈춘다.
- 세로·4:3 원본은 주간 영상과 같은 맞춤 필터(`fit`)로 흐린 배경 위에 올린다. 편집표의 좌표는 맞춘 뒤의 화면 비율이다.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import math
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Mapping

from PIL import Image, ImageDraw, ImageFilter

from .. import fit, graphics as G, render as R
from ..media import MediaError, run_ffmpeg, run_ffprobe
from ..workspace import FINAL_SUFFIX
from . import audio, cards, plan as P_
from .draw import bbox, ease_back, length, write
from .plan import WIPE, EventError, EventFolder, is_card

COCOA = (92, 60, 52, 255)
CROP_SLACK = 0.004  # 잘라 낼 곳이 원본 자리를 이만큼까지 벗어나면 원본 안으로 붙인다(화면 비율)
H264 = {"hevc_videotoolbox": "h264_videotoolbox", "hevc_nvenc": "h264_nvenc", "hevc_qsv": "h264_qsv", "hevc_amf": "h264_amf"}


def view_filter(clip: Mapping[str, Any], crop: tuple[float, float, float] | None, size: tuple[int, int],
                pix: str = "yuv420p", hdr_ok: bool | None = None) -> str:
    """원본 한 구간을 출력 화면으로 만드는 필터. `crop`(x, y, w)은 맞춘 뒤의 화면 비율이다.

    잘라 낼 곳이 원본이 놓인 자리 안이면 원본에서 바로 잘라 키운다(세로 원본도 선명하다). 흐린 배경까지 걸치면
    화면에 맞춘 뒤 자른다."""
    W, H = size
    src = fit.clip_display_size(clip)
    hdr = fit.hdr_prefix(clip.get("hdr"), hdr_ok, pix=pix)
    x, y, w = crop or (0, 0, 1)
    if w == 1:
        return hdr + fit.fit_filter(W, H, src)
    fx, fy, fw, fh = fit.fit_fractions(src, size)
    e = CROP_SLACK
    if x >= fx - e and y >= fy - e and x + w <= fx + fw + e and y + w <= fy + fh + e:
        cw, ch = min(1, w / fw), min(1, w / fh)
        cx, cy = min(max(0, (x - fx) / fw), 1 - cw), min(max(0, (y - fy) / fh), 1 - ch)
        return f"{hdr}crop=iw*{cw:.6f}:ih*{ch:.6f}:iw*{cx:.6f}:ih*{cy:.6f},scale={W}:{H}:flags=lanczos"
    return f"{hdr}{fit.fit_filter(W, H, src)},crop=iw*{w}:ih*{w}:iw*{x}:ih*{y},scale={W}:{H}:flags=lanczos"


class Builder:
    def __init__(self, folder: str | Path, preview: bool, settings: Mapping[str, Any] | None = None):
        self.w = EventFolder(folder, settings)
        self.pre = preview
        self.W, self.H = (960, 540) if preview else self.w.size
        self.fps, self.rate = self.w.fps, self.w.rate
        self.out = self.w.edit / ("pre" if preview else "full")
        self.out.mkdir(exist_ok=True)
        self.meta, self.S = self.w.plan()
        self.key = P_.plan_key(self.meta, self.S)  # 이 편집표로 만든 화면·완성본에 남긴다
        self.music = self.w.music()
        self.total = P_.prepare(self.meta, self.S, self.w.clips, self.fps, self.music)

    def setup_encoder(self) -> None:
        """미리보기는 빠른 libx264, 완성본은 설정·기기에 맞는 인코더. 구간 열쇠(`self.code`)도 정한다."""
        if self.pre:
            self.codec, self.depth, self.jobs = "libx264", 8, 5
            self.enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", *R.COLOR_ARGS]
        else:
            self.depth = R.bit_depth(self.w.settings)
            self.codec = self.pick_encoder(R.default_final_encoders(self.w.settings))
            self.enc = R.encoder_args(self.codec, self.depth, "final", (self.W, self.H))
            self.jobs = 3 if self.codec in R.HW_ENCODERS else 1
            print("인코더:", self.codec, f"{self.depth}비트")
        self.pf = R.pix_fmt(self.depth)
        # 구간 모양을 정하는 함수만 열쇠에 넣는다(순서·보고 등 다른 곳을 고쳐도 구간을 다시 만들지 않게)
        draw = (Builder.caption, Builder.bubble, Builder.pop, Builder.date_img, Builder.wipe_img, Builder.name_img,
                Builder.segment, view_filter, fit.fit_filter, G.place_card_image, G.dday_layout, G._soft_text_image)
        code = "".join(inspect.getsource(f) for f in draw)
        font = str(G.dday_font(self.w.settings))
        self.code = hashlib.sha1((code + str([self.enc, self.meta["kids"], self.W, self.H, self.rate, font])).encode()).hexdigest()

    def pick_encoder(self, names: Any) -> str:
        """이 기기에서 되는 첫 인코더. 구간을 그대로 이어 붙이므로 모든 구간이 같은 인코더를 써야 한다."""
        for n in names:
            try:
                run_ffmpeg(["-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={self.W}x{self.H}:d=0.2",
                            *R.encoder_args(n, self.depth, "final", (self.W, self.H)), "-f", "null", "-"], timeout=120)
                return n
            except MediaError:
                continue
        raise EventError("쓸 수 있는 인코더가 없습니다: " + ", ".join(names))

    def P(self, v):
        return max(1, int(round(v * self.H / 1080)))

    # ---------- 그림 ----------
    def caption(self, text, k):
        P = self.P
        fill, edge = [((255, 243, 107), (255, 92, 138)), ((255, 255, 255), (255, 138, 61)), ((255, 255, 255), (53, 167, 245)), ((255, 226, 236), (150, 90, 220))][k % 4]
        f, sw, pad = P(88), P(18), P(16)
        while length(text, f) > self.W * 0.86:
            f = int(f * 0.95)
        b = bbox(text, f, sw)
        im = Image.new("RGBA", (b[2] - b[0] + 2 * pad, b[3] - b[1] + 2 * pad), (0, 0, 0, 0))
        sh = im.copy()
        o = (pad - b[0], pad - b[1])
        write(ImageDraw.Draw(sh), (o[0], o[1] + P(6)), text, f, (60, 30, 30, 150), stroke=sw, stroke_fill=(60, 30, 30, 150))
        im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(P(3))))
        d = ImageDraw.Draw(im)
        write(d, o, text, f, "white", stroke=sw, stroke_fill="white")
        write(d, o, text, f, fill, stroke=P(8), stroke_fill=edge)
        return im.rotate((-1.6, 1.6, 0)[k % 3], expand=True, resample=Image.BICUBIC)

    def bubble(self, text, who, head, body):
        """생각 말풍선: 구름 몸통 + 머리 쪽으로 작아지는 동그라미 3개 + 이름표. (그림, 왼쪽 위)"""
        P, W, H = self.P, self.W, self.H
        f = P(56)
        l, t, r, b = bbox(text, f)
        tw, th = r - l, b - t
        iw, ih, m = tw + P(96), th + P(74), P(36)
        cx = min(max(body[0] * W, iw / 2 + m), W - iw / 2 - m)
        cy = min(max(body[1] * H, ih / 2 + P(60)), H - ih / 2 - m)
        hx, hy = min(max(head[0] * W, 0), W), min(max(head[1] * H, 0), H)
        n = max(4, int(iw / P(95)))
        blobs = []
        for i in range(n):
            x, rr = cx - iw / 2 + ih * 0.35 + (iw - ih * 0.7) * i / (n - 1), ih * (0.36 if i % 2 else 0.30)
            blobs += [(x, cy - ih * 0.24, rr), (x, cy + ih * 0.24, rr * (0.94 if i % 2 else 1.05))]
        blobs += [(cx - iw / 2 + ih * 0.3, cy, ih * 0.40), (cx + iw / 2 - ih * 0.3, cy, ih * 0.40)]
        dx, dy = hx - cx, hy - cy
        L = math.hypot(dx, dy) or 1
        ux, uy = dx / L, dy / L
        e = min(1 / max(abs(ux) / (iw / 2), abs(uy) / (ih / 2) + 1e-6, 1e-6), L)
        span = max(P(70), min(L - e - P(105), P(250)))
        dots = [(cx + ux * (e + span * q), cy + uy * (e + span * q), P(s)) for q, s in ((0.28, 20), (0.62, 14), (0.95, 9))]
        col = tuple(self.meta["kids"][who])
        nw, nh = length(who, P(38)) + P(40), P(54)
        nx, ny = cx - iw / 2 + P(18), cy - ih / 2 - nh * 0.72
        xs = [v for x, _, q in blobs + dots for v in (x - q, x + q)] + [nx, nx + nw]
        ys = [v for _, y, q in blobs + dots for v in (y - q, y + q)] + [ny]
        mg = P(20)
        ox, oy = int(min(xs)) - mg, int(min(ys)) - mg
        im = Image.new("RGBA", (int(max(xs)) - ox + mg, int(max(ys)) - oy + mg), (0, 0, 0, 0))
        box = (cx - iw / 2 + ih * 0.25 - ox, cy - ih * 0.46 - oy, cx + iw / 2 - ih * 0.25 - ox, cy + ih * 0.46 - oy)

        def lay(d, g, fill, sy=0):
            d.rounded_rectangle((box[0] - g, box[1] - g + sy, box[2] + g, box[3] + g + sy), radius=ih * 0.3, fill=fill)
            for x, y, q in blobs + dots:
                d.ellipse((x - q - g - ox, y - q - g - oy + sy, x + q + g - ox, y + q + g - oy + sy), fill=fill)
        sh = im.copy()
        lay(ImageDraw.Draw(sh), P(6), (70, 40, 50, 110), P(7))
        im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(P(6))))
        d = ImageDraw.Draw(im)
        lay(d, P(6), col + (255,))
        lay(d, 0, (255, 253, 248, 255))
        write(d, (cx - tw / 2 - l - ox, cy - th / 2 - t - oy), text, f, COCOA)
        d.rounded_rectangle((nx - ox, ny - oy, nx + nw - ox, ny + nh - oy), radius=nh / 2, fill=col + (255,), outline="white", width=P(4))
        write(d, (nx + nw / 2 - ox, ny + nh / 2 - oy), who, P(38), "white", "mm")
        return im, (ox, oy)

    def pop(self, im, xy, d, tag, n=9):
        """튀어나오는 등장 프레임을 저장하고 캔버스의 왼쪽 위를 돌려준다"""
        w, h = im.size
        cw, ch = int(w * 1.12), int(h * 1.12)
        for i in range(n + 1):
            s = max(0.05, ease_back((i + 1) / n)) if i < n else 1.0
            c = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            q = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.BICUBIC) if s != 1 else im
            c.paste(q, ((cw - q.width) // 2, (ch - q.height) // 2))
            c.save(d / f"{tag}_{i:02d}.png", compress_level=1)
        return int(xy[0] - (cw - w) / 2), int(xy[1] - (ch - h) / 2)

    def date_img(self, text):
        P, W, H = self.P, self.W, self.H
        f0 = G.dday_layout(W, H, text, self.w.settings)
        size = int(f0.font_size * 0.66)
        l, t, r, b = G._font(f0.font, size).getbbox(text)
        x, y = W - P(44) - (r - l), P(48)
        lay = dataclasses.replace(f0, font_size=size, box=(x, y, r - l, b - t), origin=(x - l, y - t))
        im, xy = G._soft_text_image(lay, H)
        a, g = im.getchannel("A"), P(10)
        c = Image.new("RGBA", (im.width + 4 * g, im.height + 4 * g), (0, 0, 0, 0))
        m = Image.new("L", c.size, 0)
        m.paste(a.point(lambda v: 255 if v > 90 else 0), (2 * g, 2 * g))
        m = m.filter(ImageFilter.MaxFilter(P(5) | 1)).filter(ImageFilter.GaussianBlur(P(5))).point(lambda v: int(v * 0.55))
        s = Image.new("RGBA", c.size, (0, 0, 0, 0))
        s.putalpha(m)
        c.alpha_composite(s)
        im.putalpha(a.point(lambda v: min(250, int(v * 1.95))))
        c.alpha_composite(im, (2 * g, 2 * g))
        return c, (xy[0] - 2 * g, xy[1] - 2 * g)

    def wipe_img(self, k):
        P, W, H = self.P, self.W, self.H
        c = [((255, 214, 90), (255, 232, 150)), ((255, 170, 195), (255, 205, 220)), ((130, 215, 205), (175, 235, 228)), ((150, 200, 250), (195, 225, 253))][k % 4]
        sl = int(H * 0.25)
        w = int(W * 1.1) + 2 * sl
        im = Image.new("RGBA", (w, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        e, g = P(26), P(120)
        d.polygon([(sl, 0), (w, 0), (w - sl, H), (0, H)], fill="white")
        d.polygon([(sl + e, 0), (w - e, 0), (w - sl - e, H), (e, H)], fill=c[0] + (255,))
        for j, y in enumerate(range(g // 2, H, g)):
            x, x1 = sl * (1 - y / H) + e + g * 0.7 + (g / 2 if j % 2 else 0), w - sl * (y / H) - e - g * 0.6
            while x < x1:
                d.ellipse((x - P(17), y - P(17), x + P(17), y + P(17)), fill=c[1] + (255,))
                x += g
        for i, n in enumerate(("star", "sparkling_heart", "teddy_bear")):
            s = Image.open(G.STICKERS_DIR / f"{n}.png").convert("RGBA").resize((P(250),) * 2, Image.LANCZOS)
            im.alpha_composite(s, (int(w * (0.26 + 0.2 * i)), int(H * (0.5 + (-0.12, 0.05, -0.1)[i]) - P(125))))
        return im

    def name_img(self, nm, tag):
        """출연진 소개 띠"""
        P, W = self.P, self.W
        col = tuple(self.meta["kids"][nm])
        x = P(80) + length(nm, P(165)) + P(50)
        w, h, sl = int(max(W * 0.68, x + length(tag, P(80)) + P(150))), P(270), P(70)
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.polygon([(0, P(28)), (w, P(28)), (w - sl, h), (0, h)], fill="white")
        d.polygon([(0, P(40)), (w - P(20), P(40)), (w - sl - P(16), h - P(12)), (0, h - P(12))], fill=col + (255,))
        write(d, (P(80), P(148)), nm, P(165), "white", "lm", stroke=P(9), stroke_fill=tuple(int(v * 0.6) for v in col) + (255,))
        write(d, (x, P(152)), tag, P(80), (255, 250, 225), "lm")
        return im

    # ---------- 구간 ----------
    def source(self, clip):
        return str(self.w.ws.proxy(clip)) if self.pre else self.w.clips[clip]["path"]

    def segment(self, g):
        W, H, P, S = self.W, self.H, self.P, self.S
        i = g["i"]
        nxt = S[i + 1] if i + 1 < len(S) else None
        out, d, kf = self.out / f"s{i:03d}.mp4", self.out / f"g{i:03d}", self.out / f"s{i:03d}.key"
        card_key = (self.w.edit / f"{g['clip']}.key").read_text() if is_card(g["clip"]) else ""
        date = "" if is_card(g["clip"]) or g.get("nodate") else self.w.date(g["clip"])
        ident = {k: v for k, v in g.items() if k not in ("t0", "bgm", "at", "sfx", "fzsfx")}
        src = None if is_card(g["clip"]) else self.w.clips[g["clip"]]["path"]
        parts = [ident, bool(nxt and nxt.get("wipe")) and nxt["wk"] % 4, date, card_key, src]
        key = hashlib.sha1((json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str) + self.code).encode()).hexdigest()
        if out.exists() and kf.exists() and kf.read_text() == key:
            return out
        kf.unlink(missing_ok=True)  # 만들다 멈추면 다음에 다시 만든다
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
        n, fz, N, sp = g["body"], self.w.frames(g.get("fz", 0)), g["n"], g.get("sp", 1)
        T = lambda t: (t - g["a"]) / sp
        end = N / self.fps
        cx, cy, cw = g.get("crop") or (0, 0, 1)
        q = lambda p: ((p[0] - cx) / cw, (p[1] - cy) / cw)  # 맞춘 화면 비율 → 자른 화면 비율
        inp, fl, cur = [], [], "v0"
        if is_card(g["clip"]):
            inp += ["-i", str(self.w.edit / f"{g['clip']}.mov")]
            fl.append(f"[0:v]scale={W}:{H}:out_color_matrix=bt709:out_range=tv,format={self.pf}[v0]")
        else:
            planar = ""
            if self.codec == "hevc_videotoolbox":
                inp += ["-hwaccel", "videotoolbox"]
                # 하드웨어로 푼 화면(nv12·p010)을 boxblur가 잘못 읽어 흐린 배경이 초록색으로 깨진다: 먼저 평면 형식으로
                planar = "format=yuv420p|yuv420p10le,"
            inp += ["-ss", f"{g['a']:.3f}", "-t", f"{g['b'] - g['a'] + 0.5:.3f}", "-i", self.source(g["clip"])]
            # 분석용 사본은 이미 화면에 맞춰져 있다
            view = (f"crop=iw*{cw}:ih*{cw}:iw*{cx}:ih*{cy},scale={W}:{H}:flags=lanczos" if self.pre
                    else view_filter(self.w.clips[g["clip"]], g.get("crop"), (W, H), self.pf))
            if g.get("lift"):  # 어두운 장면만 밝힌다
                view += ",curves=all='0/0 0.12/0.2 0.35/0.48 0.7/0.8 1/1'"
            hold = f",trim=end_frame={n},tpad=stop_mode=clone:stop={fz}" if fz else ",tpad=stop_mode=clone:stop=30"
            fl.append(f"[0:v]setpts=(PTS-STARTPTS)/{sp},fps={self.rate},{planar}{view},setsar=1{hold},format={self.pf}[v0]")
        k = 0

        def add(files, x, y, t0, t1, fade=0.15, anim=True, mv=None):
            nonlocal k, cur
            k += 1
            if anim:
                inp.extend(["-framerate", self.rate, "-i", str(files)])
                hold = "tpad=stop=-1:stop_mode=clone"
            else:
                inp.extend(["-i", str(files)])
                hold = f"loop=-1:1:0,setpts=N/({self.rate})/TB"
            fo = f",fade=t=out:st={t1 - t0 - fade:.3f}:d={fade}:alpha=1" if fade else ""
            ten = "10le" if self.depth == 10 else ""
            fl.append(f"[{k}:v]format=rgba,{hold},scale=out_color_matrix=bt709:out_range=tv,format=yuva420p{ten}{fo},setpts=PTS-STARTPTS+{t0:.4f}/TB[o{k}]")
            if mv:
                x, y = (f"'{v}+({m})*clip((t-{t0:.3f})/{t1 - t0:.3f},0,1)'" for v, m in ((x, mv[0]), (y, mv[1])))
            fl.append(f"[{cur}][o{k}]overlay=x={x}:y={y}:enable='between(t,{t0:.4f},{t1:.4f})':eof_action=pass:format={'yuv420p10' if self.depth == 10 else 'yuv420'}[v{k}]")
            cur = f"v{k}"

        def flash(t, length, alpha):
            nonlocal cur
            fl.append(f"[{cur}]drawbox=x=0:y=0:w=iw:h=ih:color=white@{alpha}:t=fill:enable='between(t,{t:.3f},{t + length:.3f})'[fl]")
            cur = "fl"

        if not is_card(g["clip"]):
            if date:
                im, xy = self.date_img(date)
                im.save(d / "date.png")
                add(d / "date.png", xy[0], xy[1], 0, end + 1, 0, False)
            if g["cardtext"]:
                im, X, Y = G.place_card_image(g["cardtext"], int(H * 1.22)), P(40), P(44)
                if g.get("newcard"):  # 왼쪽에서 밀려 들어온다
                    full = im.width + X
                    for j in range(12):
                        c = Image.new("RGBA", (int(full * 1.06), im.height), (0, 0, 0, 0))
                        xx = int(X - (1 - (ease_back((j + 1) / 11) if j < 11 else 1)) * full)
                        c.paste(im if xx >= 0 else im.crop((min(-xx, im.width - 1), 0, im.width, im.height)), (max(0, xx), 0))
                        c.save(d / f"card_{j:02d}.png", compress_level=1)
                    add(d / "card_%02d.png", 0, Y, 0.30 if g.get("wipe") else 0.1, end + 1, 0)
                else:
                    im.save(d / "card.png")
                    add(d / "card.png", X, Y, 0, end + 1, 0, False)
            if "nm" in g:
                t, im = n / self.fps, self.name_img(*g["nm"])
                for j in range(10):
                    c = Image.new("RGBA", im.size, (0, 0, 0, 0))
                    xx = int((1 - (j + 1) / 10) ** 3 * im.width)
                    c.paste(im.crop((xx, 0, im.width, im.height)), (0, 0))
                    c.save(d / f"nm_{j:02d}.png", compress_level=1)
                flash(t, 0.067, 0.85)
                add(d / "nm_%02d.png", 0, int(H * 0.69), t + 0.05, end + 1, 0)
            for j, b in enumerate(g.get("bubs", [])):
                h0 = q(b[4])
                h1 = q(b[6]) if len(b) > 6 else h0
                im, xy = self.bubble(b[3], b[2], h0, q(b[5]))
                X, Y = self.pop(im, xy, d, f"b{j}")
                mv = None
                if len(b) > 6:  # 머리를 따라 움직이되 화면 밖으로 나가지 않는다
                    mv = (max(-xy[0], min(W - im.width - xy[0], (h1[0] - h0[0]) * W)), max(-xy[1] + P(10), min(H - im.height - xy[1], (h1[1] - h0[1]) * H)))
                add(d / f"b{j}_%02d.png", X, Y, T(b[0]), T(b[1]), 0.15, True, mv)
            rows = [(T(c[0]), T(c[1]), c[2], ck, c[3] if len(c) > 3 else None) for c, ck in zip(g.get("caps", []), g["capk"])]
            if "fzcap" in g:
                rows.append((n / self.fps + 0.1, end + 1, g["fzcap"], g["fck"], None))
            for j, (a, b, text, ck, at) in enumerate(rows):
                im = self.caption(text, ck)
                pos = (int(at[0] * W - im.width / 2), int(at[1] * H - im.height / 2)) if at else ((W - im.width) // 2, H - P(95) - im.height)
                X, Y = self.pop(im, pos, d, f"c{j}")
                add(d / f"c{j}_%02d.png", X, Y, a, b)
            if "fzcap" in g:
                flash(n / self.fps, 0.1, 0.9)
        sl = int(H * 0.25)
        ww = int(W * 1.1) + 2 * sl
        if g.get("wipe"):
            add(self.out / f"wipe{g['wk'] % 4}.png", f"'-{sl}-({ww - sl})*pow(t/{WIPE},1.3)'", 0, 0, WIPE, 0, False)
        if nxt and nxt.get("wipe"):
            s0 = end - WIPE
            add(self.out / f"wipe{nxt['wk'] % 4}.png", f"'{W}-({W + sl})*(1-pow(1-clip((t-{s0:.4f})/{WIPE - 1 / self.fps:.4f},0,1),1.6))'", 0, s0, end + 1, 0, False)
        try:
            run_ffmpeg(["-v", "error", *inp, "-filter_complex", ";".join(fl), "-map", f"[{cur}]", "-an", "-frames:v", str(N),
                        "-r", self.rate, *self.enc, "-video_track_timescale", "30000", str(out)])
        except MediaError as e:
            raise EventError(f"구간 {i} {g['clip']}: {e}") from e
        nb = run_ffprobe(["-v", "error", "-count_packets", "-select_streams", "v", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(out)])
        if int(nb.strip().strip(",")) != N:
            raise EventError(f"구간 {i} 프레임 수가 {nb.strip()}개로 계획({N}개)과 다릅니다")
        shutil.rmtree(d)
        kf.write_text(key)
        print(f"구간 {i} {g['clip']} {N}프레임", flush=True)
        return out

    def video(self):
        self.setup_encoder()
        for k in range(4):
            self.wipe_img(k).save(self.out / f"wipe{k}.png")
        # 제목·날짜 화면을 그리는 동안 원본 구간을 먼저 만든다. 4K는 하드웨어 인코더 하나를 나눠 쓰므로 3개까지만 동시에
        with ThreadPoolExecutor(self.jobs) as ex, ThreadPoolExecutor(1) as one:
            drawn = one.submit(cards.make_all, self.w.dir, self.w.settings, self.S)
            clips = {g["i"]: ex.submit(self.segment, g) for g in self.S if not is_card(g["clip"])}
            drawn.result()
            clips.update({g["i"]: ex.submit(self.segment, g) for g in self.S if is_card(g["clip"])})
            outs = [clips[g["i"]].result() for g in self.S]
        kf = self.out / "video.key"
        kf.unlink(missing_ok=True)
        lst = self.out / "list.txt"
        lst.write_text("".join(f"file '{o.name}'\n" for o in outs), encoding="utf-8")  # 목록 파일 옆의 이름만 적는다(경로의 따옴표를 피한다)
        run_ffmpeg(["-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(self.out / "video.mp4")])
        kf.write_text(self.key, encoding="utf-8")

    def report(self, table=False):
        sec = self.total / self.fps
        bubs, must = P_.screen_time(self.meta, self.S)
        print(f"총 {int(sec // 60)}분 {sec % 60:.0f}초, 구간 {len(self.S)}개, 말풍선 " + ", ".join(f"{k} {v}개" for k, v in bubs.items()) + f", 꼭 넣을 장면 {must:.0f}초 포함")
        for g in self.S if table else ():
            t = g["t0"] / self.fps
            print(f"{g['i']:3d} {int(t // 60)}:{t % 60:04.1f} {g['n'] / self.fps:5.1f}초 {g['clip']} {g['a']}~{g['b']} [{g['cardtext'] or ''}]")

    def check_ready(self) -> None:
        """미리보기용 사본(proxy 단계)이나 소리(`event prep`)를 빼먹었으면 만들기 전에 알려 준다."""
        real = [g for g in self.S if not is_card(g["clip"])]
        if self.pre and any(not self.w.ws.proxy(g["clip"]).is_file() for g in real):
            raise EventError(f'미리보기용 사본이 없습니다. 먼저 `uv run jiane-pd stage proxy "{self.w.dir}"`를 실행하세요')
        need = {g["clip"] for g in real if g.get("sp", 1) == 1 and not g.get("mute")  # 현장음을 쓰는 구간만
                and self.w.clips[g["clip"]].get("has_audio", True)}
        if any(not (self.w.edit / f"wav/{c}.wav").is_file() for c in need):
            raise EventError(f'편집 준비가 덜 됐습니다. 먼저 `uv run jiane-pd event prep "{self.w.dir}"`를 실행하세요')

    def make(self) -> None:
        self.check_ready()
        with ThreadPoolExecutor(1) as ex:  # 소리는 화면과 따로 만들 수 있으므로 동시에 섞는다
            sound = ex.submit(audio.mix, self)
            self.video()
            audio.mux(self, sound.result())

    def export(self) -> list[Path]:
        """완성본을 원본 폴더에 둔다. 이름이 `완성본`으로 끝나야 다음 ingest가 원본으로 읽지 않는다."""
        src, name = self.out / "final.mp4", self.meta["file"]
        if not src.is_file():
            raise EventError(f'완성본이 아직 없습니다. 먼저 `uv run jiane-pd event build "{self.w.dir}"`를 실행하세요')
        if not P_.same_key(self.out / "final.key", self.key):
            raise EventError("완성본이 지금 편집표로 만든 것이 아닙니다(편집표를 고친 뒤 완성본을 다시 만들지 않았습니다). "
                             f'먼저 `uv run jiane-pd event build "{self.w.dir}"`를 실행하세요')
        big, small = self.w.dir / f"{name}{FINAL_SUFFIX}.mp4", self.w.dir / f"{name} 공유용{FINAL_SUFFIX}.mp4"
        self.w.export_key.unlink(missing_ok=True)  # 내보내다 끊긴 파일을 올리지 않게
        shutil.copy2(src, big)
        hw = H264.get(R.default_final_encoders(self.w.settings)[0])
        dec = ["-hwaccel", "videotoolbox"] if hw == "h264_videotoolbox" else []
        tries = [["-c:v", hw]] if hw else []
        for enc in [*tries, ["-c:v", "libx264", "-preset", "medium"]]:  # 하드웨어 인코더가 안 되면 CPU로(몇 분 걸린다)
            try:
                run_ffmpeg(["-v", "error", *dec, "-i", str(src), "-vf", "scale=1920:1080:flags=lanczos,format=yuv420p", *enc,
                            "-b:v", "8M", "-maxrate", "12M", "-bufsize", "16M", *R.COLOR_ARGS, "-c:a", "copy",
                            "-movflags", "+faststart", str(small)])
                break
            except MediaError as e:
                error = e
        else:
            raise EventError(f"공유용 파일을 만들지 못했습니다: {error}")
        self.w.export_key.write_text(self.key, encoding="utf-8")
        for p in (big, small):
            print(p, f"{p.stat().st_size / 1e6:.0f}MB")
        return [big, small]

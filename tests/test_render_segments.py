"""구간 렌더: 가림은 상자 안만 바꾸고, 인코더가 안 되면 다음 것을 쓴다."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from jianepd import render
from jianepd.edl import Segment
from jianepd.media import probe, run_ffmpeg


@pytest.fixture(scope="module", autouse=True)
def _fast_sw_encoders():
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(render.ENCODER_BASE, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
        mp.setitem(render.ENCODER_BASE, "libx265", ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error"])
        yield


SETTINGS = {"render": {"scale": 0.25}, "output": {"width": 3840, "height": 2160, "fps": 30}}
W, H = 960, 540
FAST = ["libx264"]  # 대부분의 테스트는 빠르고 결과가 일정한 libx264로


@pytest.fixture(scope="module")
def clip(media_factory):
    return media_factory.make_clip(6.0, (640, 360), audio="tone", name="render_src")


def _seg(**kw) -> Segment:
    base = dict(id="s1", clip="c001", src_in=1.0, src_out=5.0, speed=1.0, dday=None)
    base.update(kw)
    return Segment.model_validate(base)


def _frame(path, t: float, tmp_path) -> np.ndarray:
    png = tmp_path / f"{path.stem}_{t:.2f}.png"
    run_ffmpeg(["-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1", str(png)])
    return np.asarray(Image.open(png).convert("RGB")).astype(np.float64)


@pytest.fixture(scope="module")
def texture_clip(media_factory):
    return media_factory.make_clip(4.0, (640, 360), audio=None, motion="pan", name="render_texture")


@pytest.mark.parametrize("mode", ["pixel", "blur"])
def test_cover_pixel_changes_only_box(texture_clip, tmp_path, mode):
    """픽셀화·흐림은 상자 안만 바꾸고 10비트 출력을 유지한다."""
    import subprocess
    from jianepd.config import find_tool
    settings = {**SETTINGS, "output": {**SETTINGS["output"], "bit_depth": 10}}
    box = {"x": 0.3, "y": 0.3, "w": 0.3, "h": 0.4, "sticker": mode, "track": 1}
    seg = _seg(src_in=0.0, src_out=3.0, covers=[{**box, "t": 0.0}, {**box, "t": 3.0}])
    out = render.render_segment(seg, texture_clip, tmp_path / f"{mode}.mp4", settings=settings,
                                has_audio=False, encoders=FAST)
    plain = render.render_segment(_seg(src_in=0.0, src_out=3.0), texture_clip, tmp_path / f"plain_{mode}.mp4",
                                  settings=settings, has_audio=False, encoders=FAST)
    a, b = _frame(out, 1.5, tmp_path), _frame(plain, 1.5, tmp_path)
    bx, by, bw, bh = int(0.3 * W), int(0.3 * H), int(0.3 * W), int(0.4 * H)
    inside = np.abs(a[by + 4:by + bh - 4, bx + 4:bx + bw - 4] - b[by + 4:by + bh - 4, bx + 4:bx + bw - 4]).mean()
    mask = np.ones(a.shape[:2], bool)
    mask[max(0, by - 8):by + bh + 8, max(0, bx - 8):bx + bw + 8] = False
    outside = np.abs(a - b)[mask].mean()
    assert inside > 8 and outside < 2, (inside, outside)
    fmt = subprocess.run([find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=pix_fmt", "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
    assert fmt == "yuv420p10le"


def test_encoder_fallback(clip, tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_FAILED_ENCODERS", set())
    out = render.render_segment(_seg(src_out=2.0), clip, tmp_path / "fb.mp4", settings=SETTINGS,
                                encoders=["no_such_encoder", "libx264"])
    assert probe(out).codec == "h264"
    assert "no_such_encoder" in render._FAILED_ENCODERS
    with pytest.raises(render.RenderError):
        render.render_segment(_seg(src_out=2.0), clip, tmp_path / "fb2.mp4", settings=SETTINGS,
                              encoders=["no_such_encoder"])

"""아웃트로 액자: 어떤 장면을 고르는지, 예전 주차의 카드 길이가 그대로인지."""

from __future__ import annotations

import json

import pytest

from jianepd import intro, render
from jianepd.edl import EDL, Segment
from jianepd.stages.qa import timeline


def _case(tmp_path, n):
    clips = {}
    for i in range(1, n + 1):
        p = tmp_path / f"c{i}.mp4"
        p.write_bytes(b"x")
        clips[f"c{i}"] = {"path": str(p), "date": f"2026-03-{i:02d}"}

    def seg(i, a=0, b=30, **kw):
        return Segment.model_validate({"id": f"s{i}", "clip": f"c{i}", "src_in": a, "src_out": b, "dday": 364 + i, **kw})

    def win(i, a=0, b=15, **kw):
        return {"clip": f"c{i}", "start": a, "end": b, "child_main": True, "highlight": 5, **kw}

    return clips, seg, win, lambda got: [(p.stem, a, d) for p, a, d in got]


def test_outro_clips_pick(tmp_path):
    """날마다 하나씩 점수 순으로 골라 촬영 순으로 낸다. 인트로 원본·가린 구간·어른 장면은 쓰지 않고, 재생할 범위 전체가
    목욕·탈의와 제외 판정 창을 피하며, 카드를 채우는 장면이 먼저다."""
    clips, seg, win, names = _case(tmp_path, 7)
    clips["c2"]["date"] = clips["c3"]["date"]
    cover = {"t": 1, "x": 0, "y": 0, "w": 0.1, "h": 0.1, "sticker": "pixel"}
    segs = [*(seg(i) for i in range(1, 7)), seg(7, covers=[cover])]
    rows = {"windows": [win(1, highlight=9), win(2, highlight=7), win(3, highlight=8), win(4, highlight=6, laughter=True),
                        win(5, highlight=6), win(6, highlight=9, adult_only=True), win(7, highlight=10)]}
    used = (tmp_path / "c1.mp4", 0.0, 5.0)
    assert [n for n, _, _ in names(render.outro_clips(segs, clips, rows, used, 8.0))] == ["c3", "c4", "c5"]
    assert [n for n, _, _ in names(render.outro_clips(segs[:3], clips, rows, used, 8.0))] == ["c2", "c3"]

    segs = [seg(1), seg(2), seg(3, b=5), seg(4), seg(5)]
    rows = [win(1, highlight=9), win(1, 7, 20, child_main=False, bath_or_undressed=True),
            win(2, highlight=9), win(2, 7, 15, sensitive="exclude"), win(3, highlight=9),
            win(4, moments=[{"t": 12.0, "what": "웃음"}]), win(5, 15, 30, highlight=4)]
    assert names(render.outro_clips(segs, clips, rows, None, 8.0)) == [("c3", 0.0, 5.0), ("c4", 9.0, 8.0), ("c5", 19.5, 8.0)]


@pytest.mark.parametrize("made, length, frames", [({"outro_s": intro.OUTRO_S}, 8.0, 3), ({}, 5.0, 0)])
def test_old_week_keeps_its_outro(tmp_path, monkeypatch, made, length, frames):
    """카드 길이가 적힌 편집 목록만 긴 액자 아웃트로를 쓴다. 예전 주차는 렌더와 시간표 모두 5초 인사 카드 그대로다."""
    clips, seg, win, _ = _case(tmp_path, 5)
    rd = tmp_path / "w" / "render"
    rd.mkdir(parents=True)
    (rd.parent / "manifest.json").write_text(json.dumps({"clips": [{"id": k, **v} for k, v in clips.items()]}), encoding="utf-8")
    (rd.parent / "scenes.json").write_text(json.dumps({"windows": [win(i) for i in range(1, 6)]}), encoding="utf-8")
    edl = EDL(segments=[seg(i) for i in range(1, 6)], intro=None, **made)
    seen = {}

    class Stop(Exception):
        pass

    def fake(kind, settings, render_dir, **kw):
        seen.update(length=intro.card_duration(settings, kind), clips=kw["clips"])
        raise Stop

    monkeypatch.setattr(render.intro_mod, "resolve_card", fake)
    with pytest.raises(Stop):
        render.render_final(rd, edl, [tmp_path / f"c{i}.mp4" for i in range(1, 6)], settings={}, audio_plan=None)
    assert (seen["length"], len(seen["clips"])) == (length, frames)
    tl = timeline(edl, {})
    assert tl.total - tl.outro_start == pytest.approx(length)

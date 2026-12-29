"""가림 명령 cover: `--apply`는 Claude 없이 가림만 바꾼다. 합성 작업 폴더."""

from __future__ import annotations

import json

import pytest

from jianepd import agents, claude, cover_cmd, pipeline
from jianepd import edl as edl_mod
from jianepd.stages import edit
from jianepd.workspace import Workspace

SETTINGS = {"edit": {"transition_s": 0.75}, "output": {"width": 1920, "height": 1080}}


def _seg(id_, clip, a, b, speed=1.0, transition="crossfade", **kw):
    return {"id": id_, "clip": clip, "src_in": a, "src_out": b, "speed": speed,
            "out_duration": round((b - a) / speed, 3), "transition_in": transition, "covers": [], **kw}


@pytest.fixture()
def ws(tmp_path):
    """시간표(인트로 5.0, 겹침 0.75): s1 5.0~25.0 (c001 10~30) · s2 24.25~30.25 (c001 40~64, 4배속)
    · s3 29.5~49.5 (c002 0~20) · s4 49.5~59.5 (c001 15~25) · 아웃트로 59.0~64.0. 단계는 render까지 끝남."""
    w = Workspace(tmp_path / "week")
    w.root.mkdir(parents=True)
    edl = {"segments": [
        _seg("s1", "c001", 10, 30),
        _seg("s2", "c001", 40, 64, speed=4.0),
        _seg("s3", "c002", 0, 20, place="놀이터", captions=[{"t": 2.0, "text": "미끄럼틀 출발", "kind": "point"}]),
        _seg("s4", "c001", 15, 25, transition="fade_black"),
    ], "intro": "generated", "outro": "generated", "total_s": 64.0}
    edl = {**edl_mod.EDL.model_validate(edl).to_json_dict(), "violations": [], "calls": 1}  # edit 단계가 쓰는 꼴
    w.edl.write_text(json.dumps(edl, ensure_ascii=False), encoding="utf-8")
    manifest = {"clips": [{"id": "c001", "path": str(tmp_path / "src" / "CLIP_0001.MP4"), "duration_s": 70.0},
                          {"id": "c002", "path": str(tmp_path / "src" / "CLIP_0002.MP4"), "duration_s": 25.0}]}
    w.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    state = w.load_state()
    for stage in ("story", "edit", "sound", "render", "qa"):
        state["stages"][stage] = {"done": True, "input_hash": pipeline.stage_hash(w, stage, SETTINGS, state),
                                  "run_id": f"run_{stage}"}
        w.save_state(state)
        state = w.load_state()
    return w


def _cover_file(ws):
    return ws.input_dir / edit.COVER_FILE


def _no_claude(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("Claude를 부르면 안 된다")

    monkeypatch.setattr(agents, "run", boom)
    monkeypatch.setattr(claude, "call", boom)
    monkeypatch.setattr(edit, "run", boom)


def test_cover_apply_changes_only_covers_without_claude(ws, monkeypatch):
    _no_claude(monkeypatch)
    before = json.loads(ws.edl.read_text(encoding="utf-8"))
    out: list[str] = []
    cover_cmd.run(ws.input_dir, "35-40", sticker="bear", do_apply=True, settings=SETTINGS, echo=out.append)
    after = json.loads(ws.edl.read_text(encoding="utf-8"))
    s3 = after["segments"][2]
    assert [(c["t"], c["sticker"], c["track"]) for c in s3["covers"]] == [(5.5, "bear.png", 1), (10.5, "bear.png", 1)]
    assert after["cover_notes"] == []
    strip = lambda e: [{k: v for k, v in s.items() if k != "covers"} for s in e["segments"]]  # noqa: E731
    assert strip(after) == strip(before)
    assert all(not s["covers"] for i, s in enumerate(after["segments"]) if i != 2)
    assert {k: after[k] for k in ("intro", "outro", "total_s", "violations", "calls")} == \
        {k: before[k] for k in ("intro", "outro", "total_s", "violations", "calls")}
    assert any("render부터" in o for o in out)

    # 다시 적용하면 같은 줄이 두 번 들어가지 않고, 줄을 지우면 가림도 빠진다
    _cover_file(ws).write_text("", encoding="utf-8")
    cover_cmd.apply(ws, SETTINGS)
    assert json.loads(ws.edl.read_text(encoding="utf-8"))["segments"][2]["covers"] == []

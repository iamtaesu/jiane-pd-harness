"""자막 고치기 명령 caption: 옮긴 자막이 양쪽 파일에 반영되고 편집을 다시 맞춰도 남는다. 합성 작업 폴더에서 Claude 없이."""

from __future__ import annotations

import json

import pytest

from jianepd import agents, caption_cmd, claude, pipeline
from jianepd import edl as edl_mod
from jianepd.stages import edit, story as story_stage
from jianepd.workspace import Workspace

SETTINGS = {"edit": {"transition_s": 0.75}, "output": {"width": 1920, "height": 1080}}


def _seg(id_, clip, a, b, speed=1.0, **kw):
    return {"id": id_, "clip": clip, "src_in": a, "src_out": b, "speed": speed,
            "out_duration": round((b - a) / speed, 3), "transition_in": "crossfade", **kw}


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    """시간표(인트로 5.0, 겹침 0.75): s1 5.0~25.0 (c001 10~30) · s2 24.25~34.25 (c002 0~20, 2배속).
    s1: 포인트 "출발" 완성본 7.0, 대사 "안녕" 8.0, 말풍선 "와!" 15.0. s2: 포인트 "끝" 완성본 29.25(원본 10).
    단계는 qa까지 끝남. Claude는 부르면 실패한다."""
    def boom(*a, **k):
        raise AssertionError("Claude를 부르면 안 된다")

    monkeypatch.setattr(agents, "run", boom)
    monkeypatch.setattr(claude, "call", boom)
    monkeypatch.setattr(edit, "run", boom)
    monkeypatch.setattr(story_stage, "run", boom)

    w = Workspace(tmp_path / "week")
    w.root.mkdir(parents=True)
    edl = {"segments": [
        _seg("s1", "c001", 10, 30,
             captions=[{"t": 2.0, "text": "출발", "kind": "point"}, {"t": 3.0, "text": "안녕", "kind": "dialogue"}],
             bubbles=[{"t": 10.0, "text": "와!", "anchor": 7}]),
        _seg("s2", "c002", 0, 20, speed=2.0, captions=[{"t": 5.0, "text": "끝", "kind": "point"}]),
    ], "intro": "generated", "outro": "generated", "total_s": 40.0}
    edl = {**edl_mod.EDL.model_validate(edl).to_json_dict(), "violations": [], "calls": 1}
    w.edl.write_text(json.dumps(edl, ensure_ascii=False), encoding="utf-8")
    story = {"order": [{"clip": "c001", "start": 10, "end": 30, "role": "highlight"},
                       {"clip": "c002", "start": 0, "end": 20, "role": "connector"}],
             "captions": [{"clip": "c001", "t": 12.0, "text": "출발", "kind": "point"},
                          {"clip": "c001", "t": 13.0, "text": "안녕", "kind": "dialogue"},
                          {"clip": "c002", "t": 10.0, "text": "끝", "kind": "point"}],
             "bubbles": [{"clip": "c001", "t": 20.0, "text": "와!", "anchor": 7, "sfx": ""}],
             "description": "", "chapters": []}
    w.story.write_text(json.dumps(story, ensure_ascii=False), encoding="utf-8")
    state = w.load_state()
    for stage in ("story", "edit", "sound", "render", "qa"):
        state["stages"][stage] = {"done": True, "input_hash": pipeline.stage_hash(w, stage, SETTINGS, state),
                                  "run_id": f"run_{stage}"}
        w.save_state(state)
        state = w.load_state()
    return w


def _edl(ws):
    return json.loads(ws.edl.read_text(encoding="utf-8"))


def _story(ws):
    return json.loads(ws.story.read_text(encoding="utf-8"))


def _run(ws, when, **kw):
    out: list[str] = []
    rec = caption_cmd.run(ws.input_dir, when, settings=SETTINGS, echo=out.append, **kw)
    return rec, "\n".join(out)


def test_caption_move_updates_both_files_and_survives_edit_sync(ws):
    rec, _ = _run(ws, "29.25", move=-1.0)  # 2배속 구간: 완성본 1초 = 원본 2초
    assert rec["new_final_t"] == 28.25 and rec["new_src_t"] == 8.0
    assert _edl(ws)["segments"][1]["captions"][0]["t"] == 4.0
    assert _story(ws)["captions"][2]["t"] == 8.0
    # edit부터 다시 만들어도 같은 자리: 작가 시각으로 다시 계산해도 바뀌지 않는다
    raw = _edl(ws)
    model = edl_mod.EDL.model_validate({k: v for k, v in raw.items() if k in edl_mod.EDL.model_fields})
    assert edit.sync_story_times(model, _story(ws)) == []
    assert model.segments[1].captions[0].t == 4.0

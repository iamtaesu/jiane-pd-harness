"""편집표 고치기와 검사: 순서·제외·길이 줄이기·말 끊지 않기."""

import json

from jianepd.edl import EDL, Rules, fix, total_duration, validate


def _manifest():
    return {
        "week": {"start": "2026-11-20", "end": "2026-11-26", "number": 89, "title": "t"},
        "clips": [
            {"id": "c001", "duration_s": 300.0, "captured_at": "2026-11-20T10:00:00+09:00", "date": "2026-11-20", "d_plus": 629},
            {"id": "c002", "duration_s": 120.0, "captured_at": "2026-11-20T15:00:00+09:00", "date": "2026-11-20", "d_plus": 629},
            {"id": "c003", "duration_s": 300.0, "captured_at": "2026-11-21T09:00:00+09:00", "date": "2026-11-21", "d_plus": 630},
        ],
    }


def _seg(id, clip, a, b, speed=1.0, tr="crossfade", dday=629, score=7, **kw):
    return {"id": id, "clip": clip, "src_in": a, "src_out": b, "speed": speed,
            "out_duration": round((b - a) / speed, 3), "dday": dday, "score": score,
            "captions": [], "bubbles": [], "covers": [], "transition_in": tr, **kw}


def _edl(*segs, intro="generated", outro="generated"):
    return {"segments": list(segs), "intro": intro, "outro": outro, "total_s": 0.0, "notes": ""}


def _codes(vs):
    return {v.code for v in vs}


def test_validate_reports_each_rule():
    rules = Rules(target_s=600, exclude={"c001": [(100.0, 110.0)]})
    edl = _edl(
        _seg("a", "c002", 0, 20, tr="crossfade"),           # 순서 위반, 첫 구간 전환 위반
        _seg("b", "c001", 0, 65, tr="crossfade"),           # max_take_s 60초 초과
        _seg("s", "c001", 66, 80),                           # 앞 구간과 원본 1초 간격(같은 장면 겹침)
        _seg("c", "c001", 95, 105),                          # 제외 구간과 겹침
        _seg("d", "c001", 200, 240, speed=4.0),             # 배속 10초(길이 제한 없음)
        _seg("e", "c003", 0, 10, dday=999),                  # D-Day 값 틀림
    )
    edl["segments"][1]["out_duration"] = 30.0  # out_duration 불일치
    codes = _codes(validate(edl, _manifest(), rules))
    assert {"order", "transition", "cut_too_long", "excluded", "dday_wrong",
            "out_duration", "total_s", "too_short", "same_scene"} <= codes


def test_fix_orders_and_cuts_exclusion():
    rules = Rules(exclude={"c001": [(100.0, 110.0)]})
    edl = _edl(
        _seg("x", "c002", 0, 10, tr="fade_black"),
        _seg("t", "c001", 200, 260, speed=4.0, score=2),
        _seg("e", "c001", 90, 120),
    )
    fixed = fix(edl, _manifest(), rules)
    ids = [s.id for s in fixed.segments]
    assert ids == ["e-1", "e-2", "t", "x"]
    e1, e2, t, x = fixed.segments
    assert (e1.src_in, e1.src_out, e2.src_in, e2.src_out) == (90, 100, 110, 120)
    assert t.out_duration == 15.0 and t.src_out == 260.0  # 배속 구간은 길이 제한 없음
    assert e1.transition_in == "fade_black" and x.transition_in == "crossfade"
    assert validate(fixed, _manifest(), rules) == []


def test_fix_reduces_length_lowest_score_first():
    rules = Rules(target_s=60, tolerance_s=10)
    edl = _edl(
        _seg("hi1", "c001", 0, 25, tr="fade_black", score=9),
        _seg("lo", "c001", 30, 55, score=2),
        _seg("mid", "c002", 0, 25, score=6),
        _seg("hi2", "c003", 0, 25, score=9, dday=630),
    )
    before = total_duration(EDL.model_validate(edl), rules)
    assert before > 70
    fixed = fix(edl, _manifest(), rules)
    assert fixed.total_s <= 70
    assert "lo" not in [s.id for s in fixed.segments]
    assert {"hi1", "hi2"} <= {s.id for s in fixed.segments}
    assert fixed.segments[0].out_duration == 25 and fixed.segments[-1].out_duration == 25
    assert not _codes(validate(fixed, _manifest(), rules)) & {"too_long", "total_s"}


def test_fix_is_idempotent_and_does_not_mutate_input():
    rules = Rules(target_s=60, tolerance_s=10)
    raw = _edl(_seg("a", "c001", 0, 80, tr="fade_black"), _seg("b", "c003", 0, 40, score=3, dday=630))
    snapshot = json.dumps(raw)
    once = fix(raw, _manifest(), rules)
    assert json.dumps(raw) == snapshot
    twice = fix(once, _manifest(), rules)
    assert twice == once


def test_fix_extends_edges_to_finish_speech():
    rules = Rules(speech={"c001": [(8.0, 13.0), (40.0, 43.0)]})
    edl = _edl(_seg("a", "c001", 10.0, 41.5, tr="fade_black", captions=[{"t": 1.0, "text": "x", "kind": "point"}]))
    fixed = fix(edl, _manifest(), rules)
    assert fixed.segments[0].src_in == 7.8  # 말 시작 −0.2초
    assert fixed.segments[-1].src_out == 43.2  # 말 끝 +0.2초
    assert fixed.segments[0].captions[0].t == 3.2  # 자막은 같은 원본 시각에 남는다

"""꼭 넣을 순간: 길이가 넘치면 덜 중요한 순간부터 빼고 알린다."""

from jianepd.edl import Rules, fix

EDL_MANIFEST = {"clips": [
    {"id": "c001", "duration_s": 300.0, "captured_at": "2026-11-20T10:00:00+09:00", "date": "2026-11-20", "d_plus": 629},
    {"id": "c002", "duration_s": 120.0, "captured_at": "2026-11-20T15:00:00+09:00", "date": "2026-11-20", "d_plus": 629},
    {"id": "c003", "duration_s": 300.0, "captured_at": "2026-11-21T09:00:00+09:00", "date": "2026-11-21", "d_plus": 630}]}


def _seg(id, clip, a, b, tr="crossfade", score=7):
    return {"id": id, "clip": clip, "src_in": a, "src_out": b, "speed": 1.0, "out_duration": b - a, "dday": 629,
            "score": score, "captions": [], "bubbles": [], "covers": [], "transition_in": tr}


def _edl(*segs):
    return {"segments": list(segs), "intro": "generated", "outro": "generated", "total_s": 0.0, "notes": ""}


def _over_max(max_s):
    rules = Rules(target_s=60, tolerance_s=10, max_s=max_s, outro_s=5.0,
                  must_moments={"c002": [(5.0, 11.0, 1, "편집 지침(적극적 행동)")],
                                "c001": [(100.0, 106.0, 3, "편집 지침(웃음)")]},
                  must_include={"c003": [(0.0, 5.0)]})
    raw = _edl(_seg("a", "c001", 0, 30, tr="fade_black"), _seg("b", "c001", 100, 130),
               _seg("m", "c002", 0, 30), _seg("k", "c003", 0, 30), _seg("z", "c003", 100, 130))
    fixed = fix(raw, EDL_MANIFEST, rules)
    return fixed, {s.id: (s.src_in, s.src_out) for s in fixed.segments}


def test_over_max_drops_lowest_priority_moment_last_and_warns():
    fixed, segs = _over_max(105)
    assert "m" not in segs and segs["b"] == (100.0, 106.0)  # 웃음 순간은 남는다
    assert fixed.total_s <= 105 + 1e-6
    # 길이 상한 때문에 뺀 순간은 빠진 순간(반려 사유)과 따로 센다(T32)
    assert any("길이 상한 때문에 뺀 순간 1곳(반려 사유 아님): c002 5.0~11.0 편집 지침(적극적 행동)" in w
               for w in fixed.warnings)
    assert not any("편집 지침 순간" in w for w in fixed.warnings)

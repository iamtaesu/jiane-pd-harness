"""locate: 완성본 시각 ↔ 원본 시각 환산(합성 EDL)."""

from __future__ import annotations

import json

import pytest

from jianepd import locate
from jianepd.workspace import Workspace

SETTINGS = {"edit": {"transition_s": 0.75}}  # 카드는 기본 생성 카드(인트로 5.0초, 길이 기록이 없는 편집 목록의 아웃트로 5.0초)


def _seg(id_, clip, a, b, speed=1.0, transition="crossfade", **kw):
    return {"id": id_, "clip": clip, "src_in": a, "src_out": b, "speed": speed,
            "out_duration": round((b - a) / speed, 3), "transition_in": transition, **kw}


@pytest.fixture()
def ws(tmp_path):
    """시간표(인트로 5.0, 겹침 0.75, 아웃트로 겹침 0.5):
    s1 5.0~25.0 (c001 10~30) · s2 24.25~30.25 (c001 40~64, 4배속) · s3 29.5~49.5 (c002 0~20, 장소·자막)
    · s4 49.5~59.5 (c001 15~25, 검은 화면 페이드, 겹침 없음) · 아웃트로 59.0~64.0."""
    w = Workspace(tmp_path / "week")
    w.root.mkdir(parents=True)
    edl = {"segments": [
        _seg("s1", "c001", 10, 30),
        _seg("s2", "c001", 40, 64, speed=4.0),
        _seg("s3", "c002", 0, 20, place="놀이터",
             captions=[{"t": 2.0, "text": "미끄럼틀 출발", "kind": "point"},
                       {"t": 15.0, "text": "또 탈래", "kind": "dialogue"}]),
        _seg("s4", "c001", 15, 25, transition="fade_black"),
    ], "intro": "generated", "outro": "generated"}
    w.edl.write_text(json.dumps(edl, ensure_ascii=False), encoding="utf-8")
    manifest = {"clips": [{"id": "c001", "path": str(tmp_path / "src" / "CLIP_0001.MP4")},
                          {"id": "c002", "path": str(tmp_path / "src" / "CLIP_0002.MP4")}]}
    w.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    return w


def _names(rows):
    return [r["segment"] for r in rows]


def test_locate_to_source_overlap_and_speed(ws):
    # 겹침 반영: s3은 5 + 20 + 6 − 0.75×2 = 29.5에서 시작한다
    rows = locate.to_source(ws, 35.0, settings=SETTINGS)
    assert _names(rows) == ["s3"]
    r = rows[0]
    assert r["clip"] == "c002" and r["file"] == "CLIP_0002.MP4"
    assert r["src_start"] == r["src_end"] == pytest.approx(5.5)
    assert r["place"] == "놀이터"
    # 첫 구간은 인트로 바로 뒤(겹침 없음)
    assert locate.to_source(ws, 10.0, settings=SETTINGS)[0]["src_start"] == pytest.approx(15.0)
    # 겹침 안의 시각은 두 구간 모두
    rows = locate.to_source(ws, 24.5, settings=SETTINGS)
    assert _names(rows) == ["s1", "s2"]
    assert rows[0]["src_start"] == pytest.approx(29.5)
    assert rows[1]["src_start"] == pytest.approx(41.0)
    # 아웃트로와 마지막 구간의 겹침도
    assert _names(locate.to_source(ws, 59.2, settings=SETTINGS)) == ["s4", "outro"]
    # 배속 구간
    rows = locate.to_source(ws, 26.0, settings=SETTINGS)
    assert _names(rows) == ["s2"]
    assert rows[0]["speed"] == 4.0
    assert rows[0]["src_start"] == pytest.approx(40 + (26.0 - 24.25) * 4)
    rng = locate.to_source(ws, 25.0, 30.0, settings=SETTINGS)
    s2 = next(r for r in rng if r["segment"] == "s2")
    assert (s2["src_start"], s2["src_end"]) == (pytest.approx(43.0), pytest.approx(63.0))

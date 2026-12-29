"""편집 요청 파일 `편집요청.txt`: 문법 읽기, 빼기가 넣기보다 먼저."""

from __future__ import annotations

from jianepd import edit_requests as req
from jianepd.stages import story

TITLE = "['26.11.20~26] 우리 하늘 89주차 일상"
CLIPS = [
    {"id": "c001", "duration_s": 90.0, "date": "2026-11-20", "captured_at": "2026-11-20T10:00:00+09:00", "d_plus": 629},
    {"id": "c002", "duration_s": 60.0, "date": "2026-11-21", "captured_at": "2026-11-21T10:00:00+09:00", "d_plus": 630},
]


def _manifest(tmp_path):
    return {"week": {"start": "2026-11-20", "end": "2026-11-26", "number": 89, "title": TITLE},
            "clips": [{**c, "path": str(tmp_path / "src" / f"CLIP_{c['id'][1:]}.MP4"), "day_index": i}
                      for i, c in enumerate(CLIPS)]}


def test_parse_grammar_comments_and_bad_lines(tmp_path):
    text = "\n".join([
        "# 이번 주 요청",
        "빼기 c001 10-20  # 울어서",
        "넣기 CLIP_002.MP4 1:00-1:30",       # 원본 파일 이름, M:SS(원본 길이 60초로 잘림 → 뒤집힘)
        "넣기 clip_002 5-12.5",               # 확장자 없는 이름·대소문자
        "빼기 c002 40-end",
        "넣기 c001 80-end",                  # 넣기는 end 안 됨
        "지우기 c001 1-2",                    # 모르는 종류
        "빼기 c009 1-2",                      # 모르는 clip
        "빼기 c001 abc-3",                   # 시각
        "빼기 c001 20-10",                   # 뒤집힘
        "빼기 c001",                          # 꼴
        "",
    ])
    reqs, bad = req.parse_requests(text, _manifest(tmp_path))
    assert [(r["line"], r["kind"], r["clip"], r["start"], r["end"]) for r in reqs] == [
        (2, "빼기", "c001", 10.0, 20.0), (4, "넣기", "c002", 5.0, 12.5), (5, "빼기", "c002", 40.0, 60.0)]
    assert reqs[0]["text"] == "빼기 c001 10-20"
    assert [b["line"] for b in bad] == [3, 6, 7, 8, 9, 10, 11]
    assert "end" in bad[1]["reason"] and "c009" in bad[3]["reason"]
    warns = req.bad_warnings(bad)
    assert len(warns) == 7 and all(req.REQUEST_FILE in w and "읽지 못함" in w for w in warns)


def test_story_exclude_wins_over_include_and_plan_must():
    out = {"order": [{"clip": "c001", "start": 0, "end": 40, "role": "highlight"}],
           "captions": [], "bubbles": [], "places": [], "description": "", "chapters": []}
    must = [{"clip": "c002", "start": 10, "end": 20, "why": "편집 요청 2줄(사용자)"}]
    res = story.finalize(out, {"clips": CLIPS}, {}, {}, must=must,
                         exclude={"c002": [(0.0, 60.0)], "c001": [(30.0, 40.0)]})
    assert [(o["clip"], o["start"], o["end"]) for o in res["order"]] == [("c001", 0.0, 30.0)]

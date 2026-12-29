"""업로드: 항상 비공개로 올리고, 검수를 통과하지 않으면 올리지 않는다(가짜 업로더)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from jianepd import youtube
from jianepd.stages import publish
from jianepd.stages.plan import StageError
from jianepd.workspace import Workspace

SETTINGS = {"edit": {"transition_s": 0.75}, "models": {"preview": "", "default": ""}}
TITLE = "['26.11.20~26] 우리 하늘 89주차 일상"


class FakeUploader:
    def __init__(self, *, thumb_error: Exception | None = None, video_id: str = "vid123"):
        self.uploads: list[dict] = []
        self.thumbs: list[tuple[str, Path]] = []
        self.thumb_error = thumb_error
        self.video_id = video_id
        self.metas: list[dict] = []

    def upload(self, video, *, title, description, on_progress=None, recording_date=None):
        self.uploads.append({"video": Path(video), "title": title, "description": description,
                             "recording_date": recording_date})
        return self.video_id

    def set_thumbnail(self, video_id, image):
        self.thumbs.append((video_id, Path(image)))
        if self.thumb_error:
            raise self.thumb_error

    def update_metadata(self, video_id, *, title, description):
        self.metas.append({"video_id": video_id, "title": title, "description": description})


class FakeCall:
    """퍼블리셔 가짜: 후보 목록에서 `pick`번째(1부터) 경로를 고른다."""

    def __init__(self, pick: int | str = 2, description: str = "하늘이의 따뜻한 한 주를 담았어요."):
        self.pick = pick
        self.description = description
        self.prompts: list[str] = []
        self.roles: list[str] = []

    def __call__(self, role, prompt, **kw):
        self.roles.append(role)
        self.prompts.append(prompt)
        if isinstance(self.pick, str):
            frame = self.pick
        else:
            start = prompt.index("```json", prompt.index("## 썸네일 후보")) + len("```json")
            cands = json.loads(prompt[start:prompt.index("```", start)])
            frame = cands[self.pick - 1]["path"]
        return {"thumbnail_frame": frame, "thumbnail_reason": "웃는 얼굴", "description": self.description}


def _seg(sid, a, b, *, dday=629, tr="crossfade", **kw):
    return {"id": sid, "clip": "c001", "src_in": a, "src_out": b, "speed": 1.0, "out_duration": round(b - a, 3),
            "dday": dday, "transition_in": tr, **kw}


EDL = {
    "intro": None, "outro": None,
    "segments": [
        _seg("s1", 0.0, 3.0, tr="fade_black", score=8),
        _seg("s2", 3.0, 5.0, score=9, covers=[{"t": 0.5, "x": 10, "y": 10, "w": 20, "h": 20, "sticker": "star.png"}]),
        _seg("s3", 5.0, 8.0, dday=None, score=6),
    ],
}


@pytest.fixture(scope="module")
def final_clip(media_factory):
    return media_factory.make_clip(8.0, (640, 360), audio="tone", motion="pan", name="publish_final")


def make_ws(root: Path, final: Path, *, qa_passed=True, short=False, chapters=None, credits=None) -> Workspace:
    ws = Workspace(root / "week")
    ws.ensure()

    def put(path: Path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    put(ws.manifest, {"week": {"title": TITLE}, "clips": [{"id": "c001", "path": str(final), "duration_s": 8.0}]})
    put(ws.plan, {"target_s": 6.5, "short": short, "title": TITLE, "video_kind": "mixed"})
    put(ws.story, {"order": [], "captions": [], "bubbles": [],
                   "description": "작가가 쓴 설명입니다.",
                   "chapters": chapters if chapters is not None else
                   [{"t_out": 0, "title": "금요일, 공놀이"}, {"t_out": 2.0, "title": "토요일, 공원"}]})
    put(ws.edl, EDL)
    put(ws.audio_plan, {"segments": [], "loudness_lufs": -14,
                        "warnings": ["음원 폴더가 비어 있어 BGM·효과음 없이 진행합니다: X", "구간 s1 답이 없어 기본값"],
                        "credits": credits if credits is not None else [
                            {"file": "a.mp3", "text": "Song A - Artist A (YouTube 오디오 보관함)"},
                            {"file": "b.mp3", "text": "Song A - Artist A (YouTube 오디오 보관함)"},
                            {"file": "c.mp3", "text": "Song C - Artist C"}]})
    put(ws.scenes, {"windows": [{"clip": "c001", "start": 0, "end": 15, "summary": "하늘이가 공을 굴린다"}]})
    put(ws.qa, {"passed": qa_passed, "checks": [], "round": 1})
    ws.render_dir.mkdir(parents=True, exist_ok=True)
    ws.final_video.write_bytes(Path(final).read_bytes())
    return ws


def test_publish_end_to_end(tmp_path, final_clip):
    ws = make_ws(tmp_path, final_clip, short=True,
                 chapters=[{"clip": "c001", "t": 1.0, "title": "금요일, 공놀이"}, {"clip": "c001", "t": 6.0, "title": "끝"}])
    call, up = FakeCall(pick=1), FakeUploader()
    result = publish.run(ws.input_dir, settings=SETTINGS, call=call, uploader=up)

    assert call.roles == ["publisher"]
    # 썸네일 후보: s2는 가림 스티커가 있어 빠진다 → s1(아이), s3(어른) 두 장
    p = call.prompts[0]
    start = p.index("```json", p.index("## 썸네일 후보")) + len("```json")
    cands = json.loads(p[start:p.index("```", start)])
    assert len(cands) == 2
    assert all(Path(c["path"]).is_file() for c in cands)
    assert cands[0]["summary"] == f"하늘이가 공을 굴린다 {publish.GUESS_MARK}"
    for c in cands:
        with Image.open(c["path"]) as img:
            assert img.size == (1280, 720)
    assert TITLE in call.prompts[0] and "작가가 쓴 설명입니다." in call.prompts[0]

    # 썸네일: 1280×720 JPG
    with Image.open(ws.thumbnail) as img:
        assert img.format == "JPEG" and img.size == (1280, 720)
    assert ws.thumbnail.stat().st_size <= publish.THUMB_MAX_BYTES

    # 업로드: 최종 영상, 코드가 정한 제목, 설명 = 규칙을 지킨 작가 설명 + 챕터 + 크레딧(중복 한 번)
    assert len(up.uploads) == 1
    u = up.uploads[0]
    assert u["video"] == ws.final_video and u["title"] == TITLE
    desc = u["description"]
    assert desc.startswith("작가가 쓴 설명입니다.") and "하늘이의 따뜻한 한 주를 담았어요." not in desc
    assert "0:00 금요일, 공놀이" in desc
    assert "끝" not in desc  # 원본 지점 꼴 챕터: 두 번째는 첫 챕터와 10초 안이라 빠짐
    assert desc.count("Song A - Artist A") == 1 and "Song C - Artist C" in desc
    assert desc.index("0:00") < desc.index("음원") < desc.index("Song A")

    assert up.thumbs == [("vid123", ws.thumbnail)]
    saved = json.loads(ws.upload.read_text(encoding="utf-8"))
    assert saved == result
    assert saved["url"] == "https://youtu.be/vid123" and saved["privacy"] == "private"
    assert saved["thumbnail_set"] is True and saved["short"] is True
    assert abs(saved["duration_s"] - 8.0) < 0.2
    assert any(w.startswith("짧음") for w in saved["warnings"])
    assert any("음원 폴더가 비어" in w for w in saved["warnings"])
    assert not any("기본값" in w for w in saved["warnings"])


@pytest.mark.parametrize("qa, match", [(False, "업로드하지 않습니다"), (None, "업로드하지 않습니다"),
                                       ("missing", "qa.json")], ids=["failed", "none", "no_qa_json"])
def test_publish_refuses_without_passed_qa(tmp_path, final_clip, qa, match):
    ws = make_ws(tmp_path, final_clip, qa_passed=qa)
    if qa == "missing":
        ws.qa.unlink()
    call, up = FakeCall(), FakeUploader()
    with pytest.raises(StageError, match=match):
        publish.run(ws.input_dir, settings=SETTINGS, call=call, uploader=up)
    assert up.uploads == [] and call.prompts == [] and not ws.upload.exists()


def test_video_body_is_private():
    body = youtube.video_body("<제목>" + "가" * 200, "설명 <b>")
    assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    assert body["snippet"]["categoryId"] == "22"
    assert body["snippet"]["defaultLanguage"] == body["snippet"]["defaultAudioLanguage"] == "ko"
    assert len(body["snippet"]["title"]) == 100 and "<" not in body["snippet"]["title"]
    assert body["snippet"]["description"] == "설명 (b)"
    assert youtube.clean_title("  ") == "주간 영상"

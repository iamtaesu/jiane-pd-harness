"""검수: 자동 검사 실패는 검수자가 통과시켜도 막고, 민감 장면은 다시 찾아 확인 목록에 남긴다."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from jianepd import claude, edl as edl_mod, render
from jianepd.stages import qa
from jianepd.workspace import Workspace


@pytest.fixture(scope="module", autouse=True)
def _fast_sw_encoders():
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(render.ENCODER_BASE, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
        mp.setitem(render.ENCODER_BASE, "libx265", ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error"])
        yield


FIXTURES = Path(__file__).resolve().parent / "fixtures"
FAKE = FIXTURES / "fake_claude.py"
FAST = ["libx264"]
SETTINGS = {
    "render": {"scale": 0.25},
    "output": {"width": 3840, "height": 2160, "fps": 30, "loudness_lufs": -14, "true_peak_db": -1},
    "edit": {"max_cut_s": 30, "transition_s": 0.75, "target_tolerance_s": 30},
    "models": {"preview": "claude-sonnet-5-5", "default": ""},
    "qa": {"max_rounds": 2},
}
D_PLUS = 629


def _seg(sid, a, b, *, dday=D_PLUS, tr="crossfade", **kw):
    return {"id": sid, "clip": "c001", "src_in": a, "src_out": b, "speed": 1.0, "out_duration": b - a,
            "dday": dday, "transition_in": tr, **kw}


EDL = {"segments": [_seg("s1", 0.0, 4.0, tr="fade_black", captions=[{"t": 1.0, "text": "하늘 안녕", "kind": "point"}]),
                    _seg("s2", 6.0, 10.0)]}
PASS = {"passed": True, "summary": "문제 없음", "issues": []}


@pytest.fixture(scope="module")
def source(media_factory):
    # 10초: s1(0~4초)과 s2(6~10초)는 원본에서 2초 떨어진다(crossfade로 이은 같은 장면이 겹쳐 보이지 않게)
    return media_factory.make_clip(10.0, (640, 360), audio="speech_like", motion="pan", name="qa_src")


def _render(tmp_path_factory, source, edl, name):
    d = tmp_path_factory.mktemp(name) / "render"
    manifest = {"clips": [{"id": "c001", "path": str(source), "has_audio": True}]}
    segs = render.render_segments(d, edl, manifest, settings=SETTINGS, encoders=FAST)
    return render.render_final(d, edl, segs, settings=SETTINGS, encoders=FAST).path


@pytest.fixture(scope="module")
def good_final(source, tmp_path_factory):
    """D-Day가 있는 정상 최종 영상(인트로 + 4초 + 4초 + 아웃트로)."""
    return _render(tmp_path_factory, source, EDL, "qa_good")


def make_ws(root: Path, source: Path, final: Path, *, plan=None, edl=None, scenes=None) -> Workspace:
    ws = Workspace(root / "week")
    ws.ensure()
    manifest = {"week": {"title": "['26.11.20~26] 우리 하늘 89주차 일상"},
                "clips": [{"id": "c001", "path": str(source), "duration_s": 10.0, "date": "2026-11-20",
                           "captured_at": "2026-11-20T10:00:00+09:00", "d_plus": D_PLUS, "has_audio": True}]}
    ws.manifest.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    ws.plan.write_text(json.dumps(plan or {"target_s": 12.0, "short": False, "title": "제목"}, ensure_ascii=False),
                       encoding="utf-8")
    ws.edl.write_text(json.dumps(edl or EDL, ensure_ascii=False), encoding="utf-8")
    ws.scenes.write_text(json.dumps(scenes or {"windows": []}), encoding="utf-8")
    ws.render_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(final, ws.final_video)
    return ws


@pytest.fixture
def fake(tmp_path, monkeypatch):
    responses = tmp_path / "responses"
    responses.mkdir()
    monkeypatch.setenv(claude.CLAUDE_BIN_ENV, str(FAKE))
    monkeypatch.setenv("JIANEPD_FAKE_CLAUDE_DIR", str(responses))
    return responses


def respond(folder, n, data):
    name = "qa.json" if n is None else f"qa.{n}.json"
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def no_wait(_s):
    raise AssertionError("대기하면 안 됨")


class NoDetector:
    """민감 구간이 없으면 민감 검출에는 부르지 않는다. 마지막 컷 얼굴 검사(검수용 사본 프레임)에는 얼굴 하나로 답한다."""

    def detect(self, image):
        h, w = image.shape[:2]
        if w == qa.REVIEW_W:
            return [{"class": "FACE_FEMALE", "score": 0.6, "box": [w * 0.4, h * 0.2, w * 0.1, h * 0.15]}]
        raise AssertionError("민감 구간이 없으면 검출기를 부르지 않는다")


class AlwaysDetector:
    def __init__(self):
        self.n = 0

    def detect(self, image):
        self.n += 1
        h, w = image.shape[:2]
        return [{"class": "MALE_GENITALIA_EXPOSED", "score": 0.9, "box": [w * 0.4, h * 0.4, w * 0.1, h * 0.1]}]


class EmptyDetector:
    def __init__(self):
        self.n = 0

    def detect(self, image):
        self.n += 1
        return []


class CenterOnlyDetector:
    """최종 영상 크기 그대로면 배만, 그 밖의 크기(잘라 낸 정중앙 영역)면 생식기를 내보낸다."""

    def __init__(self):
        self.full = self.crops = 0
        self.size = None

    def detect(self, image):
        h, w = image.shape[:2]
        if self.size is None or self.size == (w, h):
            self.size = (w, h)
            self.full += 1
            return [{"class": "BELLY_EXPOSED", "score": 0.8, "box": [w * 0.4, h * 0.3, w * 0.2, h * 0.2]}]
        self.crops += 1
        assert max(w, h) >= 640
        return [{"class": "FEMALE_GENITALIA_EXPOSED", "score": 0.7, "box": [w * 0.4, h * 0.4, w * 0.2, h * 0.2]}]


class Recorder:
    def __init__(self):
        self.reviews = []

    def __call__(self, input_dir, *, review, settings, call=None, **kw):
        self.reviews.append(review)


def _qa_parts(ws, settings):
    """auto_checks와 같게 읽은 (edl, 시간표, manifest, scenes)."""
    raw = json.loads(ws.edl.read_text(encoding="utf-8"))
    edl = edl_mod.as_edl({k: v for k, v in raw.items() if k in edl_mod.EDL.model_fields})
    tl = qa.timeline(edl, settings)
    manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    scenes = json.loads(ws.scenes.read_text(encoding="utf-8")) if ws.scenes.is_file() else {}
    return edl, tl, manifest, scenes


def _sensitive_check(ws, settings, detector):
    """auto_checks의 민감 재검출 검사만."""
    from jianepd.media import probe

    edl, tl, _manifest, scenes = _qa_parts(ws, settings)
    ms = qa.review_min_score(settings)
    return qa.check_sensitive(ws.final_video, qa.sensitive_ranges(edl, tl, scenes), detector,
                              probe(ws.final_video).duration_s, min_score=ms,
                              extra=qa.source_review_points(ws, edl, tl, ms))[0]


def test_sensitive_recheck(tmp_path, source, good_final):
    covers = [{"t": 1.0, "x": 0.4, "y": 0.4, "w": 0.1, "h": 0.1, "sticker": "a.png"},
              {"t": 2.0, "x": 0.4, "y": 0.4, "w": 0.1, "h": 0.1, "sticker": "a.png"}]
    edl = {"segments": [{**EDL["segments"][0], "covers": covers}, EDL["segments"][1]]}
    ws = make_ws(tmp_path, source, good_final, edl=edl)
    det = AlwaysDetector()
    by = {c["name"]: c for c in qa.auto_checks(ws, settings=SETTINGS, detector=det)[0]}
    # 업로드를 막지 않고(늘 통과) 확인할 시각만 남긴다
    s = by["sensitive"]
    assert s["passed"] and "확인해 볼" in s["detail"] and s["data"]["review"] and det.n >= 10
    assert s["data"]["review"][0]["score"] >= 0.7
    clean = EmptyDetector()
    by = {"sensitive": _sensitive_check(ws, SETTINGS, clean)}
    assert by["sensitive"]["passed"] and clean.n == by["sensitive"]["data"]["frames"] >= 10
    assert by["sensitive"]["data"]["review"] == []
    # 점수 기준을 넘지 못하면 목록에 올리지 않는다
    high = {**SETTINGS, "qa": {**(SETTINGS.get("qa") or {}), "review_min_score": 0.95}}
    by = {"sensitive": _sensitive_check(ws, high, AlwaysDetector())}
    assert by["sensitive"]["data"]["review"] == []
    # 정중앙 재검출도 확인 목록에 들어간다
    center = CenterOnlyDetector()
    by = {"sensitive": _sensitive_check(ws, SETTINGS, center)}
    assert by["sensitive"]["passed"] and by["sensitive"]["data"]["review"]
    assert center.crops >= 10 and center.full >= 10


def test_auto_check_failure_blocks_even_if_reviewer_passes(tmp_path, fake, source, good_final):
    ws = make_ws(tmp_path, source, good_final, plan={"target_s": 200.0, "short": False})
    respond(fake, None, PASS)
    rec = Recorder()
    settings = {**SETTINGS, "qa": {"max_rounds": 1}}
    with pytest.raises(qa.QAFailed):
        qa.run(ws.input_dir, settings=settings, detector=NoDetector(), rebuilder=rec, wait=no_wait)
    assert len(rec.reviews) == 1 and [c["name"] for c in rec.reviews[0]["자동 검사 실패"]] == ["length"]
    saved = json.loads(ws.qa.read_text(encoding="utf-8"))
    assert saved["passed"] is False and saved["history"][0]["failed_checks"] == ["length"]
    assert saved["history"][0]["agent_passed"] is True

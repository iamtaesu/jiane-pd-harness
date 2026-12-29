"""여러 시험이 함께 쓰는 가짜 도구와 답: 가짜 알림·업로더·받아쓰기·텔레그램, 가짜 에이전트의 답 파일, 절차서의 예시 답."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from jianepd import pipeline

REPO = Path(__file__).resolve().parents[1]
INTERVIEW = "docs/agent/setup-interview.md"
EXAMPLE_MARK = "<!-- setup-answers-example -->"
# 가짜 토큰. 비밀 값 검사에 걸리지 않게 글자 그대로 적지 않고 조립한다.
TOKEN = "123456789:" + "A" * 35
OTHER_TOKEN = "987654321:" + "B" * 35
BOT = {"id": 123456789, "is_bot": True, "first_name": "알림봇", "username": "sample_notice_bot"}


def read(rel: str | Path) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def example_answers() -> dict:
    """절차서에서 표시 줄 바로 다음 코드 울타리의 JSON."""
    lines = read(INTERVIEW).splitlines()
    assert lines.count(EXAMPLE_MARK) == 1
    at = lines.index(EXAMPLE_MARK)
    assert lines[at + 1].strip() == "```json", "표시 줄 바로 다음 줄이 코드 울타리여야 한다"
    end = next(i for i in range(at + 2, len(lines)) if lines[i].strip() == "```")
    return json.loads("\n".join(lines[at + 2:end]))


class _Resp:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


class FakeApi:
    """가짜 `opener`. 메서드마다 준 결과를 차례로 돌려준다(마지막 것은 되풀이). 예외면 던지고 dict면 응답 본문."""

    def __init__(self, **results):
        self.results = {"getMe": [{"ok": True, "result": BOT}], "getUpdates": [updates()],
                        "sendMessage": [{"ok": True, "result": {}}]}
        self.results.update({k: v if isinstance(v, list) else [v] for k, v in results.items()})
        self.calls: list[tuple[str, dict | None]] = []
        self.urls: list[str] = []

    def count(self, method: str) -> int:
        return sum(1 for m, _ in self.calls if m == method)

    def sent(self) -> list[dict]:
        return [body for m, body in self.calls if m == "sendMessage"]

    def __call__(self, req, timeout=None):
        assert req.full_url.startswith("https://api.telegram.org/bot")
        method = req.full_url.rsplit("/", 1)[1]
        self.urls.append(req.full_url)
        self.calls.append((method, json.loads(req.data.decode("utf-8")) if req.data else None))
        queue = self.results[method]
        r = queue[min(self.count(method), len(queue)) - 1]
        if isinstance(r, BaseException):
            raise r
        return _Resp(json.dumps(r).encode("utf-8"))


def message(update_id: int, chat: dict, kind: str = "message") -> dict:
    return {"update_id": update_id, kind: {"chat": chat, "text": "안녕"}}


def updates(*items: dict) -> dict:
    return {"ok": True, "result": list(items)}


class FakeNotifier:
    def __init__(self):
        self.sent: list[str] = []

    def send(self, text):
        self.sent.append(text)
        return True


class FakeUploader:
    def __init__(self):
        self.uploads: list[dict] = []

    def upload(self, video, *, title, description, on_progress=None):
        self.uploads.append({"video": Path(video), "title": title, "description": description})
        return "vid123"

    def set_thumbnail(self, video_id, image):
        pass


class FakeTranscriber:
    def transcribe(self, audio, sr):
        return [{"start": 0.5, "end": 2.0, "text": "하늘아 안녕"}]


class FakeTagger:
    def label_probs(self, audio, sr):
        n = int(np.ceil(len(audio) / sr))
        return [{"Speech": 0.3, "Wind": 0.1} for _ in range(n)]


class EmptyDetector:
    def detect(self, image):
        return []


def no_wait(_s):
    raise AssertionError("대기하면 안 됨")


def fake_vad(audio, sr):
    """가짜 VAD(테스트는 Silero를 부르지 않는다): 소리가 거의 없으면 말소리 없음, 있으면 5초마다 0.5~3.5초."""
    if len(audio) == 0 or float(np.max(np.abs(audio))) < 1e-3:
        return []
    dur = len(audio) / sr
    return [(k * 5 + 0.5, min(dur, k * 5 + 3.5)) for k in range(int(dur // 5) + 1) if k * 5 + 0.5 < dur]


def services(**kw):
    base = dict(notifier=FakeNotifier(), uploader=FakeUploader(), transcriber=FakeTranscriber(), tagger=FakeTagger(),
                vad=fake_vad, detector=EmptyDetector(), wait=no_wait)
    base.update(kw)
    return pipeline.Services(**base)


def respond(folder: Path, role: str, data, n: int | None = None):
    name = f"{role}.json" if n is None else f"{role}.{n}.json"
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def respond_writer(folder: Path, answer: dict) -> None:
    """작가 답 하나를 나누어 부를 때(`[edit] writer_split`, 기본 켬)의 두 답으로 나눠 둔다: 구성 호출(`writer`)에는 대사 자막과
    순서·설명·챕터, 날짜별 화면 글 호출(`writer_screen`)에는 모든 날의 화면 글(코드가 그날 것만 쓴다)."""
    screen = {"captions": [c for c in answer["captions"] if c["kind"] == "point"],
              "bubbles": answer["bubbles"], "places": answer["places"]}
    composed = {k: v for k, v in answer.items() if k not in ("bubbles", "places")}
    respond(folder, "writer", {**composed, "captions": [c for c in answer["captions"] if c["kind"] == "dialogue"]})
    respond(folder, "writer_screen", screen)


def calls(folder: Path, role: str) -> int:
    c = folder / ".calls" / f"{role}.count"
    return int(c.read_text(encoding="utf-8")) if c.exists() else 0


def _window(clip, start, end, **kw):
    w = {"clip": clip, "start": start, "end": end, "child_main": True, "adult_only": False, "transit": False,
         "bath_or_undressed": False, "scenery": False, "action": True, "laughter": True, "dialogue": False,
         "highlight": 8, "summary": f"{clip} {start}초 하늘 놀이"}
    w.update(kw)
    return w


def _seg(sid, clip, a, b, *, speed=1.0, dday=None, tr="crossfade", score=8, captions=()):
    return {"id": sid, "clip": clip, "src_in": a, "src_out": b, "speed": speed, "out_duration": round((b - a) / speed, 3),
            "dday": dday, "score": score, "captions": list(captions), "bubbles": [], "covers": [], "transition_in": tr}

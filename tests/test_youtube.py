"""업로드 진행 기록과 이어 올리기. 진짜 유튜브를 부르지 않고 가짜 서버·요청 객체로 본다."""

from __future__ import annotations

import json

import httplib2
import pytest
from googleapiclient.errors import HttpError

from jianepd import youtube
from jianepd.stages import publish

SIZE = 1000
CHUNK = 100


class Cut(Exception):
    """프로세스가 업로드 도중 끊긴 것을 흉내 낸다(업로더가 잡지 않는 예외)."""


class FakeServer:
    """재개 세션: 주소 → 받은 바이트. `expired`의 주소는 404."""

    def __init__(self):
        self.sessions: dict[str, int] = {}
        self.expired: set[str] = set()
        self.queries: list[str] = []
        self.sent: list[tuple[str, int]] = []  # (주소, 보낸 조각의 시작 바이트)

    def open(self) -> str:
        uri = f"https://upload.example/session/{len(self.sessions) + 1}"
        self.sessions[uri] = 0
        return uri

    def query(self, uri, method, headers=None):
        self.queries.append(uri)
        assert method == "PUT" and headers["Content-Range"] == f"bytes */{SIZE}"
        if uri in self.expired or uri not in self.sessions:
            return httplib2.Response({"status": 404}), b"{}"
        got = self.sessions[uri]
        head = {"status": 308}
        if got:
            head["range"] = f"bytes=0-{got - 1}"
        return httplib2.Response(head), b""


class _Status:
    def __init__(self, p):
        self.p = p

    def progress(self):
        return self.p


class _Http:
    def __init__(self, server):
        self.request = server.query


class FakeRequest:
    """`googleapiclient.http.HttpRequest`처럼 `resumable_uri`·`resumable_progress`·`http`·`next_chunk`를 가진다."""

    def __init__(self, server: FakeServer, cut_after: int | None = None):
        self.server = server
        self.http = _Http(server)
        self.resumable_uri = None
        self.resumable_progress = 0
        self.cut_after = cut_after
        self.chunks = 0

    def next_chunk(self):
        if self.cut_after is not None and self.chunks >= self.cut_after:
            raise Cut()
        if self.resumable_uri is None:
            self.resumable_uri = self.server.open()
        if self.resumable_uri in self.server.expired:
            raise HttpError(httplib2.Response({"status": 404}), b"{}")
        self.server.sent.append((self.resumable_uri, self.resumable_progress))
        self.resumable_progress = min(SIZE, self.resumable_progress + CHUNK)
        self.server.sessions[self.resumable_uri] = self.resumable_progress
        self.chunks += 1
        if self.resumable_progress >= SIZE:
            return None, {"id": "vid1"}
        return _Status(self.resumable_progress / SIZE), None


class FakeService:
    def __init__(self, server, cut_after=None):
        self.server = server
        self.cut_after = cut_after
        self.requests: list[FakeRequest] = []

    def videos(self):
        return self

    def insert(self, **kw):
        req = FakeRequest(self.server, self.cut_after)
        self.requests.append(req)
        return req


def _video(tmp_path):
    video = tmp_path / "final.mp4"
    video.write_bytes(b"\0" * SIZE)
    return video


def _upload(server, video, session, key, *, cut_after=None, progress=None, notes=None):
    up = youtube.YouTubeUploader(FakeService(server, cut_after), sleep=lambda s: None)
    return up.upload(video, title="t", description="d", session=session, session_key=key,
                     on_progress=progress, on_note=notes)


def test_upload_resumes_same_final_sig(tmp_path):
    server = FakeServer()
    video = _video(tmp_path)
    session = tmp_path / "publish" / "upload_session.json"
    key = {"size": SIZE, "mtime": 123.456}
    with pytest.raises(Cut):
        _upload(server, video, session, key, cut_after=4)  # 400바이트 보내고 끊김
    saved = json.loads(session.read_text(encoding="utf-8"))
    assert saved["final_sig"] == key and saved["resumable_uri"] == "https://upload.example/session/1"

    progress, notes = [], []
    assert _upload(server, video, session, key, progress=progress.append, notes=notes.append) == "vid1"
    assert server.queries == ["https://upload.example/session/1"]
    resumed = [start for uri, start in server.sent[4:]]
    assert resumed == list(range(400, SIZE, CHUNK))  # 받은 곳부터 이어서, 새 세션 없이
    assert len(server.sessions) == 1
    assert progress[0] == pytest.approx(0.5) and progress[-1] == 1.0
    assert any("이어 올리기" in n and "부터" in n for n in notes)

    # 지문이 다른 완성본(다시 만든 판)의 세션은 쓰지 않고 처음부터
    server2 = FakeServer()
    with pytest.raises(Cut):
        _upload(server2, video, session, key, cut_after=3)
    assert _upload(server2, video, session, {"size": SIZE, "mtime": 999.0}) == "vid1"
    assert server2.queries == [] and len(server2.sessions) == 2
    assert server2.sent[3] == ("https://upload.example/session/2", 0)

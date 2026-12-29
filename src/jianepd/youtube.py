"""유튜브 비공개 업로드(YouTube Data API v3).

- 인증: OAuth 설치형 흐름. 기기별 설정 폴더(`config.app_dir()`: Windows `%APPDATA%\\jianepd`,
  Mac `~/Library/Application Support/jianepd`, 환경 변수 `JIANEPD_HOME`이 있으면 그 폴더)의 `youtube-client.json`(구글 클라우드 콘솔에서 받은
  "데스크톱 앱" 클라이언트)과 `youtube-token.json`. 기기마다 `jiane-pd youtube-login`을 한 번 한다.
  이후에는 저장된 토큰을 새로 고쳐 쓴다(브라우저를 열지 않는다).
- 업로드: 재개 가능 업로드(`MediaFileUpload(resumable=True)`), 일시 오류(5xx·연결 끊김)는 지수 대기로 다시 시도.
  `session`(파일)을 주면 재개 세션 주소(`resumable_uri`)를 `session_key`(완성본 지문)와 함께 저장한다. 다음 실행에서
  같은 열쇠면 그 세션에 서버가 받은 범위를 물어(`Content-Range: bytes */크기` 빈 PUT, 308의 `Range`) 거기서 이어 올린다.
  세션이 만료·거부되면(308·완료가 아닌 답, 연결 실패, 이어 올리던 중 404·410) 세션을 버리고 처음부터 올린다.
  업로드가 끝나면 세션 파일을 지운다. 세션 주소는 그 파일에만 두고 알림 글(`on_note`)과 오류에 쓰지 않는다.
  `privacyStatus=private`로 항상 비공개다. 카테고리와 아동용 표시는 설정 `[publish] category_id`(기본 "22",
  People & Blogs)와 `made_for_kids`(기본 false)를 따른다(`publish_options`). 제목·말소리 언어는 늘 한국어(`ko`)로 적는다.
  촬영일 `recordingDetails.recordingDate`는 주 시작일이다(모르면 넣지 않는다).
- 썸네일: `thumbnails.set`. 채널 인증이 없으면 실패하는데, 실패해도 업로드는 성공으로 본다(호출하는 쪽이 경고로 남김).
- 제목·설명 고치기(`meta` 명령): `videos.update(part=snippet)`. 다시 올리지 않고 카테고리·언어는 지금 값 그대로.
  업로드 권한만으로는 안 되고 `youtube-login --edit`로 받는 권한(`EDIT_SCOPE`)이 있어야 한다.

업로드는 `Uploader` 인터페이스(`upload`, `set_thumbnail`, `update_metadata`) 뒤에 둔다. 테스트는 가짜 업로더를 쓴다.
"""

from __future__ import annotations

import datetime as dt
import os
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from .config import APP_NAME

# upload: 비공개 업로드·썸네일. readonly: 로그인한 채널 이름 확인(브랜드 계정 중 어느 채널인지).
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
# 올린 영상의 제목·설명을 고치는(`meta`, videos.update) 권한. 영상을 지울 수도 있는 넓은 권한이라 기본 로그인은 받지 않고
# `youtube-login --edit`일 때만 받는다. 업로드와 썸네일에는 필요 없다.
EDIT_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
CATEGORY_ID = "22"  # People & Blogs. 설정 `[publish] category_id`의 기본값
MADE_FOR_KIDS = False  # 설정 `[publish] made_for_kids`의 기본값
PRIVACY = "private"
LANGUAGE = "ko"  # 제목·설명 언어(defaultLanguage)와 말소리 언어(defaultAudioLanguage)
TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
CHUNK_BYTES = 16 * 1024 * 1024
MAX_RETRIES = 8
RETRY_STATUS = (500, 502, 503, 504)
EXPIRED_STATUS = (404, 410)  # 이어 올리던 세션이 없어짐(만료) → 처음부터


class YouTubeError(RuntimeError):
    """업로드·인증 실패."""


class Uploader(Protocol):
    def upload(self, video: Path, *, title: str, description: str,
               on_progress: Callable[[float], None] | None = None) -> str:
        """영상을 비공개로 올리고 영상 ID를 돌려준다. 받을 수 있으면 `recording_date`(주 시작일)도 받는다."""
        ...

    def set_thumbnail(self, video_id: str, image: Path) -> None:
        """썸네일을 설정한다. 실패하면 예외."""
        ...

    def update_metadata(self, video_id: str, *, title: str, description: str) -> None:
        """올린 영상의 제목·설명만 고친다(다시 올리지 않음, 카테고리·공개 범위는 그대로). 실패하면 예외."""
        ...


# ---- 경로 ----
def app_dir() -> Path:
    from .config import app_dir as config_app_dir

    base = config_app_dir()
    if base is None:
        raise YouTubeError("이 기기의 설정 폴더를 정할 수 없어 유튜브 인증 파일 위치를 모릅니다(Windows는 APPDATA 필요)")
    return base


def client_path() -> Path:
    return app_dir() / "youtube-client.json"


def token_path() -> Path:
    return app_dir() / "youtube-token.json"


def video_url(video_id: str) -> str:
    return f"https://youtu.be/{video_id}"


# ---- 요청 본문 ----
def clean_title(title: str) -> str:
    """유튜브 제목 규칙: `<`·`>` 금지, 100자 이하, 비면 안 됨. 맨 앞 대괄호 안 날짜 사이의 물결은 늘 붙여 쓴다
    (`['26.10.17 ~ 18]` → `['26.10.17~18]`. 이벤트 영상 제목은 손으로 적으므로 주간 영상 제목과 여기서 맞춘다)."""
    t = " ".join(str(title).replace("<", "").replace(">", "").split())
    t = re.sub(r"^\[[^\]]*\]", lambda m: re.sub(r"(?<=\d)\s*[~～〜]\s*(?=['‘’]?\d)", "~", m[0]), t)
    return (t[:TITLE_MAX].rstrip() or "주간 영상")


def clean_description(text: str) -> str:
    """`<`·`>`를 빼고 5000바이트(UTF-8) 이하로 자른다."""
    t = str(text).replace("<", "(").replace(">", ")").strip()
    data = t.encode("utf-8")
    if len(data) <= DESCRIPTION_MAX_BYTES:
        return t
    return data[:DESCRIPTION_MAX_BYTES].decode("utf-8", errors="ignore").rstrip()


def publish_options(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """설정 `[publish]`의 유튜브 메타데이터 `{made_for_kids, category_id}`. 없으면 기본값(아동용 아님, "22").
    `made_for_kids`가 true/false가 아니거나 `category_id`가 숫자가 아니면 `YouTubeError`. 공개 범위는 설정에 없다."""
    table = (settings or {}).get("publish")
    table = table if isinstance(table, Mapping) else {}
    kids = table.get("made_for_kids", MADE_FOR_KIDS)
    if not isinstance(kids, bool):
        raise YouTubeError(f"설정 [publish] made_for_kids는 true 또는 false여야 합니다: {kids!r}")
    raw = table.get("category_id", CATEGORY_ID)
    category = str(raw).strip() or CATEGORY_ID
    if isinstance(raw, bool) or not (category.isascii() and category.isdigit()):
        raise YouTubeError(f'설정 [publish] category_id는 유튜브 카테고리 번호여야 합니다(예: "22"): {raw!r}')
    return {"made_for_kids": kids, "category_id": category}


def recording_datetime(date: Any) -> str | None:
    """주 시작일(`2025-05-26`) → `recordingDetails.recordingDate`(`2025-05-26T00:00:00Z`). 날짜가 아니면 None."""
    if date is None or str(date).strip() == "":
        return None
    try:
        day = dt.date.fromisoformat(str(date).strip()[:10])
    except ValueError:
        return None
    return f"{day.isoformat()}T00:00:00Z"


def video_body(title: str, description: str, *, made_for_kids: bool = MADE_FOR_KIDS,
               category_id: str = CATEGORY_ID, recording_date: Any = None) -> dict[str, Any]:
    """`videos.insert` 본문. 공개 범위는 항상 비공개, 언어는 한국어다. 아동용 표시와 카테고리를 받고,
    `recording_date`(주 시작일)가 있으면 `recordingDetails.recordingDate`를 넣는다."""
    body: dict[str, Any] = {
        "snippet": {"title": clean_title(title), "description": clean_description(description),
                    "categoryId": str(category_id), "defaultLanguage": LANGUAGE, "defaultAudioLanguage": LANGUAGE},
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": bool(made_for_kids)},
    }
    when = recording_datetime(recording_date)
    if when:
        body["recordingDetails"] = {"recordingDate": when}
    return body


def body_parts(body: Mapping[str, Any]) -> str:
    """요청 본문에 든 부분(`snippet,status[,recordingDetails]`)."""
    return ",".join(k for k in ("snippet", "status", "recordingDetails") if k in body)


def snippet_update(current: Mapping[str, Any] | None, title: str, description: str) -> dict[str, Any]:
    """`videos.update(part=snippet)` 본문의 snippet: 제목·설명만 바꾸고 카테고리·언어·태그는 지금 값 그대로.
    snippet을 통째로 덮어쓰므로 빠진 칸은 지워진다: 카테고리를 모르면 기본(22), 제목·말소리 언어를 모르면 `ko`
    (말소리 언어를 비워 보내면 유튜브가 `en-US`로 채운다)."""
    current = current or {}
    out: dict[str, Any] = {"title": clean_title(title), "description": clean_description(description),
                           "categoryId": str(current.get("categoryId") or CATEGORY_ID),
                           "defaultLanguage": current.get("defaultLanguage") or LANGUAGE,
                           "defaultAudioLanguage": current.get("defaultAudioLanguage") or LANGUAGE}
    if current.get("tags"):
        out["tags"] = list(current["tags"])
    return out


# ---- 인증 ----
def login(client: Path | None = None, token: Path | None = None, *, open_browser: bool = True,
          edit: bool = False):
    """설치형 OAuth 흐름으로 로그인하고 토큰을 저장한다. 저장한 Credentials를 돌려준다.
    `edit`면 제목·설명을 고치는 권한(`EDIT_SCOPE`)도 받는다."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    client = client or client_path()
    token = token or token_path()
    if not client.is_file():
        raise YouTubeError(
            f"OAuth 클라이언트 파일이 없습니다: {client}\n"
            "구글 클라우드 콘솔에서 YouTube Data API v3를 켜고 '데스크톱 앱' OAuth 클라이언트를 만들어 "
            "JSON을 이 경로에 저장하세요."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES + ([EDIT_SCOPE] if edit else []))
    creds = flow.run_local_server(port=0, open_browser=open_browser)
    save_credentials(creds, token)
    return creds


def channel_title(creds: Any = None) -> str:
    """토큰이 연결된 채널 이름(`channels.list(mine=true)`). 로그인 때 고른 계정·브랜드 계정의 채널이다."""
    from googleapiclient.discovery import build

    service = build("youtube", "v3", credentials=creds or load_credentials(), cache_discovery=False)
    items = service.channels().list(part="snippet", mine=True).execute().get("items", [])
    if not items:
        raise YouTubeError("로그인한 계정에 유튜브 채널이 없습니다(브랜드 계정 채널을 골랐는지 확인)")
    return str(items[0]["snippet"]["title"])


def save_credentials(creds: Any, token: Path) -> None:
    token.parent.mkdir(parents=True, exist_ok=True)
    tmp = token.with_name(token.name + ".tmp")
    tmp.write_text(creds.to_json(), encoding="utf-8")
    os.replace(tmp, token)


RELOGIN = "`jiane-pd youtube-login`을 다시 하세요"


def token_scopes(token: Path) -> set[str]:
    """저장된 토큰의 `scopes`(목록 또는 공백으로 이은 글). 읽지 못하면 예외(`OSError`·`ValueError`)."""
    import json

    data = json.loads(token.read_text(encoding="utf-8"))
    scopes = data.get("scopes") if isinstance(data, dict) else None
    if isinstance(scopes, str):
        scopes = scopes.split()
    return {str(s) for s in scopes or []}


def token_problem(token: Path | None = None) -> str | None:
    """저장된 토큰을 네트워크 없이 본다: 파일이 있는지, 저장된 `scopes`가 `SCOPES`를 모두 포함하는지.
    문제가 없으면 None, 있으면 한 줄 설명(다시 로그인 안내 포함). 미리 보지 않으면 권한이 모자란 토큰으로
    렌더·검수를 다 한 뒤 publish에서 `invalid_scope`로 실패한다."""
    try:
        token = token or token_path()
    except YouTubeError as e:
        return str(e)
    if not token.is_file():
        return f"토큰 없음: {token} ({RELOGIN})"
    try:
        have = token_scopes(token)
    except (OSError, ValueError) as e:
        return f"토큰을 읽지 못함: {token} ({e}) ({RELOGIN})"
    lacking = [s for s in SCOPES if s not in have]
    if lacking:
        names = ", ".join(s.rsplit("/", 1)[-1] for s in lacking)
        return f"권한 부족(빠짐: {names}): {token} ({RELOGIN})"
    return None


def require_token(token: Path | None = None) -> None:
    """`token_problem`이 있으면 `YouTubeError`."""
    problem = token_problem(token)
    if problem:
        raise YouTubeError(f"유튜브 토큰 문제: {problem}")


def require_edit_scope(token: Path | None = None) -> None:
    """제목·설명을 고치는 권한(`EDIT_SCOPE`)이 저장된 토큰에 없으면 `YouTubeError`(네트워크 없이 본다)."""
    require_token(token)
    if EDIT_SCOPE not in token_scopes(token or token_path()):
        raise YouTubeError("올린 영상의 제목·설명을 고치는 권한이 없습니다. `jiane-pd youtube-login --edit`로 다시 "
                           "로그인해 권한을 모두 허용하세요(썸네일만 고칠 때는 필요 없습니다)")


def load_credentials(token: Path | None = None):
    """저장된 토큰을 읽고 만료됐으면 새로 고친다. 없거나 못 고치면 `YouTubeError`(먼저 youtube-login)."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    token = token or token_path()
    if not token.is_file():
        raise YouTubeError(f"유튜브 토큰이 없습니다: {token} (먼저 `jiane-pd youtube-login`)")
    # 새로 고칠 때 요청한 권한만 남으므로, 고치기 권한을 받아 둔 토큰은 그 권한도 함께 요청한다.
    edit = [EDIT_SCOPE] if EDIT_SCOPE in token_scopes(token) else []
    creds = Credentials.from_authorized_user_file(str(token), SCOPES + edit)
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise YouTubeError(f"유튜브 토큰을 새로 고치지 못했습니다(다시 `jiane-pd youtube-login`): {e}") from e
        save_credentials(creds, token)
        return creds
    raise YouTubeError(f"유튜브 토큰이 유효하지 않습니다(다시 `jiane-pd youtube-login`): {token}")


# ---- 이어 올리기 세션 ----
def gb(n: float) -> str:
    """바이트 → GB(10억 바이트) 소수 한 자리."""
    return f"{float(n) / 1e9:.1f}"


def save_session(path: Path, uri: str, key: Any) -> None:
    """재개 세션 주소를 완성본 지문(`final_sig`)과 함께 저장한다."""
    import json

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    data = {"resumable_uri": uri, "final_sig": key,
            "saved_at": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")}
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_session(path: Path, key: Any) -> str | None:
    """저장한 세션 주소. 파일이 없거나 읽지 못하거나 지문이 다르면 None(다른 완성본의 세션은 지운다)."""
    import json

    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        remove_session(path)
        return None
    uri = data.get("resumable_uri") if isinstance(data, dict) else None
    if not uri or data.get("final_sig") != key:
        remove_session(path)
        return None
    return str(uri)


def remove_session(path: Path) -> None:
    Path(path).unlink(missing_ok=True)


# ---- 업로더 ----
class YouTubeUploader:
    """YouTube Data API v3 업로더. `service`를 주면 그것을 쓴다(없으면 저장된 토큰으로 만든다).
    `made_for_kids`·`category_id`는 올리는 영상의 메타데이터다(`publish_options`로 설정에서 읽는다)."""

    def __init__(self, service: Any = None, *, token: Path | None = None,
                 sleep: Callable[[float], None] = time.sleep, chunk_bytes: int = CHUNK_BYTES,
                 made_for_kids: bool = MADE_FOR_KIDS, category_id: str = CATEGORY_ID):
        self._service = service
        self.made_for_kids = bool(made_for_kids)
        self.category_id = str(category_id)
        self._token = token
        self._sleep = sleep
        self._chunk = chunk_bytes

    @property
    def service(self) -> Any:
        if self._service is None:
            from googleapiclient.discovery import build

            self._service = build("youtube", "v3", credentials=load_credentials(self._token),
                                  cache_discovery=False)
        return self._service

    def check_credentials(self) -> None:
        """올리기 전에 자격을 확인한다: 토큰 권한(네트워크 없이) → 읽기·새로 고치기. 실패하면 `YouTubeError`.
        `service`를 직접 받았으면(테스트) 보지 않는다."""
        if self._service is not None:
            return
        require_token(self._token)
        load_credentials(self._token)

    def upload(self, video: Path, *, title: str, description: str,
               on_progress: Callable[[float], None] | None = None, recording_date: Any = None,
               session: Path | None = None, session_key: Any = None,
               on_note: Callable[[str], None] | None = None) -> str:
        """올리고 영상 ID를 돌려준다. `session`이면 이어 올리기(모듈 설명). `on_note`는 이어 올리기·처음부터 알림 한 줄."""
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        video = Path(video)
        if not video.is_file():
            raise YouTubeError(f"올릴 영상이 없습니다: {video}")
        body = video_body(title, description, made_for_kids=self.made_for_kids, category_id=self.category_id,
                          recording_date=recording_date)
        note = on_note or (lambda text: None)

        def new_request() -> Any:
            media = MediaFileUpload(str(video), mimetype="video/*", chunksize=self._chunk, resumable=True)
            return self.service.videos().insert(part=body_parts(body), body=body, media_body=media)

        request = new_request()
        response = None
        resumed = False
        if session is not None:
            saved = load_session(session, session_key)
            if saved:
                state, value = self._query_session(request, saved, video.stat().st_size)
                if state == "done":
                    response = value
                elif state == "resume":
                    request.resumable_uri, request.resumable_progress = saved, int(value)
                    resumed = True
                    note(f"이어 올리기: {gb(value)}/{gb(video.stat().st_size)}GB부터")
                else:
                    note(f"이어 올릴 세션이 만료·거부되어 처음부터 올림({value})")
                    remove_session(session)
        if response is None:
            try:
                response = self._resumable(request, on_progress, session=session, session_key=session_key)
            except HttpError as e:
                if not resumed or getattr(e.resp, "status", None) not in EXPIRED_STATUS:
                    raise YouTubeError(f"업로드 실패(HTTP {getattr(e.resp, 'status', '?')}): {e}") from e
                note(f"이어 올리던 세션이 만료되어 처음부터 올림(HTTP {e.resp.status})")
                if session is not None:
                    remove_session(session)
                response = self._resumable(new_request(), on_progress, session=session, session_key=session_key,
                                           wrap=True)
        elif on_progress is not None:
            on_progress(1.0)
        if session is not None:
            remove_session(session)
        video_id = (response or {}).get("id")
        if not video_id:
            raise YouTubeError(f"업로드 응답에 영상 ID가 없습니다: {response}")
        return str(video_id)

    def _query_session(self, request: Any, uri: str, size: int) -> tuple[str, Any]:
        """저장한 세션에 받은 범위를 묻는다. `("resume", 받은 바이트)`·`("done", 응답)`·`("expired", 까닭)`."""
        import json

        try:
            resp, content = request.http.request(uri, "PUT", headers={"Content-Range": f"bytes */{size}",
                                                                      "content-length": "0"})
        except Exception as e:  # 연결 실패도 이어 올릴 수 없으니 처음부터. 오류 글에는 세션 주소가 있을 수 있어 종류만 적는다
            return "expired", f"연결 실패: {type(e).__name__}"
        status = int(getattr(resp, "status", 0) or 0)
        if status == 308:
            got = resp.get("range") if hasattr(resp, "get") else None
            if not got:
                return "resume", 0
            try:
                received = int(str(got).rsplit("-", 1)[-1]) + 1
            except ValueError:
                return "expired", f"범위를 읽지 못함: {got}"
            if received >= size:  # 더 보낼 조각이 없는데 완료 응답도 없으면 이 세션으로는 끝낼 수 없다
                return "expired", "다 받았지만 완료되지 않음"
            return "resume", received
        if status in (200, 201):
            try:
                data = json.loads(content.decode("utf-8") if isinstance(content, bytes) else content)
            except (ValueError, AttributeError):
                data = None
            if isinstance(data, dict) and data.get("id"):
                return "done", data
            return "expired", "완료 응답에 영상 ID 없음"
        return "expired", f"HTTP {status or '?'}"

    def _resumable(self, request: Any, on_progress: Callable[[float], None] | None, *,
                   session: Path | None = None, session_key: Any = None, wrap: bool = False) -> dict[str, Any]:
        """`next_chunk`를 끝까지 부른다. 일시 오류는 같은 요청으로 이어서(재개) 다시 시도한다.
        세션 주소가 처음 생기면 `session`에 저장한다. 영구 오류는 `HttpError`로 올린다(`wrap`이면 `YouTubeError`)."""
        import httplib2
        from googleapiclient.errors import HttpError

        response = None
        retries = 0
        saved = getattr(request, "resumable_uri", None)
        while response is None:
            try:
                status, response = request.next_chunk()
                retries = 0
                uri = getattr(request, "resumable_uri", None)
                if session is not None and response is None and uri and uri != saved:
                    save_session(session, uri, session_key)
                    saved = uri
                if status is not None and on_progress is not None:
                    on_progress(float(status.progress()))
            except HttpError as e:
                if getattr(e.resp, "status", None) not in RETRY_STATUS:
                    if wrap:
                        raise YouTubeError(f"업로드 실패(HTTP {getattr(e.resp, 'status', '?')}): {e}") from e
                    raise
                retries = self._backoff(retries, e)
            except (httplib2.HttpLib2Error, OSError) as e:
                retries = self._backoff(retries, e)
        if on_progress is not None:
            on_progress(1.0)
        return response

    def _backoff(self, retries: int, error: Exception) -> int:
        retries += 1
        if retries > MAX_RETRIES:
            raise YouTubeError(f"업로드가 {MAX_RETRIES}번 다시 시도해도 실패했습니다: {error}") from error
        self._sleep(min(64.0, 2 ** retries) + random.random())
        return retries

    def set_thumbnail(self, video_id: str, image: Path) -> None:
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(image), mimetype="image/jpeg")
        self.service.thumbnails().set(videoId=video_id, media_body=media).execute()

    def update_metadata(self, video_id: str, *, title: str, description: str) -> None:
        """`videos.list`로 지금 snippet을 읽어 카테고리·언어를 지키고 `videos.update(part=snippet)`로 제목·설명만 바꾼다."""
        from googleapiclient.errors import HttpError

        if self._service is None:
            require_edit_scope(self._token)
        videos = self.service.videos()
        try:
            items = videos.list(part="snippet", id=video_id).execute().get("items", [])
            if not items:
                raise YouTubeError(f"유튜브에서 영상을 찾지 못했습니다: {video_id}")
            snippet = snippet_update(items[0].get("snippet"), title, description)
            videos.update(part="snippet", body={"id": video_id, "snippet": snippet}).execute()
        except HttpError as e:
            raise YouTubeError(f"제목·설명 고치기 실패(HTTP {getattr(e.resp, 'status', '?')}): {e}") from e

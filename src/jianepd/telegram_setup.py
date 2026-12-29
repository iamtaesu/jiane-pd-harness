"""`jiane-pd setup telegram`: 텔레그램 알림을 터미널에서 대화형으로 설정한다.

봇 토큰은 비밀 값이라 에이전트와의 대화나 답 JSON을 거치지 않고, 사용자가 터미널에서 이 명령에 직접 넣는다.

- `run`(기본): ① 표준 입력이 터미널이 아니면 거절(종료 코드 2, 아무것도 묻거나 보내지 않는다) ② 토큰을 숨김 입력으로
  받는다(모양이 틀리면 다시, 3번까지) ③ 봇 API `getMe`로 확인하고 봇 이름을 보여 준다 ④ `getUpdates`로 이 봇에게
  말을 건 대화를 찾는다(없으면 한마디 보내고 Enter를 누르게 한 뒤 다시, 5번까지. 여럿이면 번호로 고른다)
  ⑤ 고른 대화로 시험 메시지를 보낸다(실패하면 저장하지 않는다) ⑥ 사용자 설정 파일의 `[notify]` 두 키와
  `enabled = true`만 바꿔 쓴다.
- `test`(`--test`): 지금 쓰는 알림 설정(설정 `[notify]`, 없으면 Claude Code 텔레그램 플러그인 폴더)으로 시험 메시지.
  알림이 꺼져 있으면 보내지 않고 종료 코드 1.
- `off`(`--off`): 설정 파일에 `enabled = false`를 쓰고 두 값을 빈 값으로 바꾼다. 플러그인 폴더로 가던 알림도 꺼진다
  (플러그인 폴더는 건드리지 않는다).
- `on`(`--on`): `enabled = true`를 쓰고 쓸 출처를 알린다. 보낼 곳이 없으면 종료 코드 1.

출력과 오류 글에는 토큰과 토큰이 든 주소가 나오지 않는다(오류는 종류, HTTP 코드, 봇 API의 `description`만).
입력(`ask_secret`, `ask`), 출력(`out`), 봇 API 호출(`opener`), 터미널 여부(`interactive`)는 인자로 바꿔 끼운다.
테스트는 가짜 `opener`만 쓰고 실제 봇 API를 부르지 않는다.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import config, notify, settings_io

API_BASE = "https://api.telegram.org/bot{token}/{method}"
TOKEN_RE = re.compile(r"\d+:[A-Za-z0-9_-]+")
TOKEN_TRIES = 3  # 토큰 모양이 틀리면 이만큼까지 묻는다
FIND_RETRIES = 5  # 대화가 없으면 이만큼까지 다시 찾는다
PICK_TRIES = 3  # 목록 번호를 잘못 적으면 이만큼까지 묻는다
TIMEOUT_S = 15.0
TOKEN_KEY = "telegram_bot_token"
CHAT_KEY = "telegram_chat_id"
# 대화를 찾는 업데이트 종류(이 안의 `chat`을 본다).
UPDATE_KINDS = ("message", "edited_message", "channel_post", "my_chat_member")
CHAT_KINDS = {"private": "개인 대화", "group": "단체방", "supergroup": "단체방", "channel": "채널"}

NOT_INTERACTIVE = ("이 명령은 터미널에서 직접 실행합니다. 봇 토큰은 비밀 값이라 에이전트와의 대화로 받지 않습니다.\n"
                   "터미널을 열어 저장소 폴더에서 `uv run jiane-pd setup telegram`을 실행하세요. (docs/telegram.md)")
BAD_TOKEN = "토큰이 틀렸습니다. BotFather가 준 토큰을 다시 확인하세요."
CONFLICT = "다른 프로그램이 이 봇으로 메시지를 받고 있습니다. 알림 전용 새 봇을 만들어 다시 실행하세요."
ENABLED_KEY = "enabled"
ON_HINT = "uv run jiane-pd setup telegram --on"
TURNED_OFF = "텔레그램 알림을 껐습니다"
PLUGIN_KEPT = (f"(Claude Code 텔레그램 플러그인 설정은 건드리지 않았습니다. {config.PRODUCT_NAME}만 알림을 보내지 "
               "않습니다.)")
IS_OFF = f"텔레그램 알림이 꺼져 있습니다. 켜려면 {ON_HINT}"
NO_TARGET = "알림을 켰지만 보낼 곳이 없습니다. 터미널에서 `uv run jiane-pd setup telegram`을 실행하세요."

Ask = Callable[[str], str]
Out = Callable[[str], None]


class BotApiError(Exception):
    """봇 API 호출 실패. 글에는 종류, HTTP 코드, 봇 API의 `description`만 담는다(토큰과 주소는 담지 않는다)."""

    def __init__(self, kind: str, code: int | None = None, description: str = ""):
        self.kind = kind
        self.code = code
        self.description = description
        parts = [kind] + ([str(code)] if code is not None else []) + ([description] if description else [])
        super().__init__(" ".join(parts))


@dataclass(frozen=True)
class Chat:
    id: str  # 대화 번호를 글 그대로(단체방은 음수)
    name: str
    kind: str  # 개인 대화, 단체방, 채널

    def label(self) -> str:
        return f"{self.name} ({self.kind})"


# ---- 봇 API ----
def _description(raw: bytes) -> tuple[int | None, str]:
    """오류 응답 본문에서 `error_code`와 `description`."""
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return None, ""
    if not isinstance(data, dict):
        return None, ""
    code = data.get("error_code")
    return (code if isinstance(code, int) else None), str(data.get("description") or "")


def call_api(token: str, method: str, *, opener: Callable[..., Any], timeout: float = TIMEOUT_S) -> Any:
    """봇 API 메서드를 부르고 `result`를 돌려준다. 실패하면 `BotApiError`(토큰이 섞이지 않는 글)."""
    req = urllib.request.Request(API_BASE.format(token=token, method=method), method="GET")
    try:
        with opener(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read() if e.fp is not None else b""
        except (OSError, ValueError):
            body = b""
        _, description = _description(body)
        raise BotApiError("HTTP 오류", e.code, _scrub(description, token)) from None
    except (urllib.error.URLError, OSError, ValueError) as e:  # 주소(토큰)가 오류 글에 섞이지 않게 종류만
        raise BotApiError(f"연결 실패({type(e).__name__})") from None
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        raise BotApiError("응답을 읽을 수 없음") from None
    if not isinstance(data, dict) or not data.get("ok"):
        code, description = _description(raw)
        raise BotApiError("봇 API 오류", code, _scrub(description, token))
    return data.get("result")


def _scrub(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text


def explain(error: BotApiError) -> str:
    """오류를 사용자에게 보일 글로. 401과 409는 무엇을 할지 안내한다."""
    if error.code == 401:
        return f"{BAD_TOKEN} ({error})"
    if error.code == 409:
        return f"{CONFLICT} ({error})"
    return f"봇 API를 부르지 못했습니다: {error}"


# ---- 대화 목록 ----
def _chat_name(chat: dict[str, Any]) -> str:
    if chat.get("type") == "private":
        name = " ".join(str(chat.get(k) or "").strip() for k in ("first_name", "last_name")).strip()
        return name or str(chat.get("username") or "").strip() or "(이름 없음)"
    return str(chat.get("title") or "").strip() or "(제목 없음)"


def chats_from_updates(updates: Any) -> list[Chat]:
    """`getUpdates` 결과에서 대화를 모은다. 대화 번호가 같은 것은 하나로 묶고 가장 최근 것이 먼저 온다.
    봇이 나갔거나 쫓겨난 대화(`my_chat_member`의 새 상태 `left`·`kicked`)는 뺀다."""
    found: dict[str, Chat] = {}
    for update in updates if isinstance(updates, list) else []:
        if not isinstance(update, dict):
            continue
        for kind in UPDATE_KINDS:
            item = update.get(kind)
            chat = item.get("chat") if isinstance(item, dict) else None
            if not isinstance(chat, dict) or isinstance(chat.get("id"), bool) or not isinstance(chat.get("id"), (int, str)):
                continue
            chat_id = str(chat["id"]).strip()
            if not chat_id:
                continue
            found.pop(chat_id, None)  # 다시 넣어 가장 최근 순서로
            member = item.get("new_chat_member") if kind == "my_chat_member" else None
            if isinstance(member, dict) and member.get("status") in ("left", "kicked"):
                continue
            found[chat_id] = Chat(chat_id, _chat_name(chat), CHAT_KINDS.get(str(chat.get("type")), "대화"))
    return list(reversed(found.values()))


def find_chats(token: str, *, opener: Callable[..., Any]) -> list[Chat]:
    return chats_from_updates(call_api(token, "getUpdates", opener=opener))


# ---- 저장 ----
class SaveError(Exception):
    """설정 파일을 읽거나 쓸 수 없다."""


def _settings_file() -> tuple[Path, dict[str, Any]]:
    """사용자 설정 파일 경로와 지금 내용(없으면 빈 dict). 아이 정보가 없어도 된다."""
    path = config.local_settings_path()
    if path is None:
        raise SaveError("설정 폴더 위치를 정할 수 없습니다(환경 변수 JIANEPD_HOME으로 폴더를 정해 주세요)")
    try:
        return path, settings_io.read(path)
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        raise SaveError(f"설정 파일을 읽을 수 없습니다({path}): {type(e).__name__}") from None


def _write_notify(values: dict[str, Any]) -> Path:
    """사용자 설정 파일의 `[notify]`에서 준 키만 바꿔 쓴다(다른 표와 키는 그대로, 파일이 없으면 만든다)."""
    path, data = _settings_file()
    table = data.get("notify")
    data["notify"] = {**(table if isinstance(table, dict) else {}), **values}
    try:
        return settings_io.write(path, data)
    except (OSError, settings_io.TomlWriteError) as e:
        raise SaveError(f"설정 파일을 쓸 수 없습니다({path}): {type(e).__name__}") from None


def save(token: str, chat_id: str) -> Path:
    """사용자 설정 파일의 `[notify]`에 `enabled = true`와 두 키를 쓴다(다른 표와 키는 그대로, 파일이 없으면 만든다)."""
    return _write_notify({ENABLED_KEY: True, TOKEN_KEY: token, CHAT_KEY: str(chat_id)})


# ---- 시험 메시지 ----
def test_message(headline: str = "알림 설정이 끝났어요") -> str:
    return notify.card("🔔", headline, [("상태", "영상이 완성되거나 멈추면 여기로 알려 드려요")])


test_message.__test__ = False  # pytest가 테스트로 모으지 않게


def send_test(token: str, chat_id: str, *, opener: Callable[..., Any], headline: str = "알림 설정이 끝났어요") -> bool:
    """시험 메시지를 한 번만 보낸다(다시 시도 없이). 실패 이유는 `TelegramNotifier`가 표준 오류에 한 줄로 남긴다."""
    notifier = notify.TelegramNotifier(token, chat_id, timeout=TIMEOUT_S, opener=opener, retry_delays=())
    return notifier.send(test_message(headline))


# ---- 명령 ----
def _defaults(ask_secret: Ask | None, ask: Ask | None, out: Out | None, opener: Callable[..., Any] | None,
              interactive: bool | None) -> tuple[Ask, Ask, Out, Callable[..., Any], bool]:
    if interactive is None:
        try:
            interactive = bool(sys.stdin.isatty())
        except (AttributeError, ValueError):
            interactive = False
    return (ask_secret or getpass.getpass, ask or input, out or print, opener or urllib.request.urlopen, interactive)


def _ask_token(ask_secret: Ask, out: Out) -> str | None:
    for attempt in range(TOKEN_TRIES):
        token = ask_secret("봇 토큰(붙여 넣어도 화면에 보이지 않습니다): ").strip()
        if TOKEN_RE.fullmatch(token):
            return token
        left = TOKEN_TRIES - attempt - 1
        out("토큰 모양이 아닙니다(숫자, 쌍점, 영문·숫자가 이어진 꼴)." + (f" 다시 넣어 주세요(남은 횟수 {left})." if left else ""))
    return None


def _pick_chat(chats: list[Chat], ask: Ask, out: Out) -> Chat | None:
    if len(chats) == 1:
        return chats[0]
    out("알림을 받을 대화를 고르세요(최근 순):")
    for i, chat in enumerate(chats, 1):
        out(f"  {i}. {chat.label()}")
    for _ in range(PICK_TRIES):
        answer = ask(f"번호(1-{len(chats)}): ").strip()
        if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(chats):
            return chats[int(answer) - 1]
        out(f"1부터 {len(chats)}까지의 번호를 적어 주세요.")
    return None


def run(*, ask_secret: Ask | None = None, ask: Ask | None = None, out: Out | None = None,
        opener: Callable[..., Any] | None = None, interactive: bool | None = None) -> int:
    """`setup telegram`: 토큰을 받아 대화를 찾고 시험 메시지를 보낸 뒤 저장한다. 종료 코드를 돌려준다."""
    ask_secret, ask, out, opener, interactive = _defaults(ask_secret, ask, out, opener, interactive)
    if not interactive:
        out(NOT_INTERACTIVE)
        return 2
    try:
        _settings_file()  # 저장할 곳을 쓸 수 없으면 토큰을 받기 전에 알린다
    except SaveError as e:
        out(f"오류: {e}")
        return 1
    try:
        return _run(ask_secret, ask, out, opener)
    except (EOFError, KeyboardInterrupt):
        out("\n취소했습니다. 저장하지 않았습니다.")
        return 1


def _run(ask_secret: Ask, ask: Ask, out: Out, opener: Callable[..., Any]) -> int:
    out("텔레그램 알림을 설정합니다. BotFather가 준 봇 토큰을 준비하세요. (docs/telegram.md)")
    token = _ask_token(ask_secret, out)
    if token is None:
        out("토큰을 받지 못해 끝냅니다. 저장하지 않았습니다.")
        return 1
    try:
        me = call_api(token, "getMe", opener=opener)
        me = me if isinstance(me, dict) else {}
        username = str(me.get("username") or "").strip()
        name = str(me.get("first_name") or "").strip()
        out("봇 확인: " + (f"@{username}" + (f" ({name})" if name else "") if username else name or "(이름 없음)"))

        chats = find_chats(token, opener=opener)
        for _ in range(FIND_RETRIES):
            if chats:
                break
            out("이 봇에게 온 대화를 찾지 못했습니다. 텔레그램에서 이 봇에게 한마디 보내 주세요"
                "(단체방으로 받으려면 봇을 방에 초대하고 방에서 한마디).")
            ask("보낸 뒤 Enter를 누르세요: ")
            chats = find_chats(token, opener=opener)
    except BotApiError as e:
        out(f"오류: {explain(e)}")
        out("저장하지 않았습니다.")
        return 1
    if not chats:
        out("대화를 찾지 못해 끝냅니다. 저장하지 않았습니다. 봇에게 한마디 보낸 뒤 다시 실행하세요.")
        return 1
    chat = _pick_chat(chats, ask, out)
    if chat is None:
        out("대화를 고르지 못해 끝냅니다. 저장하지 않았습니다.")
        return 1
    out(f"알림 받을 대화: {chat.label()}")

    if not send_test(token, chat.id, opener=opener):
        out("오류: 시험 메시지를 보내지 못했습니다. 저장하지 않았습니다.")
        return 1
    out("시험 메시지를 보냈습니다. 텔레그램에서 확인하세요.")
    try:
        path = save(token, chat.id)
    except SaveError as e:
        out(f"오류: {e}")
        return 1
    out(f"저장했습니다: {path}")
    out("다시 확인: uv run jiane-pd setup telegram --test / 끄기: uv run jiane-pd setup telegram --off")
    return 0


def test(*, out: Out | None = None, opener: Callable[..., Any] | None = None) -> int:
    """`setup telegram --test`: 지금 쓰는 알림 설정으로 시험 메시지를 보낸다. 설정이 없거나 못 보내면 1."""
    out = out or print
    opener = opener or urllib.request.urlopen
    try:
        settings = config.load_settings()
    except Exception as e:  # noqa: BLE001 - 설정 파일이 깨져 있어도 글로 알린다
        out(f"오류: 설정을 읽을 수 없습니다: {type(e).__name__}")
        return 1
    try:
        if not notify.telegram_enabled(settings):
            out(IS_OFF)
            return 1
    except config.SettingsError as e:
        out(f"오류: {e}")
        return 1
    found, source = notify.telegram_source(settings)
    if found is None:
        out("텔레그램 알림 설정이 없습니다. 터미널에서 `uv run jiane-pd setup telegram`을 실행하세요. (docs/telegram.md)")
        return 1
    if not send_test(found.token, found.chat_id, opener=opener, headline="시험 메시지"):
        out(f"오류: 시험 메시지를 보내지 못했습니다(출처: {source}).")
        return 1
    out(f"시험 메시지를 보냈습니다(출처: {source}). 텔레그램에서 확인하세요.")
    return 0


test.__test__ = False  # pytest가 테스트로 모으지 않게


def off(*, out: Out | None = None) -> int:
    """`setup telegram --off`: 설정 파일에 `enabled = false`를 쓰고 두 값을 빈 값으로 바꾼다(다른 키는 그대로, 파일이
    없으면 만든다). 플러그인 폴더는 건드리지 않는다."""
    out = out or print
    try:
        path = _write_notify({ENABLED_KEY: False, TOKEN_KEY: "", CHAT_KEY: ""})
    except SaveError as e:
        out(f"오류: {e}")
        return 1
    out(f"{TURNED_OFF}: {path}")
    out(f"다시 켜기: {ON_HINT}")
    if notify.load_telegram() is not None:
        out(PLUGIN_KEPT)
    return 0


def on(*, out: Out | None = None) -> int:
    """`setup telegram --on`: 설정 파일에 `enabled = true`를 쓰고 쓸 출처(설정 `[notify]`, 없으면 플러그인 폴더 경로)를
    알린다. 보낼 곳이 없으면 1. 토큰을 받지 않으므로 터미널이 아니어도 된다."""
    out = out or print
    try:
        _write_notify({ENABLED_KEY: True})
    except SaveError as e:
        out(f"오류: {e}")
        return 1
    try:
        found, source = notify.telegram_source(config.load_settings())
    except Exception as e:  # noqa: BLE001 - 설정 파일이 깨져 있어도 글로 알린다
        out(f"오류: 설정을 읽을 수 없습니다: {type(e).__name__}")
        return 1
    if found is None:
        out(NO_TARGET)
        return 1
    out(f"텔레그램 알림을 켰습니다(출처: {source})")
    return 0


def cmd_telegram(args: argparse.Namespace) -> int:
    if getattr(args, "test", False):
        return test()
    if getattr(args, "off", False):
        return off()
    if getattr(args, "on", False):
        return on()
    return run()

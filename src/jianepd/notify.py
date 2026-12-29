"""텔레그램 알림: 완료·실패·사용 한도 대기.

규칙
- 설정 `[notify] enabled`(기본 `true`)가 거짓이면 아래 어느 쪽 설정이 있어도 보내지 않는다(`telegram_enabled`).
- 설정 `[notify] telegram_bot_token`과 `telegram_chat_id`가 둘 다 있으면 그것을 쓴다.
- 둘 중 하나라도 비어 있으면 Claude Code 텔레그램 플러그인 폴더를 읽는다: 봇 토큰은
  `~/.claude/channels/telegram/.env`(`TELEGRAM_BOT_TOKEN=...`), 받는 대상은 같은 폴더 `access.json`의 `allowFrom` 첫 번째 값.
- 어느 쪽도 없으면 알림 없이 진행한다(`NullNotifier`).
- 보내는 때: 완료(제목, 길이, 비공개 링크, 경고), 실패(단계, 오류 한 줄, 로그 경로),
  사용 한도 대기 시작(단계, 재개 예정 시각을 설정 시간대의 "오후 3:20" 형식으로). 같은 대기에는 한 번만.
  시간대는 설정 `timezone`(빈 값이면 OS 시간대, `config.timezone_of`)이다.

보내기는 `Notifier` 인터페이스(`send(text) -> bool`) 뒤에 둔다. 텔레그램 전송은 실패하면 두 번 더 시도한다.
한 메시지 한도(`MAX_TEXT`)를 넘는 글은 잘라 버리지 않고 줄 경계에서 여러 메시지로 나눠 차례로 보낸다(`split_text`).
완료 알림의 경고는 "꼭 볼 곳"(민감 의심), "참고"(자막 싱크·흐림·무음·음량 차·의심 대사), 그 밖의 "경고"로 나눠 보인다.
알림 실패는 하네스를 멈추지 않는다(`send`는 예외 대신 False를 돌려준다). 테스트는 가짜 Notifier를 쓴다.
완료 알림 끝에는 있을 때만 검수자의 사소한 지적·빠진 말풍선 수·미커밋 코드 표시를 붙인다(`done_extras`).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from .config import PRODUCT_NAME, SettingsError, timezone_of

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
TOKEN_KEY = "TELEGRAM_BOT_TOKEN"
MAX_TEXT = 4000  # 텔레그램 한 메시지 한도(4096자)보다 조금 작게
ERROR_LINE_MAX = 200
PREFIX = f"[{PRODUCT_NAME}]"
RETRY_DELAYS_S = (3.0, 10.0)  # 실패하면 이만큼 쉬고 두 번 더 보낸다
MINOR_NOTES_MAX = 5  # 완료 알림에 넣는 검수자의 사소한 지적 수
PART_MARK_ROOM = 16  # 나눈 메시지 끝에 붙이는 `(2/3)` 자리
MUST_SEE_MARK = "민감 의심 장면"  # 이 말로 시작하는 경고는 "꼭 볼 곳"
REFERENCE_LABELS = ("자막 싱크", "한 색 화면", "흐린 화면", "무음", "구간 음량 차", "확인할 대사", "의심 대사")


class Notifier(Protocol):
    def send(self, text: str) -> bool: ...


class NullNotifier:
    """설정이 없을 때 쓰는 아무것도 보내지 않는 알림."""

    def send(self, text: str) -> bool:
        return False


class TelegramNotifier:
    """텔레그램 봇 API `sendMessage`로 보낸다. 실패하면 `RETRY_DELAYS_S`만큼 쉬고 두 번 더 시도하고,
    그래도 실패하면 표준 오류에 한 줄 남기고 False. `sleep`은 테스트에서 바꿔 끼운다."""

    def __init__(self, token: str, chat_id: str | int, *, timeout: float = 15.0,
                 opener: Callable[..., Any] = urllib.request.urlopen,
                 sleep: Callable[[float], None] = time.sleep,
                 retry_delays: Iterable[float] = RETRY_DELAYS_S):
        self.token = token
        self.chat_id = str(chat_id)
        self.timeout = timeout
        self._open = opener
        self.sleep = sleep
        self.retry_delays = tuple(retry_delays)

    def send(self, text: str) -> bool:
        """한도를 넘으면 줄 경계에서 나눠 차례로 보낸다. 한 조각이라도 끝내 못 보내면 거기서 멈추고 False."""
        return all(self._send_part(part) for part in split_text(text))

    def _send_part(self, text: str) -> bool:
        if self._send_once(text):
            return True
        for delay in self.retry_delays:
            self.sleep(delay)
            if self._send_once(text):
                return True
        return False

    def _send_once(self, text: str) -> bool:
        body = json.dumps({"chat_id": self.chat_id, "text": text,
                           "disable_web_page_preview": True}).encode("utf-8")
        req = urllib.request.Request(API_URL.format(token=self.token), data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self._open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
            if not data.get("ok"):
                reason = str(data.get("description") or "응답 ok 아님").replace(self.token, "***")  # 토큰은 가린다
                print(f"텔레그램 알림 실패: {reason}", file=sys.stderr)
                return False
            return True
        except (urllib.error.URLError, OSError, ValueError) as e:  # 토큰이 오류 글에 섞이지 않게 종류만
            print(f"텔레그램 알림 실패: {type(e).__name__}", file=sys.stderr)
            return False


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    """`limit`자를 넘는 글을 줄 경계에서 나눈다. 나뉘면 조각 끝에 `(i/n)`을 붙인다(붙인 뒤에도 `limit` 이하).
    한 줄이 혼자 한도를 넘을 때만 그 줄을 글자 단위로 나눈다. 글은 하나도 버리지 않는다."""
    if len(text) <= limit:
        return [text]
    room = max(1, limit - PART_MARK_ROOM)
    parts: list[str] = []
    cur: list[str] = []
    size = -1  # cur를 줄바꿈으로 이은 길이
    for line in text.split("\n"):
        pieces = [line[i:i + room] for i in range(0, len(line), room)] or [""]  # 아주 긴 한 줄만 글자 단위로
        for piece in pieces:
            if cur and size + 1 + len(piece) > room:
                parts.append("\n".join(cur))
                cur, size = [], -1
            cur.append(piece)
            size += 1 + len(piece)
    if cur:
        parts.append("\n".join(cur))
    n = len(parts)
    return [f"{p}\n({i}/{n})" for i, p in enumerate(parts, 1)]


# ---- 설정 읽기 ----
def channel_dir() -> Path:
    return Path.home() / ".claude" / "channels" / "telegram"


def read_env_file(path: Path) -> dict[str, str]:
    """`KEY=VALUE` 줄들(따옴표·`export ` 허용, `#` 주석 무시)."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key] = value
    return out


def first_allowed(path: Path) -> str | None:
    """`access.json`의 `allowFrom` 첫 번째 대상."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        return None
    allow = data.get("allowFrom") if isinstance(data, dict) else None
    if isinstance(allow, list) and allow:
        return str(allow[0])
    return None


def load_telegram(folder: str | os.PathLike[str] | None = None) -> TelegramNotifier | None:
    """플러그인 폴더에서 토큰과 대상을 읽는다. 하나라도 없으면 None."""
    folder = Path(folder) if folder is not None else channel_dir()
    token = read_env_file(folder / ".env").get(TOKEN_KEY) or ""
    chat = first_allowed(folder / "access.json")
    if not token or not chat:
        return None
    return TelegramNotifier(token, chat)


def telegram_settings(settings: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """설정 `[notify]`의 `(telegram_bot_token, telegram_chat_id)`. 둘 다 있어야 하고 하나라도 비면 None.
    대상은 숫자로 적어도 받는다."""
    table = (settings or {}).get("notify")
    if not isinstance(table, Mapping):
        return None
    token, chat = table.get("telegram_bot_token"), table.get("telegram_chat_id")
    token = token.strip() if isinstance(token, str) else ""
    chat = "" if chat is None or isinstance(chat, bool) else str(chat).strip()
    if not token or not chat:
        return None
    return token, chat


def telegram_enabled(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[notify] enabled`. 없으면 켬(`True`)이고, 참거짓이 아닌 값이면 `SettingsError`."""
    table = (settings or {}).get("notify")
    value = table.get("enabled", True) if isinstance(table, Mapping) else True
    if not isinstance(value, bool):
        raise SettingsError(f"[notify] enabled는 true 또는 false여야 한다: {value!r}")
    return value


SOURCE_SETTINGS = "설정 [notify]"
# `telegram_state`가 주는 값(`setup status --json`의 `notify`)과 `setup show`에 보이는 글.
STATE_LABELS = {"settings": f"켬({SOURCE_SETTINGS})", "plugin": "켬(Claude Code 텔레그램 플러그인)",
                "none": "켬(보낼 곳 없음)", "off": "끔"}


def telegram_source(settings: Mapping[str, Any] | None = None,
                    folder: str | os.PathLike[str] | None = None) -> tuple[TelegramNotifier | None, str]:
    """쓸 텔레그램 알림과 그 출처 설명. 설정 `[notify]`가 먼저, 없으면 플러그인 폴더, 둘 다 없으면 `(None, "")`.
    알림이 꺼져 있으면(`[notify] enabled = false`) 토큰과 플러그인 폴더가 있어도 `(None, "")`."""
    if not telegram_enabled(settings):
        return None, ""
    pair = telegram_settings(settings)
    if pair is not None:
        return TelegramNotifier(*pair), SOURCE_SETTINGS
    folder = Path(folder) if folder is not None else channel_dir()
    found = load_telegram(folder)
    return found, (str(folder) if found is not None else "")


def telegram_state(settings: Mapping[str, Any] | None = None,
                   folder: str | os.PathLike[str] | None = None) -> str:
    """알림 상태: `off`(끔), `settings`(설정 `[notify]`로 보냄), `plugin`(플러그인 폴더로 보냄), `none`(켰지만 보낼 곳
    없음). 토큰과 대상 값은 담지 않는다. `enabled`가 참거짓이 아니면 `SettingsError`."""
    if not telegram_enabled(settings):
        return "off"
    found, source = telegram_source(settings, folder)
    if found is None:
        return "none"
    return "settings" if source == SOURCE_SETTINGS else "plugin"


def _load_settings_quietly() -> dict[str, Any]:
    """설정을 읽는다. 읽지 못하면 빈 dict(알림 준비가 하네스를 멈추지 않게)."""
    from .config import load_settings

    try:
        return load_settings()
    except Exception:  # noqa: BLE001
        return {}


def default_notifier(folder: str | os.PathLike[str] | None = None,
                     settings: Mapping[str, Any] | None = None) -> Notifier:
    """설정 `[notify]`의 토큰·대상이 둘 다 있으면 그것으로, 없으면 플러그인 폴더에서 읽은 TelegramNotifier.
    둘 다 없거나 알림이 꺼져 있으면(`[notify] enabled = false`) NullNotifier. `enabled` 값이 틀렸으면 보내지 않고
    표준 오류에 한 줄 남긴다. `settings`를 안 주면 설정 파일을 읽는다."""
    if settings is None:
        settings = _load_settings_quietly()
    try:
        return telegram_source(settings, folder)[0] or NullNotifier()
    except SettingsError as e:
        print(f"텔레그램 알림을 보내지 않습니다: {e}", file=sys.stderr)
        return NullNotifier()


# ---- 글 모양 ----
def format_duration(seconds: float) -> str:
    """`17분 32초`, `1시간 2분 3초`, `45초`."""
    s = max(0, int(round(float(seconds))))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}시간 {m}분 {sec}초"
    if m:
        return f"{m}분 {sec}초"
    return f"{sec}초"


def format_clock(when: dt.datetime) -> str:
    """`오후 3:20`, `오전 12:05`(자정 넘어), `오후 12:00`(정오)."""
    ampm = "오전" if when.hour < 12 else "오후"
    h = when.hour % 12 or 12
    return f"{ampm} {h}:{when.minute:02d}"


def format_resume(resets_at: float, *, now: float | None = None, tz: dt.tzinfo | None = None) -> str:
    """재개 예정 시각(epoch 초)을 `tz` 시간대의 글로. 오늘이면 `오후 3:20`, 내일이면 `내일 오전 1:05`,
    그 뒤면 `12월 6일 오전 9:00`. `tz`를 안 주면 설정의 시간대(`config.timezone_of`)."""
    zone = tz if tz is not None else timezone_of()
    when = dt.datetime.fromtimestamp(float(resets_at), zone)
    today = dt.datetime.fromtimestamp(time.time() if now is None else float(now), zone).date()
    clock = format_clock(when)
    days = (when.date() - today).days
    if days == 0:
        return clock
    if days == 1:
        return f"내일 {clock}"
    return f"{when.month}월 {when.day}일 {clock}"


def one_line(error: BaseException | str, limit: int = ERROR_LINE_MAX) -> str:
    """오류를 한 줄로: 첫 번째 비지 않은 줄, 길면 자름. 예외면 종류 이름을 앞에 붙인다."""
    text = str(error)
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if isinstance(error, BaseException):
        line = f"{type(error).__name__}: {line}" if line else type(error).__name__
    line = line or "알 수 없는 오류"
    return line if len(line) <= limit else line[: limit - 1] + "…"


def card(icon: str, headline: str, fields: Iterable[tuple[str, Any]]) -> str:
    """알림을 개요 모양으로: 첫 줄은 아이콘과 제목, 그 아래 `• 항목: 값` 줄들. 빈 값은 뺀다."""
    lines = [f"{icon} {PREFIX} {headline}"]
    lines += [f"• {key}: {value}" for key, value in fields if value not in (None, "")]
    return "\n".join(lines)


def _clip(text: str, limit: int = ERROR_LINE_MAX) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def warning_group(warning: str) -> str:
    """완료 알림 경고의 묶음: `must`(꼭 볼 곳: 민감 의심), `ref`(참고: 자막 싱크·흐림·무음·음량 차·의심 대사),
    `other`(그 밖의 경고)."""
    w = str(warning).strip()
    if w.startswith(MUST_SEE_MARK):
        return "must"
    if w.split(":", 1)[0].strip() in REFERENCE_LABELS:
        return "ref"
    return "other"


def _items(warnings: Iterable[str]) -> str:
    """`  - 첫 줄` 아래에 이어지는 줄(시각·링크)은 한 칸 더 들여 쓴다."""
    out = []
    for w in warnings:
        first, *rest = str(w).strip().split("\n")
        out.append(f"  - {first}")
        out += [f"    {ln.strip()}" for ln in rest if ln.strip()]
    return "\n".join(out)


def done_message(title: str, duration_s: float, url: str, warnings: Iterable[str] = ()) -> str:
    text = card("✅", "완료 (비공개 업로드)", [("제목", title), ("길이", format_duration(duration_s)), ("링크", url)])
    return text + _warning_groups(warnings)


def _warning_groups(warnings: Iterable[str]) -> str:
    """완료 알림에 붙일 경고 묶음 글(없으면 빈 글). 묶음마다 줄바꿈으로 시작한다."""
    text = ""
    warnings = [str(w) for w in warnings if str(w).strip()]
    for group, head in (("must", "꼭 볼 곳"), ("ref", "참고"), ("other", "경고")):
        picked = [w for w in warnings if warning_group(w) == group]
        if picked:
            text += f"\n• {head}:\n" + _items(picked)
    return text


LOCAL_DONE = "완성 (업로드 안 함)"  # 업로드 없이 끝난 실행의 결과 글(완료 알림과 status가 함께 쓴다)


def local_done_message(title: Any, path: Any, duration_s: Any = None, warnings: Iterable[str] = ()) -> str:
    """업로드 없이 끝났을 때의 완료 알림: 링크 대신 완성본 파일 경로. 없는 값은 줄을 뺀다."""
    text = card("✅", LOCAL_DONE, [("제목", title), ("길이", format_duration(duration_s) if duration_s else None),
                                  ("완성본 파일", str(path) if path else None)])
    return text + _warning_groups(warnings)


def done_extras(minor: Iterable[tuple[str, str]] = (), dropped_bubbles: int = 0, dirty: int = 0,
                commit: str = "") -> str:
    """완료 알림 끝에 붙일 줄(있을 때만): 검수자의 사소한 지적(`(시각, 한 줄)`, 5개까지), 빠진 말풍선 수,
    미커밋 코드로 돌았다는 표시. 붙일 것이 없으면 빈 글."""
    lines: list[str] = []
    minor = [(str(t or "-"), one_line(str(d), limit=ERROR_LINE_MAX // 2)) for t, d in minor if str(d).strip()]
    if minor:
        lines.append("• 검수자 사소한 지적:")
        lines += [f"  - {t} {d}" for t, d in minor[:MINOR_NOTES_MAX]]
        if len(minor) > MINOR_NOTES_MAX:
            lines.append(f"  - 외 {len(minor) - MINOR_NOTES_MAX}개")
    if dropped_bubbles > 0:
        lines.append(f"• 빠진 말풍선: {dropped_bubbles}개(화면에 넣지 못함)")
    if dirty > 0:
        at = f", 커밋 {commit}" if commit else ""
        lines.append(f"• 미커밋 코드로 실행됨(바뀐 파일 {dirty}개{at})")
    return "\n".join(lines)


def render_done_message(path: str | os.PathLike[str], duration_s: float, note: str = "") -> str:
    """렌더가 끝나 완성본 파일이 생겼을 때(검수 전)."""
    return card("🎬", "영상 완성 (검수 전)", [("파일", str(path)), ("길이", format_duration(duration_s)),
                                         ("상태", note or "이어서 자동 검수 → 비공개 업로드")])


def failure_message(stage: str, error: BaseException | str, log_path: str | os.PathLike[str] | None) -> str:
    line = one_line(error, limit=ERROR_LINE_MAX * 2)
    head, sep, cause = line.partition(" 마지막 문제: ")  # 재시도 끝의 실패는 원인을 따로 한 줄로
    return card("❌", "실패", [("단계", stage), ("오류", _clip(head)), ("원인", _clip(cause) if sep else None),
                              ("로그", log_path if log_path else "(없음)")])


def wait_message(stage: str, resets_at: float | None, *, now: float | None = None,
                 tz: dt.tzinfo | None = None) -> str:
    when = format_resume(resets_at, now=now, tz=tz) if resets_at is not None else "알 수 없음(초기화 시각 미상)"
    return card("⏸", "사용 한도 대기", [("단계", stage), ("재개", when), ("상태", "풀리면 자동으로 이어 감")])


# ---- 보내기 ----
def notify_done(notifier: Notifier, title: str, duration_s: float, url: str, warnings: Iterable[str] = ()) -> bool:
    return notifier.send(done_message(title, duration_s, url, warnings))


def notify_failure(notifier: Notifier, stage: str, error: BaseException | str,
                   log_path: str | os.PathLike[str] | None) -> bool:
    return notifier.send(failure_message(stage, error, log_path))


class LimitWaitNotifier:
    """`claude.call`의 `on_wait(role, resets_at)` 콜백. 같은 대기(같은 단계·같은 재개 시각)에는 한 번만 보낸다.

    단계 이름은 `stage` 속성(파이프라인이 단계마다 바꾼다)이고, 비어 있으면 역할 이름을 쓴다.
    `tz`는 재개 시각을 적을 시간대(안 주면 설정의 시간대).
    """

    def __init__(self, notifier: Notifier, stage: str = "", *, clock: Callable[[], float] = time.time,
                 tz: dt.tzinfo | None = None):
        self.notifier = notifier
        self.stage = stage
        self.clock = clock
        self.tz = tz
        self._sent: set[tuple[str, int | None]] = set()

    def __call__(self, role: str, resets_at: float | None) -> bool:
        stage = self.stage or role
        key = (stage, None if resets_at is None else int(round(float(resets_at))))
        if key in self._sent:
            return False
        self._sent.add(key)
        return self.notifier.send(wait_message(stage, resets_at, now=self.clock(), tz=self.tz))

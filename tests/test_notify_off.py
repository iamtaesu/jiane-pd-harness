"""텔레그램 알림을 끄면 토큰이 있어도 보내지 않는다. 가짜 봇 API와 가상 값만 쓴다."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import OTHER_TOKEN, TOKEN, FakeApi, message, updates
from jianepd import config, notify, telegram_setup

PLUGIN_CHAT = "4444"
PRIVATE = {"id": 1111, "type": "private", "first_name": "하늘", "last_name": "엄마"}
# 있던 설정(가상 값). 알림을 끄고 켜도 그대로여야 한다.
OTHER_TABLES = """\
timezone = "Asia/Seoul"

[child]
name = "하늘"
birth_date = 2025-03-02

[publish]
upload = false
"""


@pytest.fixture
def settings_file(monkeypatch, _isolate_user_settings) -> Path:
    """임시 `JIANEPD_HOME` 아래의 사용자 설정 파일 경로(아직 없음)."""
    monkeypatch.delenv("JIANEPD_SETTINGS", raising=False)
    path = config.local_settings_path()
    assert path is not None and Path(_isolate_user_settings) in path.parents
    return path


@pytest.fixture
def plugin_dir(monkeypatch, tmp_path) -> Path:
    """가짜 플러그인 폴더(아직 비어 있음). `notify.channel_dir`가 이 폴더를 준다."""
    folder = tmp_path / "plugin" / "telegram"
    folder.mkdir(parents=True)
    monkeypatch.setattr(notify, "channel_dir", lambda: folder)
    return folder


@pytest.fixture
def plugin(plugin_dir) -> Path:
    """토큰과 대상이 든 가짜 플러그인 폴더."""
    (plugin_dir / ".env").write_text(f"{notify.TOKEN_KEY}={OTHER_TOKEN}\n", encoding="utf-8")
    (plugin_dir / "access.json").write_text(json.dumps({"allowFrom": [PLUGIN_CHAT]}), encoding="utf-8")
    return plugin_dir


@pytest.fixture
def api(monkeypatch) -> FakeApi:
    """가짜 봇 API. 기본 알림(`default_notifier`가 만드는 것)과 `setup telegram`이 모두 이것으로 보낸다."""
    fake = FakeApi(getUpdates=updates(message(1, PRIVATE)))

    class Wired(notify.TelegramNotifier):
        def __init__(self, token, chat_id, **kwargs):
            kwargs["opener"] = fake
            kwargs.setdefault("retry_delays", ())
            super().__init__(token, chat_id, **kwargs)

    monkeypatch.setattr(notify, "TelegramNotifier", Wired)
    monkeypatch.setattr(telegram_setup.urllib.request, "urlopen", fake)
    return fake


def write_settings(path: Path, notify_lines: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OTHER_TABLES + ("\n[notify]\n" + notify_lines if notify_lines else ""), encoding="utf-8")


def with_token(enabled: str = "") -> str:
    return (f"enabled = {enabled}\n" if enabled else "") + (f'telegram_bot_token = "{TOKEN}"\n'
                                                           'telegram_chat_id = "1111"\n')


def test_disabled_sends_nothing_even_with_token_in_settings(settings_file, plugin_dir, api):
    write_settings(settings_file, with_token("false"))
    settings = config.load_settings()
    assert notify.telegram_settings(settings) == (TOKEN, "1111")  # 값은 있지만
    assert notify.telegram_source(settings) == (None, "")
    notifier = notify.default_notifier()
    assert isinstance(notifier, notify.NullNotifier) and notifier.send("글") is False
    assert api.calls == []

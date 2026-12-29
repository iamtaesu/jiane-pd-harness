"""`jiane-pd setup telegram`: 가짜 봇 API와 임시 `JIANEPD_HOME`만 쓴다."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from helpers import OTHER_TOKEN, TOKEN, FakeApi, message, updates
from jianepd import config, notify, telegram_setup

# 있던 설정(가상 값). 텔레그램을 저장해도 그대로여야 한다.
EXISTING_TOML = """\
timezone = "Asia/Seoul"

[child]
name = "하늘"
birth_date = 2025-03-02

[notify]
other_key = "keep"

[publish]
upload = false
"""


PRIVATE = {"id": 1111, "type": "private", "first_name": "도토리", "last_name": "숲"}


class Console:
    """가짜 입력·출력. `secrets`(숨김 입력 답)와 `answers`(줄 입력 답)를 차례로 준다."""

    def __init__(self, secrets=(TOKEN,), answers=()):
        self.secrets = list(secrets)
        self.answers = list(answers)
        self.lines: list[str] = []
        self.prompts: list[str] = []

    def ask_secret(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.secrets.pop(0)

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0)

    def out(self, text: str = "") -> None:
        self.lines.append(str(text))

    @property
    def text(self) -> str:
        return "\n".join(self.lines + self.prompts)


@pytest.fixture
def settings_file(monkeypatch, _isolate_user_settings) -> Path:
    """임시 `JIANEPD_HOME` 아래의 사용자 설정 파일 경로(아직 없음)."""
    monkeypatch.delenv("JIANEPD_SETTINGS", raising=False)
    path = config.local_settings_path()
    assert path is not None and path.parent == Path(_isolate_user_settings) / "jianepd-home"
    return path


def run(api: FakeApi, console: Console, *, interactive: bool = True) -> int:
    return telegram_setup.run(ask_secret=console.ask_secret, ask=console.ask, out=console.out, opener=api,
                              interactive=interactive)


def saved(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def no_token(console: Console, api: FakeApi, capsys) -> None:
    """출력(가짜 출력, 표준 출력·오류)에 토큰이 없다."""
    captured = capsys.readouterr()
    for text in (console.text, captured.out, captured.err):
        assert TOKEN not in text and OTHER_TOKEN not in text
        assert "api.telegram.org" not in text


def test_not_interactive_refuses_without_asking(settings_file, capsys):
    api, console = FakeApi(), Console()
    assert run(api, console, interactive=False) == 2
    assert console.lines[0].startswith("이 명령은 터미널에서 직접 실행합니다")
    assert console.prompts == [] and api.calls == []
    assert not settings_file.exists()


def test_single_chat_saves_two_keys_and_keeps_others(settings_file, capsys):
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(EXISTING_TOML, encoding="utf-8")
    before = tomllib.loads(EXISTING_TOML)
    api, console = FakeApi(getUpdates=updates(message(1, PRIVATE))), Console()

    assert run(api, console) == 0
    after = saved(settings_file)
    assert after["notify"] == {"other_key": "keep", "enabled": True, "telegram_bot_token": TOKEN,
                               "telegram_chat_id": "1111"}
    assert {k: v for k, v in after.items() if k != "notify"} == {k: v for k, v in before.items() if k != "notify"}
    assert [m for m, _ in api.calls] == ["getMe", "getUpdates", "sendMessage"]
    assert any("@sample_notice_bot" in line for line in console.lines)
    assert any("도토리 숲 (개인 대화)" in line for line in console.lines)
    assert any(str(settings_file) in line for line in console.lines)
    assert notify.telegram_settings(config.load_settings()) == (TOKEN, "1111")
    no_token(console, api, capsys)

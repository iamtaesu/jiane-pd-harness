"""claude.py: 구독 인증만 쓰기, 스키마에 어긋난 답 다시 묻기, 한도 대기(가짜 Claude)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jianepd import claude
from jianepd.claude import ClaudeError

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_claude.py"

SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "score": {"type": "integer", "minimum": 0, "maximum": 10}},
    "required": ["title", "score"],
    "additionalProperties": False,
}
GOOD = {"title": "하늘이의 하루", "score": 7}


class Env:
    def __init__(self, root: Path):
        self.responses = root / "responses"
        self.responses.mkdir()
        self.agents = root / "agents"
        self.agents.mkdir()
        self.work = root / "_jianepd"
        self.work.mkdir()
        self.waits: list[float] = []
        self.notices: list[tuple[str, float | None]] = []
        self.now = 1_000_000.0

    def role(self, name: str) -> None:
        (self.agents / f"{name}.md").write_text(f"{name} 지시문", encoding="utf-8")

    def respond(self, role: str, data, n: int | None = None) -> None:
        name = f"{role}.{n}.json" if n else f"{role}.json"
        (self.responses / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def recorded(self, role: str, n: int) -> dict:
        return json.loads((self.responses / ".calls" / f"{role}.{n}.json").read_text(encoding="utf-8"))

    def calls(self, role: str) -> int:
        p = self.responses / ".calls" / f"{role}.count"
        return int(p.read_text(encoding="utf-8")) if p.exists() else 0

    def wait(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now

    def on_wait(self, role: str, resets_at) -> None:
        self.notices.append((role, resets_at))

    def call(self, role: str, prompt: str = "장면을 골라 줘", **kw):
        kw.setdefault("settings", {})
        return claude.call(
            role, prompt, SCHEMA, add_dirs=[self.work], agents_dir=self.agents,
            wait=self.wait, clock=self.clock, on_wait=self.on_wait, **kw,
        )


@pytest.fixture
def env(tmp_path, monkeypatch) -> Env:
    e = Env(tmp_path)
    monkeypatch.setenv(claude.CLAUDE_BIN_ENV, str(FAKE))
    monkeypatch.setenv("JIANEPD_FAKE_CLAUDE_DIR", str(e.responses))
    e.role("pd")
    return e


def test_schema_violation_retry_includes_errors(env):
    env.respond("pd", {"title": "x", "score": 99}, n=1)
    env.respond("pd", GOOD, n=2)
    assert env.call("pd") == GOOD
    retry = env.recorded("pd", 2)["stdin"]
    assert "score" in retry and "스키마 위반" in retry


def test_rate_limit_does_not_use_retry_budget_and_notifies_once(env):
    resets = env.now + 100
    limited = {"_fake": {"is_error": True, "rate_limit": {
        "status": "allowed", "unifiedWindows": {"seven_day": {"status": "rejected", "resetsAt": resets}}}}}
    for n in (1, 2, 3):
        env.respond("pd", limited, n=n)
    env.respond("pd", GOOD, n=4)
    assert env.call("pd") == GOOD
    assert env.calls("pd") == 4
    assert env.notices == [("pd", resets)]  # 같은 대기에는 한 번만
    assert len(env.waits) == 3
    assert 100 <= env.waits[0] <= 160  # 초기화 시각 + RESET_MARGIN_S(5초) = 105초
    # 한도 대기 뒤에는 원래 프롬프트 그대로 다시 부른다.
    assert "이전 응답 오류" not in env.recorded("pd", 4)["stdin"]


def test_child_env_drops_non_subscription_settings(env, monkeypatch):
    """목록의 변수(대소문자 무시)는 하위 프로세스에 넘어가지 않고, 다른 변수는 넘어간다."""
    for name in claude.NON_SUBSCRIPTION_ENV:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("ANTHROPIC_MODEL_HINT_X", "keep")
    monkeypatch.setenv("JIANEPD_TEST_KEEP", "1")
    env.respond("pd", GOOD)
    assert env.call("pd") == GOOD
    passed = env.recorded("pd", 1)["env"]
    assert not {k.upper() for k in passed} & set(claude.NON_SUBSCRIPTION_ENV)
    assert passed.get("JIANEPD_TEST_KEEP") == "1"
    assert passed.get("ANTHROPIC_MODEL_HINT_X") == "keep"
    # 이름 대소문자가 달라도 뺀다
    got = claude.child_env({"Anthropic_Base_Url": "u", "claude_code_use_vertex": "1", "PATH": "p"})
    assert got == {"PATH": "p", "PYTHONIOENCODING": "utf-8"}


def test_non_subscription_login_stops_without_retry(env):
    env.respond("pd", {"_fake": {"structured_output": GOOD, "api_key_source": "ANTHROPIC_API_KEY"}})
    with pytest.raises(ClaudeError, match=r"구독이 아닌 인증\(ANTHROPIC_API_KEY\)으로 claude를 부르려 해 멈췄습니다"):
        env.call("pd")
    assert env.calls("pd") == 1
    assert env.waits == [] and env.notices == []
    end = json.loads((env.work / "logs" / "claude_pd_1.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert end["type"] == "jianepd_end" and end["auth_blocked"] == "ANTHROPIC_API_KEY"
    assert not (env.work / "logs" / "claude_pd_2.jsonl").exists()

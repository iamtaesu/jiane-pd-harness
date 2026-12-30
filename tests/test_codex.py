"""codex.py: 엄격한 스키마, 구독 로그인만 쓰기, 쓸 수 없는 모델 대신 부르기, 한도 대기(가짜 Codex)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jianepd import agents, codex, llm

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FAKE = FIXTURES / "fake_codex.py"

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "score": {"type": "integer", "minimum": 0, "maximum": 10},
        "note": {"type": "string"},
    },
    "required": ["title", "score"],
    "additionalProperties": False,
}
GOOD = {"title": "하늘이의 하루", "score": 7}
MODEL_ERROR = "The 'gpt-6-luna' model is not supported when using Codex with a ChatGPT account."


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
        (self.agents / f"{name}.md").write_text(f"# 역할: {name}\n{name} 지시문", encoding="utf-8")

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

    def call(self, role: str = "pd", prompt: str = "장면을 골라 줘", schema=SCHEMA, **kw):
        kw.setdefault("settings", {})
        kw.setdefault("add_dirs", [self.work])
        return llm.call(
            role, prompt, schema, backend="codex", agents_dir=self.agents,
            wait=self.wait, clock=self.clock, on_wait=self.on_wait, **kw,
        )


@pytest.fixture
def env(tmp_path, monkeypatch) -> Env:
    e = Env(tmp_path)
    monkeypatch.setenv(codex.CODEX_BIN_ENV, str(FAKE))
    monkeypatch.setenv("JIANEPD_FAKE_CODEX_DIR", str(e.responses))
    monkeypatch.setattr(codex.BACKEND, "_logged_in", set())
    e.role("pd")
    return e


def _nodes(node):
    if isinstance(node, dict):
        yield node
        for key, value in node.items():
            if key in ("properties", "$defs"):
                for sub in value.values():
                    yield from _nodes(sub)
            elif key not in ("enum", "required"):
                yield from _nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _nodes(value)


def test_codex_schema_is_strict_for_every_role():
    for role in agents.ROLES:
        original = agents.load_schema(role)
        before = json.dumps(original, ensure_ascii=False, sort_keys=True)
        strict = codex.codex_schema(original)
        assert json.dumps(original, ensure_ascii=False, sort_keys=True) == before  # 원래 스키마는 그대로
        objects = 0
        for node in _nodes(strict):
            assert "oneOf" not in node and "const" not in node and "default" not in node
            kind = node.get("type")
            if kind == "object" or (isinstance(kind, list) and "object" in kind):
                objects += 1
                assert isinstance(node.get("properties"), dict), "키가 자유로운 객체가 남았다"
                assert sorted(node["required"]) == sorted(node["properties"])
                assert node["additionalProperties"] is False
        assert objects >= 1
        llm.schema_errors({}, strict)  # 스키마로 읽을 수 있다


def test_limit_text_waits_ten_minutes_and_calls_again(env):
    limit = {"_fake": {"error": "You've hit your usage limit. Try again later."}}
    env.respond("pd", limit, n=1)
    env.respond("pd", limit, n=2)
    env.respond("pd", GOOD, n=3)
    assert env.call() == GOOD and env.calls("pd") == 3
    assert env.waits == [600.0, 600.0]  # 초기화 시각을 모르므로 10분 간격
    assert env.notices == [("pd", None)]  # 대기 안내는 한 번
    assert env.recorded("pd", 3)["stdin"] == env.recorded("pd", 1)["stdin"]  # 재시도 횟수에 넣지 않는다


def test_only_subscription_login_is_used_unless_turned_off(env, monkeypatch):
    """API 키를 넘기지 않고, 구독 로그인이 아니면 부르지 않는다. 설정으로 끄면 그대로 넘긴다. 내 Codex 설정은 안 읽는다."""
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    env.respond("pd", GOOD)
    reads = []
    assert env.call(on_reads=reads.append) == GOOD
    assert reads == [set()]  # 이미지를 하나도 열지 않은 답은 안다(작가·검수자에게 다시 보게 한다)
    first = env.recorded("pd", 1)
    assert "OPENAI_API_KEY" not in first["env"]
    assert "--ignore-user-config" in first["argv"] and 'model_reasoning_effort="medium"' in first["argv"]

    monkeypatch.setattr(codex.BACKEND, "_logged_in", set())
    monkeypatch.setenv("JIANEPD_FAKE_CODEX_LOGIN", "Logged in using an API key")
    with pytest.raises(llm.AgentAuthError, match="ChatGPT 구독"):
        env.call()
    assert env.calls("pd") == 1
    assert env.call(settings={"codex": {"subscription_only": False}}) == GOOD
    assert env.recorded("pd", 2)["env"]["OPENAI_API_KEY"] == "x"


@pytest.fixture
def role_run(env, monkeypatch):
    """실제 역할(`agents.run`)을 가짜 Codex로 부른다. 앞 테스트가 기억한 모델은 비운다."""
    monkeypatch.setattr(agents, "_UNSUPPORTED", set())
    monkeypatch.setattr(agents, "rendered_dir", lambda settings: env.agents)
    calls = []

    def run(models, role="pd"):
        settings = {"agent": {"backend": "codex"}, "models": {"codex": models}}
        return agents.run(role, "장면을 골라 줘", schema=SCHEMA, settings=settings, add_dirs=[env.work], wait=env.wait,
                          on_call=lambda r, info: calls.append((info["requested_model"], info["unsupported_model"])))

    run.calls = calls
    return run


def test_unsupported_model_falls_back_and_is_not_tried_again(env, role_run):
    """Sol을 못 쓰는 계정: default(Luna)로 이어 가고, 다음 호출부터는 Luna로 바로 부른다."""
    models = {"preview": "gpt-6-luna", "default": "gpt-6-luna", "pd": "gpt-6.2-sol"}
    env.respond("pd", {"_fake": {"error": MODEL_ERROR.replace("gpt-6-luna", "gpt-6.2-sol")}}, n=1)
    env.respond("pd", GOOD)
    assert role_run(models) == GOOD and role_run(models) == GOOD
    assert role_run.calls == [("gpt-6.2-sol", True), ("gpt-6-luna", False), ("gpt-6-luna", False)]
    assert env.waits == []

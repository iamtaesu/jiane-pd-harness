"""`claude -p` backend와 옛 호출 함수.

공통층(`llm.py`)이 지시문 파일 확인·호출 기록·제한 시간·스키마 검증과 재시도·한도 대기를 맡고, 여기서는 Claude Code에
맞는 것만 한다: 명령 구성(`build_args`), stream-json 출력 해석(`parse_stream`, 마지막 `result` 메시지의
`structured_output`, 없으면 `result` 텍스트의 JSON), 실패와 한도 판정(`rate_limit_event`가 허용 상태가 아니거나
오류 글이 한도 글일 때), 실패 종류(`failure_kind`), 구독 전용과 프롬프트 캐시 끄기.

- 설정 `[claude] subscription_only`(기본 켬)면 구독 로그인으로만 부른다: 하위 프로세스 환경에서 API 키·다른 제공자
  설정(`NON_SUBSCRIPTION_ENV`)을 빼고, 시작 이벤트의 `apiKeySource`가 `none`이 아니면 첫 요청 전에 끝내고 다시 시도하지
  않는 `ClaudeAuthError`를 낸다. 끄면 환경 변수를 그대로 넘기고 `apiKeySource`를 보지 않는다.
- 설정 `[claude] prompt_cache_off`에 든 역할은 하위 프로세스 환경에 `DISABLE_PROMPT_CACHING=1`을 둔다.
- `call`은 backend를 Claude로 고정한 `llm.call`이다(서명과 동작은 공통층을 나누기 전과 같다).
- 호출 기록은 `<로그 폴더>/claude_<역할>_<n>.jsonl`.
- 실행 파일은 환경 변수 `JIANEPD_CLAUDE_BIN`(테스트의 가짜 Claude) → 설정 `tools.claude` → PATH.
  `.py`로 끝나면 현재 Python으로 실행한다.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import llm
from .llm import path_key, schema_errors  # noqa: F401  (옛 이름 `claude.schema_errors`로도 쓴다)

CLAUDE_BIN_ENV = "JIANEPD_CLAUDE_BIN"
AGENTS_DIR = llm.AGENTS_DIR
MAX_RETRIES = llm.MAX_RETRIES  # 첫 호출 뒤 다시 부르는 최대 횟수
DEFAULT_TIMEOUT_S = llm.DEFAULT_TIMEOUT_S  # 호출 하나의 제한 시간(설정 `[agent] timeout_s`로 바꿀 수 있다)
PROBE_SECONDS = 60.0  # 초기화 시각을 모르거나 이미 지났을 때 다시 부르기 전 대기
RESET_MARGIN_S = llm.RESET_MARGIN_S  # 초기화 시각 뒤 여유
LIMIT_TEXT = re.compile(
    r"(usage|rate|session|weekly|5-hour|five.hour)[ -]limit|limit (reached|exceeded)|hit your limit", re.I
)
# 구독 대신 이 설정으로 과금하거나 다른 제공자로 가게 하는 환경 변수. 구독 전용이면 뺀다(대소문자 무시).
NON_SUBSCRIPTION_ENV = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
)
CACHE_OFF_ENV = "DISABLE_PROMPT_CACHING"
PERMANENT_TEXT = re.compile(
    r"prompt is too long|input is too long|not a valid json schema|invalid api key|authentication|"
    r"oauth token|please run /login|not logged in|unknown option|unknown argument|invalid model|"
    r"api error: (400|401|403|404|413)\b",
    re.I,
)
TRANSIENT_TEXT = re.compile(
    r"api error: 5\d\d\b|overloaded|internal server error|service unavailable|bad gateway|gateway timeout",
    re.I,
)

# 공통층의 오류와 같은 클래스다(어느 backend가 실패하든 `ClaudeError`로 잡는 코드가 그대로 돈다).
ClaudeError = llm.AgentError
ClaudeTimeout = llm.AgentTimeout
ClaudeAuthError = llm.AgentAuthError
ClaudePermanentError = llm.AgentPermanentError


# ---- stream-json 해석 ----

def parse_stream(lines: list[str] | str) -> dict[str, Any]:
    """stream-json 출력 줄을 해석해 `{events, result, rate, raw}`를 돌려준다.

    `result`는 마지막 `result` 메시지, `rate`는 마지막 `rate_limit_event`의 `rate_limit_info`.
    JSON이 아닌 줄은 `raw`에 모은다.
    """
    if isinstance(lines, str):
        lines = lines.splitlines()
    events: list[dict[str, Any]] = []
    raw: list[str] = []
    result: dict[str, Any] | None = None
    rate: dict[str, Any] | None = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            raw.append(line)
            continue
        if not isinstance(event, dict):
            raw.append(line)
            continue
        events.append(event)
        kind = event.get("type")
        if kind == "result":
            result = event
        elif kind == "rate_limit_event":
            info = event.get("rate_limit_info")
            if isinstance(info, dict):
                rate = info
    return {"events": events, "result": result, "rate": rate, "raw": raw}


def is_init(event: Mapping[str, Any]) -> bool:
    """시작 이벤트(`{"type": "system", "subtype": "init", …}`)인가."""
    return event.get("type") == "system" and event.get("subtype") == "init"


def non_subscription_source(event: Mapping[str, Any]) -> str | None:
    """시작 이벤트의 `apiKeySource`가 `none`이 아니면 그 값. 구독 로그인이거나 값이 없으면 None."""
    source = event.get("apiKeySource")
    if source is None:
        return None
    text = str(source).strip()
    return None if text.lower() == "none" else (text or "(빈 값)")


def read_files(events: list[dict[str, Any]]) -> set[str]:
    """이 호출에서 Read 도구로 실제로 연 파일(`path_key`). 열다 실패한 것은 뺀다."""
    opened: dict[str, str] = {}
    failed: set[str] = set()
    for event in events:
        content = (event.get("message") or {}).get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("name") == "Read":
                path = (part.get("input") or {}).get("file_path")
                if path:
                    opened[str(part.get("id"))] = path_key(path)
            elif part.get("type") == "tool_result" and part.get("is_error"):
                failed.add(str(part.get("tool_use_id")))
    return {p for i, p in opened.items() if i not in failed}


def blocked_windows(rate: dict[str, Any] | None) -> dict[str, float | None]:
    """한도 정보에서 막힌 창을 `{이름: 초기화 시각(epoch 초) 또는 None}`으로 돌려준다."""
    if not isinstance(rate, dict):
        return {}
    blocked: dict[str, float | None] = {}
    for name, window in (rate.get("unifiedWindows") or {}).items():
        if isinstance(window, dict) and not str(window.get("status", "allowed")).startswith("allowed"):
            blocked[name] = window.get("resetsAt")
    if not str(rate.get("status", "allowed")).startswith("allowed"):
        blocked.setdefault(rate.get("rateLimitType") or "unknown", rate.get("resetsAt"))
    return blocked


def _strip_fence(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return m.group(1).strip() if m else text.strip()


def extract_output(result: dict[str, Any] | None) -> Any:
    """`result` 메시지에서 출력 JSON을 꺼낸다. 없거나 JSON이 아니면 ValueError."""
    if not result:
        raise ValueError("result 메시지가 없다")
    if result.get("structured_output") is not None:
        return result["structured_output"]
    text = result.get("result")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("structured_output과 result 텍스트가 모두 비어 있다")
    body = _strip_fence(text)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        pass
    start, end = body.find("{"), body.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(body[start : end + 1])
        except json.JSONDecodeError:
            pass
    raise ValueError(f"result 텍스트가 JSON이 아니다: {text[:200]!r}")


# ---- 명령 만들기 ----
def cli_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """`--json-schema`로 넘길 스키마: `$schema`를 빼고 `#/$defs/…` 참조를 펼친다.

    Claude Code CLI(2.1.337에서 확인)는 `"$schema": draft 2020-12`가 있으면 "not a valid JSON Schema"로
    거부한다. 결과 검증(`schema_errors`)은 원래 스키마로 한다.
    """
    defs = schema.get("$defs") or {}

    def expand(node: Any, seen: tuple[str, ...] = ()) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                name = ref[len("#/$defs/"):]
                if name in defs and name not in seen:
                    rest = {k: v for k, v in node.items() if k != "$ref"}
                    return {**expand(defs[name], seen + (name,)), **expand(rest, seen)}
            return {k: expand(v, seen) for k, v in node.items() if k not in ("$schema", "$defs")}
        if isinstance(node, list):
            return [expand(v, seen) for v in node]
        return node

    return expand(dict(schema))


def claude_command(settings: dict[str, Any] | None = None) -> list[str]:
    """Claude 실행 파일 명령. `.py`면 현재 Python으로 실행한다."""
    return BACKEND.executable(settings)


def build_args(
    system_prompt_file: Path,
    schema: dict[str, Any],
    model: str | None = None,
    add_dirs: list[str | os.PathLike[str]] | tuple = (),
) -> list[str]:
    """`claude` 뒤에 붙는 인자를 만든다(프롬프트는 표준 입력)."""
    args = [
        "-p",
        "--output-format", "stream-json",
        "--verbose",
        "--system-prompt-file", str(system_prompt_file),
        "--json-schema", json.dumps(cli_schema(schema), ensure_ascii=False, separators=(",", ":")),
        "--tools", "Read",
    ]
    for d in add_dirs:
        args += ["--add-dir", str(d)]
    args += ["--setting-sources", "", "--strict-mcp-config"]
    if model:
        args += ["--model", model]
    return args


# ---- 구독 전용과 프롬프트 캐시 ----

def _section(settings: Mapping[str, Any] | None) -> Mapping[str, Any]:
    section = (settings or {}).get("claude")
    return section if isinstance(section, Mapping) else {}


def subscription_only(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[claude] subscription_only`. `false`라고 적었을 때만 끈다."""
    return _section(settings).get("subscription_only") is not False


def cache_off_roles(settings: Mapping[str, Any] | None) -> set[str]:
    """설정 `[claude] prompt_cache_off`의 역할 목록(없으면 빈 집합)."""
    roles = _section(settings).get("prompt_cache_off") or []
    if isinstance(roles, str):
        roles = [roles]
    return {str(r).strip() for r in roles if str(r).strip()}


def child_env(base: Mapping[str, str] | None = None, *, subscription: bool = True,
              cache_off: bool = False) -> dict[str, str]:
    """`claude -p`에 넘길 환경. `subscription`이면 `NON_SUBSCRIPTION_ENV`를 빼고(대소문자 무시), `cache_off`면
    `DISABLE_PROMPT_CACHING=1`을 둔다."""
    drop = set(NON_SUBSCRIPTION_ENV) if subscription else set()
    env = {k: v for k, v in (os.environ if base is None else base).items() if k.upper() not in drop}
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if cache_off:
        env[CACHE_OFF_ENV] = "1"
    return env


def auth_stop_message(source: str) -> str:
    return (f"구독이 아닌 인증({source})으로 claude를 부르려 해 멈췄습니다. 구독으로 쓰려면 터미널에서 `claude`를 열고 "
            "`/login`으로 구독 계정에 로그인하세요. API 키 등 다른 인증을 쓰려면 설정 [claude] subscription_only를 "
            "끄세요: `{\"subscription_only\": false}`를 적은 JSON 파일로 "
            "`uv run jiane-pd setup apply --answers <JSON 파일>`을 실행합니다")


# ---- 실패와 한도 판정 ----

def _limit_reset(run: dict[str, Any]) -> tuple[bool, float | None]:
    """(한도에 걸렸나, 초기화 시각). 결과가 정상이면 한도 경고가 있어도 걸린 것으로 보지 않는다."""
    result = run.get("result") or {}
    failed = bool(run.get("returncode")) or not result or bool(result.get("is_error"))
    if not failed:
        return False, None
    blocked = blocked_windows(run.get("rate"))
    if blocked:
        resets = [float(v) for v in blocked.values() if isinstance(v, (int, float))]
        return True, (max(resets) if resets else None)
    text = " ".join([str(result.get("result", "")), run.get("stderr", ""), *run.get("raw", [])])
    if LIMIT_TEXT.search(text):
        return True, None
    return False, None


def _failure_text(run: dict[str, Any]) -> str:
    result = run.get("result") or {}
    if result.get("is_error"):
        return f"Claude 오류 결과: {str(result.get('result', ''))[:300]}"
    if run.get("returncode"):
        tail = (run.get("stderr") or "").strip().splitlines()[-3:]
        return f"claude 종료 코드 {run['returncode']}: {' / '.join(tail)}"
    return ""


def failure_kind(run: Mapping[str, Any]) -> str:
    """호출 실패의 종류(`llm.PERMANENT`·`TRANSIENT`·`RETRY`). `result.api_error_status`가 있으면 그것을 먼저 보고,
    없으면 결과 글·stderr·JSON 아닌 출력 줄을 본다."""
    result = run.get("result") or {}
    try:
        code = int(result.get("api_error_status") or 0)
    except (TypeError, ValueError):
        code = 0
    if code >= 500:
        return llm.TRANSIENT
    if code in llm.PERMANENT_STATUS:
        return llm.PERMANENT
    text = " ".join([str(result.get("result", "")), str(run.get("stderr") or ""), *map(str, run.get("raw") or [])])
    if PERMANENT_TEXT.search(text):
        return llm.PERMANENT
    if TRANSIENT_TEXT.search(text):
        return llm.TRANSIENT
    return llm.RETRY


# ---- backend ----

class ClaudeBackend(llm.Backend):
    """`claude -p`: 지시문은 `--system-prompt-file`, 스키마는 `--json-schema`, 프롬프트는 표준 입력."""

    name = "claude"
    label = "Claude"
    bin_env = CLAUDE_BIN_ENV

    @property
    def probe_seconds(self) -> float:  # 모듈 값(`PROBE_SECONDS`)을 부를 때 읽는다
        return PROBE_SECONDS

    def args(self, system_prompt_file: Path, schema: dict[str, Any], model: str | None,
             add_dirs: Sequence[str | os.PathLike[str]]) -> list[str]:
        return build_args(system_prompt_file, schema, model, list(add_dirs))

    def env(self, role: str, settings: Mapping[str, Any]) -> dict[str, str]:
        return child_env(subscription=subscription_only(settings), cache_off=role in cache_off_roles(settings))

    def call_info(self, role: str, settings: Mapping[str, Any]) -> dict[str, Any]:
        return {"cache_off": role in cache_off_roles(settings)}

    def started(self, event: Mapping[str, Any]) -> str | None:
        return str(event.get("model") or "") if is_init(event) else None

    def auth_problem(self, event: Mapping[str, Any], settings: Mapping[str, Any]) -> str | None:
        return non_subscription_source(event) if subscription_only(settings) else None

    def auth_message(self, source: str) -> str:
        return auth_stop_message(source)

    def parse(self, lines: list[str]) -> dict[str, Any]:
        return parse_stream(lines)

    def limit(self, run: dict[str, Any]) -> tuple[bool, float | None]:
        return _limit_reset(run)

    def failure(self, run: dict[str, Any]) -> str:
        return _failure_text(run)

    def failure_kind(self, run: dict[str, Any]) -> str:
        return failure_kind(run)

    def output(self, run: dict[str, Any], schema: dict[str, Any]) -> Any:
        return extract_output(run.get("result"))

    def read_files(self, run: dict[str, Any]) -> set[str] | None:
        return read_files(run.get("events") or [])


BACKEND = ClaudeBackend()


# ---- 공개 함수 ----

def call(
    role: str,
    prompt: str,
    schema: dict[str, Any] | str | os.PathLike[str],
    model: str | None = None,
    add_dirs: list[str | os.PathLike[str]] | None = None,
    *,
    log_dir: str | os.PathLike[str] | None = None,
    settings: dict[str, Any] | None = None,
    agents_dir: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
    max_retries: int = MAX_RETRIES,
    wait: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    on_wait: Callable[[str, float | None], None] | None = None,
    on_reads: Callable[[set[str] | None], None] | None = None,
    on_call: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """역할 하나로 Claude를 불러 스키마를 통과한 출력 dict를 돌려준다(설정의 backend와 상관없이 Claude를 부른다).

    - `schema`: JSON Schema dict 또는 스키마 파일 경로.
    - `add_dirs`: `--add-dir`로 줄 폴더(보통 작업 폴더 `_jianepd`).
    - `log_dir`: 호출 기록 폴더. 없으면 `add_dirs[0]/logs`, 그것도 없으면 기록하지 않는다.
    - `wait`/`clock`: 한도 대기·일시적 실패 뒤 쉬기용(테스트에서 바꿔 실제로 자지 않게 한다).
    - `on_wait(role, resets_at)`: 한도 대기를 시작할 때 한 번 부른다(`resets_at`은 epoch 초 또는 None).
    - `on_reads(paths)`: 답을 돌려주기 직전에, 그 답을 낸 호출이 Read로 연 파일(`read_files`)로 한 번 부른다.
    - `on_call(role, info)`와 실패할 때 내는 오류는 `llm.call`과 같다. `info`에 `cache_off`가 더 있다.
    """
    return llm.call(
        role, prompt, schema, model, add_dirs, backend=BACKEND, log_dir=log_dir, settings=settings,
        agents_dir=agents_dir, timeout=timeout, max_retries=max_retries, wait=wait, clock=clock, on_wait=on_wait,
        on_reads=on_reads, on_call=on_call,
    )

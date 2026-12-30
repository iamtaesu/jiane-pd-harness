"""`codex exec` backend.

공통층(`llm.py`)이 지시문 파일 확인·호출 기록·제한 시간·스키마 검증과 재시도·한도 대기를 맡고, 여기서는 Codex CLI에
맞는 것만 한다(codex-cli 0.180에서 확인한 사실에 맞춘다).

- 명령: `codex exec --json --output-schema <스키마 파일> -o <마지막 답 파일> -s read-only -C <작업 폴더>
  --skip-git-repo-check --ephemeral --ignore-user-config -c … [-m <모델>] -`. 프롬프트는 표준 입력이다. 작업 폴더는 `add_dirs`의 첫 폴더,
  없으면 임시 폴더다. 스키마 파일과 마지막 답 파일은 호출마다 만든 임시 폴더에 두고 호출이 끝나면 지운다.
  스키마 파일 이름은 `<역할>.schema.json`이다.
- 사용자의 Codex 설정(`~/.codex/config.toml`)은 읽지 않는다. 대화용으로 고른 모델·생각 강도·플러그인이 편집 호출에 섞이지
  않게 하고, 생각 강도는 설정 `[codex] effort`, 승인 요청과 웹 검색은 늘 끈다(`FIXED_CONFIG`).
- 설정 `[codex] subscription_only`(기본 켬)면 구독(ChatGPT) 로그인으로만 부른다: 하위 프로세스 환경에서 API 키와 다른
  주소(`NON_SUBSCRIPTION_ENV`)를 빼고(키가 있으면 Codex가 구독 대신 그 키를 쓴다), 이벤트에는 인증이 없으므로 첫 호출
  전에 `codex login status`로 확인한다.
- 지시문 파일을 따로 넘기는 옵션이 없어 프롬프트 앞에 붙인다(`[역할 지시문]` 다음에 지시문, `[요청]` 다음에 프롬프트).
  지시문의 "Read 도구"가 Codex에서 무엇인지는 `TOOL_NOTE`로 알린다(지시문 파일은 두 backend가 같이 쓴다).
- `--output-schema`는 엄격한 스키마만 받는다. `codex_schema`가 선택 속성을 `required`에 올리고 null을 허용하게 바꾸고,
  `oneOf`를 `anyOf`로, `const`를 값 하나짜리 `enum`으로 바꾸고 `default`를 빼고, `$ref`가 든 마디는 `$ref`만 남긴다. 답을 받으면 `clean_answer`가 원래
  스키마에서 선택이던 속성 가운데 null인 것을 지우고, 그 뒤 공통층이 원래 스키마로 검증한다.
- 출력은 한 줄에 JSON 이벤트 하나다. 최종 답은 `-o` 파일의 글, 없으면 마지막 `agent_message`의 글이다(중간 안내 글도
  `agent_message`로 나온다).
- 실패: `error`·`turn.failed` 이벤트나 0이 아닌 종료 코드. 오류 글이 한도 글(`claude.LIMIT_TEXT`)이면 한도로 보고
  초기화 시각을 모르므로 10분 간격으로 다시 부른다. 실패 종류는 오류 글로 가린다(`failure_kind`).
- 이벤트에 실제 모델이 없어 호출 기록의 `model`은 빈 글이다. 설정 `[claude]`는 보지 않는다.
- 그림을 연 이벤트(`view_image`)에는 어느 파일인지 적혀 있지 않다. 그래서 연 파일은 모름이고
  (`CodexBackend.read_files`가 None), 하나도 열지 않고 답한 것만은 분명하므로 그때는 빈 집합이다(작가·검수자에게 다시
  보게 한다).
- 호출 기록은 `<로그 폴더>/codex_<역할>_<n>.jsonl`.
- 실행 파일은 환경 변수 `JIANEPD_CODEX_BIN`(테스트의 가짜 Codex) → 설정 `tools.codex` → PATH.
  `.py`로 끝나면 현재 Python으로 실행한다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import llm
from .claude import LIMIT_TEXT

CODEX_BIN_ENV = "JIANEPD_CODEX_BIN"
PROBE_SECONDS = 600.0  # 한도에 걸렸을 때 다시 부르기 전 대기(초기화 시각을 알 수 없다)
TEMP_PREFIX = "jianepd-codex-"  # 호출마다 만드는 임시 폴더 이름 앞말
SCHEMA_SUFFIX = ".schema.json"  # 스키마 파일 이름은 `<역할>.schema.json`
LAST_MESSAGE_NAME = "last_message.txt"
VIEW_TOOL = "view_image"  # 이미지를 연 이벤트(`tool_call`)의 도구 이름
DEFAULT_EFFORT = "medium"  # 설정 `[codex] effort`가 비었을 때의 생각 강도
FIXED_CONFIG = ('approval_policy="never"', 'web_search="disabled"')
# 구독 대신 이 설정으로 과금하거나 다른 주소로 가게 하는 환경 변수. 구독 전용이면 뺀다(대소문자 무시).
NON_SUBSCRIPTION_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL", "OPENAI_API_BASE")
SUBSCRIPTION_TEXT = re.compile(r"logged in using chatgpt", re.I)  # `codex login status`의 구독 로그인 글
LOGIN_TIMEOUT_S = 30.0
TOOL_NOTE = ("[도구 안내]\n지시문의 \"Read 도구로 연다\"는 말은 이미지 보기 도구(view_image)로 그 파일을 직접 여는 것이다. "
             "열라고 한 이미지는 빠짐없이 열고, 여러 장이면 한꺼번에 연다. 지시문과 요청에 적힌 파일 말고는 찾거나 "
             "읽지 않고, 파일을 만들거나 고치지 않는다.")
INSTRUCTIONS_HEAD = "[역할 지시문]"
REQUEST_HEAD = "[요청]"
UNSUPPORTED_MODEL = re.compile(r"model\b.*\b(is not supported|does not exist|not found)", re.I)
MODEL_HINT = ("설정 [models.codex]의 preview·default를 계정이 쓸 수 있는 모델 이름이나 "
              "빈 값(Codex CLI 기본 모델)으로 바꾸세요")
PERMANENT_TEXT = re.compile(
    r"\bstatus\W{1,4}(400|401|403|404|413)\b|invalid_request_error|invalid_json_schema|context_length_exceeded|"
    r"context window|not logged in|unauthorized|unexpected argument",
    re.I,
)
TRANSIENT_TEXT = re.compile(
    r"\bstatus\W{1,4}5\d\d\b|overloaded|at capacity|high demand|internal server error|service unavailable|"
    r"bad gateway|gateway timeout",
    re.I,
)
PAIRS_NOTE = "키·값 쌍의 목록으로 답한다(키 하나에 항목 하나)"

# 값이 "이름 → 스키마"인 키(이름을 스키마 낱말로 읽지 않는다)와 스키마가 아닌 값을 담는 키
_NAMED_SCHEMAS = ("properties", "$defs", "definitions", "patternProperties")
_PLAIN_VALUES = ("enum", "examples", "required")
_COMBINATORS = ("anyOf", "oneOf", "allOf")


# ---- 엄격한 스키마 ----

def _is_map(node: Any) -> bool:
    """이름이 정해지지 않은 키를 받는 객체(`properties` 없이 `additionalProperties`가 스키마)인가."""
    if not isinstance(node, Mapping) or isinstance(node.get("properties"), Mapping):
        return False
    kind = node.get("type")
    return (kind == "object" or (isinstance(kind, list) and "object" in kind)) \
        and isinstance(node.get("additionalProperties"), Mapping)


def _allows_null(node: Mapping[str, Any]) -> bool:
    kind = node.get("type")
    if kind == "null" or (isinstance(kind, list) and "null" in kind):
        return True
    if isinstance(node.get("enum"), list) and None in node["enum"]:
        return True
    return any(isinstance(sub, Mapping) and _allows_null(sub) for sub in node.get("anyOf") or [])


def _nullable(node: Any) -> Any:
    """엄격하게 바꾼 속성 스키마가 null도 받게 한다."""
    if not isinstance(node, dict) or _allows_null(node):
        return node
    kind = node.get("type")
    if kind is not None and "enum" not in node:
        return {**node, "type": [*(kind if isinstance(kind, list) else [kind]), "null"]}
    return {"anyOf": [node, {"type": "null"}]}


def _pairs(node: Mapping[str, Any]) -> dict[str, Any]:
    """키가 자유로운 객체를 `{key, value}` 목록으로 바꾼다(엄격한 스키마는 모든 객체의 키가 정해져 있어야 한다)."""
    names = node.get("propertyNames")
    key = {"type": "string", **({k: v for k, v in names.items() if k != "type"} if isinstance(names, Mapping) else {})}
    note = f"{node['description']} ({PAIRS_NOTE})" if node.get("description") else PAIRS_NOTE
    out: dict[str, Any] = {"type": "array", "description": note}
    for src, dst in (("minProperties", "minItems"), ("maxProperties", "maxItems")):
        if src in node:
            out[dst] = node[src]
    out["items"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["key", "value"],
        "properties": {"key": key, "value": _strict(node["additionalProperties"])},
    }
    return out


def _strict(node: Any) -> Any:
    if isinstance(node, list):
        return [_strict(v) for v in node]
    if not isinstance(node, Mapping):
        return node
    if "$ref" in node:
        return {"$ref": node["$ref"]}  # 엄격한 스키마는 `$ref` 옆의 다른 키(`description` 등)를 거절한다
    if _is_map(node):
        return _pairs(node)
    if "oneOf" in node and "anyOf" in node:
        raise ValueError("oneOf와 anyOf를 함께 쓴 스키마는 Codex용으로 바꿀 수 없다")
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "default":
            continue
        if key == "const":
            out["enum"] = [value]
        elif key == "oneOf":
            out["anyOf"] = _strict(value)
        elif key in _NAMED_SCHEMAS and isinstance(value, Mapping):
            out[key] = {name: _strict(sub) for name, sub in value.items()}
        elif key in _PLAIN_VALUES:
            out[key] = list(value) if isinstance(value, list) else value
        else:
            out[key] = _strict(value)
    props = out.get("properties")
    if isinstance(props, dict):
        required = set(node.get("required") or [])
        for name in props:
            if name not in required:
                props[name] = _nullable(props[name])
        out["required"] = list(props)
        out["additionalProperties"] = False
    return out


def codex_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """`--output-schema`로 넘길 엄격한 스키마.

    - 객체마다 `required`에 `properties`의 모든 키를 올린다. 원래 선택이던 속성은 null도 받게 한다.
    - `oneOf` → `anyOf`, `const` → 값 하나짜리 `enum`, `default`는 뺀다.
    - 키가 자유로운 객체(`additionalProperties`가 스키마)는 `{key, value}` 목록으로 바꾼다.
    - `$ref`가 든 마디는 `$ref`만 남긴다(옆의 `description` 등은 뺀다). 넘긴 스키마 객체는 바꾸지 않는다.

    답은 `clean_answer`로 되돌린 뒤 원래 스키마로 검증한다.
    """
    return _strict(dict(schema))


def _variants(node: Any, root: Mapping[str, Any], seen: tuple[str, ...] = ()) -> list[Mapping[str, Any]]:
    """스키마 마디가 가리킬 수 있는 마디들(`$ref`와 `anyOf`·`oneOf`·`allOf`를 따라간 것, 자신 포함)."""
    if not isinstance(node, Mapping):
        return []
    out: list[Mapping[str, Any]] = []
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/") and ref not in seen:
        out += _variants((root.get("$defs") or {}).get(ref[len("#/$defs/"):]), root, seen + (ref,))
    for key in _COMBINATORS:
        for sub in node.get(key) or []:
            out += _variants(sub, root, seen)
    out.append(node)
    return out


def _clean(data: Any, node: Any, root: Mapping[str, Any]) -> Any:
    variants = _variants(node, root)
    if isinstance(data, list):
        table = next((v for v in variants if _is_map(v)), None)
        if table is not None and all(isinstance(x, dict) and set(x) == {"key", "value"} for x in data):
            return {str(x["key"]): _clean(x["value"], table["additionalProperties"], root) for x in data}
        items = next((v["items"] for v in variants if isinstance(v.get("items"), Mapping)), None)
        return [_clean(x, items, root) for x in data] if items is not None else data
    if isinstance(data, dict):
        objects = [v for v in variants if isinstance(v.get("properties"), Mapping)]
        out: dict[str, Any] = {}
        for key, value in data.items():
            owners = [v for v in objects if key in v["properties"]]
            if value is None and owners and all(key not in (v.get("required") or []) for v in owners):
                continue  # 원래 선택이던 속성의 null: 없는 것으로 되돌린다
            out[key] = _clean(value, owners[0]["properties"][key], root) if owners else value
        return out
    return data


def clean_answer(data: Any, schema: Mapping[str, Any]) -> Any:
    """`codex_schema`로 받은 답을 원래 스키마 꼴로 되돌린다: 원래 선택이던 속성 가운데 null인 것을 지우고,
    `{key, value}` 목록으로 받은 객체를 객체로 되돌린다. `schema`는 원래 스키마다."""
    return _clean(data, schema, schema)


# ---- 명령 만들기 ----

def build_args(schema_file: str | os.PathLike[str], last_message_file: str | os.PathLike[str],
               work_dir: str | os.PathLike[str], model: str | None = None, effort: str = DEFAULT_EFFORT) -> list[str]:
    """`codex` 뒤에 붙는 인자를 만든다(프롬프트는 표준 입력)."""
    args = [
        "exec",
        "--json",
        "--output-schema", str(schema_file),
        "-o", str(last_message_file),
        "-s", "read-only",
        "-C", str(work_dir),
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
    ]
    for value in (*FIXED_CONFIG, f'model_reasoning_effort="{effort}"'):
        args += ["-c", value]
    if model:
        args += ["-m", model]
    return args + ["-"]


def _section(settings: Mapping[str, Any] | None) -> Mapping[str, Any]:
    section = (settings or {}).get("codex")
    return section if isinstance(section, Mapping) else {}


def effort(settings: Mapping[str, Any] | None) -> str:
    """설정 `[codex] effort`(생각 강도). 비었으면 `DEFAULT_EFFORT`."""
    return str(_section(settings).get("effort") or "").strip() or DEFAULT_EFFORT


# ---- 구독 로그인 ----

def subscription_only(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[codex] subscription_only`. `false`라고 적었을 때만 끈다."""
    return _section(settings).get("subscription_only") is not False


def login_status(cmd: Sequence[str]) -> str:
    """`codex login status`의 글(표준 출력과 표준 오류). 실행하지 못하면 `AgentError`."""
    try:
        done = subprocess.run([*cmd, "login", "status"], stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=LOGIN_TIMEOUT_S,
                              env=llm.env_without(NON_SUBSCRIPTION_ENV))
    except (OSError, subprocess.SubprocessError) as exc:
        raise llm.AgentError(f"codex 로그인 상태를 확인하지 못했다: {exc}") from exc
    return f"{done.stdout}\n{done.stderr}"


def compose_stdin(instructions: str, prompt: str) -> str:
    """도구 안내와 지시문을 프롬프트 앞에 붙인 표준 입력 글."""
    return f"{TOOL_NOTE}\n\n{INSTRUCTIONS_HEAD}\n{instructions.strip()}\n\n{REQUEST_HEAD}\n{prompt}"


def _arg(cmd: Sequence[str], name: str) -> str | None:
    if name in cmd:
        i = list(cmd).index(name)
        if i + 1 < len(cmd):
            return cmd[i + 1]
    return None


# ---- 출력 해석 ----

def parse_events(lines: list[str] | str) -> dict[str, Any]:
    """이벤트 줄을 해석해 `{events, messages, errors, failed, usage, raw}`를 돌려준다.

    - `messages`: `agent_message` 글(나온 순서). 마지막 것이 최종 답이다.
    - `errors`: `error`와 `turn.failed`의 오류 글.
    - `failed`: `turn.failed`가 있었거나, `error` 뒤에 `turn.completed`가 오지 않았다.
    - JSON이 아닌 줄은 `raw`에 모은다.
    """
    if isinstance(lines, str):
        lines = lines.splitlines()
    events: list[dict[str, Any]] = []
    raw: list[str] = []
    messages: list[str] = []
    errors: list[str] = []
    usage: dict[str, Any] | None = None
    failed = turn_failed = False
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
        if kind == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                messages.append(item["text"])
        elif kind == "error":
            errors.append(str(event.get("message", "")))
            failed = True
        elif kind == "turn.failed":
            error = event.get("error")
            errors.append(str(error.get("message", "")) if isinstance(error, dict) else str(error or ""))
            failed = turn_failed = True
        elif kind == "turn.completed":
            usage = event.get("usage") if isinstance(event.get("usage"), dict) else usage
            failed = turn_failed  # 다시 이어 붙어 끝까지 간 차례는 실패가 아니다
    return {"events": events, "messages": messages, "errors": errors, "failed": failed, "usage": usage, "raw": raw}


def _strip_fence(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return m.group(1).strip() if m else text.strip()


def parse_answer(text: str | None) -> Any:
    """답 글에서 JSON을 꺼낸다. 없거나 JSON이 아니면 ValueError."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("답 글이 비어 있다(agent_message와 마지막 답 파일이 모두 없다)")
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
    raise ValueError(f"답 글이 JSON이 아니다: {text[:200]!r}")


def answer_text(run: Mapping[str, Any]) -> str | None:
    """최종 답 글: `-o` 파일에 글이 있으면 그것, 없으면 마지막 `agent_message`."""
    path = _arg(run.get("cmd") or [], "-o")
    if path:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
        if text.strip():
            return text
    messages = run.get("messages") or []
    return messages[-1] if messages else None


# ---- 실패와 한도 판정 ----

def _failed(run: Mapping[str, Any]) -> bool:
    return bool(run.get("returncode")) or bool(run.get("failed"))


def _error_text(run: Mapping[str, Any]) -> str:
    return " / ".join(dict.fromkeys(e for e in run.get("errors") or [] if e))  # 같은 글은 한 번만


def _limit_reset(run: Mapping[str, Any]) -> tuple[bool, float | None]:
    """(한도에 걸렸나, 초기화 시각). 초기화 시각은 출력에서 알 수 없어 늘 None이다."""
    if not _failed(run):
        return False, None
    text = " ".join([_error_text(run), str(run.get("stderr", "")), *run.get("raw", [])])
    return bool(LIMIT_TEXT.search(text)), None


def _failure_text(run: Mapping[str, Any]) -> str:
    if not _failed(run):
        return ""
    message = _error_text(run)
    if message:
        text = f"Codex 오류: {message[:300]}"
    else:
        tail = (run.get("stderr") or "").strip().splitlines()[-3:]
        text = f"codex 종료 코드 {run.get('returncode')}: {' / '.join(tail)}"
    if UNSUPPORTED_MODEL.search(text):
        text += f" → {MODEL_HINT}"
    return text


def _failure_source(run: Mapping[str, Any]) -> str:
    """실패 종류를 가릴 글: 오류 이벤트의 글, 없을 때만 stderr와 JSON 아닌 출력 줄."""
    return _error_text(run) or " ".join([str(run.get("stderr") or ""), *map(str, run.get("raw") or [])])


def unsupported_model(run: Mapping[str, Any]) -> bool:
    """계정이나 Codex가 지원하지 않는 모델이라 실패했는지(한도는 아니다)."""
    return _failed(run) and not _limit_reset(run)[0] and bool(UNSUPPORTED_MODEL.search(_failure_source(run)))


def failure_kind(run: Mapping[str, Any]) -> str:
    """호출 실패의 종류(`llm.PERMANENT`·`TRANSIENT`·`RETRY`). 오류 이벤트의 글을 보고, 없을 때만 stderr와 JSON 아닌 출력
    줄을 본다(stderr에는 실패와 상관없는 로그도 섞인다)."""
    text = _failure_source(run)
    if UNSUPPORTED_MODEL.search(text) or PERMANENT_TEXT.search(text):
        return llm.PERMANENT
    if TRANSIENT_TEXT.search(text):
        return llm.TRANSIENT
    return llm.RETRY


# ---- backend ----

class CodexBackend(llm.Backend):
    """`codex exec`: 지시문은 프롬프트 앞에, 스키마는 임시 파일(`--output-schema`), 프롬프트는 표준 입력."""

    name = "codex"
    label = "Codex"
    bin_env = CODEX_BIN_ENV

    def __init__(self) -> None:
        self._logged_in: set[tuple[str, ...]] = set()  # 구독 로그인을 확인한 실행 파일(프로세스마다 한 번만 본다)

    @property
    def probe_seconds(self) -> float:  # 모듈 값(`PROBE_SECONDS`)을 부를 때 읽는다
        return PROBE_SECONDS

    def env(self, role: str, settings: Mapping[str, Any]) -> dict[str, str]:
        return llm.env_without(NON_SUBSCRIPTION_ENV if subscription_only(settings) else ())

    def login_problem(self, settings: Mapping[str, Any] | None = None) -> str | None:
        """구독(ChatGPT) 로그인으로 확인되지 않으면 안내 글. 상태 글은 키 일부가 들어 있을 수 있어 옮기지 않는다."""
        cmd = tuple(self.executable(settings))
        if not subscription_only(settings) or cmd in self._logged_in:
            return None
        if not SUBSCRIPTION_TEXT.search(login_status(cmd)):
            return ("codex가 ChatGPT 구독으로 로그인되어 있지 않아 멈췄습니다. 구독으로 쓰려면 터미널에서 `codex login`으로 "
                    "ChatGPT 계정에 로그인하세요. API 키 등 다른 인증을 쓰려면 설정 [codex] subscription_only를 끄세요: "
                    "`{\"codex_subscription_only\": false}`를 적은 JSON 파일로 "
                    "`uv run jiane-pd setup apply --answers <JSON 파일>`을 실행합니다")
        self._logged_in.add(cmd)
        return None

    def args(self, system_prompt_file: Path, schema: dict[str, Any], model: str | None,
             add_dirs: Sequence[str | os.PathLike[str]], settings: Mapping[str, Any]) -> list[str]:
        """호출 하나에 쓸 임시 폴더를 만들어 스키마 파일을 쓰고 인자를 만든다(`close`가 그 폴더를 지운다)."""
        temp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
        schema_file = temp / f"{Path(system_prompt_file).stem}{SCHEMA_SUFFIX}"
        schema_file.write_text(json.dumps(codex_schema(schema), ensure_ascii=False), encoding="utf-8")
        if add_dirs:
            work_dir = Path(add_dirs[0])
        else:
            work_dir = temp / "work"
            work_dir.mkdir()
        return build_args(schema_file, temp / LAST_MESSAGE_NAME, work_dir, model, effort(settings))

    def stdin(self, prompt: str, system_prompt_file: Path) -> str:
        return compose_stdin(Path(system_prompt_file).read_text(encoding="utf-8"), prompt)

    def before_run(self, cmd: list[str]) -> None:
        """앞 시도가 남긴 마지막 답 파일을 지운다(이번 시도의 답과 섞이지 않게)."""
        path = _arg(cmd, "-o")
        if path:
            Path(path).unlink(missing_ok=True)

    def close(self, cmd: list[str]) -> None:
        """`args`가 만든 임시 폴더를 지운다."""
        path = _arg(cmd, "--output-schema")
        if path and Path(path).parent.name.startswith(TEMP_PREFIX):
            shutil.rmtree(Path(path).parent, ignore_errors=True)

    def parse(self, lines: list[str]) -> dict[str, Any]:
        return parse_events(lines)

    def limit(self, run: dict[str, Any]) -> tuple[bool, float | None]:
        return _limit_reset(run)

    def failure(self, run: dict[str, Any]) -> str:
        return _failure_text(run)

    def failure_kind(self, run: dict[str, Any]) -> str:
        return failure_kind(run)

    def unsupported_model(self, run: dict[str, Any]) -> bool:
        return unsupported_model(run)

    def output(self, run: dict[str, Any], schema: dict[str, Any]) -> Any:
        return clean_answer(parse_answer(answer_text(run)), schema)

    def read_files(self, run: dict[str, Any]) -> set[str] | None:
        """이미지를 하나도 열지 않았으면 빈 집합, 열었으면 어느 파일인지 알 수 없어 None."""
        items = [e.get("item") for e in run.get("events") or [] if e.get("type") == "item.completed"]
        viewed = any(isinstance(i, dict) and i.get("type") == "tool_call" and i.get("tool") == VIEW_TOOL for i in items)
        return None if viewed else set()


BACKEND = CodexBackend()

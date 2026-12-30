"""에이전트 호출 공통층.

역할(`agents/<역할>.md`)과 출력 JSON Schema로 에이전트 CLI를 한 번 부르고, 스키마를 통과한 출력을 돌려준다.
어느 CLI를 부르는지는 backend가 정한다(설정 `[agent] backend`: `claude` 또는 `codex`).
backend를 바꿔도 이미 끝난 단계는 다시 만들지 않는다(단계 입력 해시에 넣지 않는다).

공통층이 맡는 일:

- 지시문 파일 확인, 제한 시간(`timeout_for`: `[agent] role_timeout_s.<역할>` → `[agent] timeout_s`).
- 호출 기록(`<로그 폴더>/<backend>_<역할>_<n>.jsonl`). 프로세스를 띄우기 전에 `jianepd_call`(명령·프롬프트·시작 시각)을
  쓰고, 출력 줄을 받는 대로 덧붙이고, 끝에 `jianepd_end`(끝난 시각 `ended_at`, 시작 이벤트의 실제 모델 포함)를 쓴다.
  옛 기록에는 `ended_at`이 없다(그때의 `started_at`은 끝난 시각이다). 호출이 끝날 때마다 `on_call(role, info)`를 부른다.
- 재시도는 최대 `MAX_RETRIES`번이다. 출력이 틀렸으면(스키마 위반·잘못된 JSON) 오류 내용을 붙여 되묻고, 호출 자체가
  실패했으면 같은 프롬프트로 다시 부른다. 일시적 실패(5xx·과부하)는 `TRANSIENT_WAITS_S`(30초·120초)를 쉬고 다시
  부른다. 다시 해도 같은 실패(인자·인증·너무 긴 프롬프트)는 곧바로 `AgentPermanentError`를 낸다. 시간 초과는
  `TIMEOUT_RETRIES`번만 다시 부른다.
- 한도에 걸리면 초기화 시각까지(모르면 backend의 `probe_seconds`만큼) 기다린 뒤 같은 호출을 다시 한다(재시도
  횟수에 넣지 않는다). 대기를 시작할 때 `on_wait(role, resets_at)`를 한 번 부른다.

backend(`Backend`)가 맡는 일: 명령 구성(`executable`·`args`·`stdin`), 출력 해석(`parse`·`output`), 실패와 한도
판정(`failure`·`failure_kind`·`limit`), 하위 프로세스 환경(`env`), 시작 이벤트의 모델과 인증 확인(`started`·
`auth_problem`), 답을 낼 때 연 파일(`read_files`), 호출에 쓰는 임시 파일 관리(`before_run`·`close`).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import jsonschema

from .config import REPO_ROOT, SettingsError, find_tool, load_settings

AGENTS_DIR = REPO_ROOT / "agents"
BACKENDS = ("claude", "codex")
DEFAULT_BACKEND = "claude"
MAX_RETRIES = 2  # 첫 호출 뒤 다시 부르는 최대 횟수
DEFAULT_TIMEOUT_S = 3600.0  # 호출 하나의 제한 시간(설정 `[agent] timeout_s`로 바꿀 수 있다)
PROBE_SECONDS = 60.0  # 초기화 시각을 모르거나 이미 지났을 때 다시 부르기 전 대기(backend 기본값)
RESET_MARGIN_S = 5.0  # 초기화 시각 뒤 여유
TRANSIENT_WAITS_S = (30.0, 120.0)  # 일시적 실패 뒤 다시 부르기 전 쉬는 시간(차례대로, 다 쓰면 마지막 값)
TIMEOUT_RETRIES = 1  # 시간 초과 뒤 다시 부르는 횟수
# 호출 실패의 종류(`Backend.failure_kind`)
PERMANENT = "permanent"  # 다시 해도 같은 실패: 바로 멈춘다
TRANSIENT = "transient"  # 5xx·과부하: 쉬었다가 다시 부른다
RETRY = "retry"  # 그 밖: 쉬지 않고 다시 부른다
PERMANENT_STATUS = frozenset({400, 401, 403, 404, 413})  # 잘못된 요청·인증·권한·없음·너무 긴 요청


class AgentError(RuntimeError):
    """에이전트 호출이 재시도 후에도 쓸 수 있는 결과를 내지 못했다."""


class AgentTimeout(AgentError):
    """호출 제한 시간을 넘겼다."""


class AgentAuthError(AgentError):
    """설정이 허용하지 않는 인증으로 부르려 해 멈췄다(다시 시도하지 않는다)."""


class AgentPermanentError(AgentError):
    """다시 불러도 같은 실패(인자·인증·너무 긴 프롬프트)라 다시 시도하지 않았다."""


class AgentModelError(AgentPermanentError):
    """계정이나 CLI가 지원하지 않는 모델이다. `agents.run`이 다른 모델로 바꿔 부른다."""


def path_key(path: str | os.PathLike[str]) -> str:
    """경로 비교용 글(한글 자모 정규화, 윈도우 대소문자·구분자)."""
    return unicodedata.normalize("NFC", os.path.normcase(os.path.normpath(str(path))))


def env_without(names: Sequence[str], base: Mapping[str, str] | None = None) -> dict[str, str]:
    """하위 프로세스 환경: 이 프로세스의 환경(또는 `base`)에서 `names`를 뺀 것(대소문자 무시)."""
    drop = {name.upper() for name in names}
    env = {k: v for k, v in (os.environ if base is None else base).items() if k.upper() not in drop}
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


# ---- backend ----

class Backend:
    """에이전트 CLI 하나를 부르는 법. 공통층(`call`)이 아래 메서드만 쓴다."""

    name = ""  # 설정 `[agent] backend` 값이자 호출 기록 파일 이름 앞말
    label = ""  # 오류 글에 쓰는 이름
    bin_env = ""  # 실행 파일을 바꿔 끼우는 환경 변수(테스트의 가짜 CLI)
    probe_seconds = PROBE_SECONDS

    def executable(self, settings: Mapping[str, Any] | None = None) -> list[str]:
        """실행 파일 명령: 환경 변수 `bin_env` → 설정 `tools.<name>` → PATH. `.py`면 현재 Python으로 실행한다."""
        exe = find_executable(self, settings, must_exist=False)
        if not exe:
            raise AgentError(f"{self.name} 실행 파일을 찾지 못했다(설정 tools.{self.name} 또는 PATH)")
        if exe.lower().endswith(".py"):
            return [sys.executable, exe]
        return [exe]

    def args(self, system_prompt_file: Path, schema: dict[str, Any], model: str | None,
             add_dirs: Sequence[str | os.PathLike[str]], settings: Mapping[str, Any]) -> list[str]:
        """실행 파일 뒤에 붙는 인자."""
        raise NotImplementedError

    def stdin(self, prompt: str, system_prompt_file: Path) -> str:
        """표준 입력으로 줄 글(기본은 프롬프트 그대로)."""
        return prompt

    def env(self, role: str, settings: Mapping[str, Any]) -> dict[str, str]:
        """하위 프로세스 환경(기본은 이 프로세스의 환경 그대로)."""
        return env_without(())

    def call_info(self, role: str, settings: Mapping[str, Any]) -> dict[str, Any]:
        """호출 기록 머리와 `on_call` 정보에 더할 backend만의 값. 기본은 없음."""
        return {}

    def started(self, event: Mapping[str, Any]) -> str | None:
        """시작 이벤트면 실제로 쓰는 모델 이름(적혀 있지 않으면 빈 글), 다른 이벤트면 None(기본)."""
        return None

    def login_problem(self, settings: Mapping[str, Any] | None = None) -> str | None:
        """부르기 전에 알 수 있는 로그인 문제(로그인 안 됨, 구독이 아님)의 안내 글. 없거나 알 수 없으면 None(기본)."""
        return None

    def check_login(self, settings: Mapping[str, Any] | None = None) -> None:
        """로그인 문제가 있으면 `AgentAuthError`를 낸다. 공통층이 호출마다 처음에 한 번 부른다."""
        problem = self.login_problem(settings)
        if problem:
            raise AgentAuthError(problem)

    def auth_problem(self, event: Mapping[str, Any], settings: Mapping[str, Any]) -> str | None:
        """시작 이벤트의 인증이 설정에서 허용되지 않으면 그 인증 이름. 그때 공통층이 첫 요청 전에 프로세스를 끝내고
        `AgentAuthError`를 낸다. 괜찮으면 None(기본)."""
        return None

    def auth_message(self, source: str) -> str:
        """`auth_problem`으로 멈췄을 때의 오류 글."""
        return f"허용하지 않은 인증({source})으로 {self.name}를 부르려 해 멈췄습니다"

    def before_run(self, cmd: list[str]) -> None:
        """명령을 한 번 실행하기 직전에 부른다(앞 시도가 남긴 출력 파일 지우기 등). 기본은 아무것도 하지 않는다."""

    def close(self, cmd: list[str]) -> None:
        """호출(`call`)이 끝나면 한 번 부른다(`args`가 만든 임시 파일 지우기 등). 기본은 아무것도 하지 않는다."""

    def parse(self, lines: list[str]) -> dict[str, Any]:
        """표준 출력 줄을 해석한 dict(공통층이 `cmd`·`returncode`·`timed_out`·`stderr`를 더한다)."""
        raise NotImplementedError

    def limit(self, run: dict[str, Any]) -> tuple[bool, float | None]:
        """(한도에 걸렸나, 초기화 시각 epoch 초 또는 None)."""
        return False, None

    def failure(self, run: dict[str, Any]) -> str:
        """호출 자체가 실패했으면 그 설명, 아니면 빈 글."""
        raise NotImplementedError

    def failure_kind(self, run: dict[str, Any]) -> str:
        """`failure`가 있을 때 그 종류: `PERMANENT`, `TRANSIENT`, `RETRY`(기본)."""
        return RETRY

    def unsupported_model(self, run: dict[str, Any]) -> bool:
        """`failure`가 지원하지 않는 모델 때문인지. 그때 공통층은 `AgentModelError`를 낸다. 기본은 아니다."""
        return False

    def output(self, run: dict[str, Any], schema: dict[str, Any]) -> Any:
        """출력 JSON을 꺼낸다. 없거나 JSON이 아니면 ValueError."""
        raise NotImplementedError

    def read_files(self, run: dict[str, Any]) -> set[str] | None:
        """이 호출에서 에이전트가 실제로 연 파일(`path_key`). 기록으로 알 수 없으면 None("모름", 기본)이고, 그때 부르는
        쪽은 안 본 파일이 있다고 여기지 않는다."""
        return None


def find_executable(backend: Backend, settings: Mapping[str, Any] | None = None, *,
                    must_exist: bool = True) -> str | None:
    """backend의 실행 파일 경로: 환경 변수 `bin_env`(가짜 CLI 등) → 설정 `tools.<name>` → PATH. 못 찾으면 None.

    `must_exist`면 환경 변수가 가리키는 파일이 없을 때도 None이다(doctor 점검용)."""
    env = os.environ.get(backend.bin_env, "").strip() if backend.bin_env else ""
    if env:
        return env if (not must_exist or Path(env).is_file()) else None
    return find_tool(backend.name, dict(settings) if settings is not None else load_settings())


def backend_name(settings: Mapping[str, Any] | None = None) -> str:
    """설정 `[agent] backend`(`claude` 또는 `codex`). 없거나 빈 값이면 `claude`, 모르는 값이면 `SettingsError`."""
    agent = (settings if settings is not None else load_settings()).get("agent") or {}
    if not isinstance(agent, Mapping):
        raise SettingsError(f"[agent]는 표여야 한다: {agent!r}")
    value = agent.get("backend")
    name = str(value).strip().lower() if value not in (None, "") else DEFAULT_BACKEND
    if name not in BACKENDS:
        raise SettingsError(f"[agent] backend는 {', '.join(BACKENDS)} 중 하나여야 한다: {value!r}")
    return name


def get_backend(name: str) -> Backend:
    """이름으로 backend를 얻는다. 모르는 이름은 `SettingsError`."""
    if name == "claude":
        from . import claude

        return claude.BACKEND
    if name == "codex":
        from . import codex

        return codex.BACKEND
    raise SettingsError(f"[agent] backend는 {', '.join(BACKENDS)} 중 하나여야 한다: {name!r}")


def backend_for(settings: Mapping[str, Any] | None = None) -> Backend:
    """설정이 고른 backend."""
    return get_backend(backend_name(settings))


def model_setting(settings: Mapping[str, Any] | None, key: str, backend: str | None = None) -> str | None:
    """모델 설정 값(`key`는 `preview`·`default` 또는 역할 이름): `[models.<backend>]`가 있으면 그 표, 없으면 `[models]`의 값.
    빈 값이면 None(CLI 기본 모델)."""
    settings = settings if settings is not None else load_settings()
    models = settings.get("models") or {}
    if not isinstance(models, Mapping):
        return None
    table = models.get(backend if backend is not None else backend_name(settings))
    if not isinstance(table, Mapping):
        table = models
    value = table.get(key)
    return (str(value).strip() or None) if isinstance(value, str) else None


# ---- 스키마 검증 ----

def schema_errors(data: Any, schema: dict[str, Any], limit: int = 10) -> list[str]:
    """스키마 위반 목록(경로: 메시지). 통과하면 빈 목록."""
    validator_cls = jsonschema.validators.validator_for(schema)
    validator = validator_cls(schema)
    out = []
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in err.absolute_path) or "(최상위)"
        out.append(f"{path}: {err.message}")
        if len(out) >= limit:
            break
    return out


# ---- 로그 ----

def next_log_path(log_dir: Path, role: str, prefix: str) -> Path:
    """다음 번호의 기록 파일. 동시에 부르는 호출이 같은 번호를 쓰지 않게 빈 파일을 먼저 만들어 둔다."""
    log_dir.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        path = log_dir / f"{prefix}_{role}_{n}.jsonl"
        try:
            path.open("x").close()
            return path
        except FileExistsError:
            n += 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# ---- 한 번 실행 ----

class _CallLog:
    """호출 기록 파일. 줄마다 바로 내려 써서, 걸리거나 죽은 호출도 그때까지 받은 줄이 남는다. 경로가 없으면 쓰지 않는다."""

    def __init__(self, path: Path | None):
        self._file = open(path, "w", encoding="utf-8") if path is not None else None
        self._lock = threading.Lock()

    def _write(self, text: str) -> None:
        with self._lock:
            if self._file is not None:
                self._file.write(text + "\n")
                self._file.flush()

    def event(self, obj: Mapping[str, Any]) -> None:
        self._write(json.dumps(obj, ensure_ascii=False))

    def line(self, line: str) -> None:
        """표준 출력 한 줄. JSON이 아니면 `{"type": "raw", "line": …}`로 감싼다."""
        line = line.strip()
        if not line:
            return
        try:
            json.loads(line)
        except json.JSONDecodeError:
            line = json.dumps({"type": "raw", "line": line}, ensure_ascii=False)
        self._write(line)

    def close(self) -> None:
        with self._lock:  # 끝난 뒤 늦게 도는 읽기 스레드가 닫힌 파일에 쓰지 않게
            if self._file is not None:
                self._file.close()
                self._file = None


def run_once(backend: Backend, cmd: list[str], stdin: str, timeout: float, log_path: Path | None,
             meta: dict[str, Any], env: Mapping[str, str] | None = None,
             settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """명령을 한 번 실행해 backend의 해석 결과에 `cmd`, `returncode`, `timed_out`, `stderr`, `model`(시작 이벤트의 실제
    모델, 모르면 빈 글), `auth_blocked`(허용하지 않은 인증 이름, 아니면 None), `elapsed_s`를 더해 돌려준다."""
    backend.before_run(cmd)
    log = _CallLog(log_path)
    try:
        log.event({"type": "jianepd_call", "started_at": _now_iso(), **meta, "prompt": stdin})
        return _run_process(backend, cmd, stdin, timeout, log, env, settings or {})
    finally:
        log.close()


def _run_process(backend: Backend, cmd: list[str], stdin: str, timeout: float, log: _CallLog,
                 env: Mapping[str, str] | None, settings: Mapping[str, Any]) -> dict[str, Any]:
    """`run_once`의 본체. 출력을 줄마다 읽어 기록하고, 시작 이벤트의 인증이 허용되지 않으면 바로 프로세스를 끝낸다."""
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            env=dict(env) if env is not None else None,
        )
    except OSError as exc:
        log.event({"type": "jianepd_end", "ended_at": _now_iso(), "returncode": None, "timed_out": False,
                   "elapsed_s": round(time.monotonic() - started, 3), "model": "", "stderr_tail": str(exc)})
        raise AgentError(f"{backend.name}를 띄우지 못했다: {exc}") from exc
    lines: list[str] = []
    err_parts: list[str] = []
    found: dict[str, str | None] = {"model": None, "blocked": None}

    def feed() -> None:
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except (OSError, ValueError):  # 프로세스가 입력을 다 읽기 전에 끝났다
            pass

    def read_out() -> None:
        for line in proc.stdout:
            lines.append(line)
            log.line(line)
            if found["model"] is not None:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            found["model"] = backend.started(event)
            if found["model"] is not None:
                found["blocked"] = backend.auth_problem(event, settings)
                if found["blocked"] is not None:
                    proc.kill()

    def read_err() -> None:
        err_parts.append(proc.stderr.read())

    threads = [threading.Thread(target=f, daemon=True) for f in (feed, read_out, read_err)]
    for t in threads:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        proc.wait()
    for t in threads:
        t.join(timeout=10)  # 손자 프로세스가 파이프를 쥐고 있어도 끝없이 기다리지 않는다
    parsed = backend.parse(list(lines))
    parsed.update(cmd=cmd, returncode=proc.returncode, timed_out=timed_out, stderr="".join(err_parts)[-2000:],
                  model=found["model"] or "", auth_blocked=found["blocked"],
                  elapsed_s=round(time.monotonic() - started, 3))
    tail = {
        "type": "jianepd_end",
        "ended_at": _now_iso(),
        "returncode": proc.returncode,
        "timed_out": timed_out,
        "elapsed_s": parsed["elapsed_s"],
        "model": parsed["model"],
        "stderr_tail": parsed["stderr"],
    }
    if parsed["auth_blocked"] is not None:
        tail["auth_blocked"] = parsed["auth_blocked"]
    log.event(tail)
    return parsed


def retry_prompt(prompt: str, problem: str) -> str:
    return (
        f"{prompt}\n\n"
        "[이전 응답 오류]\n"
        f"이전 응답이 요구한 출력 형식에 맞지 않았다:\n{problem}\n"
        "같은 요청에 대해 출력 JSON Schema를 정확히 지켜 다시 답하라."
    )


def _seconds(value: Any) -> float | None:
    """0보다 큰 초. 아니면 None."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


def timeout_for(settings: Mapping[str, Any] | None, role: str | None = None) -> float:
    """호출 제한 시간(초): `[agent] role_timeout_s.<역할>` → `[agent] timeout_s` → 기본값. 옛 키 `[claude] timeout_s`는
    `[agent] timeout_s`가 없거나 기본값 그대로일 때 쓴다(기본 설정에 늘 `[agent] timeout_s`가 있으므로)."""
    def table(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    agent = table((settings or {}).get("agent"))
    own = _seconds(table(agent.get("role_timeout_s")).get(role))
    if own is not None:
        return own
    common = _seconds(agent.get("timeout_s"))
    if common is None or common == DEFAULT_TIMEOUT_S:
        return _seconds(table((settings or {}).get("claude")).get("timeout_s")) or DEFAULT_TIMEOUT_S
    return common


# ---- 공개 함수 ----

def call(
    role: str,
    prompt: str,
    schema: dict[str, Any] | str | os.PathLike[str],
    model: str | None = None,
    add_dirs: list[str | os.PathLike[str]] | None = None,
    *,
    backend: Backend | str | None = None,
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
    """역할 하나로 에이전트를 불러 스키마를 통과한 출력 dict를 돌려준다.

    - `backend`: `Backend`나 그 이름. 없으면 설정 `[agent] backend`.
    - `schema`: JSON Schema dict 또는 스키마 파일 경로.
    - `add_dirs`: 에이전트가 읽을 수 있는 폴더(보통 작업 폴더 `_jianepd`).
    - `log_dir`: 호출 기록 폴더. 없으면 `add_dirs[0]/logs`, 그것도 없으면 기록하지 않는다.
    - `timeout`: 호출 하나의 제한 시간(초). 없으면 `timeout_for(settings, role)`.
    - `wait`/`clock`: 한도 대기·일시적 실패 뒤 쉬기용(테스트에서 바꿔 실제로 자지 않게 한다). `wait`에 `pause` 메서드가
      있으면 일시적 실패 뒤에는 그것을 부른다.
    - `on_wait(role, resets_at)`: 한도 대기를 시작할 때 한 번 부른다(`resets_at`은 epoch 초 또는 None).
    - `on_reads(paths)`: 답을 돌려주기 직전에, 그 답을 낸 호출이 연 파일(`Backend.read_files`, 모르면 None)로 한 번 부른다.
    - `on_call(role, info)`: 하위 프로세스 하나가 끝날 때마다 부른다. `info`는 `label`(backend 이름), `attempt`, `model`(시작
      이벤트의 실제 모델, 모르면 빈 글), `requested_model`, `elapsed_s`, `returncode`, `timed_out`, `unsupported_model`, `log`와
      `Backend.call_info`의 값.
    - 허용하지 않은 인증이면 `AgentAuthError`, 다시 해도 같은 실패면 `AgentPermanentError`(지원하지 않는
      모델이면 `AgentModelError`)를 내고 다시 부르지 않는다.
      시간 초과는 `TIMEOUT_RETRIES`번 다시 부르고, 그래도 넘기면 `AgentTimeout`을 낸다.
    """
    add_dirs = list(add_dirs or [])
    if not isinstance(schema, dict):
        schema = json.loads(Path(schema).read_text(encoding="utf-8"))
    if settings is None:
        settings = load_settings()
    if backend is None:
        backend = backend_for(settings)
    elif isinstance(backend, str):
        backend = get_backend(backend)
    if timeout is None:
        timeout = timeout_for(settings, role)
    system_prompt_file = Path(agents_dir) if agents_dir is not None else AGENTS_DIR
    system_prompt_file = system_prompt_file / f"{role}.md"
    if not system_prompt_file.is_file():
        raise AgentError(f"역할 지시문이 없다: {system_prompt_file}")
    if log_dir is None and add_dirs:
        log_dir = Path(add_dirs[0]) / "logs"

    exe = backend.executable(settings)
    backend.check_login(settings)
    cmd = exe + backend.args(system_prompt_file, schema, model, add_dirs, settings)
    try:
        return _call_loop(backend, cmd, role, prompt, schema, model, system_prompt_file, log_dir, timeout,
                          max_retries, wait, clock, on_wait, on_reads, on_call, settings)
    finally:
        backend.close(cmd)


def _call_loop(backend: Backend, cmd: list[str], role: str, prompt: str, schema: dict[str, Any], model: str | None,
               system_prompt_file: Path, log_dir: str | os.PathLike[str] | None, timeout: float, max_retries: int,
               wait: Callable[[float], None], clock: Callable[[], float],
               on_wait: Callable[[str, float | None], None] | None,
               on_reads: Callable[[set[str] | None], None] | None,
               on_call: Callable[[str, dict[str, Any]], None] | None,
               settings: Mapping[str, Any]) -> dict[str, Any]:
    """`call`의 본체: 쓸 수 있는 답이 나올 때까지 실행·한도 대기·재시도를 돈다."""
    pause = getattr(wait, "pause", wait)  # `wait`에 `pause`가 있으면 일시적 실패 뒤에는 그것으로 쉰다(한도 대기와 구별)
    env = backend.env(role, settings)
    extra = backend.call_info(role, settings)
    current_prompt = prompt
    attempt = timeouts = transient = 0
    problem = ""
    last_notified: tuple[bool, float | None] | None = None
    while True:
        log_path = next_log_path(Path(log_dir), role, backend.name) if log_dir is not None else None
        meta = {"role": role, "attempt": attempt + 1, "backend": backend.name, "model": model or "",
                **extra, "cmd": cmd}
        run = run_once(backend, cmd, backend.stdin(current_prompt, system_prompt_file), timeout, log_path, meta, env,
                       settings)
        if on_call is not None:
            on_call(role, {"label": backend.label, "attempt": attempt + 1, "model": run["model"],
                           "requested_model": model or "", "elapsed_s": run["elapsed_s"],
                           "returncode": run["returncode"], "timed_out": run["timed_out"], **extra,
                           "unsupported_model": backend.unsupported_model(run),
                           "log": str(log_path) if log_path is not None else ""})
        if run["auth_blocked"] is not None:
            raise AgentAuthError(f"{role}: {backend.auth_message(run['auth_blocked'])} (기록 {log_path})")
        if run["timed_out"]:
            timeouts += 1
            if timeouts > TIMEOUT_RETRIES or attempt >= max_retries:
                raise AgentTimeout(f"{role}: 호출 제한 시간 {timeout:.0f}초를 {timeouts}번 넘겼다 (기록 {log_path})")
            attempt += 1
            current_prompt = prompt
            continue

        limited, resets_at = backend.limit(run)
        if limited:
            now = clock()
            target = (resets_at + RESET_MARGIN_S if resets_at is not None and resets_at > now
                      else now + backend.probe_seconds)
            key = (True, resets_at)
            if on_wait is not None and key != last_notified:
                on_wait(role, resets_at)
            last_notified = key
            wait(max(0.0, target - now))
            continue  # 한도 대기는 재시도 횟수에 넣지 않는다

        problem = backend.failure(run)
        process_failed = bool(problem)
        kind = backend.failure_kind(run) if process_failed else ""
        if kind == PERMANENT:
            error = AgentModelError if backend.unsupported_model(run) else AgentPermanentError
            raise error(
                f"{role}: 다시 불러도 같은 실패라 다시 부르지 않았다. {problem} (기록 {log_path})")
        if not problem:
            try:
                data = backend.output(run, schema)
            except ValueError as exc:
                problem = f"잘못된 JSON: {exc}"
            else:
                errors = schema_errors(data, schema)
                if not errors and isinstance(data, dict):
                    if on_reads is not None:
                        on_reads(backend.read_files(run))
                    return data
                problem = "스키마 위반:\n" + "\n".join(errors or ["최상위가 객체가 아니다"])

        if attempt >= max_retries:
            raise AgentError(f"{role}: {attempt + 1}번 불렀지만 쓸 수 있는 결과가 없다. 마지막 문제: {problem}")
        attempt += 1
        if kind == TRANSIENT:
            pause(TRANSIENT_WAITS_S[min(transient, len(TRANSIENT_WAITS_S) - 1)])
            transient += 1
        # 호출 자체가 실패했으면 같은 프롬프트로, 출력이 틀렸으면 오류 내용을 붙여 다시 부른다.
        current_prompt = prompt if process_failed else retry_prompt(prompt, problem)

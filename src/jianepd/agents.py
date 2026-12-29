"""역할 호출: 역할 이름으로 지시문(`agents/<역할>.md`)과 출력 스키마(`schemas/<역할>.schema.json`)를
읽고 설정이 고른 backend(`[agent] backend`)로 `llm.call`을 부르는 얇은 층.

프롬프트 내용은 각 단계(stages/)가 만든다. 여기서는 사실 묶음을 프롬프트 글로 이어 붙이는
`compose_prompt`와 역할별 모델 선택(`model_for`)만 돕는다.

`run_or_reuse`는 입력(프롬프트·채운 지시문·스키마·backend·모델)이 지난번과 같으면 작업 폴더에 남긴 지난 답
(`{key, role, output}` JSON)을 다시 쓴다(설정 `[agent] reuse_same_input`, edit·sound 단계).

`run_parallel`·`wait_once`는 서로의 답을 보지 않는 묶음을 `PARALLEL_CALLS`개까지 동시에 부르고 한도 기다림 알림을
잠금으로 하나씩만 내게 한다(preview·speaker 묶음).

지시문의 자리표시는 두 가지다(`load_instructions`, `freeze`, `run`이 넘기는 지시문 파일 모두 채운 글).

- 조각 파일: `{{description_rules}}`는 `agents/_description.md`(설명 규칙) 내용으로 바꾼다.
- 값: 아이 이름 `{{child}}`와 조사가 붙은 꼴(`{{child가}}`·`{{child는}}`·`{{child를}}`·`{{child의}}`·`{{child와}}`·
  `{{child에게}}`·`{{child도}}`·`{{child야}}`), 설명 편지를 보내는 사람 `{{letter_from}}`·`{{letter_from가}}`는 설정
  (`[child] name`, `[publish] letter_from`)으로 채운다. 그래서 이름을 바꾸면 지시문 해시도 바뀐다.

지시문만 따로 둔 하위 역할(`SUB_ROLES`, 예: 작가의 날짜별 화면 글 `writer_screen`)은 `agents/<하위 역할>.md`를
지시문으로 쓰고, 출력 스키마·모델은 바탕 역할의 것을 쓴다(단계가 `schema`로 부분 스키마를 준다). 호출 기록·제한 시간
(`[agent] role_timeout_s`)·캐시 끄기는 하위 역할 이름으로 따로 본다.

`freeze()`는 실행을 시작할 때 지시문·스키마를 읽어 고정한다. 고정한 동안 `load_*`·`run`은 그 내용을 쓴다
(실행 중에 저장소 파일이 바뀌어도 옛 지시문과 새 지시문이 섞이지 않게).
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TypeVar

from . import claude, llm, profile
from .config import REPO_ROOT, load_settings

T = TypeVar("T")
R = TypeVar("R")
PARALLEL_CALLS = 3  # 서로의 답을 보지 않는 묶음(preview·speaker)을 동시에 부르는 수
ROLES = ("previewer", "pd", "writer", "editor", "sound", "speaker", "qa", "publisher")
# 지시문만 따로 둔 하위 역할 → 바탕 역할(스키마·모델을 바탕 역할에서 가져온다)
SUB_ROLES = {"writer_screen": "writer"}
AGENTS_DIR = REPO_ROOT / "agents"
SCHEMAS_DIR = REPO_ROOT / "schemas"
PREVIEW_ROLES = ("previewer",)  # 이미지가 많아 설정 models.preview 모델을 쓰는 역할
# 지시문 자리표시 → 공용 조각 파일(agents/ 안). 여러 역할이 같은 규칙을 한 곳에서 쓴다.
PARTIALS = {"description_rules": "_description.md"}
PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")
# 값 자리표시에 붙일 수 있는 조사. `{{child가}}`는 이름 조사(하늘이가, 보리가), `{{letter_from가}}`는 낱말 조사(삼촌이, 엄마 아빠가).
CHILD_JOSA = ("가", "는", "를", "의", "와", "에게", "도", "야")
LETTER_FROM_JOSA = ("가",)
# 이 프로세스에서 지원하지 않는다고 답한 (backend, 모델). 다음 호출부터는 부르지 않고 건너뛴다
_UNSUPPORTED: set[tuple[str, str | None]] = set()
CHILD_FALLBACK = "아이"  # 설정에 아이 이름이 없을 때(설치 인터뷰 전) 쓰는 말
LETTER_FROM_FALLBACK = "엄마 아빠"
VALUE_PLACEHOLDERS = ("child", *(f"child{j}" for j in CHILD_JOSA),
                      "letter_from", *(f"letter_from{j}" for j in LETTER_FROM_JOSA))


def _check(role: str) -> str:
    if role not in ROLES:
        raise ValueError(f"알 수 없는 역할: {role!r} (가능: {', '.join(ROLES)})")
    return role


def _check_any(role: str) -> str:
    """역할 또는 하위 역할(`SUB_ROLES`)."""
    return role if role in SUB_ROLES else _check(role)


def base_role(role: str) -> str:
    """하위 역할이면 바탕 역할, 아니면 그대로."""
    return SUB_ROLES.get(role) or _check(role)


def instructions_path(role: str) -> Path:
    return AGENTS_DIR / f"{_check_any(role)}.md"


def schema_path(role: str) -> Path:
    return SCHEMAS_DIR / f"{_check(role)}.schema.json"


@dataclass(frozen=True)
class Snapshot:
    """실행을 시작할 때 읽어 둔 지시문·스키마(실행 중에 파일이 바뀌어도 이것을 끝까지 쓴다).

    `agents_dir`는 지시문 사본 폴더다(`claude -p --system-prompt-file`이 파일을 읽으므로 사본을 준다).
    """

    instructions: Mapping[str, str]
    schemas: Mapping[str, str]  # 스키마 원문(JSON 글)
    agents_dir: Path
    digest: str


_FROZEN: Snapshot | None = None


def letter_from(settings: Mapping[str, Any] | None) -> str:
    """설명 편지를 보내는 사람(`[publish] letter_from`). 없으면 "엄마 아빠"."""
    publish = (settings or {}).get("publish") or {}
    value = publish.get("letter_from") if isinstance(publish, Mapping) else None
    return str(value or "").strip() or LETTER_FROM_FALLBACK


def placeholder_values(settings: Mapping[str, Any] | None) -> dict[str, str]:
    """값 자리표시 이름 → 채울 글. 아이 이름이 없으면 "아이"로 채운다."""
    name = profile.child_name(settings) or CHILD_FALLBACK
    sender = letter_from(settings)
    values = {"child": name, "letter_from": sender}
    values.update({f"child{j}": profile.name_josa(name, j) for j in CHILD_JOSA})
    values.update({f"letter_from{j}": profile.word_josa(sender, j) for j in LETTER_FROM_JOSA})
    return values


def render_instructions(text: str, settings: Mapping[str, Any] | None = None,
                        agents_dir: Path | None = None) -> str:
    """지시문의 자리표시를 채운다: 조각 파일(`PARTIALS`)은 그 파일 내용으로, 값(`VALUE_PLACEHOLDERS`)은 설정으로.

    `settings`를 안 주면 `load_settings()`를 쓴다. 조각 파일 안의 자리표시도 채운다. 모르는 자리표시는 오류다.
    """
    base = Path(agents_dir) if agents_dir is not None else AGENTS_DIR
    values = placeholder_values(settings if settings is not None else load_settings())

    def piece(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in values:
            return values[key]
        name = PARTIALS.get(key)
        if name is None:
            raise ValueError(f"알 수 없는 지시문 자리표시: {m.group(0)} "
                             f"(가능: {', '.join((*PARTIALS, *VALUE_PLACEHOLDERS))})")
        return PLACEHOLDER_RE.sub(piece, (base / name).read_text(encoding="utf-8").strip())

    return PLACEHOLDER_RE.sub(piece, text)


def read_instructions(role: str, settings: Mapping[str, Any] | None = None) -> str:
    """저장소 지시문을 읽어 자리표시를 채운 글."""
    return render_instructions(instructions_path(role).read_text(encoding="utf-8"), settings)


def read_sources(settings: Mapping[str, Any] | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """지금 저장소의 지시문(자리표시를 채운 것, 하위 역할 포함)·스키마 원문(역할 → 글)."""
    if settings is None:
        settings = load_settings()
    return ({r: read_instructions(r, settings) for r in (*ROLES, *SUB_ROLES)},
            {r: schema_path(r).read_text(encoding="utf-8") for r in ROLES})


_RENDERED_DIR: Path | None = None
_RENDER_LOCK = threading.Lock()


def rendered_dir(settings: Mapping[str, Any] | None = None) -> Path:
    """고정하지 않은 호출이 `--system-prompt-file`로 줄 지시문 사본 폴더(자리표시를 채운 지금 지시문을 쓴다).
    동시에 부른 호출이 쓰다 만 파일을 읽지 않게, 내용이 바뀐 파일만 임시 이름으로 쓴 뒤 바꿔 단다."""
    global _RENDERED_DIR
    if settings is None:
        settings = load_settings()
    with _RENDER_LOCK:
        if _RENDERED_DIR is None or not _RENDERED_DIR.is_dir():
            _RENDERED_DIR = Path(tempfile.mkdtemp(prefix="jianepd-agents-"))
        for role in (*ROLES, *SUB_ROLES):
            path, text = _RENDERED_DIR / f"{role}.md", read_instructions(role, settings)
            if path.is_file() and path.read_text(encoding="utf-8") == text:
                continue
            part = path.with_suffix(".part")
            part.write_text(text, encoding="utf-8")
            os.replace(part, path)
        return _RENDERED_DIR


def sources_digest(instructions: Mapping[str, str], schemas: Mapping[str, str]) -> str:
    """지시문·스키마 내용 해시(12자)."""
    h = hashlib.sha256()
    for role in ROLES:
        for kind, text in (("md", instructions[role]), ("schema", schemas[role])):
            h.update(f"{role}.{kind}\0".encode("utf-8"))
            h.update(text.encode("utf-8"))
            h.update(b"\0")
    for role in SUB_ROLES:  # 하위 역할 지시문(없는 고정본이면 건너뛴다)
        if role in instructions:
            h.update(f"{role}.md\0".encode("utf-8"))
            h.update(instructions[role].encode("utf-8"))
            h.update(b"\0")
    return h.hexdigest()[:12]


def content_hash(settings: Mapping[str, Any] | None = None) -> str:
    """지금 쓰는 지시문(설정으로 채운 글)·스키마의 내용 해시(고정돼 있으면 고정한 것)."""
    if _FROZEN is not None:
        return _FROZEN.digest
    return sources_digest(*read_sources(settings))


def freeze(copy_dir: str | os.PathLike[str] | None = None,
           settings: Mapping[str, Any] | None = None) -> Snapshot:
    """지시문(설정으로 채운 글)·스키마를 지금 읽어 고정한다. `copy_dir`를 주면 지시문 사본을 거기 쓰고 Claude 호출이
    그 사본을 쓴다. `settings`를 안 주면 `load_settings()`를 쓴다."""
    global _FROZEN
    instructions, schemas = read_sources(settings)
    agents_dir = AGENTS_DIR
    if copy_dir is not None:
        agents_dir = Path(copy_dir)
        agents_dir.mkdir(parents=True, exist_ok=True)
        for role, text in instructions.items():
            (agents_dir / f"{role}.md").write_text(text, encoding="utf-8")
    _FROZEN = Snapshot(instructions, schemas, agents_dir, sources_digest(instructions, schemas))
    return _FROZEN


def unfreeze() -> None:
    """고정을 푼다(다시 파일에서 읽는다)."""
    global _FROZEN
    _FROZEN = None


def frozen() -> Snapshot | None:
    return _FROZEN


def load_instructions(role: str, settings: Mapping[str, Any] | None = None) -> str:
    if _FROZEN is not None:
        return _FROZEN.instructions[_check_any(role)]
    return read_instructions(role, settings)


def role_digest(role: str, settings: Mapping[str, Any] | None = None) -> str:
    """역할 하나의 지시문(설정으로 채운 글)·스키마 내용 해시(12자, 고정돼 있으면 고정한 것). 저장해 둔 답을 다시 쓸지
    정할 때 쓴다. 아이 이름이 바뀌면 지시문 글이 바뀌므로 해시도 바뀐다."""
    _check(role)
    if _FROZEN is not None:
        md, schema = _FROZEN.instructions[role], _FROZEN.schemas[role]
    else:
        md, schema = read_instructions(role, settings), schema_path(role).read_text(encoding="utf-8")
    h = hashlib.sha256()
    for text in (md, schema):
        h.update(text.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:12]


def load_schema(role: str) -> dict[str, Any]:
    if _FROZEN is not None:
        return json.loads(_FROZEN.schemas[_check(role)])  # 매번 새 dict(호출 쪽이 고쳐도 고정본은 그대로)
    return json.loads(schema_path(role).read_text(encoding="utf-8"))


def role_models(settings: Mapping[str, Any] | None = None) -> dict[str, str]:
    """고른 backend의 표에 역할 이름 키로 따로 정한 모델(역할 → 모델). 없으면 빈 dict."""
    settings = settings if settings is not None else load_settings()
    found = {r: llm.model_setting(settings, r) for r in ROLES}
    return {r: m for r, m in found.items() if m}


def model_for(role: str, settings: Mapping[str, Any] | None = None) -> str | None:
    """역할의 모델: 고른 backend의 표(`[models.claude]`·`[models.codex]`)에 역할 이름 키가 있으면 그것, 없으면
    `base_model`(비면 CLI 기본 = None). backend 표가 없으면 `[models]`에서 같은 키를 읽는다."""
    settings = settings if settings is not None else load_settings()
    return llm.model_setting(settings, _check(role)) or base_model(role, settings)


def base_model(role: str, settings: Mapping[str, Any] | None = None) -> str | None:
    """역할 이름 키를 보지 않은 모델: 프리뷰어는 `preview`, 나머지는 `default`."""
    _check(role)
    return llm.model_setting(settings if settings is not None else load_settings(),
                             "preview" if role in PREVIEW_ROLES else "default")


def model_chain(model: str | None, role: str, settings: Mapping[str, Any]) -> list[str | None]:
    """차례로 불러 볼 모델: 고른 모델 → 설정 `default`(프리뷰어는 `preview`) → None(CLI 기본). 같은 것은 한 번만 넣는다."""
    return list(dict.fromkeys([model, base_model(role, settings), None])) if model else [None]


def compose_prompt(task: str, facts: Mapping[str, Any] | None = None) -> str:
    """할 일 한 줄 + 사실 묶음(`## 이름` 아래 JSON 또는 글)을 이어 붙인 프롬프트."""
    parts = [task.strip()]
    for name, value in (facts or {}).items():
        body = value if isinstance(value, str) else "```json\n" + json.dumps(value, ensure_ascii=False, indent=1) + "\n```"
        parts.append(f"## {name}\n{body}")
    return "\n\n".join(parts) + "\n"


def wait_once(kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """동시 호출용 인자: `on_wait`(한도 기다림 알림)를 잠금으로 감싸, 여러 호출이 함께 한도에 걸려도 알림이 한
    번에 하나씩만 나가게 한다. `on_wait`가 없으면 그대로 복사한다."""
    out = dict(kwargs)
    notify = out.get("on_wait")
    if notify:
        lock = threading.Lock()

        def on_wait(*args: Any) -> None:
            with lock:
                notify(*args)

        out["on_wait"] = on_wait
    return out


def run_parallel(fn: Callable[[T], R], items: Sequence[T], workers: int = PARALLEL_CALLS) -> list[tuple[T, R]]:
    """`items`마다 `fn`을 `workers`개까지 동시에 부르고 끝난 차례로 `(항목, 결과)`를 돌려준다(preview·speaker 묶음).
    하나가 예외를 내면 아직 시작하지 않은 것은 부르지 않고 그 예외를 낸다."""
    done: list[tuple[T, R]] = []
    if not items:
        return done
    with ThreadPoolExecutor(max(1, int(workers))) as pool:
        jobs = {pool.submit(fn, it): it for it in items}
        try:
            for job in as_completed(jobs):
                done.append((jobs[job], job.result()))
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return done


def reuse_enabled(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[agent] reuse_same_input`(없으면 true): 입력이 같으면 지난 답을 다시 쓸지."""
    return bool(((settings or {}).get("agent") or {}).get("reuse_same_input", True))


def answer_key(role: str, prompt: str, *, settings: Mapping[str, Any] | None = None,
               schema: Mapping[str, Any] | None = None, model: str | None = None) -> str:
    """지난 답을 다시 쓸지 가리는 열쇠: sha256(역할 + 프롬프트 + 지시문(설정으로 채운 글)·스키마 해시 + 부를 때 스키마 +
    backend 이름 + 모델). Claude와 Codex를 바꾸거나 아이 이름을 바꾸면 열쇠가 바뀐다."""
    settings = settings if settings is not None else load_settings()
    h = hashlib.sha256()
    used = schema if schema is not None else load_schema(role)
    for text in (role, prompt, role_digest(role, settings), json.dumps(used, ensure_ascii=False, sort_keys=True),
                 llm.backend_name(settings), model or ""):
        h.update(text.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def read_answer(path: str | os.PathLike[str], key: str) -> dict[str, Any] | None:
    """`path`(`{key, role, output}`)에 같은 열쇠의 답이 있으면 그 답, 없거나 못 읽거나 열쇠가 다르면 None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, Mapping) or data.get("key") != key or not isinstance(data.get("output"), dict):
        return None
    return data["output"]


def write_answer(path: str | os.PathLike[str], key: str, role: str, output: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"key": key, "role": role, "output": output}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


def run_or_reuse(
    role: str,
    prompt: str,
    answer_path: str | os.PathLike[str],
    *,
    call: Any = None,
    settings: dict[str, Any] | None = None,
    schema: Mapping[str, Any] | None = None,
    model: str | None = None,
    **kwargs: Any,
) -> tuple[dict[str, Any], bool]:
    """입력(프롬프트·지시문·스키마·backend·모델)이 지난번과 같으면 `answer_path`에 남긴 지난 답을, 아니면 불러서 받은 답을
    돌려준다(답, 다시 썼는지). 새로 받은 답은 열쇠와 함께 `answer_path`에 남긴다. 설정
    `[agent] reuse_same_input = false`면 늘 부른다. `call`은 `run`과 같은 꼴(테스트의 가짜 호출 등), 없으면 `run`."""
    _check(role)
    if settings is None:
        settings = load_settings()
    call = call or run
    key = answer_key(role, prompt, settings=settings, schema=schema,
                     model=model if model is not None else model_for(role, settings))
    if reuse_enabled(settings):
        saved = read_answer(answer_path, key)
        if saved is not None:
            return saved, True
    extra = {k: v for k, v in (("schema", schema), ("model", model)) if v is not None}
    output = call(role, prompt, settings=settings, **extra, **kwargs)
    write_answer(answer_path, key, role, output)
    return output, False


def run(
    role: str,
    prompt: str,
    *,
    add_dirs: list[str | os.PathLike[str]] | None = None,
    settings: dict[str, Any] | None = None,
    model: str | None = None,
    schema: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """역할 하나를 설정이 고른 backend(`[agent] backend`)로 불러 스키마를 통과한 출력을 돌려준다. 나머지 인자
    (`on_wait`, `wait`, `log_dir` 등)는 `llm.call`에 그대로 넘긴다.

    `schema`를 주면 역할 스키마 대신 그것으로 부르고 검증한다(후속 호출이 고칠 칸만 받는 부분 스키마 등. `$defs` 참조를
    쓰면 `$defs`도 함께 넣는다). 없으면 역할 스키마(`load_schema(role)`).
    하위 역할(`SUB_ROLES`)은 자기 지시문으로 부르고 스키마·모델은 바탕 역할의 것을 쓴다.
    지원하지 않는 모델이라 실패하면(`llm.AgentModelError`, Codex) `model_chain`의 다음 모델로 바꿔 부른다."""
    base = base_role(role)
    if settings is None:
        settings = load_settings()
    backend = llm.backend_for(settings)
    if backend is claude.BACKEND:
        call = claude.call  # Claude는 옛 호출 함수로 부른다(`llm.call`에 backend를 Claude로 준 것과 같다)
    else:
        call = functools.partial(llm.call, backend=backend)
    chain = model_chain(model if model is not None else model_for(base, settings), base, settings)
    models = [m for m in chain if (backend.name, m) not in _UNSUPPORTED] or chain[-1:]
    while True:
        current = models.pop(0)
        try:
            return call(
                role,
                prompt,
                json.loads(json.dumps(schema)) if schema is not None else load_schema(base),
                model=current,
                add_dirs=add_dirs,
                settings=settings,
                agents_dir=_FROZEN.agents_dir if _FROZEN is not None else rendered_dir(settings),
                **kwargs,
            )
        except llm.AgentModelError:
            _UNSUPPORTED.add((backend.name, current))
            if not models:
                raise

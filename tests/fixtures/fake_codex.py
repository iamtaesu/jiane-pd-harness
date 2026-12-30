"""테스트용 가짜 `codex exec`.

진짜 Codex CLI처럼 한 줄에 JSON 이벤트 하나(thread.started → turn.started → item.completed(agent_message) →
turn.completed, 실패하면 error → turn.failed)를 표준 출력에 내고, 마지막 답 글을 `-o` 파일에 쓴다.
진짜 `codex`는 부르지 않는다.

- 응답 폴더: 환경 변수 `JIANEPD_FAKE_CODEX_DIR`.
- 역할: `--output-schema` 파일 이름(`<역할>.schema.json` → `<역할>`). 프롬프트 앞의 지시문 글은 보지 않는다.
- 역할별 호출 횟수를 `<응답 폴더>/.calls/<역할>.count`에 세고, n번째 호출은
  `<역할>.<n>.json`이 있으면 그것, 없으면 `<역할>.json`을 응답으로 쓴다.
- 응답 파일이 `{"_fake": {...}}` 꼴이면 지시로 읽는다:
    output        답 JSON. 진짜처럼 엄격한 스키마 꼴로 바꿔 낸다(빠진 속성은 null, 키가 자유로운 객체는 키·값 목록)
    text          마지막 agent_message의 글(output 대신 그대로 낸다. JSON이 아닌 답 흉내 등)
    preamble      답 앞에 내는 중간 안내 글 목록(각각 agent_message)
    commands      답 앞에 내는 명령 실행 항목의 명령 글 목록(command_execution)
    error         오류 글. error와 turn.failed 이벤트를 내고 답은 내지 않는다(종료 코드 기본 1)
    no_last_file  true면 `-o` 파일을 쓰지 않는다
    exit_code     종료 코드(기본 0, error면 1)
    sleep_s       출력 전에 잘 초(제한 시간 시험용)
    stderr        표준 오류에 쓸 글
  그 밖의 JSON은 통째로 `output`으로 본다.
- 받은 인자·표준 입력·스키마 파일 내용과 인증 관련 환경 변수(`WATCH_ENV`로 시작하는 이름)를 `<응답 폴더>/.calls/<역할>.<n>.json`에 남긴다.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

DIR_ENV = "JIANEPD_FAKE_CODEX_DIR"
SCHEMA_SUFFIX = ".schema.json"
LOGIN_ENV = "JIANEPD_FAKE_CODEX_LOGIN"
WATCH_ENV = ("OPENAI_", "CODEX_")


def _arg(argv: list[str], name: str) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _variants(node, root, seen=()) -> list[dict]:
    if not isinstance(node, dict):
        return []
    out = []
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/") and ref not in seen:
        out += _variants((root.get("$defs") or {}).get(ref[len("#/$defs/"):]), root, seen + (ref,))
    for sub in node.get("anyOf") or []:
        out += _variants(sub, root, seen)
    out.append(node)
    return out


def to_strict(data, node, root):
    """답을 엄격한 스키마 꼴로 바꾼다: 빠진 속성은 null로 채우고, 목록 자리에 온 객체는 키·값 목록으로."""
    variants = _variants(node, root)
    if isinstance(data, dict):
        obj = next((v for v in variants if isinstance(v.get("properties"), dict)), None)
        if obj is not None:
            out = {k: to_strict(v, obj["properties"].get(k), root) for k, v in data.items()}
            for name in obj["properties"]:
                out.setdefault(name, None)
            return out
        arr = next((v for v in variants if isinstance(v.get("items"), dict)), None)
        if arr is not None:
            value = (arr["items"].get("properties") or {}).get("value")
            return [{"key": k, "value": to_strict(v, value, root)} for k, v in data.items()]
        return data
    if isinstance(data, list):
        arr = next((v for v in variants if isinstance(v.get("items"), dict)), None)
        return [to_strict(x, arr["items"], root) for x in data] if arr is not None else data
    return data


def _count(calls: Path, role: str) -> int:
    """이 역할을 몇 번째 부르는지 센다. 동시에 불려도 번호가 겹치지 않게 잠근다(5초 넘게 남은 잠금은 무시)."""
    lock = calls / f"{role}.lock"
    limit = time.monotonic() + 5
    while time.monotonic() < limit:
        try:
            lock.mkdir()
            break
        except OSError:
            time.sleep(0.01)
    try:
        counter = calls / f"{role}.count"
        n = int(counter.read_text(encoding="utf-8")) + 1 if counter.exists() else 1
        counter.write_text(str(n), encoding="utf-8")
        return n
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    if argv[:2] == ["login", "status"]:
        print(os.environ.get(LOGIN_ENV, "Logged in using ChatGPT"))
        return 0
    prompt = sys.stdin.read()
    folder = Path(os.environ[DIR_ENV])
    schema_file = _arg(argv, "--output-schema") or f"unknown{SCHEMA_SUFFIX}"
    name = Path(schema_file).name
    role = name[: -len(SCHEMA_SUFFIX)] if name.endswith(SCHEMA_SUFFIX) else Path(name).stem
    try:
        schema = json.loads(Path(schema_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        schema = None
    calls = folder / ".calls"
    calls.mkdir(parents=True, exist_ok=True)
    n = _count(calls, role)
    (calls / f"{role}.{n}.json").write_text(
        json.dumps({"argv": argv, "stdin": prompt, "schema": schema,
                    "env": {k: v for k, v in os.environ.items() if k.upper().startswith(WATCH_ENV)}},
                   ensure_ascii=False, indent=2), encoding="utf-8"
    )

    path = folder / f"{role}.{n}.json"
    if not path.exists():
        path = folder / f"{role}.json"
    if not path.exists():
        sys.stderr.write(f"fake_codex: 응답 파일 없음: {path}\n")
        return 2
    data = json.loads(path.read_text(encoding="utf-8"))
    spec = data["_fake"] if isinstance(data, dict) and "_fake" in data else {"output": data}

    if spec.get("sleep_s"):
        time.sleep(float(spec["sleep_s"]))
    _emit({"type": "thread.started", "thread_id": f"fake-{role}-{n}"})
    _emit({"type": "turn.started"})
    item_no = 0
    for text in spec.get("preamble") or []:
        _emit({"type": "item.completed", "item": {"id": f"item_{item_no}", "type": "agent_message", "text": text}})
        item_no += 1
    for command in spec.get("commands") or []:
        item = {"id": f"item_{item_no}", "type": "command_execution", "command": command,
                "aggregated_output": "", "exit_code": None, "status": "in_progress"}
        _emit({"type": "item.started", "item": item})
        _emit({"type": "item.completed", "item": {**item, "exit_code": 0, "status": "completed"}})
        item_no += 1

    error = spec.get("error")
    if error:
        _emit({"type": "error", "message": str(error)})
        _emit({"type": "turn.failed", "error": {"message": str(error)}})
    else:
        text = spec.get("text")
        if text is None:
            answer = spec.get("output")
            if isinstance(schema, dict):
                answer = to_strict(answer, schema, schema)
            text = json.dumps(answer, ensure_ascii=False)
        _emit({"type": "item.completed", "item": {"id": f"item_{item_no}", "type": "agent_message", "text": text}})
        _emit({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 0,
                                                   "output_tokens": 5, "reasoning_output_tokens": 0}})
        last = _arg(argv, "-o")
        if last and not spec.get("no_last_file"):
            Path(last).write_text(text, encoding="utf-8")
    if spec.get("stderr"):
        sys.stderr.write(str(spec["stderr"]) + "\n")
    return int(spec.get("exit_code", 1 if error else 0))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""테스트용 가짜 `claude -p`.

진짜 Claude Code처럼 stream-json 줄(system init → assistant → [rate_limit_event] → result)을
표준 출력에 낸다. 진짜 `claude`는 부르지 않는다.

- 응답 폴더: 환경 변수 `JIANEPD_FAKE_CLAUDE_DIR`.
- 역할: `--system-prompt-file`의 파일 이름(`agents/<역할>.md` → `<역할>`).
- 역할별 호출 횟수를 `<응답 폴더>/.calls/<역할>.count`에 세고, n번째 호출은
  `<역할>.<n>.json`이 있으면 그것, 없으면 `<역할>.json`을 응답으로 쓴다.
- 응답 파일이 `{"_fake": {...}}` 꼴이면 지시로 읽는다:
    structured_output  출력 JSON(생략 가능)
    result_text        result 메시지의 텍스트(structured_output이 없을 때 JSON 텍스트 등)
    rate_limit         rate_limit_info 객체(그대로 rate_limit_event로 낸다)
    is_error           true면 오류 result(한도 초과 흉내 등)
    exit_code          종료 코드(기본 0, is_error면 1)
    sleep_s            출력 전에 잘 초(제한 시간 시험용)
    stderr             표준 오류에 쓸 글
    reads              Read로 연 것처럼 낼 파일 목록(없으면 프롬프트에 적힌 .jpg를 모두 연 것으로 낸다)
    api_key_source     시작 이벤트의 apiKeySource(기본 "none" = 구독 로그인)
    init_model         시작 이벤트의 model(기본 --model 값, 없으면 "claude-fake")
  그 밖의 JSON은 통째로 `structured_output`으로 낸다.
- 받은 인자와 표준 입력, 인증·캐시 관련 환경 변수(`WATCH_ENV`로 시작하는 이름)를
  `<응답 폴더>/.calls/<역할>.<n>.json`에 남긴다.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

DIR_ENV = "JIANEPD_FAKE_CLAUDE_DIR"
WATCH_ENV = ("ANTHROPIC_", "CLAUDE_CODE_", "DISABLE_PROMPT_CACHING", "JIANEPD_TEST_")


def _arg(argv: list[str], name: str) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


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
    prompt = sys.stdin.read()
    folder = Path(os.environ[DIR_ENV])
    spf = _arg(argv, "--system-prompt-file") or "unknown.md"
    role = Path(spf).stem
    calls = folder / ".calls"
    calls.mkdir(parents=True, exist_ok=True)
    n = _count(calls, role)
    (calls / f"{role}.{n}.json").write_text(
        json.dumps({"argv": argv, "stdin": prompt,
                    "env": {k: v for k, v in os.environ.items() if k.upper().startswith(WATCH_ENV)}},
                   ensure_ascii=False, indent=2), encoding="utf-8"
    )

    path = folder / f"{role}.{n}.json"
    if not path.exists():
        path = folder / f"{role}.json"
    if not path.exists():
        sys.stderr.write(f"fake_claude: 응답 파일 없음: {path}\n")
        return 2
    data = json.loads(path.read_text(encoding="utf-8"))
    spec = data["_fake"] if isinstance(data, dict) and "_fake" in data else {"structured_output": data}

    if spec.get("sleep_s"):
        time.sleep(float(spec["sleep_s"]))
    session = f"fake-{role}-{n}"
    model = _arg(argv, "--model") or "claude-fake"
    _emit({"type": "system", "subtype": "init", "session_id": session, "model": spec.get("init_model") or model,
           "tools": ["Read"], "apiKeySource": spec.get("api_key_source", "none")})
    is_error = bool(spec.get("is_error"))
    structured = spec.get("structured_output")
    text = spec.get("result_text")
    if text is None:
        text = "" if structured is not None else "OK"
    _emit({
        "type": "assistant",
        "session_id": session,
        "message": {"model": model, "role": "assistant", "content": [{"type": "text", "text": text}],
                    "usage": {"input_tokens": 10, "output_tokens": 5}},
    })
    reads = spec.get("reads")
    if reads is None:
        reads = [json.loads(f'"{p}"') for p in dict.fromkeys(re.findall(r'"([^"\n]+\.jpg)"', prompt))]
        folder = re.search(r"^시트 폴더: (.+)$", prompt, re.M)  # 작가 프롬프트: 상대 경로는 이 폴더를 붙여 연다
        if folder:
            reads = [p if os.path.isabs(p) else os.path.join(folder.group(1).strip(), p) for p in reads]
    for i, p in enumerate(reads):
        _emit({"type": "assistant", "session_id": session, "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": f"r{i}", "name": "Read", "input": {"file_path": p}}]}})
    if spec.get("rate_limit") is not None:
        _emit({"type": "rate_limit_event", "rate_limit_info": spec["rate_limit"], "session_id": session})
    result = {
        "type": "result",
        "subtype": "error_during_execution" if is_error else "success",
        "is_error": is_error,
        "duration_ms": 1,
        "num_turns": 1,
        "result": text,
        "session_id": session,
        "total_cost_usd": 0.0,
    }
    if structured is not None and not is_error:
        result["structured_output"] = structured
    _emit(result)
    if spec.get("stderr"):
        sys.stderr.write(str(spec["stderr"]) + "\n")
    return int(spec.get("exit_code", 1 if is_error else 0))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

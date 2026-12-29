"""세션 창에 단계 진행을 알리는 감시 스크립트(jiane-video 스킬이 Monitor로 띄운다).

`<폴더>/_jianepd/logs/run.log`에서 단계 시작·끝·실패·한도 대기·make 시작/끝 줄만 골라 사람이 읽는 말로 한 줄씩
stdout에 낸다(Monitor가 한 줄을 대화 알림 하나로 보낸다). 예: "✅ 23:10 5/12 장면 판정(프리뷰어) 끝 · 4분 39초 걸림".
단계 번호의 순번과 분모는 이번 실행이 도는 단계 목록(`status --json`의 `stages`, 업로드를 끄면 11단계)으로 센다.
감시를 시작할 때 한 번 읽어 정하고, 읽지 못하면 12단계 목록을 쓴다.
이어진 "이미 끝남" 줄은 한 줄로 모은다. 60초마다 `jiane-pd status --json`으로 상태를 보고
done·failed·stopped·crashed·not_started면 마지막 줄을 내고 끝낸다(로그 없이 프로세스가 죽어도 알린다).

읽은 줄 번호는 `_jianepd/logs/.session_watch_pos`에 남긴다. Monitor는 30분이면 끝나므로 다시 띄울 때 `--resume`을
붙이면 그 사이 쌓인 줄부터 이어 낸다. `--resume` 없이 띄우면 이번 실행의 시작 줄("make 시작")부터 낸다(새 start
직후·새 세션). 감시를 켜기 전에 이미 찍힌 건너뜀·시작 줄도 빠뜨리지 않는다.

사용: python3 watch_log.py "<폴더>" [--resume]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
POLL_S = 5
STATUS_EVERY_S = 60
END_STATES = {"done", "failed", "stopped", "crashed", "not_started"}
STAGES = ["ingest", "proxy", "signals", "sensitive", "preview", "plan", "story",
          "edit", "sound", "render", "qa", "publish"]
run_stages = list(STAGES)  # 이번 실행이 도는 단계(번호의 기준). main이 status로 정한다.
LABELS = {  # 사람이 읽는 단계 이름(누가 하는지)
    "ingest": "원본 읽기", "proxy": "분석용 사본 만들기", "signals": "소리 분석·받아쓰기",
    "sensitive": "민감 장면 검출", "preview": "장면 판정(프리뷰어)", "plan": "구성 계획(PD)",
    "story": "대본·자막 쓰기(작가)", "edit": "컷 편집(편집자)", "sound": "음악·소리(음향감독)",
    "render": "영상 렌더", "qa": "검수(검수자)", "publish": "유튜브 업로드(퍼블리셔)",
}
LINE = re.compile(r"^(\S+)T(\d\d:\d\d):\d\d\S* \[([^\]]+)\] (.*)$")


def status(folder: str) -> dict | None:
    try:
        out = subprocess.run(["uv", "run", "--quiet", "jiane-pd", "status", folder, "--json"],
                             cwd=REPO, capture_output=True, text=True, timeout=60)
        return json.loads(out.stdout)
    except Exception:
        return None


def duration(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s}초"
    if s < 3600:
        return f"{s // 60}분 {s % 60}초" if s % 60 else f"{s // 60}분"
    return f"{s // 3600}시간 {s % 3600 // 60}분"


def stages_of(st: dict | None) -> list[str]:
    """`status --json`의 `stages`. 읽지 못했거나 목록이 아니면 12단계 목록."""
    got = st.get("stages") if isinstance(st, dict) else None
    if isinstance(got, list) and got and all(isinstance(s, str) for s in got):
        return list(got)
    return list(STAGES)


def use_stages(st: dict | None) -> list[str]:
    """단계 번호의 기준을 `st`(status 결과)로 정한다."""
    run_stages[:] = stages_of(st)
    return run_stages


def step(stage: str) -> str:
    n = f"{run_stages.index(stage) + 1}/{len(run_stages)} " if stage in run_stages else ""
    return f"{n}{LABELS.get(stage, stage)}"


def describe(line: str) -> tuple[str, str] | None:
    """로그 한 줄을 `(종류, 알림 글)`로. 알릴 줄이 아니면 None. 종류 skip은 모아서 한 줄로 낸다."""
    m = LINE.match(line)
    if not m:
        return None
    _, hhmm, stage, msg = m.groups()
    if msg.startswith("make 시작"):
        return "start", f"🎬 {hhmm} 영상 만들기를 시작했어요"
    if msg.startswith("make 끝"):
        k = re.search(r"실행 (\d+)개, 건너뜀 (\d+)개", msg)
        tail = f" (새로 한 단계 {k.group(1)}개, 건너뛴 단계 {k.group(2)}개)" if k else ""
        return "end", f"🏁 {hhmm} 모든 단계가 끝났어요{tail}"
    if msg.startswith("모든 단계가 이미 끝나"):
        return "end", f"🏁 {hhmm} 바뀐 입력이 없어 다시 만들지 않았어요"
    if msg.startswith("이미 끝남"):
        return "skip", step(stage)
    if msg == "시작":
        return "stage", f"▶ {hhmm} {step(stage)} 시작"
    k = re.match(r"끝 \(([\d.]+)초\)", msg)
    if k:
        return "stage", f"✅ {hhmm} {step(stage)} 끝 · {duration(float(k.group(1)))} 걸림"
    if msg.startswith("실패:"):
        return "stage", f"❌ {hhmm} {step(stage)} 실패 — {msg[3:].strip()}"
    if msg.startswith("사용 한도 대기"):
        k = re.search(r"재개 예정 \S*T(\d\d:\d\d)", msg)
        when = f" {k.group(1)}에 이어서 해요" if k else " 풀리면 이어서 해요"
        return "stage", f"⏸ {hhmm} {step(stage)} — Claude 사용 한도에 걸려{when}"
    return None


def render(lines: list[str]) -> list[str]:
    """알릴 줄들을 알림 글로. 이어진 건너뜀은 한 줄로 모은다."""
    out: list[str] = []
    skipped: list[str] = []
    for line in lines:
        item = describe(line)
        if item is None:
            continue
        kind, text = item
        if kind == "skip":
            skipped.append(text)
            continue
        if skipped:
            out.append("⏭ 이미 끝난 단계는 건너뛰었어요: " + ", ".join(skipped))
            skipped = []
        out.append(text)
    if skipped:
        out.append("⏭ 이미 끝난 단계는 건너뛰었어요: " + ", ".join(skipped))
    return out


def final_line(st: dict) -> str:
    state = st.get("state")
    if state == "done":
        r = st.get("result") or {}
        parts = [r.get("title") or "", r.get("duration") or "", r.get("url") or r.get("final") or ""]
        return "🎉 완성됐어요! " + " · ".join(p for p in parts if p)
    err = st.get("last_error") or {}
    if isinstance(err, dict):
        where = step(err["stage"]) + " 단계에서 " if err.get("stage") else ""
        err = where + str(err.get("message") or err.get("error") or "")
    return f"⚠️ 영상 만들기가 멈췄어요({st.get('label', state)}): {err or '오류 정보 없음'} · 로그 {st.get('log', '')}"


def main() -> int:
    folder = sys.argv[1]
    resume = "--resume" in sys.argv[2:]
    use_stages(status(folder))  # 단계 번호의 기준은 시작할 때 한 번 정한다
    log = Path(folder) / "_jianepd" / "logs" / "run.log"
    pos_file = log.parent / ".session_watch_pos"

    def run_start() -> int:
        """마지막 "make 시작" 줄의 앞 줄 번호(없으면 로그 끝)."""
        if not log.exists():
            return 0
        with open(log, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        for i in range(len(lines) - 1, -1, -1):
            if "] make 시작:" in lines[i]:
                return i
        return len(lines)

    def count() -> int:
        if not log.exists():
            return 0
        with open(log, encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)

    pos = int(pos_file.read_text()) if resume and pos_file.exists() else run_start()
    if pos > count():  # 로그가 새로 만들어졌으면 처음부터
        pos = 0
    pos_file.parent.mkdir(parents=True, exist_ok=True)
    pos_file.write_text(str(pos))

    last_status = 0.0
    while True:
        if log.exists():
            with open(log, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            for text in render(lines[pos:]):
                print(text, flush=True)
            pos = len(lines)
            pos_file.write_text(str(pos))
        if time.time() - last_status >= STATUS_EVERY_S:
            last_status = time.time()
            st = status(folder)
            if st and st.get("state") in END_STATES:
                time.sleep(1)  # 마지막 로그 줄이 늦게 써질 수 있어 한 번 더 읽는다
                if log.exists():
                    with open(log, encoding="utf-8", errors="replace") as f:
                        for text in render(f.read().splitlines()[pos:]):
                            print(text, flush=True)
                print(final_line(st), flush=True)
                pos_file.unlink(missing_ok=True)
                return 0
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main())

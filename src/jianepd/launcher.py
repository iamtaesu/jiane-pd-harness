"""`make`를 대화·터미널과 분리된 독립 프로세스로 띄우고(start), 상태를 보고(status), 끝낸다(stop).

- start: `python -m jianepd.cli make <폴더> --upload|--no-upload [--from 단계]`를 독립 프로세스로 띄우고 바로 돌아온다.
  Windows는 `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB`(breakaway가 거부되면
  그 플래그 없이 다시), 그 밖은 새 세션. 표준 입출력은 `_jianepd/logs/run.out`(이어 쓰기)으로 돌린다.
  같은 폴더에 살아 있는 실행(`state.json`의 `status=running`과 `pid` 생존)이 있으면 새로 띄우지 않는다.
- 띄운 직후 `state.json`에 `status=running`, `pid`·`launcher_pid`(띄운 프로세스 ID)를 먼저 적는다. 자식
  `make`가 시작하면 `pid`를 자기 프로세스 ID로 덮어쓴다(Windows 가상 환경의 python.exe는 진짜 인터프리터를
  자식으로 띄우는 런처일 수 있어 둘이 다를 수 있다).
- stop: `pid`·`launcher_pid`를 프로세스 트리째 끝내고 `status=stopped`로 적는다. 끝난 단계 기록은 그대로라
  다음 start가 이어 간다.
- 커밋된 코드로 고정: 저장소가 git 작업 폴더이면 `git archive HEAD`(`music/` 제외)를 설정 폴더 아래
  `runs/<짧은 해시>/`에 풀고(이미 있으면 덮어쓴다) 그 사본의 `src`를 `PYTHONPATH` 맨 앞에 둬 `make`를 띄운다.
  패키지는 자기 파일 위치로 지시문·스키마·설정·글꼴·스티커를 찾으므로 사본의 것을 쓴다. 사본에는 `.git`이 없어
  커밋 해시는 환경 변수 `JIANEPD_CODE_COMMIT`로 넘긴다. 미커밋 변경은 안내만 한다. `--working-tree`이거나 git
  저장소가 아니면 작업 폴더의 코드로 띄운다. 사본은 `runs/` 아래 5개까지 두고 오래된 것부터 지운다(실행 중인 작업이
  쓰는 것은 사본 안 `.jianepd-users`에 적힌 프로세스가 살아 있는지로 보고 남긴다).
- 테스트: 환경 변수 `JIANEPD_FAKE_MAKE_SECONDS`가 있으면 `make` 대신 그 시간 동안 단계를 차례로 끝냈다고
  적는 가짜 실행(`python -m jianepd.launcher fake-make <폴더> <초>`)을 띄운다.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from . import notify
from .config import REPO_ROOT, app_dir, timezone_of
from .workspace import STAGES, Workspace

FAKE_ENV = "JIANEPD_FAKE_MAKE_SECONDS"
CODE_COMMIT_ENV = "JIANEPD_CODE_COMMIT"
RUN_OUT = "run.out"
RUNS_DIR_NAME = "runs"
KEEP_SNAPSHOTS = 5
USERS_FILE = ".jianepd-users"

# Windows 프로세스 생성 플래그
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

STATE_LABELS = {
    "not_started": "시작 전",
    "running": "실행 중",
    "waiting": "사용 한도 대기 중",
    "done": "완료",
    "failed": "실패",
    "stopped": "중지됨",
    "crashed": "비정상 종료(프로세스 없음)",
}


# ---- 시각 ----
def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


# ---- 프로세스 ----
def pid_alive(pid: Any) -> bool:
    """프로세스 ID가 살아 있는지."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # 권한 없음 = 있기는 하다
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    # 이 프로세스가 띄운 자식이 끝났으면 거둬 들인다. 안 거두면 좀비로 남아 os.kill(pid, 0)이 성공해
    # 살아 있는 것처럼 보인다(Mac·Linux에서 start와 stop을 한 프로세스에서 부를 때, 예: 테스트).
    try:
        done_pid, _ = os.waitpid(pid, os.WNOHANG)
        if done_pid == pid:
            return False
    except ChildProcessError:  # 내 자식이 아님(보통): 아래 신호 검사로 본다
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_tree(pid: int) -> None:
    """프로세스와 그 자식들(ffmpeg·claude 등)을 끝낸다."""
    if not pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True)
        return
    import signal

    try:
        os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass


# ---- state.json ----
def read_state(ws: Workspace) -> dict[str, Any]:
    """state.json 읽기(다른 프로세스가 쓰는 중이라 잠깐 실패하면 다시 읽는다)."""
    for attempt in range(10):
        try:
            return ws.load_state()
        except (OSError, json.JSONDecodeError):
            if attempt == 9:
                raise
            time.sleep(0.05)
    return {"stages": {}}


def update_state(ws: Workspace, **fields: Any) -> dict[str, Any]:
    for attempt in range(10):
        try:
            return ws.update_state(**fields)
        except (OSError, json.JSONDecodeError):
            if attempt == 9:
                raise
            time.sleep(0.05)
    return {}


def live_pids(state: dict[str, Any]) -> list[int]:
    """state에 적힌 실행 프로세스(`pid`, `launcher_pid`) 중 살아 있는 것."""
    out: list[int] = []
    for key in ("pid", "launcher_pid"):
        p = state.get(key)
        if p and pid_alive(p) and int(p) not in out:
            out.append(int(p))
    return out


def is_running(state: dict[str, Any]) -> bool:
    return state.get("status") == "running" and bool(live_pids(state))


def busy_message(ws: Workspace) -> str | None:
    """이 폴더에서 영상을 만드는 중이면 고치기를 막는 안내, 아니면 None. 도는 렌더는 시작할 때 읽은 편집 목록으로
    끝까지 가고 끝나면 render를 끝남으로 적으므로, 그 사이에 고친 것은 영상에 들어가지 않은 채 끝난 것이 된다."""
    state = read_state(ws)
    if not is_running(state):
        return None
    stage = state.get("current_stage") or "준비"
    return (f"지금 이 영상을 만드는 중이라 고칠 수 없습니다(현재 단계 {stage}). 지금 고치면 이번 영상에 들어가지 "
            "않습니다. 끝난 뒤에 고치거나 `jiane-pd stop`으로 멈추고 고치세요. 아무것도 바꾸지 않았습니다.")


# ---- 실행할 코드(커밋 사본 / 작업 폴더) ----
@dataclass
class CodeChoice:
    """`make`를 띄울 코드. `root`가 None이면 작업 폴더의 코드(지금 import된 패키지)."""
    root: Path | None = None
    commit: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def src(self) -> Path | None:
        return self.root / "src" if self.root else None


def _git(repo: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def runs_dir() -> Path | None:
    base = app_dir()
    return base / RUNS_DIR_NAME if base else None


def _extract_head(repo: Path, dest: Path) -> None:
    """`git archive HEAD`를 `dest`에 푼다. 있던 파일은 덮어쓴다. `music/`은 `setup`만 쓰고 커서 뺀다."""
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(["git", "-C", str(repo), "archive", "--format=tar", "HEAD", "--", ".",
                             ":(exclude)music"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert proc.stdout is not None
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            tar.extractall(dest, filter="data")
        # tarfile은 끝 표시에서 읽기를 멈춘다. git이 뒤에 붙이는 채움 블록을 마저 읽지 않으면 파이프가 닫혀
        # git archive가 실패로 끝난다(저장소 크기에 따라 나타남).
        while proc.stdout.read(1 << 16):
            pass
    finally:
        if proc.stdout:
            proc.stdout.close()
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        code = proc.wait(timeout=60)
    if code != 0:
        raise OSError(f"git archive 실패: {err.strip()}")


def _snapshot_users(snap: Path) -> list[int]:
    try:
        text = (snap / USERS_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    return [int(t) for t in text.split() if t.strip().isdigit()]


def add_snapshot_user(snap: Path, pid: int) -> None:
    """사본을 쓰는 실행 프로세스를 적는다(정리할 때 살아 있으면 남긴다)."""
    live = [p for p in _snapshot_users(snap) if pid_alive(p)]
    if pid not in live:
        live.append(int(pid))
    try:
        (snap / USERS_FILE).write_text("\n".join(map(str, live)) + "\n", encoding="utf-8")
    except OSError:
        pass


def prune_snapshots(base: Path, keep: int = KEEP_SNAPSHOTS, protect: Sequence[Path] = ()) -> list[Path]:
    """`base` 아래 사본이 `keep`개를 넘으면 오래된 것(마지막으로 쓴 시각)부터 지운다.
    실행 중인 작업이 쓰는 것과 `protect`는 남긴다. 지운 경로 목록."""
    try:
        snaps = [p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return []
    keep_set = {p.resolve() for p in protect}
    snaps.sort(key=lambda p: p.stat().st_mtime)
    removed: list[Path] = []
    excess = len(snaps) - keep
    for snap in snaps:
        if excess <= 0:
            break
        if snap.resolve() in keep_set or any(pid_alive(p) for p in _snapshot_users(snap)):
            continue
        shutil.rmtree(snap, ignore_errors=True)
        if not snap.exists():
            removed.append(snap)
            excess -= 1
    return removed


def prepare_code(working_tree: bool = False, repo: Path | None = None,
                 base: Path | None = None) -> CodeChoice:
    """start가 띄울 코드를 정한다. 저장소가 git 작업 폴더이면 HEAD 사본을 `base`(기본: 설정 폴더/runs)에 푼다."""
    repo = Path(repo or REPO_ROOT)
    if working_tree:
        return CodeChoice(notes=["작업 폴더의 코드로 실행합니다(--working-tree)."])
    base = base or runs_dir()
    commit = (_git(repo, "rev-parse", "--short", "HEAD") or "").strip()
    prefix = (_git(repo, "rev-parse", "--show-prefix") or "").strip()
    if not commit:
        return CodeChoice(notes=["경고: git이 없거나 커밋된 저장소가 아니어서 작업 폴더의 코드로 실행합니다."])
    if base is None:
        return CodeChoice(notes=["경고: 설정 폴더를 찾지 못해 작업 폴더의 코드로 실행합니다."])
    notes: list[str] = []
    dirty = sum(1 for ln in (_git(repo, "status", "--porcelain") or "").splitlines() if ln.strip())
    if dirty:
        notes.append(f"미커밋 변경 {dirty}개는 이번 실행에 들어가지 않습니다(커밋 {commit}로 실행).")
    snap = base / commit
    try:
        _extract_head(repo, snap)
        os.utime(snap)  # 마지막으로 쓴 시각(정리 순서)
    except (OSError, tarfile.TarError, subprocess.SubprocessError) as e:
        return CodeChoice(notes=notes + [f"경고: 커밋 사본을 만들지 못해 작업 폴더의 코드로 실행합니다: {e}"])
    root = snap / prefix if prefix else snap
    prune_snapshots(base, protect=[snap])
    return CodeChoice(root=root, commit=commit, notes=notes)


# ---- start ----
@dataclass
class StartResult:
    started: bool
    pid: int | None
    message: str
    notes: list[str] = field(default_factory=list)


def make_command(folder: Path, from_stage: str | None = None, qa: str | None = None,
                 upload: bool = True) -> list[str]:
    """`make` 명령줄. `qa`(검수 모드)가 None이면 `--qa`를 붙이지 않아 pipeline이 기본값을 정한다."""
    fake = os.environ.get(FAKE_ENV, "").strip()
    if fake:
        return [sys.executable, "-m", "jianepd.launcher", "fake-make", str(folder), fake]
    # 업로드 여부는 start가 정한 대로 늘 적는다(띄운 make가 설정을 다시 읽어 다르게 정하지 않게).
    cmd = [sys.executable, "-m", "jianepd.cli", "make", str(folder), "--upload" if upload else "--no-upload"]
    if from_stage:
        cmd += ["--from", from_stage]
    if qa:
        cmd += ["--qa", qa]
    return cmd


def _spawn(cmd: Sequence[str], out_path: Path, code: CodeChoice | None = None) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env.pop(CODE_COMMIT_ENV, None)
    cwd: str | None = None
    if code is not None and code.src is not None:
        old = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(code.src) + (os.pathsep + old if old else "")
        env[CODE_COMMIT_ENV] = code.commit
        cwd = str(code.root)  # `-m`가 현재 폴더를 sys.path 맨 앞에 넣으므로 사본 폴더에서 띄운다
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "ab") as out:
        where = f" (code {code.root})" if code is not None and code.root else ""
        out.write(f"\n===== {_now_iso()} start: {' '.join(cmd)}{where}\n".encode("utf-8"))
        out.flush()
        kw: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT,
                              "env": env, "close_fds": True, "cwd": cwd}
        if os.name == "nt":
            # DETACHED_PROCESS로 띄우면 콘솔이 없어, 가상환경 python.exe가 다시 띄우는 진짜 파이썬이나
            # ffmpeg 같은 손자 프로세스마다 Windows가 새 콘솔 창을 연다. CREATE_NO_WINDOW는 숨긴 콘솔을
            # 새로 만들어 자손이 그것을 물려받으므로 창이 뜨지 않고, 부모 콘솔과도 분리된다.
            base = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            try:
                return subprocess.Popen(list(cmd), creationflags=base | CREATE_BREAKAWAY_FROM_JOB, **kw)
            except OSError:  # 작업 개체가 breakaway를 허용하지 않음
                return subprocess.Popen(list(cmd), creationflags=base, **kw)
        return subprocess.Popen(list(cmd), start_new_session=True, **kw)


def start(folder: str | os.PathLike[str], from_stage: str | None = None, qa: str | None = None,
          upload: bool = True, working_tree: bool = False) -> StartResult:
    """make를 독립 프로세스로 띄운다. 살아 있는 실행이 있으면 띄우지 않는다. `upload`에 따라 `--upload`나 `--no-upload`를 넘긴다.
    기본은 커밋된 코드(HEAD 사본)로, `working_tree=True`면 작업 폴더의 코드로 띄운다.
    유튜브 토큰 확인은 부르는 쪽(`cli start`)이 띄우기 전에 한다."""
    ws = Workspace(folder)
    state = read_state(ws)
    if is_running(state):
        pid = live_pids(state)[0]
        stage = state.get("current_stage") or "준비"
        return StartResult(False, pid, f"이미 실행 중입니다(pid {pid}, 현재 단계 {stage}). 새로 띄우지 않았습니다.")
    ws.ensure()
    code = prepare_code(working_tree)
    out_path = ws.logs_dir / RUN_OUT
    proc = _spawn(make_command(ws.input_dir, from_stage, qa, upload), out_path, code)
    if code.root is not None:
        add_snapshot_user(code.root, proc.pid)
    # `options`는 띄운 make가 같은 값으로 다시 적는다. 여기서도 적어 두어, make가 적기 전에 읽은 `status`(진행 알림의
    # 단계 번호 기준)가 지난 실행의 값이 아니라 이번 실행의 단계 목록을 준다. `qa`가 None이면 make가 기본값을 정해 적는다.
    update_state(ws, status="running", pid=proc.pid, launcher_pid=proc.pid, started_at=_now_iso(),
                 current_stage=None, stage_started_at=None, waiting_until=None, finished_at=None,
                 last_error=None, result=None, run_out=str(out_path),
                 code_dir=str(code.root) if code.root else None,
                 options={"from": from_stage, "until": None, "upload": upload, "skip_qa": qa == "skip",
                          "qa": qa})
    where = f"커밋 {code.commit} 사본" if code.root else "작업 폴더 코드"
    return StartResult(True, proc.pid, f"시작했습니다(pid {proc.pid}, {where}). 출력: {out_path}", code.notes)


# ---- status ----
def _stage_total(state: dict[str, Any]) -> list[str]:
    """이번 실행이 도는 단계 목록(`--until`·업로드 안 함 반영)."""
    opts = state.get("options") or {}
    stages = list(STAGES)
    until = opts.get("until")
    if until in stages:
        stages = stages[: stages.index(until) + 1]
    if opts.get("upload") is False and "publish" in stages:
        stages.remove("publish")
    return stages


def _tail(path: Path, lines: int = 3) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [ln for ln in text.splitlines() if ln.strip()][-lines:]


def _resume_text(waiting_until: str | None) -> str | None:
    """한도 대기의 재개 시각 글. 설정의 시간대(`timezone`, 빈 값이면 OS 시간대)로 적는다."""
    if not waiting_until:
        return None
    try:
        return notify.format_resume(dt.datetime.fromisoformat(waiting_until).timestamp(), tz=timezone_of())
    except (ValueError, TypeError):
        return str(waiting_until)


def status(folder: str | os.PathLike[str]) -> dict[str, Any]:
    """현재 상태 요약(사전). `state` 값: not_started|running|waiting|done|failed|stopped|crashed."""
    ws = Workspace(folder)
    st = read_state(ws)
    raw = st.get("status")
    alive = bool(live_pids(st))
    if not raw:
        kind = "not_started"
    elif raw == "running":
        kind = ("waiting" if st.get("waiting_until") else "running") if alive else "crashed"
    else:
        kind = raw
    stages = _stage_total(st)
    done = [s for s in stages if ((st.get("stages") or {}).get(s) or {}).get("done")]
    out: dict[str, Any] = {
        "folder": str(ws.input_dir),
        "state": kind,
        "label": STATE_LABELS.get(kind, kind),
        "running": kind in ("running", "waiting"),
        "alive": alive,
        "pid": st.get("pid"),
        "current_stage": st.get("current_stage"),
        "done_count": len(done),
        "total": len(stages),
        "stages": stages,
        "done_stages": done,
        "waiting": bool(st.get("waiting_until")) and alive,
        "waiting_until": st.get("waiting_until"),
        "resume_at": _resume_text(st.get("waiting_until")),
        "started_at": st.get("started_at"),
        "finished_at": st.get("finished_at"),
        "last_error": st.get("last_error"),
        "result": None,
        "log": str(ws.logs_dir / "run.log"),
        "run_out": str(ws.logs_dir / RUN_OUT),
    }
    if kind == "crashed":
        tail = _tail(ws.logs_dir / RUN_OUT)
        out["last_error"] = out["last_error"] or {"stage": st.get("current_stage"),
                                                  "message": tail[-1] if tail else "프로세스가 사라졌습니다",
                                                  "at": None}
        out["output_tail"] = tail
    if kind == "done":
        res = st.get("result") or {}
        # 링크 없이 완성본 파일만 있으면 업로드하지 않고 끝난 것이다.
        local = notify.LOCAL_DONE if res.get("final") and not res.get("url") else None
        out["result"] = {"outcome": local, "title": res.get("title"), "url": res.get("url"), "duration_s": res.get("duration_s"),
                         "duration": notify.format_duration(res["duration_s"]) if res.get("duration_s") else None,
                         "warnings": res.get("warnings") or [], "qa_passed": res.get("qa_passed"),
                         "final": res.get("final")}
    return out


def format_status(s: dict[str, Any]) -> str:
    lines = [f"폴더: {s['folder']}"]
    head = f"상태: {s['label']}"
    if s["running"]:
        head += f" (pid {s['pid']})"
    lines.append(head)
    if s["state"] != "not_started":
        stage = s.get("current_stage") or "-"
        lines.append(f"현재 단계: {stage} / 끝난 단계 {s['done_count']}/{s['total']}")
    if s["waiting"]:
        lines.append(f"한도 대기: {s['resume_at']}에 다시 시작")
    err = s.get("last_error")
    if err and s["state"] in ("failed", "crashed", "stopped"):
        lines.append(f"마지막 오류: {err.get('stage') or '-'} 단계 - {err.get('message')}")
    res = s.get("result")
    if res:
        if res.get("outcome"):
            lines.append(f"결과: {res['outcome']}")
        if res.get("title"):
            lines.append(f"제목: {res['title']}")
        if res.get("url"):
            lines.append(f"업로드 링크: {res['url']}")
        if res.get("duration"):
            lines.append(f"길이: {res['duration']}")
        if res.get("qa_passed") is not None:
            lines.append(f"검수: {'통과' if res['qa_passed'] else '실패'}")
        if res.get("final"):
            lines.append(f"완성본 파일: {res['final']}")
        for w in res.get("warnings") or []:
            lines.append(f"경고: {w}")
    if s["state"] in ("failed", "crashed"):
        lines.append(f"로그: {s['log']}, {s['run_out']}")
    return "\n".join(lines)


# ---- stop ----
def stop(folder: str | os.PathLike[str], timeout: float = 10.0) -> tuple[bool, str]:
    """실행 중인 프로세스를 끝낸다. (문제없음, 메시지). 실행 중인 것이 없어도 문제없음이다."""
    ws = Workspace(folder)
    st = read_state(ws)
    pids = live_pids(st) if st.get("status") == "running" else []
    if not pids:
        return True, "실행 중인 작업이 없습니다."
    for pid in pids:
        kill_tree(pid)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(pid_alive(p) for p in pids):
        time.sleep(0.1)
    left = [p for p in pids if pid_alive(p)]
    if left:
        return False, f"프로세스를 끝내지 못했습니다: {', '.join(map(str, left))}"
    stage = read_state(ws).get("current_stage")
    update_state(ws, status="stopped", waiting_until=None, finished_at=_now_iso(),
                 last_error={"stage": stage, "message": "사용자가 중지함", "at": _now_iso()})
    return True, f"중지했습니다(pid {', '.join(map(str, pids))}). 끝난 단계는 남아 다음 start가 이어 갑니다."


# ---- 가짜 make(테스트) ----
def fake_make(folder: str | os.PathLike[str], seconds: float) -> int:
    """`seconds` 동안 단계를 차례로 끝냈다고 state.json에 적는다."""
    ws = Workspace(folder)
    ws.ensure()
    update_state(ws, status="running", pid=os.getpid(), started_at=_now_iso(), current_stage=None,
                 waiting_until=None, finished_at=None, last_error=None, result=None,
                 options={"from": None, "until": None, "upload": True})
    print(f"fake code {Path(__file__).resolve().parent}", flush=True)  # 어느 코드로 돌았는지(테스트)
    step = max(0.0, float(seconds)) / len(STAGES)
    for stage in STAGES:
        update_state(ws, current_stage=stage)
        print(f"fake {stage}", flush=True)
        time.sleep(step)
        for attempt in range(10):
            try:
                ws.mark_done(stage)
                break
            except (OSError, json.JSONDecodeError):
                time.sleep(0.05)
    update_state(ws, status="done", current_stage=None, finished_at=_now_iso(),
                 result={"title": "가짜 실행", "url": "https://youtu.be/fake", "duration_s": 960,
                         "warnings": [], "qa_passed": True})
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "fake-make":
        return fake_make(args[1], float(args[2]))
    print("사용법: python -m jianepd.launcher fake-make <폴더> <초>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

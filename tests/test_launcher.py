"""독립 실행(start)·상태(status)·중지(stop). 진짜 make 대신 `JIANEPD_FAKE_MAKE_SECONDS` 가짜 실행을 띄운다."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from jianepd import cleanup, cli, launcher
from jianepd.workspace import STAGES, Workspace


def _status_json(folder: Path, capsys) -> dict:
    capsys.readouterr()
    assert cli.main(["status", str(folder), "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _wait_for(folder: Path, states: set[str], timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    s = launcher.status(folder)
    while s["state"] not in states and time.monotonic() < deadline:
        time.sleep(0.2)
        s = launcher.status(folder)
    return s


@pytest.fixture(autouse=True)
def _reap_spawned(monkeypatch):
    """테스트가 띄운 프로세스는 테스트가 실패해도 끝내고 거둔다(남으면 전체 실행이 멈출 수 있다)."""
    procs: list[subprocess.Popen] = []
    real_spawn = launcher._spawn

    def spawn(cmd, out_path, code=None):
        proc = real_spawn(cmd, out_path, code)
        procs.append(proc)
        return proc

    monkeypatch.setattr(launcher, "_spawn", spawn)
    yield procs
    for proc in procs:
        if proc.poll() is None:
            launcher.kill_tree(proc.pid)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


@pytest.fixture(autouse=True)
def _code_root_not_git(monkeypatch, tmp_path):
    """기본은 git 저장소가 아닌 폴더를 코드 위치로 둬 작업 폴더 코드로 돈다(snapshot 테스트가 따로 바꾼다)."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    no_repo = tmp_path / "no-repo"
    no_repo.mkdir()
    monkeypatch.setattr(launcher, "REPO_ROOT", no_repo)


@pytest.fixture(autouse=True)
def _youtube_token_ok(monkeypatch):
    """start는 업로드가 범위에 있으면 유튜브 토큰을 먼저 본다. 이 기기 토큰과 상관없이 통과로 둔다."""
    monkeypatch.setattr(cli, "upload_problem", lambda: None)


@pytest.fixture(autouse=True)
def _disk_has_room(monkeypatch):
    """start는 남은 용량이 적으면 경고한다. 이 기기 디스크와 상관없이 넉넉한 것으로 둔다."""
    monkeypatch.setattr(cleanup.shutil, "disk_usage", lambda p: SimpleNamespace(total=0, used=0, free=500e9))


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "week"
    d.mkdir()
    return d


def test_stop_then_start_resumes(folder, monkeypatch, capsys):
    monkeypatch.setenv(launcher.FAKE_ENV, "6")
    t0 = time.monotonic()
    assert cli.main(["start", str(folder)]) == 0
    assert time.monotonic() - t0 < 1.0
    out = capsys.readouterr().out
    assert "시작했습니다" in out
    assert "경고" in out and "작업 폴더의 코드" in out  # 코드 위치가 git 저장소가 아니다(autouse)

    s = _status_json(folder, capsys)
    assert s["running"] and s["alive"] and s["state"] == "running"
    first = launcher.read_state(Workspace(folder))["launcher_pid"]

    assert cli.main(["start", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "이미 실행 중" in out
    assert launcher.read_state(Workspace(folder))["launcher_pid"] == first  # 새로 띄우지 않았다

    ws = Workspace(folder)
    deadline = time.monotonic() + 15
    while not (launcher.read_state(ws).get("stages") or {}) and time.monotonic() < deadline:
        time.sleep(0.2)  # 단계 하나 이상 끝날 때까지
    pids = launcher.live_pids(launcher.read_state(ws))
    assert pids

    assert cli.main(["stop", str(folder)]) == 0
    assert "중지했습니다" in capsys.readouterr().out
    assert not any(launcher.pid_alive(p) for p in pids)
    s = launcher.status(folder)
    assert s["state"] == "stopped" and not s["running"] and s["done_count"] >= 1
    assert ws.is_done("ingest")

    assert cli.main(["stop", str(folder)]) == 0
    assert "없습니다" in capsys.readouterr().out

    monkeypatch.setenv(launcher.FAKE_ENV, "0.5")
    assert cli.main(["start", str(folder)]) == 0
    s = _wait_for(folder, {"done", "failed", "crashed"}, timeout=20)
    assert s["state"] == "done", s
    assert s["done_count"] == s["total"] == len(STAGES)
    assert s["result"]["url"] and s["result"]["duration"] == "16분 0초"
    run_out = _run_out(folder)
    assert "fake ingest" in run_out and "fake publish" in run_out  # 표준 출력이 run.out으로 간다
    assert f"fake code {PKG_DIR}" in run_out

    capsys.readouterr()
    assert cli.main(["status", str(folder)]) == 0
    text = capsys.readouterr().out
    assert "완료" in text and "업로드 링크" in text


def test_dead_running_state_reports_crashed_and_allows_start(folder, monkeypatch):
    ws = Workspace(folder)
    ws.update_state(status="running", pid=2**22 + 3, current_stage="render")
    (ws.logs_dir).mkdir(parents=True, exist_ok=True)
    (ws.logs_dir / "run.out").write_text("Traceback ...\nRuntimeError: 터짐\n", encoding="utf-8")
    s = launcher.status(folder)
    assert s["state"] == "crashed" and not s["running"]
    assert "터짐" in s["last_error"]["message"]
    assert "비정상" in launcher.format_status(s)

    monkeypatch.setenv(launcher.FAKE_ENV, "0.5")
    r = launcher.start(folder)
    assert r.started


PKG_DIR = Path(launcher.__file__).resolve().parent


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    return done.stdout


@pytest.fixture
def code_repo(tmp_path, monkeypatch):
    """지금 패키지 코드를 커밋한 임시 git 저장소. launcher가 이 저장소를 자기 코드 위치로 본다."""
    if shutil.which("git") is None:
        pytest.skip("git 없음")
    repo = tmp_path / "code"
    shutil.copytree(PKG_DIR, repo / "src" / "jianepd", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (repo / "music" / "bgm" / "행복").mkdir(parents=True)
    (repo / "music" / "bgm" / "행복" / "곡.mp3").write_bytes(b"ID3")
    _git(tmp_path, "init", "-q", str(repo))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setattr(launcher, "REPO_ROOT", repo)
    return repo


def _run_out(folder: Path) -> str:
    return (Workspace(folder).logs_dir / "run.out").read_text(encoding="utf-8")


def test_snapshot_start_runs_committed_copy(folder, code_repo, monkeypatch, capsys, tmp_path):
    # --working-tree면 사본을 만들지 않고 작업 폴더의 코드로 돈다
    monkeypatch.setenv(launcher.FAKE_ENV, "0.5")
    wt = tmp_path / "week-wt"
    wt.mkdir()
    assert cli.main(["start", str(wt), "--working-tree"]) == 0
    assert "작업 폴더의 코드" in capsys.readouterr().out
    assert _wait_for(wt, {"done", "failed", "crashed"}, timeout=20)["state"] == "done"
    assert f"fake code {PKG_DIR}" in _run_out(wt)
    runs = launcher.runs_dir()
    assert not runs.exists() or not any(runs.iterdir())

    head = _git(code_repo, "rev-parse", "--short", "HEAD").strip()
    marker = "# 미커밋-표시-T39"
    with open(code_repo / "src" / "jianepd" / "launcher.py", "a", encoding="utf-8") as f:
        f.write("\n" + marker + "\n")
    (code_repo / "new.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv(launcher.FAKE_ENV, "0.5")

    assert cli.main(["start", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "미커밋 변경 2개는 이번 실행에 들어가지 않습니다" in out and head in out

    snap = launcher.runs_dir() / head
    assert (snap / "src" / "jianepd" / "launcher.py").is_file()
    assert marker not in (snap / "src" / "jianepd" / "launcher.py").read_text(encoding="utf-8")
    assert not (snap / "new.txt").exists()
    assert not (snap / "music").exists()  # 음원은 실행에 쓰지 않아 사본에 넣지 않는다
    assert launcher.read_state(Workspace(folder))["code_dir"] == str(snap)

    assert _wait_for(folder, {"done", "failed", "crashed"}, timeout=20)["state"] == "done"
    assert f"fake code {(snap / 'src' / 'jianepd').resolve()}" in _run_out(folder)

    # 이미 있는 사본은 다시 쓴다
    (snap / "src" / "jianepd" / "launcher.py").write_text("깨진 파일", encoding="utf-8")
    code = launcher.prepare_code()
    assert code.root == snap and code.commit == head
    assert "def start" in (snap / "src" / "jianepd" / "launcher.py").read_text(encoding="utf-8")

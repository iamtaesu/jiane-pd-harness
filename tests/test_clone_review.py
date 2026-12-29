"""저장소를 `git clone`으로 받은 사람의 흐름을 명령줄로 끝까지 밟는다.

이 저장소의 추적 파일을 임시 폴더에 복사해 가짜 음원과 함께 커밋한 저장소를, 위쪽 폴더가 다른 git 저장소인 임시
폴더에 `git clone`으로 받는다(인터넷을 쓰지 않는다). 받은 폴더의 `src`를 `PYTHONPATH` 맨 앞에 두고 그 폴더를 현재
폴더로 해 지금 가상환경의 파이썬으로 `-m jianepd.cli`를 부른다(새 가상환경을 만들지 않는다). 설정 폴더
(`JIANEPD_HOME`), 홈 폴더, 작업 폴더는 모두 임시 폴더다.

- 받은 사람의 흐름: `--version` → `doctor` → `setup status`(설정 전) → `setup apply` → `setup music` →
  `setup status`(설정 뒤) → 가짜 실행으로 `start` → `status`.
- 새 버전으로 바꾸기: 곡이 더 든 커밋을 `git pull --ff-only`로 받는다.
- 문서: 없는 파일을 가리키는 링크와 경로가 없다.

진짜 `claude`·`codex`, 유튜브, 텔레그램은 부르지 않는다. 실제 음원 폴더는 읽지 않는다.
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
import tomllib
import unicodedata
from pathlib import Path

import pytest

from conftest import FIXTURES_DIR
from helpers import example_answers
from jianepd import __version__

ROOT = Path(__file__).resolve().parents[1]
TOP = "jiane-pd-harness"
AUDIO_DIRS = ("music/bgm/", "music/sfx/")  # 저장소의 음원. 가짜 음원만 쓰려고 뺀다

pytestmark = pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(),
                                reason="git 저장소가 아님")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})  # 이 기기의 git 설정(훅, 서명)을 타지 않는다
    cmd = ["git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid", "-c", "core.quotepath=off",
           *args]
    return subprocess.run(cmd, cwd=repo, env=env, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def put(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tracked() -> list[str]:
    out = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "-z"], cwd=ROOT, check=True,
                         capture_output=True).stdout.decode("utf-8")
    return [rel for rel in out.split("\0") if rel and (ROOT / rel).is_file()]


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    """이 저장소의 추적 파일(지금 작업 폴더의 내용)과 가짜 음원 3개(BGM 2곡, 효과음 1개)를 커밋한 저장소."""
    root = tmp_path_factory.mktemp("clone_source") / "source"
    root.mkdir()
    for rel in tracked():
        if not nfc(rel).startswith(AUDIO_DIRS):
            put(root, rel, (ROOT / rel).read_bytes())
    for rel, data in FIRST_SONGS.items():
        put(root, f"music/{rel}", data)
    git(root, "init", "-q", "-b", "main")
    commit_all(root, "init")
    return root


class Recipient:
    """저장소를 받은 사람: 위쪽 폴더가 다른 git 저장소인 곳에 받고, 모든 일을 그 폴더에서 명령줄로 한다."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.outer = tmp / "홈 폴더"  # 받는 곳. 다른 git 저장소다(홈 폴더를 git으로 관리하는 경우)
        put(self.outer, "메모.txt", "다른 저장소\n".encode())
        git(self.outer, "init", "-q")
        commit_all(self.outer, "outer")
        self.outer_commit = git(self.outer, "rev-parse", "--short", "HEAD").strip()
        self.repo = self.outer / TOP
        self.config_dir = tmp / "설정 폴더"
        self.work = tmp / "작업 폴더"
        self.library = self.work / "_library"
        home = tmp / "user-home"
        home.mkdir()
        # start는 남은 용량이 적으면 경고한다. 띄운 파이썬이 이 기기 디스크 대신 넉넉한 값을 보게 한다
        patch_dir = tmp / "python-start"
        put(patch_dir, "sitecustomize.py", b"import shutil, types\n"
            b"shutil.disk_usage = lambda p: types.SimpleNamespace(total=0, used=0, free=500e9)\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JIANEPD_", "GIT_"))}
        env.update({
            "PYTHONPATH": os.pathsep.join([str(self.repo / "src"), str(patch_dir)]),
            "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
            "JIANEPD_HOME": str(self.config_dir),
            "HOME": str(home), "USERPROFILE": str(home),  # 실제 홈의 텔레그램 플러그인·작업 폴더를 보지 않는다
            "JIANEPD_CLAUDE_BIN": str(FIXTURES_DIR / "fake_claude.py"),
            "JIANEPD_FAKE_MAKE_SECONDS": "0.5",
        })
        self.env = env

    def clone(self, source: Path) -> str:
        """저장소를 받고 짧은 커밋 해시를 돌려준다."""
        git(self.outer, "clone", "-q", str(source), TOP)
        assert (self.repo / "README.md").is_file()
        return git(self.repo, "rev-parse", "--short", "HEAD").strip()

    def python(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *args], cwd=self.repo, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", timeout=180)

    def cli(self, *args) -> subprocess.CompletedProcess:
        return self.python("-m", "jianepd.cli", *map(str, args))

    def ok(self, *args) -> str:
        res = self.cli(*args)
        assert res.returncode == 0, f"{args}\n{res.stdout}{res.stderr}"
        assert "Traceback" not in res.stderr, res.stderr
        return res.stdout

    def status(self) -> dict:
        return json.loads(self.ok("setup", "status", "--json"))

    def apply(self, answers: dict) -> str:
        path = self.tmp / "answers.json"  # 저장소 폴더 밖 임시 파일
        path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        try:
            return self.ok("setup", "apply", "--answers", path)
        finally:
            path.unlink()

    def settings(self) -> dict:
        with (self.config_dir / "settings.toml").open("rb") as f:
            return tomllib.load(f)

    def songs(self) -> dict[str, bytes]:
        """음원 폴더의 파일: `{NFC 상대 경로: 내용}`."""
        return {nfc(p.relative_to(self.library).as_posix()): p.read_bytes()
                for p in sorted(self.library.rglob("*")) if p.is_file()}

    def music_line(self) -> str:
        """`doctor`의 작업 폴더 줄."""
        out = self.ok("doctor")
        return next(line for line in out.splitlines() if line.startswith("작업 폴더"))


def first_answers(person: Recipient) -> dict:
    """절차서의 예시 답(가상 값). 작업 폴더만 임시 폴더로 바꾼다."""
    return {**example_answers(), "work_dir": str(person.work)}


FIRST_SONGS = {"bgm/행복/노래.mp3": b"ID3 happy", "bgm/행복/노래.mp3.credit.txt": "노래 - 가상 작곡가\n".encode(),
               "bgm/밝음/a.WAV": b"RIFF bright", "sfx/pop/p.mp3": b"ID3 pop"}


@pytest.mark.e2e
def test_recipient_flow_from_clone_to_first_run(source, tmp_path):
    person = Recipient(tmp_path)
    commit = person.clone(source)
    assert commit != person.outer_commit
    # 받은 폴더의 코드로 돈다(이 저장소의 코드가 아니다).
    where = person.python("-c", "import jianepd; print(jianepd.__file__)")
    assert where.returncode == 0, where.stderr
    package = (person.repo / "src" / "jianepd").resolve()
    assert Path(where.stdout.strip()).resolve().parent == package

    version = person.ok("--version").strip()
    assert version == f"지안해PD (jiane-pd) {__version__}"

    doctor = person.ok("doctor")
    assert doctor.splitlines()[0] == "지안해PD 점검"
    assert "아이 정보가 없습니다. 설치 인터뷰를 먼저 진행하세요" in doctor
    assert str(person.repo.resolve() / "assets" / "fonts") in doctor  # 글꼴·스티커는 받은 폴더의 것

    before = person.status()
    assert before["configured"] is False and before["missing"] == ["아이 이름", "출생일"]
    assert before["settings_exists"] is False

    applied = person.apply(first_answers(person))
    assert f"음원 3개를 넣었습니다: {person.library.resolve().as_posix()}" in applied
    assert "경고" not in applied and "오류" not in applied
    assert person.songs() == FIRST_SONGS

    music = person.ok("setup", "music")
    assert "음원 0개를 넣었습니다" in music and "이미 있는 3개는 그대로 뒀습니다" in music
    assert person.songs() == FIRST_SONGS

    after = person.status()
    assert after["configured"] is True and after["missing"] == [] and after["problems"] == []
    assert Path(after["work_dir"]).resolve() == person.work.resolve()
    assert after["backend"] == "claude" and after["upload"] is False

    line = person.music_line()
    assert "OK" in line and "BGM 2곡, 효과음 1개" in line

    # 가짜 실행으로 start → status
    week = person.work / "week"
    week.mkdir()
    started = person.ok("start", week)
    assert "경고" not in started
    assert "미커밋" not in started  # 받은 그대로면 바뀐 파일이 없다
    assert "시작했습니다" in started and f"커밋 {commit} 사본" in started
    deadline = time.monotonic() + 60
    state = json.loads(person.ok("status", week, "--json"))
    while state["state"] not in {"done", "failed", "crashed"} and time.monotonic() < deadline:
        time.sleep(0.3)
        state = json.loads(person.ok("status", week, "--json"))
    assert state["state"] == "done", state
    assert state["done_count"] == state["total"] == len(state["stages"])
    assert "상태: 완료" in person.ok("status", week)
    run_out = Path(state["run_out"]).read_text(encoding="utf-8")
    snap = (person.config_dir / "runs" / commit).resolve()
    assert f"fake code {snap / 'src' / 'jianepd'}" in run_out  # 받은 커밋의 사본으로 돈다
    assert not (snap / "music").exists()

    # 실행 정보의 커밋은 받은 저장소의 커밋이다(위쪽 저장소의 커밋이 아니다).
    code = ("import json; from jianepd import config, pipeline; "
            "i = pipeline.run_info(config.load_settings()); print(json.dumps([i['commit'], i['dirty']]))")
    run_info = person.python("-c", code)
    assert run_info.returncode == 0, run_info.stderr
    assert json.loads(run_info.stdout) == [commit, 0]
    assert git(person.repo, "status", "--porcelain") == ""  # 쓰는 동안 저장소 폴더가 바뀌지 않는다


@pytest.mark.e2e
def test_update_keeps_settings_and_music(source, tmp_path):
    origin = tmp_path / "origin"
    git(tmp_path, "clone", "-q", str(source), str(origin))
    person = Recipient(tmp_path)
    before = person.clone(origin)
    person.apply(first_answers(person))
    assert person.songs() == FIRST_SONGS
    # 쓰는 동안 사용자가 곡 하나를 넣고 하나를 지웠다.
    own = person.library / "bgm" / "행복" / "내가 넣은 곡.mp3"
    own.write_bytes(b"ID3 my own")
    (person.library / "bgm" / "밝음" / "a.WAV").unlink()
    mine = {**FIRST_SONGS, "bgm/행복/내가 넣은 곡.mp3": b"ID3 my own"}
    del mine["bgm/밝음/a.WAV"]
    assert person.songs() == mine
    settings_file = person.config_dir / "settings.toml"
    saved = settings_file.read_bytes()
    old_settings = person.settings()

    # 새 버전: 곡이 하나 더 들고, 먼저 있던 곡 하나는 내용이 다르다(덮어쓰지 않는 것을 보려고).
    put(origin, "music/bgm/행복/노래.mp3", b"ID3 happy (new version)")
    put(origin, "music/bgm/잔잔/새 곡.mp3", b"ID3 calm")
    put(origin, "music/bgm/잔잔/새 곡.mp3.credit.txt", "새 곡 - 가상 작곡가\n".encode())
    commit_all(origin, "new songs")
    git(person.repo, "pull", "-q", "--ff-only")
    after = git(person.repo, "rev-parse", "--short", "HEAD").strip()
    assert after != before and after == git(origin, "rev-parse", "--short", "HEAD").strip()
    # 설정과 음원은 저장소 폴더 밖에 있어 그대로다.
    assert settings_file.read_bytes() == saved
    assert person.status()["configured"] is True
    assert person.songs() == mine

    # 설정을 바꿔도(`apply`) 넣은 곡과 지운 곡의 상태는 그대로다.
    applied = person.apply({"captions": "point"})
    assert ("음원 폴더에 이미 음원이 있어 기본 음원을 넣지 않았습니다. "
            "빠진 곡을 넣으려면 uv run jiane-pd setup music") in applied
    assert "넣었습니다" not in applied
    assert person.songs() == mine
    new_settings = person.settings()
    assert new_settings["captions"]["mode"] == "point"
    for key in ("child", "people", "people_groups", "work_dir", "agent", "edit", "output", "publish"):
        assert new_settings[key] == old_settings[key], key
    assert "BGM 2곡, 효과음 1개" in person.music_line()

    # `setup music`은 빠진 곡(새 버전에 더 든 곡과 지웠던 곡)만 넣고 있던 파일은 건드리지 않는다.
    music = person.ok("setup", "music")
    assert f"음원 2개를 넣었습니다: {person.library.resolve().as_posix()}" in music
    assert "이미 있는 2개는 그대로 뒀습니다" in music
    assert person.songs() == {**mine, "bgm/밝음/a.WAV": b"RIFF bright", "bgm/잔잔/새 곡.mp3": b"ID3 calm",
                              "bgm/잔잔/새 곡.mp3.credit.txt": "새 곡 - 가상 작곡가\n".encode()}
    assert "BGM 4곡, 효과음 1개" in person.music_line()


REPO_DIRS = ("docs", "src", "config", "schemas", "agents", "assets", "tests", "tools", ".claude")
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
TICK_RE = re.compile(r"`([^`\n]+)`")
PATH_RE = re.compile(r"(?<![\w./<>~-])((?:%s)/[\w.*/-]*)" % "|".join(re.escape(d) for d in REPO_DIRS))
EXTERNAL = ("http://", "https://", "mailto:")


def exists_in(names: set[str], path: str) -> bool:
    """`path`(파일, 폴더, `*`가 든 꼴)가 저장소에 있는가."""
    path = path.rstrip("/.")
    if "*" in path:
        return any(fnmatch.fnmatchcase(n, path) or fnmatch.fnmatchcase(n, path + "/*") for n in names)
    return path in names or any(n.startswith(path + "/") for n in names)


def test_docs_point_only_to_files_in_the_repo():
    names = {nfc(rel) for rel in tracked()}
    docs = {rel for rel in names if rel.endswith(".md")}
    assert {"README.md", "AGENTS.md", "NOTICE.md", "docs/agent/make-video.md", "docs/agent/setup-interview.md",
            ".claude/skills/jiane-setup/SKILL.md", ".claude/skills/jiane-video/SKILL.md"} <= docs
    links = paths = 0
    for rel in sorted(docs):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for target in LINK_RE.findall(text):
            if target.startswith(EXTERNAL):
                continue
            path = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target.split("#")[0]))
            assert path in names, f"{rel}: 링크 {target}"
            links += 1
        for ticked in TICK_RE.findall(text):
            for path in PATH_RE.findall(ticked):
                assert exists_in(names, path), f"{rel}: 경로 {path}"
                paths += 1
    assert links >= 10 and paths >= 10, (links, paths)  # 검사가 실제로 링크와 경로를 본다

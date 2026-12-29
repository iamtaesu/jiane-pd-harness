"""`tools/check_private.py`: 추적 파일의 개인 문자열 검사. 임시 git 저장소와 임시 목록 폴더만 쓴다."""

import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "check_private.py"
NAME = "도토리"  # names.txt 1번째 줄
NAME2 = "솔 이모"  # names.txt 3번째 줄(2번째 줄은 빈 줄)
CHILD = "하늘"  # child.txt 1번째 줄
BIRTH = "2025-03-02"  # child.txt 2번째 줄

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git이 없음")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    _git(root, "init", "-q")
    (root / "src" / "clean.py").write_text("print('안녕')\n", encoding="utf-8")
    (root / "docs" / "글.md").write_text("첫 줄\n둘째 줄\n", encoding="utf-8")
    (root / "font.bin").write_bytes(b"\xff\xfe\x00\x01" + NAME.encode("utf-16-le"))  # UTF-8이 아닌 파일은 보지 않는다
    _git(root, "add", "-A")
    return root


@pytest.fixture
def lists(tmp_path):
    d = tmp_path / "private"
    d.mkdir()
    (d / "names.txt").write_text(f"{NAME}\n\n{NAME2}\n", encoding="utf-8")
    (d / "child.txt").write_text(f"{CHILD}\n{BIRTH}\n", encoding="utf-8")
    return d


def run(repo: Path, lists: Path | None, *args: str, home: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("JIANEPD_PRIVATE_DIR", None)
    if lists is not None:
        env["JIANEPD_PRIVATE_DIR"] = str(lists)
    if home is not None:  # 목록 폴더 기본값(~/.jianepd-private)이 실제 홈을 보지 않게 한다
        env["HOME"] = env["USERPROFILE"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=repo, env=env, capture_output=True,
                          text=True, encoding="utf-8")


def add(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")


def test_hit_exits_one_and_never_prints_the_string(repo, lists):
    add(repo, "src/a.py", f"x = 1\n# {NAME}랑 놀기\ny = '{NAME2} 왔다'\n")
    res = run(repo, lists)
    assert res.returncode == 1
    assert res.stdout.splitlines() == ["src/a.py:2 [names#1]", "src/a.py:3 [names#3]"]
    for secret in (NAME, NAME2, "놀기", "왔다"):
        assert secret not in res.stdout and secret not in res.stderr


def test_file_name_hit_is_found_without_printing_it(repo, lists):
    """파일·폴더 이름에 걸리면(자모로 풀린 이름도) 찾고, 이름은 출력하지 않는다. 글로 읽히지 않는 파일의 이름도 본다."""
    (repo / "music").mkdir()
    (repo / "music" / (unicodedata.normalize("NFD", NAME) + ".mp3")).write_bytes(b"\xff\xfe\x00")
    add(repo, f"docs/{CHILD}/memo.md", f"{NAME2}\n")
    _git(repo, "add", "-A")
    res = run(repo, lists)
    assert res.returncode == 1
    out = unicodedata.normalize("NFC", res.stdout + res.stderr)
    lines = res.stdout.splitlines()
    assert len(lines) == 3 and all(re.match(r"추적 파일 \d+번째 이름", line) for line in lines), lines
    assert sorted(re.findall(r"\[(\w+#\d+)\]", res.stdout)) == ["child#1", "names#1", "names#3"]
    for word in (NAME, NAME2, CHILD):
        assert word not in out

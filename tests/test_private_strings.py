"""저장소 추적 파일에 개인 문자열이 남지 않았는지 `tools/check_private.py --group all`로 확인한다.

목록 폴더(환경 변수 `JIANEPD_PRIVATE_DIR`, 없으면 `~/.jianepd-private`)는 유지관리자 기기에만 있다.
목록 폴더나 목록 파일이 없으면 건너뛴다. 목록의 내용은 읽지 않고 도구의 종료 코드와 위치 출력만 본다.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "check_private.py"
LIST_FILES = ("names.txt", "child.txt")


def _private_dir() -> Path:
    # conftest가 `Path.home()`을 임시 폴더로 돌리므로 환경 변수 HOME 기준(`os.path.expanduser`)으로 찾는다.
    value = os.environ.get("JIANEPD_PRIVATE_DIR", "").strip()
    return Path(os.path.expanduser(value or "~/.jianepd-private"))


def test_tracked_files_have_no_private_strings():
    directory = _private_dir()
    if not directory.is_dir() or not all((directory / name).is_file() for name in LIST_FILES):
        pytest.skip("개인 문자열 목록 폴더가 없음")
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("git 저장소가 아님")
    env = {**os.environ, "JIANEPD_PRIVATE_DIR": str(directory)}
    proc = subprocess.run([sys.executable, str(TOOL), "--group", "all"], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8")
    # 출력은 `경로:줄번호 [묶음#번호]`뿐이다(걸린 문자열은 나오지 않는다).
    assert proc.returncode == 0, f"개인 문자열이 남아 있음(종료 코드 {proc.returncode}):\n{proc.stdout}{proc.stderr}"

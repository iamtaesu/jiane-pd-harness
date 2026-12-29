"""추적 파일에 개인 문자열(주변 사람 이름, 아이 이름 등)이 남았는지 검사한다.

목록 폴더(환경 변수 `JIANEPD_PRIVATE_DIR`, 없으면 `~/.jianepd-private`)의 `names.txt`와 `child.txt`에서
줄마다 문자열 하나를 읽어, 현재 폴더의 git 추적 파일(`git ls-files`) 이름과, 그 가운데 UTF-8로 읽히는 파일의 내용에서
부분 일치를 찾는다. 목록 파일은 저장소 밖에 두고 저장소에 넣지 않는다.

    python tools/check_private.py [--group names|child|all] [--paths 경로 ...]

출력은 `경로:줄번호 [묶음#번호]`뿐이다(번호는 목록 파일의 줄 번호). 이름에 걸린 파일은 경로 대신 `추적 파일 N번째 이름`으로
적는다(N은 `git ls-files` 차례). 걸린 문자열과 그 줄의 내용은 출력하지 않는다.
종료 코드: 0 걸린 곳 없음, 1 걸린 곳 있음, 2 목록 폴더나 파일이 없음(또는 git 저장소가 아님).
표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

ENV_DIR = "JIANEPD_PRIVATE_DIR"
DEFAULT_DIR = "~/.jianepd-private"
GROUP_FILES = {"names": "names.txt", "child": "child.txt"}

EXIT_CLEAN = 0
EXIT_FOUND = 1
EXIT_MISSING = 2


class ListMissing(Exception):
    """목록 폴더나 목록 파일이 없다."""


def private_dir() -> Path:
    value = os.environ.get(ENV_DIR, "").strip()
    return Path(value).expanduser() if value else Path(DEFAULT_DIR).expanduser()


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def load_terms(directory: Path, groups: list[str]) -> list[tuple[str, int, str]]:
    """(묶음, 목록 파일의 줄 번호, 문자열) 목록. 빈 줄은 건너뛴다."""
    if not directory.is_dir():
        raise ListMissing(f"목록 폴더가 없습니다: {ENV_DIR} 또는 {DEFAULT_DIR}")
    terms: list[tuple[str, int, str]] = []
    for group in groups:
        path = directory / GROUP_FILES[group]
        if not path.is_file():
            raise ListMissing(f"목록 파일이 없습니다: {GROUP_FILES[group]}")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise ListMissing(f"목록 파일을 읽을 수 없습니다: {GROUP_FILES[group]}") from exc
        for number, line in enumerate(text.splitlines(), start=1):
            term = _norm(line.strip())
            if term:
                terms.append((group, number, term))
    return terms


def tracked_files(paths: list[str]) -> list[str]:
    """현재 폴더 기준 추적 파일 경로(`--paths`를 주면 그 아래만)."""
    cmd = ["git", "-c", "core.quotepath=off", "ls-files", "-z"]
    if paths:
        cmd += ["--", *paths]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise ListMissing("git 추적 파일 목록을 읽을 수 없습니다(git 저장소 안에서 실행하세요)")
    return [name for name in proc.stdout.decode("utf-8", errors="surrogateescape").split("\0") if name]


def decode_text(data: bytes) -> str | None:
    """UTF-8로 읽히는 글이면 그 글, 아니면(글꼴·그림 등) `None`."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if "\0" in text else text


def match_name(name: str, terms: list[tuple[str, int, str]]) -> list[tuple[str, int]]:
    """글 한 토막(한 줄이나 파일 이름)에 걸린 (묶음, 목록 파일의 줄 번호). NFC로 맞춰 부분 일치를 본다."""
    name = _norm(name)
    return [(group, number) for group, number, term in terms if term in name]


def match_lines(label: str, text: str, terms: list[tuple[str, int, str]]) -> list[str]:
    """글에서 걸린 곳마다 `label:줄번호 [묶음#번호]` 한 줄. 걸린 문자열은 담지 않는다."""
    hits: list[str] = []
    for lineno, line in enumerate(_norm(text).splitlines(), start=1):
        for group, number in match_name(line, terms):
            hits.append(f"{label}:{lineno} [{group}#{number}]")
    return hits


def scan(files: list[str], terms: list[tuple[str, int, str]]) -> list[str]:
    """걸린 곳마다 `경로:줄번호 [묶음#번호]` 한 줄. 걸린 문자열은 담지 않는다."""
    hits: list[str] = []
    for index, name in enumerate(files, start=1):
        named = match_name(name, terms)
        label = f"추적 파일 {index}번째 이름" if named else name  # 걸린 이름은 출력하지 않는다
        hits.extend(f"{label} [{group}#{number}]" for group, number in named)
        try:
            data = Path(name).read_bytes()
        except OSError:
            continue  # 지워진 파일은 보지 않는다
        text = decode_text(data)
        if text is None:
            continue  # UTF-8이 아닌 파일(글꼴·그림)은 보지 않는다
        hits.extend(match_lines(label, text, terms))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="추적 파일에 개인 문자열이 남았는지 검사한다.")
    parser.add_argument("--group", choices=["names", "child", "all"], default="all", help="검사할 목록 묶음(기본 all)")
    parser.add_argument("--paths", nargs="+", default=[], metavar="경로", help="주면 이 경로 아래의 추적 파일만 본다")
    args = parser.parse_args(argv)
    groups = list(GROUP_FILES) if args.group == "all" else [args.group]
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        terms = load_terms(private_dir(), groups)
        files = tracked_files(args.paths)
    except ListMissing as exc:
        print(f"check_private: {exc}", file=sys.stderr)
        return EXIT_MISSING
    hits = scan(files, terms)
    for hit in hits:
        print(hit)
    if hits:
        print(f"check_private: 개인 문자열이 {len(hits)}곳에 남아 있습니다", file=sys.stderr)
        return EXIT_FOUND
    return EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())

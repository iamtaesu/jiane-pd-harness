"""문서에 적힌 `jiane-pd` 명령이 실제로 있다."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from jianepd import cli

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"
# 설계 "사용자 문서" 표의 파일
USER_DOCS = [
    "README.md",
    "docs/install-windows.md",
    "docs/install-mac.md",
    "docs/youtube-setup.md",
    "docs/music-library.md",
    "docs/settings.md",
    "docs/telegram.md",
    "docs/troubleshooting.md",
    "NOTICE.md",
]
# 링크와 명령을 함께 보는 문서: 사용자 문서에 에이전트 절차서를 더한다(절차서가 사용자 문서를 가리킨다).
LINKED_DOCS = sorted({*USER_DOCS, *(p.relative_to(REPO).as_posix() for p in DOCS.rglob("*.md"))})


def read(rel: str | Path) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


COMMAND_RE = re.compile(r"jiane-pd ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?")


def doc_commands(rel: str) -> set[tuple[str, str]]:
    """문서에 적힌 `jiane-pd <하위 명령> [다음 낱말]`. 명령 이름 뒤에 영문 낱말이 오지 않으면 다음 낱말은 빈 값."""
    return {(m.group(1), m.group(2) or "") for m in COMMAND_RE.finditer(read(rel))}


def test_doc_commands_exist_in_parser():
    """문서의 `jiane-pd <하위 명령>`이 실제 명령줄 파서에 있다. `setup`은 그다음 낱말(status·show·apply)도 본다."""
    for rel in LINKED_DOCS:
        commands = subcommands(cli.build_parser())
        assert commands, "명령줄 파서에 하위 명령이 있어야 한다"
        for command, following in sorted(doc_commands(rel)):
            assert command in commands, f"{rel}: jiane-pd {command}"
            nested = subcommands(commands[command])
            if nested and following:
                assert following in nested, f"{rel}: jiane-pd {command} {following}"

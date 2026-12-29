"""`jiane-pd event …` 명령줄."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .. import youtube
from ..config import SettingsError
from ..media import MediaError
from .plan import EventError, EventFolder


def _numbers(text: str) -> set[int]:
    try:
        return {int(v) for v in text.split(",")}
    except ValueError:
        raise argparse.ArgumentTypeError(f"구간 번호는 7,8,15처럼 적습니다: {text}") from None


def add_parser(sub: Any) -> None:
    ev = sub.add_parser("event", help="이벤트 영상(하루 이틀 찍은 원본으로 만드는 3~5분 예능 영상)을 만든다",
                        description="이벤트 영상. 에이전트가 장면을 보고 쓴 편집표(_jianepd/event/plan.py)대로 만든다. "
                                    "절차와 편집표 형식은 docs/agent/make-event.md를 따른다.")
    action = ev.add_subparsers(dest="action", required=True)

    def add(name: str, text: str) -> argparse.ArgumentParser:
        p = action.add_parser(name, help=text, description=text)
        p.add_argument("folder", type=Path, help="원본 영상 폴더")
        p.set_defaults(func=run)
        return p

    p = add("prep", "소리와 장면 시트를 만든다(stage ingest·proxy 뒤)")
    p.add_argument("--grid", nargs="+", default=[], metavar="CLIP:시작-끝",
                   help="좌표를 읽을 눈금 시트만 만든다. 예: --grid c012:0-20 c023:16-24")
    add("check", "편집표를 검사하고 시간표를 보여 준다(만들지 않음)")
    add("preview", "960x540 미리보기를 만든다")
    p = add("sheets", "만든 영상에서 자막·말풍선·전환이 뜬 순간의 확인 시트를 만든다")
    p.add_argument("--segments", type=_numbers, default=set(), metavar="번호,번호", help="볼 구간 번호(없으면 모두)")
    p.add_argument("--full", action="store_true", help="미리보기 대신 완성본을 본다")
    add("build", "설정한 화질로 완성본을 만든다(바뀐 구간만 다시 만든다)")
    add("export", "완성본과 1080p 공유용 파일을 원본 폴더에 둔다")
    p = add("publish", "완성본을 유튜브에 비공개로 올린다(사용자가 올려 달라고 했을 때만)")
    p.add_argument("--title", required=True, help="영상 제목")
    p.add_argument("--desc", default="", help="영상 설명")
    p.add_argument("--again", action="store_true", help="이미 올린 영상이 있어도 새로 올린다")
    m = action.add_parser("music", help="음원 폴더의 배경음악 목록(편집표의 bgm에 그대로 적는 이름)을 보여 준다")
    m.set_defaults(func=run)


def list_music() -> None:
    from ..config import load_settings
    from ..stages.sound import library_files, scan_library

    lib = scan_library(load_settings().get("library_dir"))
    files = library_files(lib, "bgm")
    for f in files:
        print(f.split("/", 1)[1])
    print(f"배경음악 {len(files)}곡 ({lib['root']})")


def run(args: argparse.Namespace) -> int:
    try:
        if args.action == "music":
            list_music()
            return 0
        if not args.folder.is_dir():
            raise EventError(f"폴더가 없습니다: {args.folder}")
        if args.action == "prep":
            from . import prep

            prep.run(EventFolder(args.folder), args.grid)
        elif args.action == "publish":
            from . import publish

            publish.run(EventFolder(args.folder), args.title, args.desc, args.again)
        else:
            from . import sheets
            from .build import Builder

            b = Builder(args.folder, args.action in ("check", "preview") or (args.action == "sheets" and not args.full))
            if args.action == "sheets":
                sheets.run(b, args.segments)
            elif args.action == "export":
                b.export()
            else:
                b.report(args.action == "check")
                if args.action != "check":
                    b.make()
    except (EventError, MediaError, SettingsError, youtube.YouTubeError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    return 0

"""`jiane-pd` 명령줄: make, doctor, setup, stage, start, status, stop, youtube-login, locate, cover, request, caption,
meta, clean, event."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from . import __version__, config
from .config import ASSETS_DIR, PRODUCT_NAME, codec_is_auto, find_tool, load_settings, local_settings_path
from .workspace import STAGES

REQUIRED_FONTS = ("Pretendard-ExtraBold.otf", "Pretendard-Bold.otf", "Pretendard-SemiBold.otf")
ENCODER_CHECK = "인코더"
WORK_DIR_CHECK = "작업 폴더"
TELEGRAM_CHECK = "텔레그램"
TELEGRAM_OFF = "알림 끔([notify] enabled = false)"
YOUTUBE_CHECK = "유튜브"
CHILD_CHECK = "아이 정보(이름·출생일)"
HDR_CHECK = "HDR 변환"
AGENT_CHECK = "에이전트 CLI"  # 필수. 표에는 고른 backend를 붙여 "에이전트 CLI(claude)"처럼 보여 준다
# 없어도 실행을 막지 않는 점검(HDR 변환 필터가 없으면 HDR 원본을 바꾸지 않고 그대로 쓴다. 인코더는 소프트웨어로 대신하고, 작업 폴더는 원본 폴더를 직접 주면 된다. 텔레그램이
# 없으면 알림만 빠진다. 유튜브 토큰은 업로드할 때만 필요하다: make·start가 업로드를 할 때 따로 확인한다.
# 업로드를 끈 상태(`[publish] upload = false`)면 유튜브 항목은 "사용 안 함"이고 빠진 항목으로 세지 않는다).
OPTIONAL_CHECKS = frozenset({HDR_CHECK, ENCODER_CHECK, WORK_DIR_CHECK, TELEGRAM_CHECK, YOUTUBE_CHECK})
# 선택 항목이지만 `doctor --strict`에서는 실패로 센다.
STRICT_CHECKS = frozenset({YOUTUBE_CHECK})


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    unused: bool = False  # 쓰지 않는 기능(끈 업로드). 빠진 항목이 아니고 표의 상태 칸에 "끔"으로 보여 준다


def _check_encoder(ffmpeg: str | None, codec: str, *, auto: bool = False, probe: Any = None) -> Check:
    """최종 인코더 점검.

    `auto`(설정 `output.codec = "auto"`)면 이 OS의 후보를 다시 시험해(저장된 결과도 고쳐 쓴다) 시도한 후보와 고른
    것을 보여 준다. 되는 그래픽 인코더가 없어 libx265로 가면 "없음"이다(막지는 않는다).
    인코더 이름이 적혀 있으면 탐지하지 않고 그 인코더로만 짧게 인코딩해 본다. `probe`는 시험 인코딩 함수(테스트용)."""
    from . import encoders

    name = ENCODER_CHECK
    if not ffmpeg:
        return Check(name, False, f"{'auto' if auto else codec}: ffmpeg 없음")
    if auto:
        found = encoders.resolve(ffmpeg, probe=probe, refresh=True)
        return Check(name, found.hardware, found.summary())
    error = (probe or encoders.trial_encode)(ffmpeg, codec)
    if error is None:
        return Check(name, True, f"{codec}(설정에 적은 인코더) 인코딩 시험 성공")
    return Check(name, False, f"{codec}(설정에 적은 인코더) 사용 불가(대체: libx265, 느림) - {error}")


SUBTITLES_CHECK = "자막 필터"
# 자막 필터(libass)가 든 Mac용 ffmpeg(Homebrew 기본 ffmpeg에는 없다).
MAC_FFMPEG_INSTALL = "brew tap homebrew-ffmpeg/ffmpeg && brew install homebrew-ffmpeg/ffmpeg/ffmpeg"
TOOLS_SETTING_HINT = "다른 곳에 있으면 사용자 설정 [tools]에 경로를 적으세요"


def ffmpeg_hint(platform: str | None = None) -> str:
    """ffmpeg·ffprobe가 없을 때의 OS별 설치 안내."""
    plat = platform or sys.platform
    if plat == "win32":
        return f"설치: winget install --id Gyan.FFmpeg -e 뒤 새 터미널. {TOOLS_SETTING_HINT}"
    if plat == "darwin":
        return f"설치(자막 필터가 든 빌드): {MAC_FFMPEG_INSTALL}. {TOOLS_SETTING_HINT}"
    return f"ffmpeg를 설치해 PATH에 두세요. {TOOLS_SETTING_HINT}"


def subtitles_hint(platform: str | None = None) -> str:
    """ffmpeg에 `subtitles` 필터가 없을 때의 OS별 안내."""
    plat = platform or sys.platform
    if plat == "win32":
        return "libass가 든 빌드로 바꾸세요: winget install --id Gyan.FFmpeg -e"
    if plat == "darwin":
        return f"Homebrew 기본 ffmpeg에는 없습니다: brew uninstall ffmpeg && {MAC_FFMPEG_INSTALL}"
    return "libass가 든 ffmpeg를 PATH에 두거나 사용자 설정 [tools]에 경로를 적으세요"


def unsupported_device(platform: str | None = None, machine: str | None = None) -> str | None:
    """지원하지 않는 기기(Intel Mac, Windows ARM)면 경고 한 줄, 아니면 None."""
    import platform as platform_module

    plat = platform or sys.platform
    arch = (machine if machine is not None else platform_module.machine()).lower()
    if plat == "darwin" and arch in ("x86_64", "i386"):
        return "경고: Intel Mac은 지원하지 않습니다(의존 패키지를 설치할 수 없습니다). Apple Silicon Mac에서 쓰세요."
    if plat == "win32" and arch in ("arm64", "aarch64"):
        return "경고: Windows ARM은 지원하지 않습니다(의존 패키지를 설치할 수 없습니다). x64 Windows에서 쓰세요."
    return None


def _check_subtitles(ffmpeg: str | None) -> Check:
    """최종 합치기에서 ASS 자막을 입히는 `subtitles` 필터(libass). Homebrew 기본 ffmpeg 9.x에는 없다.
    없으면 render가 실패한다(No such filter: 'subtitles')."""
    if not ffmpeg:
        return Check(SUBTITLES_CHECK, False, "ffmpeg 없음")
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return Check(SUBTITLES_CHECK, False, f"실행 실패: {e}")
    if any(line.split()[1:2] == ["subtitles"] for line in r.stdout.splitlines()):
        return Check(SUBTITLES_CHECK, True, "subtitles(libass) 있음")
    return Check(SUBTITLES_CHECK, False, f"subtitles 필터 없음(libass 빠진 ffmpeg). {subtitles_hint()}")


def _check_hdr(ffmpeg: str | None, missing: Sequence[str] | None = None) -> Check:
    """HDR 원본(폰 영상)을 표준 범위로 바꾸는 `zscale`·`tonemap` 필터(zimg가 든 ffmpeg). 없어도 실행을 막지
    않는다: HDR 원본을 바꾸지 않고 그대로 써서 색이 바래 보일 수 있다. `missing`은 없는 필터 이름(테스트용, 안
    주면 ffmpeg를 확인한다)."""
    from . import fit

    if not ffmpeg:
        return Check(HDR_CHECK, False, "ffmpeg 없음")
    missing = fit.missing_hdr_filters(ffmpeg) if missing is None else tuple(missing)
    if not missing:
        return Check(HDR_CHECK, True, f"{'·'.join(fit.HDR_FILTERS)} 있음")
    return Check(HDR_CHECK, False, f"{'·'.join(missing)} 필터 없음(HDR 원본을 바꾸지 않고 그대로 씀. zimg가 든 "
                                   "ffmpeg가 있으면 표준 범위로 바꿈)")


def _check_work_dir(settings: dict[str, Any]) -> Check:
    """작업 폴더(주차별 원본 폴더가 있는 곳)와 음원 폴더가 이 기기에 있는지, 음원 수, 디스크 남은 용량."""
    work = Path(str(settings.get("work_dir") or ""))
    lib = Path(str(settings.get("library_dir") or ""))
    if not work.is_dir():
        return Check(WORK_DIR_CHECK, False, f"{work} 없음(만들고 주차 폴더를 넣는다)")
    return Check(WORK_DIR_CHECK, True, f"{work} ({library_summary(lib)}: {lib}) 남은 용량 {_free_gb(work)}")


def library_counts(library_dir: Path | str | None) -> tuple[int, int]:
    """음원 폴더의 (BGM 곡 수, 효과음 수). sound 단계와 같은 방식(`bgm/<분위기>/`, `sfx/<종류>/`)으로 센다."""
    from .stages.sound import library_files, scan_library

    lib = scan_library(library_dir)
    return len(library_files(lib, "bgm")), len(library_files(lib, "sfx"))


def library_summary(library_dir: Path | str | None) -> str:
    """"BGM N곡, 효과음 N개". 0이면 경고를 붙인다(막지 않는다. 효과음 폴더가 비었는데 "음원 있음")."""
    if not library_dir or not Path(library_dir).is_dir():
        return "음원 폴더 없음(음악 없이 만든다)"
    bgm, sfx = library_counts(library_dir)
    text = f"BGM {bgm}곡, 효과음 {sfx}개"
    empty = [name for name, n in (("BGM", bgm), ("효과음", sfx)) if n == 0]
    if empty:
        text += f" - 경고: {'·'.join(empty)} 없음({'·'.join(empty)} 없이 만든다)"
    return text


def _free_gb(path: Path) -> str:
    import shutil

    try:
        return f"{shutil.disk_usage(path).free / 1e9:.1f}GB"
    except OSError:
        return "알 수 없음"


def _check_fonts(settings: dict[str, Any]) -> Check:
    """자막 글꼴(Pretendard)과 D-Day 글꼴(`[style] dday_font`, 빈 값이면 Pretendard ExtraBold).
    적어 둔 D-Day 글꼴 파일이 없으면 Pretendard ExtraBold로 대신 그리므로 막지 않고 내용에만 적는다."""
    from .graphics import DDAY_FONT, _repo_path

    fonts_dir = ASSETS_DIR / "fonts"
    missing = [f for f in REQUIRED_FONTS if not (fonts_dir / f).is_file()]
    value = str(((settings.get("style") or {}).get("dday_font")) or "").strip()
    dday = _repo_path(value) if value else DDAY_FONT
    dday_text = f"D-Day {dday.name}" if dday.is_file() else f"D-Day 글꼴 없음(Pretendard로 대신): {dday}"
    if missing:
        return Check("글꼴", False, f"빠짐: {', '.join(missing)}; {dday_text}")
    return Check("글꼴", True, f"{len(REQUIRED_FONTS)}개, {dday_text} ({fonts_dir})")


def _check_youtube() -> Check:
    """유튜브 토큰 파일과 저장된 권한(네트워크 없이)."""
    from . import youtube

    problem = youtube.token_problem()
    return Check(YOUTUBE_CHECK, problem is None, problem or "토큰 권한 OK")


def upload_problem() -> str | None:
    """업로드를 할 실행(make·start)이 시작 전에 보는 유튜브 토큰 문제. 없으면 None."""
    from . import youtube

    return youtube.token_problem()


YOUTUBE_UNUSED = "사용 안 함([publish] upload = false). 올리려면 설정을 켜고 `jiane-pd youtube-login`"


def upload_enabled(settings: dict[str, Any] | None) -> bool:
    """설정 `[publish] upload`(유튜브 비공개 업로드). 기본은 끔이고 true라고 적어야만 켜진다."""
    publish = (settings or {}).get("publish")
    return isinstance(publish, dict) and publish.get("upload") is True


def resolve_upload(args: argparse.Namespace, settings: dict[str, Any] | None) -> bool:
    """이번 실행이 업로드를 하는지: `--upload`·`--no-upload`가 먼저, 둘 다 없으면 설정 `[publish] upload`."""
    flag = getattr(args, "upload", None)
    return upload_enabled(settings) if flag is None else bool(flag)


def _add_upload_flags(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--upload", dest="upload", action="store_true", default=None,
                       help="유튜브에 비공개로 올린다(설정 [publish] upload보다 먼저)")
    group.add_argument("--no-upload", dest="upload", action="store_false", default=None,
                       help="업로드(publish) 단계를 하지 않는다(설정 [publish] upload보다 먼저)")


def _check_child(settings: dict[str, Any], path: Path | None) -> Check:
    """아이 이름과 출생일(설정 `[child]`). 저장소 기본 설정에는 없고 사용자 설정에 적는다. 값은 보여 주지 않는다."""
    from . import profile

    where = str(path) if path else "사용자 설정"
    try:
        profile.require(settings)
    except profile.ProfileError as e:  # 없음(ProfileMissing)과 틀린 값
        return Check(CHILD_CHECK, False, f"{e} ({where})")
    return Check(CHILD_CHECK, True, f"있음 ({where})")


def profile_problem(settings: dict[str, Any]) -> str | None:
    """make·start·stage가 시작할 때 보는 프로필 문제(아이 이름·출생일 없음, 틀린 값). 없으면 None."""
    from . import profile

    try:
        profile.require(settings)
        profile.people(settings)
    except profile.ProfileError as e:
        return str(e)
    return None


def agent_check_name(backend: str) -> str:
    """doctor 필수 항목 "에이전트 CLI"의 이름(고른 backend를 괄호에 적는다)."""
    return f"{AGENT_CHECK}({backend})"


def _check_agent(settings: dict[str, Any]) -> Check:
    """에이전트 CLI: 설정 `[agent] backend`가 고른 CLI(`claude` 또는 `codex`)의 실행 파일과 로그인(Codex)을 본다. 환경 변수
    (`JIANEPD_CLAUDE_BIN`·`JIANEPD_CODEX_BIN`, 가짜 CLI)가 있으면 그것, 없으면 설정 `[tools]` → PATH."""
    from . import llm

    try:
        name = llm.backend_name(settings)
    except ValueError as e:
        return Check(AGENT_CHECK, False, str(e))
    try:
        path = llm.find_executable(llm.get_backend(name), settings)
    except llm.AgentError as e:
        return Check(agent_check_name(name), False, str(e))
    if path is None:
        return Check(agent_check_name(name), False, f"{name} 실행 파일을 찾지 못함(설정 [tools] {name} 또는 PATH)")
    try:
        problem = llm.get_backend(name).login_problem(settings)
    except llm.AgentError as e:
        problem = str(e)
    return Check(agent_check_name(name), problem is None, problem or path)


def doctor_checks(settings: dict[str, Any] | None = None, *, encoder: bool = True) -> list[Check]:
    """doctor가 보여 줄 점검 항목들. `encoder=False`면 하드웨어 인코딩 시험(필수 아님)을 뺀다."""
    # 설정을 받았으면 거기 적힌 대로, 아니면 설정 파일에 `auto`로 적혀 있는지 본다(읽은 설정은 이미 채워져 있다).
    auto_codec = codec_is_auto(settings)
    settings = settings if settings is not None else load_settings()
    checks: list[Check] = []
    paths: dict[str, str | None] = {}
    for tool in ("ffmpeg", "ffprobe"):
        p = find_tool(tool, settings)
        paths[tool] = p
        checks.append(Check(tool, p is not None, p or f"찾지 못함. {ffmpeg_hint()}"))
    checks.append(_check_agent(settings))
    checks.append(_check_subtitles(paths["ffmpeg"]))
    checks.append(_check_hdr(paths["ffmpeg"]))
    if encoder:
        codec = str((settings.get("output") or {}).get("codec") or "") or "libx265"
        checks.append(_check_encoder(paths["ffmpeg"], codec, auto=auto_codec))

    checks.append(_check_fonts(settings))

    stickers_dir = ASSETS_DIR / "stickers"
    stickers = sorted(stickers_dir.glob("*.png")) if stickers_dir.is_dir() else []
    checks.append(Check("스티커", bool(stickers), f"{len(stickers)}개 ({stickers_dir})" if stickers else f"PNG 없음 ({stickers_dir})"))

    checks.append(_check_child(settings, local_settings_path()))
    checks.append(_check_work_dir(settings))
    checks.append(_check_telegram(settings))
    checks.append(_check_youtube() if upload_enabled(settings) else
                  Check(YOUTUBE_CHECK, True, YOUTUBE_UNUSED, unused=True))
    return checks


def _check_telegram(settings: dict[str, Any] | None = None) -> Check:
    """텔레그램 알림: 설정 `[notify]`의 토큰·대상이 먼저, 없으면 Claude Code 텔레그램 플러그인 폴더. 값은 보여 주지 않는다.
    알림이 꺼져 있으면(`[notify] enabled = false`) 상태 `끔`이다."""
    from . import notify

    settings = settings if settings is not None else load_settings()
    try:
        if not notify.telegram_enabled(settings):
            return Check(TELEGRAM_CHECK, True, TELEGRAM_OFF, unused=True)
    except ValueError as e:  # `[notify] enabled`가 참거짓이 아님
        return Check(TELEGRAM_CHECK, False, f"설정 값 오류: {e}")
    found, source = notify.telegram_source(settings)
    return Check(TELEGRAM_CHECK, found is not None, f"설정됨 ({source})" if found is not None else
                 "없음(알림만 빠짐): docs/telegram.md를 보고 터미널에서 `uv run jiane-pd setup telegram`을 실행하세요")


def _cols(text: str) -> int:
    """터미널 칸 수(한글 등 넓은 글자는 2칸)."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * (width - _cols(text))


def _print_table(checks: Sequence[Check]) -> None:
    width = max(_cols(c.name) for c in [Check("항목", True, ""), *checks])
    print(f"{_pad('항목', width)}  상태  내용")
    for c in checks:
        state = "끔  " if c.unused else "OK  " if c.ok else "없음"
        print(f"{_pad(c.name, width)}  {state}  {c.detail}")


def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"{PRODUCT_NAME} 점검")
    warning = unsupported_device()
    if warning:
        print(f"{warning}\n")
    checks = doctor_checks()
    _print_table(checks)
    missing = [c.name for c in checks if not c.ok]
    required = [n for n in missing if n not in OPTIONAL_CHECKS]
    strict = [n for n in missing if n not in OPTIONAL_CHECKS or n in STRICT_CHECKS]
    if missing:
        print(f"\n빠진 항목: {', '.join(missing)}")
        if not required:
            print("(HDR 변환·인코더·작업 폴더·텔레그램·유튜브는 없어도 실행을 막지 않습니다. 유튜브는 업로드할 때만 확인합니다)")
        if YOUTUBE_CHECK in missing:
            print("유튜브: `jiane-pd youtube-login`을 다시 하세요")
        return 1 if args.strict and strict else 0
    print("\n모든 항목 OK")
    return 0


def default_services():
    """make·stage가 쓰는 진짜 모델·업로더·텔레그램(테스트에서 바꿔 끼운다)."""
    from .pipeline import Services

    return Services()


def preflight(settings: dict[str, Any]) -> list[Check]:
    """make 시작 전 doctor 필수 항목 중 빠진 것."""
    from .pipeline import required_missing

    checks = doctor_checks(settings, encoder=False)
    missing = set(required_missing(checks))
    return [c for c in checks if c.name in missing]


def _profile_stop(settings: dict[str, Any]) -> bool:
    """프로필(아이 이름·출생일)이 없거나 틀리면 오류를 내고 True(make·start·stage는 시작하지 않는다)."""
    problem = profile_problem(settings)
    if problem:
        print(f"오류: {problem}", file=sys.stderr)
    return problem is not None


def _folder(path: Path) -> Path | None:
    if not path.is_dir():
        print(f"오류: 폴더가 없습니다: {path}", file=sys.stderr)
        return None
    return path


def cmd_make(args: argparse.Namespace) -> int:
    from . import notify, pipeline

    folder = _folder(args.folder)
    if folder is None:
        return 1
    settings = load_settings()
    if _profile_stop(settings):
        return 1
    upload = resolve_upload(args, settings)
    try:
        selected = pipeline.select_stages(args.from_stage, args.until, upload)
        qa_mode = qa_option(args)
    except (pipeline.PipelineError, ValueError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    missing = preflight(settings)
    services = default_services()
    problem = upload_problem() if pipeline.UPLOAD_STAGE in selected and services.uploader is None else None
    if problem:
        print(f"오류: 유튜브 토큰 문제로 시작하지 않습니다(업로드 없이 하려면 --no-upload): {problem}", file=sys.stderr)
        notify.notify_failure(services.get_notifier(), "doctor", f"유튜브 토큰 문제: {problem}", None)
        return 1
    if missing:
        _print_table(missing)
        names = ", ".join(c.name for c in missing)
        print(f"\n오류: doctor 필수 항목이 빠져 시작하지 않습니다: {names}", file=sys.stderr)
        notify.notify_failure(services.get_notifier(), "doctor", f"필수 항목 빠짐: {names}", None)
        return 1
    outcome = pipeline.make(folder, settings=settings, from_stage=args.from_stage, until=args.until,
                            upload=upload, services=services, qa=qa_mode,
                            cache=not args.no_cache)
    if not outcome.ok:
        print(f"오류: {outcome.failed_stage} 단계 실패: {notify.one_line(outcome.error or '')}", file=sys.stderr)
    return outcome.exit_code


def cmd_stage(args: argparse.Namespace) -> int:
    from . import notify, pipeline

    folder = _folder(args.folder)
    if folder is None:
        return 1
    settings = load_settings()
    if _profile_stop(settings):
        return 1
    outcome = pipeline.run_stage(folder, args.name, settings=settings, services=default_services(),
                                 cache=not args.no_cache)
    if not outcome.ok:
        print(f"오류: {args.name} 단계 실패: {notify.one_line(outcome.error or '')}", file=sys.stderr)
    return outcome.exit_code


def clear_render_cache(folder: Path) -> int | None:
    """`start --no-cache`: 띄울 make 프로세스에는 옵션을 넘기지 않고, 주차 폴더의 렌더 캐시 열쇠를 지워 다음 렌더가
    모든 구간·묶음을 새로 만들게 한다. 이미 실행 중이면(지우면 도는 렌더가 섞인다) 지우지 않고 None."""
    from . import launcher, render
    from .workspace import Workspace

    ws = Workspace(folder)
    if launcher.is_running(launcher.read_state(ws)):
        return None
    return render.clear_cache(ws.render_dir)


def cmd_start(args: argparse.Namespace) -> int:
    from . import cleanup, launcher, pipeline

    folder = _folder(args.folder)
    if folder is None:
        return 1
    settings = load_settings()
    if _profile_stop(settings):
        return 1
    upload = resolve_upload(args, settings)
    try:
        selected = pipeline.select_stages(args.from_stage, None, upload)
        qa_mode = qa_option(args)
    except (pipeline.PipelineError, ValueError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    problem = upload_problem() if pipeline.UPLOAD_STAGE in selected else None
    if problem:
        print(f"오류: 유튜브 토큰 문제로 시작하지 않습니다(업로드 없이 하려면 --no-upload): {problem}", file=sys.stderr)
        return 1
    if args.no_cache:
        cleared = clear_render_cache(folder)
        if cleared is not None:
            print(f"렌더 캐시 열쇠 {cleared}개를 지웠습니다(--no-cache, 이번 렌더는 모든 구간을 새로 만듭니다)")
    try:
        result = launcher.start(folder, args.from_stage, qa=qa_mode, upload=upload,
                                working_tree=args.working_tree)
    except OSError as e:
        print(f"오류: 실행을 띄우지 못했습니다: {e}", file=sys.stderr)
        return 1
    for note in result.notes:
        print(note)
    print(result.message)
    notice = cleanup.disk_notice(folder) if result.started else None
    if notice:
        print(notice)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    import json

    from . import launcher

    folder = _folder(args.folder)
    if folder is None:
        return 1
    s = launcher.status(folder)
    print(json.dumps(s, ensure_ascii=False, indent=2) if args.json else launcher.format_status(s))
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    from . import launcher

    folder = _folder(args.folder)
    if folder is None:
        return 1
    ok, message = launcher.stop(folder)
    print(message)
    return 0 if ok else 1


def cmd_youtube_login(args: argparse.Namespace) -> int:
    from . import youtube

    try:
        creds = youtube.login(open_browser=not args.no_browser, edit=args.edit)
        title = youtube.channel_title(creds)
    except youtube.YouTubeError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    print(f"유튜브 로그인 완료. 업로드 채널: {title}")
    print(f"토큰을 저장했습니다: {youtube.token_path()}")
    print("채널이 다르면 youtube-login을 다시 실행해 브라우저에서 올바른 채널(브랜드 계정)을 고르세요.")
    return 0


def cmd_locate(args: argparse.Namespace) -> int:
    import json

    from . import locate

    folder = _folder(args.folder)
    if folder is None:
        return 1
    try:
        t0, t1 = locate.parse_range(args.when)
        rows = locate.to_source(folder, t0, t1, settings=load_settings())
    except locate.LocateError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    print(json.dumps(rows, ensure_ascii=False, indent=2) if args.json else locate.format_rows(rows))
    note = locate.basis_note(folder)
    if note:
        print(note, file=sys.stderr if args.json else sys.stdout)  # JSON 출력은 깨지지 않게 안내를 stderr로
    return 0


def cmd_cover(args: argparse.Namespace) -> int:
    from . import cover_cmd, locate

    folder = _folder(args.folder)
    if folder is None:
        return 1
    try:
        cover_cmd.run(folder, args.when, sticker=args.sticker, pixel=args.pixel, blur=args.blur, place=args.place,
                      whole_clip=args.whole_clip, do_apply=args.apply, grid=args.grid, boxes=args.box,
                      settings=load_settings())
    except (cover_cmd.CoverError, locate.LocateError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    return 0


def cmd_request(args: argparse.Namespace) -> int:
    from . import edit_requests, locate

    folder = _folder(args.folder)
    if folder is None:
        return 1
    try:
        edit_requests.run(folder, args.kind, args.when, settings=load_settings())
    except (edit_requests.RequestError, locate.LocateError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    return 0


def cmd_caption(args: argparse.Namespace) -> int:
    from . import caption_cmd, locate

    folder = _folder(args.folder)
    if folder is None:
        return 1
    try:
        caption_cmd.run(folder, args.when, text=args.text, delete=args.delete, move=args.move, pick=args.pick,
                        current=args.current, settings=load_settings())
    except caption_cmd.StaleError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    except (caption_cmd.CaptionError, locate.LocateError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    from . import setup_cmd, telegram_setup

    return {"status": setup_cmd.cmd_status, "show": setup_cmd.cmd_show, "apply": setup_cmd.cmd_apply,
            "telegram": telegram_setup.cmd_telegram, "music": setup_cmd.cmd_music}[args.action](args)


def _add_setup_parser(sub: Any) -> None:
    su = sub.add_parser("setup", help="설치 인터뷰의 답을 설정에 넣고(apply) 설정 상태를 보여 주고(status, show) 텔레그램 알림을 설정한다(telegram). 기본 음원을 음원 폴더에 넣는다(music)",
                        description="설치 인터뷰와 설정. 인터뷰 절차는 docs/agent/setup-interview.md를 따른다.")
    action = su.add_subparsers(dest="action", required=True)
    s1 = action.add_parser("status", help="설정됐는지, 빠진 항목, 설정 파일 경로, 에이전트, 작업 폴더, 업로드 여부, 부모 사진 수")
    s1.add_argument("--json", action="store_true", help="JSON으로 출력")
    s2 = action.add_parser("show", help="지금 프로필과 옵션을 보여 준다")
    s3 = action.add_parser("apply", help="답 JSON을 검증해 사용자 설정에 겹쳐 쓰고 작업 폴더 뼈대와 부모 사진 폴더를 만든다")
    s3.add_argument("--answers", required=True, type=Path, metavar="JSON파일",
                    help="인터뷰 답(schemas/setup.schema.json). 준 키만 바꾼다")
    s3.add_argument("--dry-run", action="store_true", help="검증만 하고 쓰지 않는다(쓸 설정을 보여 준다)")
    s4 = action.add_parser("telegram", help="텔레그램 알림을 설정한다(터미널에서 직접 실행. 봇 토큰을 숨김 입력으로 받는다)",
                           description="텔레그램 알림 설정. 봇 토큰을 숨김 입력으로 받아 확인하고, 이 봇에게 말을 건 대화를 "
                                       "찾아 시험 메시지를 보낸 뒤 사용자 설정 [notify]에 저장한다. 터미널에서 직접 "
                                       "실행한다(--test, --off, --on은 터미널이 아니어도 된다). 안내: docs/telegram.md")
    only = s4.add_mutually_exclusive_group()
    only.add_argument("--test", action="store_true", help="지금 쓰는 알림 설정으로 시험 메시지를 보낸다(토큰을 묻지 않는다)")
    only.add_argument("--off", action="store_true",
                      help="텔레그램 알림을 끈다([notify] enabled = false. 설정 파일의 토큰과 대화 번호도 비운다)")
    only.add_argument("--on", action="store_true", help="텔레그램 알림을 다시 켠다([notify] enabled = true)")
    s5 = action.add_parser("music", help="기본 음원(music/) 가운데 음원 폴더에 없는 것만 음원 폴더로 복사한다",
                           description="지안해PD에 든 기본 음원(music/)을 설정의 음원 폴더로 복사한다. 음원 폴더에 같은 "
                                       "이름의 파일이 있으면 덮어쓰지 않고 빠진 것만 넣는다. 기본 음원이 없으면 "
                                       "docs/music-library.md대로 직접 넣는다.")
    for parser in (s1, s2, s3, s4, s5):
        parser.set_defaults(func=cmd_setup)


def cmd_clean(args: argparse.Namespace) -> int:
    from . import cleanup
    from .workspace import Workspace

    folder = _folder(args.folder)
    if folder is None:
        return 1
    ws = Workspace(folder)
    why = cleanup.blocked(ws)
    if why:
        print(f"오류: {why}", file=sys.stderr)
        return 1
    found = cleanup.leftovers(ws, everything=args.all)
    if not found.items:
        print("정리할 중간 파일이 없습니다")
        return 0
    for label, _, size in found.items:
        print(f"  {label}: {cleanup.gb(size)}")
    if not args.apply:
        print(f"모두 {cleanup.gb(found.total)}를 지울 수 있습니다. 아직 지우지 않았습니다(지우려면 --apply).")
    else:
        try:
            freed = cleanup.remove(ws, found)
        except (cleanup.CleanError, OSError) as e:
            print(f"오류: 정리하지 못했습니다: {e}", file=sys.stderr)
            return 1
        print(f"중간 파일 {cleanup.gb(freed)}를 지웠습니다.")
    print("원본, 완성본, 편집 기록은 그대로입니다. 이 주차를 나중에 고치면 지운 파일을 다시 만드느라 렌더가 더 오래 걸립니다.")
    return 0


def cmd_meta(args: argparse.Namespace) -> int:
    from .stages import publish
    from .stages.plan import StageError

    folder = _folder(args.folder)
    if folder is None:
        return 1
    description = None
    if args.description_file is not None:
        try:
            description = Path(args.description_file).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as e:
            print(f"오류: 설명 파일을 읽지 못했습니다(UTF-8이어야 합니다): {e}", file=sys.stderr)
            return 2
    if args.title is None and description is None and args.thumbnail is None and not args.rebuild_description:
        print("오류: 고칠 것이 없습니다(--title, --description-file, --thumbnail, --rebuild-description 중 하나)",
              file=sys.stderr)
        return 2
    try:
        done = publish.update_meta(folder, title=args.title, description=description, thumbnail=args.thumbnail,
                                   rebuild=args.rebuild_description, settings=load_settings(),
                                   uploader=default_services().uploader)
    except StageError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    print(f"고쳤습니다(다시 올리지 않음): {done.get('url') or done.get('video_id')}")
    print(f"제목: {done.get('title')}")
    if args.thumbnail is not None:
        print(f"썸네일: {done.get('thumbnail')}")
    return 0


NO_CACHE_HELP = "렌더 캐시를 쓰지 않고 모든 구간·묶음을 새로 만든다(설정 [render] cache)"
QA_CHOICES = ("full", "auto", "skip")
QA_HELP = ("검수 모드: full(자동 검사 + 검수자), auto(자동 검사만), skip(검수 없이 통과로 기록). "
           "기본은 이미 한 번 완성한 주차(올린 기록이 있거나, 업로드를 끈 실행이면 검수까지 마친 기록이 있음)를 "
           "다시 만들 때 auto, 처음이면 full")
SKIP_QA_HELP = "--qa skip과 같다(사용자가 이미 확인한 다시 만들기)"


def qa_option(args: argparse.Namespace) -> str | None:
    """`--qa`·`--skip-qa`를 검수 모드 하나로(None이면 pipeline이 기본값을 정한다). 둘이 어긋나면 ValueError."""
    mode = getattr(args, "qa", None)
    if getattr(args, "skip_qa", False):
        if mode not in (None, "skip"):
            raise ValueError(f"--skip-qa와 --qa {mode}를 함께 쓸 수 없습니다")
        return "skip"
    return mode


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jiane-pd", description=f"{PRODUCT_NAME} — 아이의 주간 영상과 이벤트 영상 편집 하네스")
    p.add_argument("--version", action="version", version=f"{PRODUCT_NAME} (%(prog)s) {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    mk = sub.add_parser("make", help="입력 폴더의 원본으로 영상을 만든다(업로드를 켰으면 비공개로 올린다)")
    mk.add_argument("folder", type=Path, help="원본 영상 폴더")
    mk.add_argument("--from", dest="from_stage", choices=STAGES, metavar="단계",
                    help="이 단계부터 다시 실행(끝난 단계여도). 단계: " + ", ".join(STAGES))
    mk.add_argument("--until", choices=STAGES, metavar="단계", help="이 단계까지만 실행")
    _add_upload_flags(mk)
    mk.add_argument("--qa", choices=QA_CHOICES, default=None, help=QA_HELP)
    mk.add_argument("--skip-qa", action="store_true", help=SKIP_QA_HELP)
    mk.add_argument("--no-cache", action="store_true", help=NO_CACHE_HELP)
    mk.set_defaults(func=cmd_make)

    dr = sub.add_parser("doctor", help="도구·글꼴·스티커·로컬 설정을 점검한다")
    dr.add_argument("--strict", action="store_true", help="빠진 항목이 있으면 종료 코드 1")
    dr.set_defaults(func=cmd_doctor)

    _add_setup_parser(sub)

    st = sub.add_parser("stage", help="한 단계만 실행한다(끝난 단계여도 다시)")
    st.add_argument("name", choices=STAGES, help="단계 이름")
    st.add_argument("folder", type=Path, help="원본 영상 폴더")
    st.add_argument("--no-cache", action="store_true", help=NO_CACHE_HELP)
    st.set_defaults(func=cmd_stage)

    sa = sub.add_parser("start", help="make를 대화·터미널과 분리된 독립 프로세스로 띄우고 바로 끝난다")
    sa.add_argument("folder", type=Path, help="원본 영상 폴더")
    sa.add_argument("--from", dest="from_stage", choices=STAGES, metavar="단계",
                    help="이 단계부터 다시 실행. 단계: " + ", ".join(STAGES))
    _add_upload_flags(sa)
    sa.add_argument("--qa", choices=QA_CHOICES, default=None, help=QA_HELP)
    sa.add_argument("--skip-qa", action="store_true", help=SKIP_QA_HELP)
    sa.add_argument("--working-tree", action="store_true",
                    help="커밋된 코드 사본(설정 폴더/runs/<해시>) 대신 작업 폴더의 코드(미커밋 변경 포함)로 실행")
    sa.add_argument("--no-cache", action="store_true", help=NO_CACHE_HELP)
    sa.set_defaults(func=cmd_start)

    ss = sub.add_parser("status", help="실행 상태(현재 단계, 진행, 한도 대기, 오류, 결과)를 보여 준다")
    ss.add_argument("folder", type=Path, help="원본 영상 폴더")
    ss.add_argument("--json", action="store_true", help="JSON으로 출력")
    ss.set_defaults(func=cmd_status)

    so = sub.add_parser("stop", help="실행 중인 make를 끝낸다(끝난 단계는 남아 다음 start가 이어 간다)")
    so.add_argument("folder", type=Path, help="원본 영상 폴더")
    so.set_defaults(func=cmd_stop)

    yt = sub.add_parser("youtube-login", help="유튜브 업로드용 OAuth 첫 로그인(토큰을 기기별 설정 폴더에 저장)")
    yt.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않고 주소만 보여 준다")
    yt.add_argument("--edit", action="store_true",
                    help="올린 영상을 고치는 권한(youtube.force-ssl)도 받는다(`meta`로 제목·설명을 고칠 때만 필요)")
    yt.set_defaults(func=cmd_youtube_login)

    lc = sub.add_parser("locate", help="완성본 시각(범위)이 원본의 어느 clip·몇 초인지 보여 준다")
    lc.add_argument("folder", type=Path, help="원본 영상 폴더")
    lc.add_argument("when", help="완성본 시각 M:SS, H:MM:SS, 초 또는 범위 A-B(예: 5:00-5:30)")
    lc.add_argument("--json", action="store_true", help="JSON으로 출력")
    lc.set_defaults(func=cmd_locate)

    cv = sub.add_parser("cover", help="완성본 시각(범위)을 가림.txt에 원본 기준 줄로 더하고 확인 시트를 만든다")
    cv.add_argument("folder", type=Path, help="원본 영상 폴더")
    cv.add_argument("when", help="가릴 완성본 시각 또는 범위 A-B(예: 5:00-5:30)")
    how = cv.add_mutually_exclusive_group()
    how.add_argument("--sticker", metavar="이름", help="가림 스티커 이름(assets/stickers, 기본 bear)")
    how.add_argument("--pixel", action="store_true", help="스티커 대신 그 영역을 픽셀화")
    how.add_argument("--blur", action="store_true", help="스티커 대신 그 영역을 흐리게")
    cv.add_argument("--place", metavar="위치", help="bottom(기본), top, center, left, right 또는 x,y,w,h(화면 비율)")
    cv.add_argument("--whole-clip", action="store_true", help="그 장면(clip)의 원본 전체(0-end)를 가린다")
    cv.add_argument("--grid", action="store_true",
                    help="확인 시트에 10칸 눈금과 비율 숫자를 그린다(따라갈 상자 x,y,w,h를 읽어 적기용)")
    cv.add_argument("--box", action="append", metavar='"@초 x,y,w,h"',
                    help='따라갈 상자(원본 초, 화면 비율). 여러 번 가능. 예: --box "@12.0 0.4,0.5,0.2,0.3". '
                         "같은 범위 줄이 이미 있으면 그 줄 아래에 더한다")
    cv.add_argument("--apply", action="store_true",
                    help="지금 edl.json에 가림만 다시 적용(편집자를 부르지 않아 컷은 그대로). 다음 start는 render부터")
    cv.set_defaults(func=cmd_cover)

    rq = sub.add_parser("request", help="완성본 범위를 편집요청.txt에 빼기·넣기 줄(원본 기준)로 더한다. 다음 start는 story부터")
    rq.add_argument("folder", type=Path, help="원본 영상 폴더")
    rq.add_argument("kind", choices=["빼기", "넣기"], help="빼기(그 장면을 뺀다) 또는 넣기(그 장면을 꼭 넣는다)")
    rq.add_argument("when", help="완성본 시각 범위 A-B(예: 5:00-5:30)")
    rq.set_defaults(func=cmd_request)

    cp = sub.add_parser("caption", help="완성본 시각 근처의 자막·말풍선 하나를 고친다(Claude 없이). 다음 start는 render부터")
    cp.add_argument("folder", type=Path, help="원본 영상 폴더")
    cp.add_argument("when", help="완성본 시각 M:SS, H:MM:SS 또는 초. 앞뒤 1.5초 안에 떠 있는 것을 찾는다")
    fix = cp.add_mutually_exclusive_group()
    fix.add_argument("--text", metavar="새 글", help="글을 바꾼다")
    fix.add_argument("--delete", action="store_true", help="지운다")
    fix.add_argument("--move", type=float, metavar="초",
                     help="완성본 기준으로 그 초만큼 옮긴다(음수면 앞당김, 예: --move -0.5)")
    cp.add_argument("--pick", type=int, metavar="번호", help="여럿이면 목록의 번호로 고른다")
    cp.add_argument("--current", action="store_true",
                    help="유튜브에 올라간 판과 지금 편집 목록이 달라도 지금 판(edl.json) 기준으로 고친다")
    cp.set_defaults(func=cmd_caption)

    from .event.commands import add_parser as add_event_parser

    add_event_parser(sub)
    cl = sub.add_parser("clean", help="끝난 주차의 렌더 중간 파일을 보여 주고 --apply로 지운다(원본·완성본·편집 기록은 남김)")
    cl.add_argument("folder", type=Path, help="원본 영상 폴더")
    cl.add_argument("--all", action="store_true", help="구간 파일까지 지운다(다시 고치면 렌더를 처음부터)")
    cl.add_argument("--apply", action="store_true", help="실제로 지운다(없으면 크기만 보여 준다)")
    cl.set_defaults(func=cmd_clean)
    mt = sub.add_parser("meta", help="올린 영상의 제목·설명·썸네일만 고친다(다시 올리지 않음)")
    mt.add_argument("folder", type=Path, help="원본 영상 폴더")
    mt.add_argument("--title", metavar="글", help="새 제목")
    mt.add_argument("--description-file", type=Path, metavar="파일",
                    help="새 설명 파일(UTF-8). --rebuild-description과 함께 주면 본문으로 쓰고 챕터·크레딧·끝 줄을 붙인다")
    mt.add_argument("--thumbnail", type=Path, metavar="이미지", help="새 썸네일 이미지(1280×720 JPG로 바꿔 올림)")
    mt.add_argument("--rebuild-description", action="store_true",
                    help="편집 기록으로 설명(작가 본문+챕터+음원 크레딧+끝 줄)을 다시 짓는다")
    mt.set_defaults(func=cmd_meta)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # 콘솔 인코딩이 한글을 못 써도 죽지 않게
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

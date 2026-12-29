"""설정 읽기와 외부 도구(ffmpeg·ffprobe·claude·codex) 경로 찾기.

설정은 저장소의 `config/default.toml`(기본값)에 로컬 설정 파일을 겹쳐 만든다.
로컬 설정은 환경 변수 `JIANEPD_SETTINGS`가 가리키는 파일, 없으면 기기별 설정 폴더(`app_dir()`)의
`settings.toml`이다.

기기마다 다른 값은 여기서 OS에 맞춰 정한다.
- 설정·인증 폴더 `app_dir()`: 환경 변수 `JIANEPD_HOME`이 있으면 그 폴더. 없으면 Windows `%APPDATA%\\jianepd`,
  Mac `~/Library/Application Support/jianepd`, 그 밖 `$XDG_CONFIG_HOME/jianepd`(없으면 `~/.config/jianepd`)
- 작업 폴더 `work_dir`(비면): Windows `~/Videos/jiane-pd`, Mac `~/Movies/jiane-pd`, 그 밖 `~/Videos/jiane-pd`.
  주차 폴더 안의 중간 파일 폴더 이름은 `_jianepd`다.
- 음원 폴더 `library_dir`(비면): `<work_dir>/_library`
- 시간대 `timezone`(비면): OS 현지 시간대(`timezone_of`)
- 최종 코덱 `output.codec = "auto"`와 구간 인코더: 이 기기에서 되는 그래픽 인코더를 시험해 고른다
  (`encoders.py`: Windows `hevc_nvenc` → `hevc_qsv` → `hevc_amf`, Mac `hevc_videotoolbox`, 그 밖 `hevc_nvenc` →
  `hevc_qsv`, 모두 안 되면 `libx265`). 결과는 설정 폴더 `encoder.json`에 저장해 다시 쓴다.

`[edit]`의 컷 길이·완성 영상 길이 값은 `length_settings`가 검증해 돌려준다(틀리면 `SettingsError`). 단계 코드는
`settings["edit"]`의 이 값들을 직접 읽지 않고 이 함수로 읽는다.
"""

from __future__ import annotations

import copy
import datetime as dt
import glob
import json
import math
import os
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_PATH = REPO_ROOT / "config" / "default.toml"
ASSETS_DIR = REPO_ROOT / "assets"
SETTINGS_ENV = "JIANEPD_SETTINGS"
HOME_ENV = "JIANEPD_HOME"
# 설정 폴더 이름과 기본 작업 폴더 이름.
APP_NAME = "jianepd"
PRODUCT_NAME = "지안해PD"  # 사람에게 보이는 제품 이름(알림 머리말, 도움말, 제목 줄). 명령·폴더 이름과는 따로다
WORK_FOLDER_NAME = "jiane-pd"
AUTO = "auto"
# Mac에서 PATH에 없을 때 볼 Homebrew 폴더(Apple Silicon, Intel).
MAC_TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")


def _platform(platform: str | None = None) -> str:
    return platform or sys.platform


def app_dir(platform: str | None = None) -> Path | None:
    """기기별 설정·인증 폴더(로컬 설정, 유튜브 클라이언트·토큰). 정할 수 없으면 None.

    환경 변수 `JIANEPD_HOME`이 있으면 OS와 관계없이 그 폴더다."""
    forced = os.environ.get(HOME_ENV, "").strip()
    if forced:
        return Path(os.path.expanduser(forced))
    plat = _platform(platform)
    if plat == "win32":
        appdata = os.environ.get("APPDATA")
        return Path(appdata) / APP_NAME if appdata else None
    if plat == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / APP_NAME


def default_work_dir(platform: str | None = None) -> Path:
    """설정 `work_dir`이 비었을 때 쓰는 작업 폴더(주차별 원본 폴더와 `_library`가 있는 곳)."""
    videos = "Movies" if _platform(platform) == "darwin" else "Videos"
    return Path.home() / videos / WORK_FOLDER_NAME


class LocalTimezone(dt.tzinfo):
    """OS 현지 시간대. 시각마다 그때의 UTC 차이를 OS에 물으므로 서머타임이 있는 곳에서도 맞다."""

    @staticmethod
    def _local(when: dt.datetime | None) -> dt.datetime:
        # 시간대 없는 값의 astimezone()은 그 값을 OS 현지 시각으로 본다.
        return (when.replace(tzinfo=None) if when is not None else dt.datetime.now()).astimezone()

    def utcoffset(self, when: dt.datetime | None) -> dt.timedelta | None:
        return self._local(when).utcoffset()

    def dst(self, when: dt.datetime | None) -> dt.timedelta | None:
        return None

    def tzname(self, when: dt.datetime | None) -> str | None:
        return self._local(when).tzname()

    def fromutc(self, when: dt.datetime) -> dt.datetime:
        local = when.replace(tzinfo=dt.timezone.utc).astimezone()
        return local.replace(tzinfo=self)

    def __repr__(self) -> str:
        return "LocalTimezone()"


LOCAL_TIMEZONE = LocalTimezone()


def timezone_of(settings: dict[str, Any] | None = None) -> dt.tzinfo:
    """설정 `timezone`의 시간대 객체. 빈 값이면 OS 현지 시간대, 값이 있으면 그 이름(예: `Asia/Seoul`).

    `settings`를 안 주면 설정을 읽는다."""
    if settings is None:
        settings = load_settings()
    name = str(settings.get("timezone") or "").strip()
    return ZoneInfo(name) if name else LOCAL_TIMEZONE


NTSC_RATES = {29.97: "30000/1001", 59.94: "60000/1001", 23.976: "24000/1001"}


def rate_str(fps: float) -> str:
    """ffmpeg에 넘길 프레임 속도. 29.97·59.94·23.976은 정확한 분수(30000/1001 등)로 쓴다(원본 프레임을 그대로 두려고)."""
    f = float(fps)
    for approx, exact in NTSC_RATES.items():
        if abs(f - approx) < 0.01:
            return exact
    s = f"{f:.4f}".rstrip("0").rstrip(".")
    return s or "0"


def platform_codec(platform: str | None = None, settings: dict[str, Any] | None = None) -> str:
    """`output.codec = "auto"`일 때의 코덱: 저장된 탐지 결과, 없으면 탐지한다(`encoders.resolve`).

    되는 그래픽 인코더가 없으면 libx265. `settings`는 ffmpeg 경로(`tools.ffmpeg`)를 찾는 데만 쓴다."""
    from . import encoders

    return encoders.resolve(find_tool("ffmpeg", settings), _platform(platform)).codec


def codec_is_auto(settings: dict[str, Any] | None = None) -> bool:
    """`output.codec`이 `auto`(또는 빈 값)인가. `settings`를 안 주면 기기별 값을 채우기 전의 설정 파일을 본다."""
    if settings is None:
        settings = with_local(_read_toml(DEFAULT_SETTINGS_PATH), load_local_settings())
    return str((settings.get("output") or {}).get("codec") or AUTO).strip().lower() == AUTO


class SettingsError(ValueError):
    """설정 값이 틀렸다(실행을 시작할 때 멈춘다)."""


# `[edit]` 길이 값의 기본값과 범위. 코드의 다른 곳은 이 값을 직접 적지 않고 `length_settings`로 읽는다.
MAX_TAKE_DEFAULT_S = 60.0  # 한 컷 상한 `max_take_s`
MAX_TAKE_MIN_S = 15.0
MAX_TAKE_MAX_S = 120.0
MAX_CUT_DEFAULT_S = 30.0  # 권장 장면 길이 `max_cut_s`
MAX_CUT_LIMIT_S = 30.0  # 권장 장면 길이의 상한(편집자 스키마의 조각 상한과 같다)
TARGET_MIN_DEFAULT_S = 900.0  # 완성 영상 길이 `target_min_s`·`target_max_s`
TARGET_MAX_DEFAULT_S = 1200.0
TARGET_TOLERANCE_DEFAULT_S = 30.0


@dataclass(frozen=True)
class LengthSettings:
    """검증을 마친 `[edit]` 길이 값(초). `warnings`는 줄여 쓴 값의 안내."""

    max_take_s: float
    max_cut_s: float
    target_min_s: float
    target_max_s: float
    tolerance_s: float
    warnings: tuple[str, ...] = ()

    def facts(self) -> dict[str, float]:
        """프롬프트에 싣는 완성 영상 길이 값(지시문은 이 이름으로 부른다)."""
        return {"target_min_s": self.target_min_s, "target_max_s": self.target_max_s, "tolerance_s": self.tolerance_s}


def _edit_number(edit: Mapping[str, Any], key: str, default: float, errors: list[str]) -> float | None:
    raw = edit.get(key, default)
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        errors.append(f"[edit] {key}는 숫자(초)여야 한다: {raw!r}")
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        errors.append(f"[edit] {key}는 숫자(초)여야 한다: {raw!r}")
        return None
    if not math.isfinite(value):
        errors.append(f"[edit] {key}는 숫자(초)여야 한다: {raw!r}")
        return None
    return value


def length_settings(settings: Mapping[str, Any] | None) -> LengthSettings:
    """`[edit]`의 컷 길이·완성 영상 길이 값을 검증해 돌려준다. 없는 키는 기본값.

    - `max_take_s`(한 컷 상한)는 15~120초.
    - `max_cut_s`(권장 장면 길이)는 `max_take_s`와 30초를 넘지 않는다. 넘으면 줄여 쓰고 `warnings`에 남긴다.
    - `target_min_s`는 0보다 크고 `target_max_s`보다 작다. `target_tolerance_s`는 0 이상.
    틀린 값이 있으면 모두 모아 `SettingsError`."""
    edit = (settings or {}).get("edit") or {}
    if not isinstance(edit, Mapping):
        raise SettingsError(f"[edit]는 표여야 한다: {edit!r}")
    errors: list[str] = []
    take = _edit_number(edit, "max_take_s", MAX_TAKE_DEFAULT_S, errors)
    cut = _edit_number(edit, "max_cut_s", MAX_CUT_DEFAULT_S, errors)
    lo = _edit_number(edit, "target_min_s", TARGET_MIN_DEFAULT_S, errors)
    hi = _edit_number(edit, "target_max_s", TARGET_MAX_DEFAULT_S, errors)
    tol = _edit_number(edit, "target_tolerance_s", TARGET_TOLERANCE_DEFAULT_S, errors)
    if take is not None and not MAX_TAKE_MIN_S <= take <= MAX_TAKE_MAX_S:
        errors.append(f"[edit] max_take_s는 {MAX_TAKE_MIN_S:g}~{MAX_TAKE_MAX_S:g}초여야 한다: {take:g}")
    if cut is not None and cut <= 0:
        errors.append(f"[edit] max_cut_s는 0보다 커야 한다: {cut:g}")
    if lo is not None and lo <= 0:
        errors.append(f"[edit] target_min_s는 0보다 커야 한다: {lo:g}")
    if lo is not None and hi is not None and lo >= hi:
        errors.append(f"[edit] target_min_s({lo:g})는 target_max_s({hi:g})보다 작아야 한다")
    if tol is not None and tol < 0:
        errors.append(f"[edit] target_tolerance_s는 0 이상이어야 한다: {tol:g}")
    if errors:
        raise SettingsError("설정 값이 틀렸다: " + "; ".join(errors))
    assert take is not None and cut is not None and lo is not None and hi is not None and tol is not None
    warnings: list[str] = []
    limit = min(take, MAX_CUT_LIMIT_S)
    if cut > limit + 1e-9:
        warnings.append(f"[edit] max_cut_s {cut:g}초는 한 컷 상한(max_take_s {take:g}초)과 {MAX_CUT_LIMIT_S:g}초를 "
                        f"넘을 수 없어 {limit:g}초로 줄여 쓴다")
        cut = limit
    return LengthSettings(take, cut, lo, hi, tol, tuple(warnings))


def duration_text(seconds: float) -> str:
    """초를 읽기 쉬운 글로: 900 → `15분`, 450 → `7분 30초`, 45 → `45초`. 코드 메시지에 설정 길이를 적을 때 쓴다."""
    total = float(seconds)
    if total < 0:
        return f"−{duration_text(-total)}"
    minutes, rest = divmod(round(total, 3), 60)
    rest_text = f"{rest:g}초"
    if minutes < 1:
        return rest_text
    return f"{int(minutes)}분" if rest < 1e-9 else f"{int(minutes)}분 {rest_text}"


def length_range_text(settings: Mapping[str, Any] | None) -> str:
    """설정의 완성 영상 길이 범위를 적은 글(예: `최소 15분 이상, 최대 20분 이하`)."""
    v = length_settings(settings)
    return f"최소 {duration_text(v.target_min_s)} 이상, 최대 {duration_text(v.target_max_s)} 이하"


def local_settings_path() -> Path | None:
    """로컬 설정 파일 경로. `JIANEPD_SETTINGS`가 있으면 그것, 없으면 설정 폴더(`app_dir()`) 아래."""
    env = os.environ.get(SETTINGS_ENV)
    if env:
        return Path(env)
    base = app_dir()
    return base / "settings.toml" if base else None


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _read_toml(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_local_settings(path: Path | None = None) -> dict[str, Any]:
    """로컬 설정만 읽는다. 파일이 없으면 빈 dict."""
    path = path if path is not None else local_settings_path()
    if path is None or not path.is_file():
        return {}
    return _read_toml(path)


def with_local(base: dict[str, Any], local: Mapping[str, Any]) -> dict[str, Any]:
    """기본 설정에 로컬 설정을 겹친다. 로컬이 `[models.<backend>] default`를 정했으면 기본 설정이 역할별로 권장한 모델은
    뺀다(사용자가 고른 모델에 권장 모델이 섞이지 않게). 로컬에 적은 역할 값은 그대로 쓴다."""
    base = copy.deepcopy(base)
    chosen = local.get("models")
    for name, table in (chosen.items() if isinstance(chosen, Mapping) else ()):
        built_in = (base.get("models") or {}).get(name)
        if isinstance(table, Mapping) and "default" in table and isinstance(built_in, dict):
            base["models"][name] = {k: v for k, v in built_in.items() if k in ("preview", "default")}
    return _deep_merge(base, dict(local))


def load_settings(path: Path | str | None = None) -> dict[str, Any]:
    """기본 설정에 로컬 설정을 겹친 dict를 돌려준다.

    `path`를 주면 그 파일을 로컬 설정으로 쓴다(없으면 `JIANEPD_SETTINGS` → 기기별 설정 폴더).
    비어 있는 기기별 값(`work_dir`, `library_dir`, `output.codec = "auto"`)은 이 기기의 OS에 맞춰 채운다.
    """
    settings = _read_toml(DEFAULT_SETTINGS_PATH)
    local = load_local_settings(Path(path) if path is not None else None)
    return resolve_platform(with_local(settings, local))


def resolve_platform(settings: dict[str, Any], platform: str | None = None) -> dict[str, Any]:
    """기기별 값을 채운 사본을 돌려준다. 이미 적힌 값은 그대로 둔다.

    `output.codec`이 `auto`면 저장된 인코더 탐지 결과를 쓰고 없으면 탐지한다. 인코더 이름이 적혀 있으면 탐지하지 않는다."""
    out = copy.deepcopy(settings)
    work = str(out.get("work_dir") or "").strip()
    work_path = Path(os.path.expanduser(work)) if work else default_work_dir(platform)
    out["work_dir"] = work_path.as_posix()
    lib = str(out.get("library_dir") or "").strip()
    out["library_dir"] = Path(os.path.expanduser(lib)).as_posix() if lib else (work_path / "_library").as_posix()
    output = out.setdefault("output", {})
    if codec_is_auto(out):
        output["codec"] = platform_codec(platform, out)
    return out


def _winget_candidates(name: str) -> list[Path]:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return []
    exe = name if name.lower().endswith(".exe") else f"{name}.exe"
    pattern = os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "ffmpeg-*", "bin", exe)
    # 버전이 여럿이면 이름순으로 가장 뒤(대개 최신)를 먼저 본다.
    return [Path(p) for p in sorted(glob.glob(pattern), reverse=True)]


def find_tool(name: str, settings: dict[str, Any] | None = None) -> str | None:
    """도구 실행 파일 경로를 찾는다: 설정 `tools.<name>` → PATH → (Mac) Homebrew 폴더 → (Windows) WinGet Gyan.FFmpeg 폴더.

    못 찾으면 None.
    """
    if settings is None:
        settings = load_settings()
    configured = str((settings.get("tools") or {}).get(name) or "").strip()
    if configured:
        if Path(configured).is_file():
            return str(Path(configured))
        found = shutil.which(configured)
        if found:
            return found
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "darwin":
        for d in MAC_TOOL_DIRS:
            if (Path(d) / name).is_file():
                return str(Path(d) / name)
    for cand in _winget_candidates(name):
        if cand.is_file():
            return str(cand)
    return None

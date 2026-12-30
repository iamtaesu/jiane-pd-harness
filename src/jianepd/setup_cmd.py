"""`jiane-pd setup`: 설치 인터뷰의 답을 사용자 설정(`settings.toml`)에 넣고, 설정 상태를 보여 준다.

- `setup status [--json]`: 설정됐는지(`configured`), 빠진 항목(`missing`), 설정 파일 경로, 고른 backend, 작업 폴더,
  업로드 여부, 부모 사진 폴더와 사진 수(`faces_dir`, `faces`). 사진은 선택이라 없어도 `missing`에 넣지 않는다. 늘
  종료 코드 0.
- `setup show`: 지금 프로필과 옵션을 사람이 읽는 글로.
- `setup apply --answers <JSON 파일> [--dry-run]`: 답을 `schemas/setup.schema.json`과 추가 규칙으로 검증하고, 있던
  사용자 설정에 겹쳐 쓴다(답에 없는 키와 모르는 키는 그대로 둔다. `people`은 답에 있으면 통째로 바꾼다). 작업
  폴더와 음원 폴더 뼈대, 부모 사진을 넣을 폴더(설정 폴더의 `faces/아빠`, `faces/엄마`)를 만든다. 검증에 실패하면 항목별 오류를 내고 종료 코드 2. 기본 음원(`music/`)이 있고
  음원 폴더에 음원이 하나도 없으면 기본 음원을 음원 폴더로 복사한다(실패해도 설정 적용은 성공이다).
- `setup music`: 기본 음원 가운데 음원 폴더에 없는 것만 복사한다. 기본 음원이 없거나 실패한 파일이 있으면
  종료 코드 1.

답 JSON의 키와 설정 키의 대응(`to_settings`):

    agent            → [agent] backend
    child            → [child] name, birth_date(TOML 날짜), nicknames
    people_groups    → people_groups
    people           → [[people]] group, name, title
    captions         → [captions] mode
    bgm              → [sound] bgm
    transit_speedup  → [edit] transit_speedup
    max_take_s       → [edit] max_take_s, max_cut_s = min(30, max_take_s)
    length           → [edit] target_min_s, target_max_s (분 → 초)
    week_start       → [week] start_day
    quality          → [output] width, height (4k 3840×2160, 1080p 1920×1080)
    work_dir         → work_dir
    youtube          → [publish] upload, letter_from, credit
    subscription_only → [claude] subscription_only (인터뷰에서는 묻지 않는다)
    codex_subscription_only → [codex] subscription_only (인터뷰에서는 묻지 않는다)

이 모듈은 `config.load_settings()`를 쓰지 않는다(그 함수는 인코더를 탐지하느라 ffmpeg를 돌릴 수 있다). 기본 설정에
사용자 설정만 겹쳐 읽고, 작업 폴더·음원 폴더는 `folders`가 같은 규칙으로 구한다.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

from . import config, faces, profile, settings_io

SCHEMA_PATH = config.REPO_ROOT / "schemas" / "setup.schema.json"
INTERVIEW_DOC = "docs/agent/setup-interview.md"
QUALITY_SIZES = {"4k": (3840, 2160), "1080p": (1920, 1080)}
# 설치 때 만드는 음원 폴더 뼈대(음원 폴더 기준). 음원 파일은 사용자가 받아 넣는다.
LIBRARY_SKELETON = ("bgm/행복", "bgm/밝음", "bgm/잔잔", "sfx/pop")
# 저장소에 든 기본 음원. 모양은 음원 폴더와 같다(`bgm/<분위기>/`, `sfx/<종류>/`).
BUNDLED_MUSIC_DIR = config.REPO_ROOT / "music"
MUSIC_KINDS = ("bgm", "sfx")
MUSIC_EXTS = (".mp3", ".wav")  # `stages.sound.AUDIO_EXTS`와 같다
CREDIT_SUFFIX = ".credit.txt"
MUSIC_DOC = "docs/music-library.md"
MUSIC_COMMAND = "uv run jiane-pd setup music"
GROUP_LABELS = {"friends": "친구·주변 지인", "family": "가족", "others": "기타"}
WEEK_DAY_LABELS = {"mon": "월요일", "tue": "화요일", "wed": "수요일", "thu": "목요일", "fri": "금요일",
                   "sat": "토요일", "sun": "일요일"}
CAPTION_LABELS = {"full": "대화 장면의 말을 모두 자막으로(full)", "point": "포인트 자막만(point)"}
# status의 빠진 항목 이름.
MISSING_NAME = "아이 이름"
MISSING_BIRTH = "출생일"
MISSING_BIRTH_FORMAT = "출생일(형식 오류)"
MISSING_PEOPLE = "주변 사람 목록(형식 오류)"
MISSING_VALUES = "설정 값(오류)"
MISSING_FILE = "설정 파일(읽기 오류)"
MISSING_YOUTUBE = "유튜브 로그인"
_JSON_TYPES = {"string": "글", "number": "숫자", "integer": "정수", "boolean": "true/false", "array": "목록",
               "object": "객체", "null": "null"}


# ---- 설정 읽기 ----
def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def merged_settings(local: Mapping[str, Any]) -> dict[str, Any]:
    """저장소 기본 설정에 사용자 설정을 겹친 것(기기별 값은 채우지 않는다)."""
    return config.with_local(settings_io.read(config.DEFAULT_SETTINGS_PATH), local)


def folders(settings: Mapping[str, Any]) -> tuple[Path, Path]:
    """(작업 폴더, 음원 폴더). `config.resolve_platform`과 같은 규칙: 빈 값이면 OS 기본 위치, `<작업 폴더>/_library`."""
    work_text = str(settings.get("work_dir") or "").strip()
    work = Path(os.path.expanduser(work_text)) if work_text else config.default_work_dir()
    lib_text = str(settings.get("library_dir") or "").strip()
    return work, (Path(os.path.expanduser(lib_text)) if lib_text else work / "_library")


# ---- 답 검증 ----
def _schema_message(err: Any) -> str:
    kind, want, got = err.validator, err.validator_value, err.instance
    if kind == "enum":
        return f"{', '.join(str(v) for v in want)} 중 하나여야 합니다: {got!r}"
    if kind == "type":
        names = [want] if isinstance(want, str) else list(want)
        return f"{' 또는 '.join(_JSON_TYPES.get(n, n) for n in names)}이어야 합니다: {got!r}"
    if kind == "required":
        missing = [k for k in want if not isinstance(got, Mapping) or k not in got]
        return f"빠진 키: {', '.join(missing)}"
    if kind == "additionalProperties":
        known = set((err.schema.get("properties") or {}))
        extra = [str(k) for k in got if k not in known]
        return f"모르는 키: {', '.join(extra)} (쓸 수 있는 키: {', '.join(sorted(known))})"
    if kind == "minimum":
        return f"{want:g} 이상이어야 합니다: {got!r}"
    if kind == "maximum":
        return f"{want:g} 이하여야 합니다: {got!r}"
    if kind == "exclusiveMinimum":
        return f"{want:g}보다 커야 합니다: {got!r}"
    if kind == "minLength":
        return "비어 있으면 안 됩니다"
    if kind == "maxLength":
        return f"너무 깁니다(최대 {want}자)"
    if kind == "pattern":
        return f"형식이 틀렸습니다(YYYY-MM-DD): {got!r}" if err.absolute_path and \
            err.absolute_path[-1] == "birth_date" else f"형식이 틀렸습니다: {got!r}"
    if kind == "uniqueItems":
        return "겹친 값이 있습니다"
    return str(err.message)


def _item(path: Any) -> str:
    """오류 항목 이름: `child.birth_date`, `people[2].name`(사람 번호는 1부터), 최상위는 `답`."""
    out = ""
    for part in path:
        out += f"[{part + 1}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "답"


def schema_errors(answers: Any) -> list[str]:
    """답 스키마 위반 목록(`항목: 내용`). 통과하면 빈 목록."""
    import jsonschema

    schema = load_schema()
    validator = jsonschema.validators.validator_for(schema)(schema)
    errors = sorted(validator.iter_errors(answers), key=lambda e: [str(p) for p in e.absolute_path])
    return [f"{_item(e.absolute_path)}: {_schema_message(e)}" for e in errors]


def _blank(value: Any) -> bool:
    return isinstance(value, str) and not value.strip()


def rule_errors(answers: Mapping[str, Any], today: dt.date | None = None) -> list[str]:
    """스키마가 보지 못하는 규칙: 이름이 공백뿐이 아님, 출생일이 실제 날짜이고 미래가 아님, 길이의 최소 < 최대."""
    errors: list[str] = []
    today = today or dt.date.today()
    child = answers.get("child") or {}
    if _blank(child.get("name")):
        errors.append("child.name: 비어 있으면 안 됩니다")
    raw_birth = child.get("birth_date")
    if isinstance(raw_birth, str):
        try:
            birth = dt.date.fromisoformat(raw_birth)
        except ValueError:
            errors.append(f"child.birth_date: 없는 날짜입니다: {raw_birth!r}")
        else:
            if birth > today:
                errors.append(f"child.birth_date: 미래 날짜입니다: {raw_birth} (오늘 {today.isoformat()})")
    for i, nick in enumerate(child.get("nicknames") or [], start=1):
        if _blank(nick):
            errors.append(f"child.nicknames[{i}]: 비어 있으면 안 됩니다")
    for i, person in enumerate(answers.get("people") or [], start=1):
        if _blank(person.get("name")):
            errors.append(f"people[{i}].name: 비어 있으면 안 됩니다")
    length = answers.get("length") or {}
    lo, hi = length.get("min_minutes"), length.get("max_minutes")
    if lo is not None and hi is not None and lo >= hi:
        errors.append(f"length: 최소({lo:g}분)는 최대({hi:g}분)보다 짧아야 합니다")
    if _blank((answers.get("youtube") or {}).get("letter_from")):
        errors.append("youtube.letter_from: 비어 있으면 안 됩니다")
    return errors


# ---- 답 → 설정 ----
def _number(value: float) -> int | float:
    """정수 꼴이면 정수로(설정 파일에 `45.0`이 아니라 `45`로 적는다)."""
    f = float(value)
    return int(f) if f.is_integer() else f


def to_settings(answers: Mapping[str, Any]) -> dict[str, Any]:
    """검증을 마친 답을 설정 키로 옮긴다. 답에 있는 키만 담는다."""
    out: dict[str, Any] = {}

    def table(name: str) -> dict[str, Any]:
        return out.setdefault(name, {})

    if "agent" in answers:
        table("agent")["backend"] = answers["agent"]
    child = answers.get("child") or {}
    if "name" in child:
        table("child")["name"] = child["name"].strip()
    if "birth_date" in child:
        table("child")["birth_date"] = dt.date.fromisoformat(child["birth_date"])
    if "nicknames" in child:
        table("child")["nicknames"] = [n.strip() for n in child["nicknames"]]
    if "people_groups" in answers:
        out["people_groups"] = list(answers["people_groups"])
    if "people" in answers:
        out["people"] = [{"group": p["group"], "name": p["name"].strip(), "title": str(p.get("title") or "").strip()}
                         for p in answers["people"]]
    if "captions" in answers:
        table("captions")["mode"] = answers["captions"]
    if "bgm" in answers:
        table("sound")["bgm"] = answers["bgm"]
    if "transit_speedup" in answers:
        table("edit")["transit_speedup"] = answers["transit_speedup"]
    if "max_take_s" in answers:
        take = _number(answers["max_take_s"])
        table("edit")["max_take_s"] = take
        table("edit")["max_cut_s"] = min(int(config.MAX_CUT_LIMIT_S), take)
    length = answers.get("length") or {}
    for key, target in (("min_minutes", "target_min_s"), ("max_minutes", "target_max_s")):
        if key in length:
            table("edit")[target] = _number(length[key] * 60)
    if "week_start" in answers:
        table("week")["start_day"] = answers["week_start"]
    if "quality" in answers:
        table("output")["width"], table("output")["height"] = QUALITY_SIZES[answers["quality"]]
    if "work_dir" in answers:
        out["work_dir"] = answers["work_dir"].strip()
    youtube = answers.get("youtube") or {}
    if "upload" in youtube:
        table("publish")["upload"] = youtube["upload"]
    if "letter_from" in youtube:
        table("publish")["letter_from"] = youtube["letter_from"].strip()
    if "credit" in youtube:
        table("publish")["credit"] = youtube["credit"]
    if "subscription_only" in answers:
        table("claude")["subscription_only"] = answers["subscription_only"]
    if "codex_subscription_only" in answers:
        table("codex")["subscription_only"] = answers["codex_subscription_only"]
    return out


def merge_local(local: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    """있던 사용자 설정에 답을 겹친다. 표는 키별로 겹치고 그 밖의 값(목록 `people` 포함)은 통째로 바꾼다."""
    return config._deep_merge(dict(local), dict(patch))


def value_errors(settings: Mapping[str, Any]) -> list[str]:
    """실행 전 검증(`pipeline.check_settings`가 보는 것)에 걸리는 설정 값의 오류 글: 에이전트, 자막 방식, 주 시작
    요일, 컷 길이·완성 영상 길이. 알림 켬·끔(`[notify] enabled`)이 참거짓이 아닌 것도 함께 본다."""
    from . import ingest, llm, notify
    from .stages import story

    errors: list[str] = []
    for check in (llm.backend_name, story.captions_mode, ingest.start_day, config.length_settings,
                  notify.telegram_enabled):
        try:
            check(settings)
        except (ValueError, RuntimeError) as e:  # SettingsError는 ValueError, StageError는 RuntimeError
            errors.append(str(e))
    return errors


def settings_errors(settings: Mapping[str, Any]) -> list[str]:
    """합친 설정(기본 + 사용자)이 프로필 검증과 실행 전 검증을 통과하는지(`항목: 내용` 목록)."""
    errors: list[str] = []
    for check in (profile.require, profile.people):
        try:
            check(settings)
        except profile.ProfileMissing:
            errors.append("child: 처음 설치에는 아이 이름(name)과 출생일(birth_date)이 있어야 합니다")
        except profile.ProfileError as e:
            errors.append(f"설정: {e}")
    return errors + [f"설정: {e}" for e in value_errors(settings)]


# ---- 기본 음원 복사 ----
def _nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def _same(name: str) -> str:
    """같은 이름인지 볼 때 쓰는 꼴(NFC, 대소문자 무시)."""
    return _nfc(name).casefold()


def _music_groups(root: Path) -> Iterator[tuple[str, Path]]:
    """`root`의 (`bgm`|`sfx`, 분위기·종류 폴더)."""
    for kind in MUSIC_KINDS:
        base = root / kind
        if base.is_dir():
            for group in sorted(p for p in base.iterdir() if p.is_dir()):
                yield kind, group


def _music_files(group: Path) -> list[Path]:
    """분위기·종류 폴더 바로 아래의 음원 파일(`.mp3`·`.wav`)."""
    return sorted(f for f in group.iterdir() if f.is_file() and f.suffix.lower() in MUSIC_EXTS)


def has_music(root: Path) -> bool:
    """`root`(저장소의 `music/`이나 음원 폴더)에 음원이 하나라도 있는지. 읽을 수 없으면 없는 것으로 본다."""
    try:
        return any(_music_files(group) for _, group in _music_groups(root))
    except OSError:
        return False


@dataclass
class MusicCopy:
    """`copy_bundled_music`의 결과. 수는 음원 파일만 센다(`.credit.txt`는 넣지 않는다)."""

    added: int = 0  # 새로 넣은 음원
    kept: int = 0  # 같은 이름이 이미 있어 그대로 둔 음원
    failed: list[str] = field(default_factory=list)  # 넣지 못한 음원(`bgm/행복/곡.mp3` 꼴)


def _copy_file(src: Path, dest: Path) -> None:
    """임시 이름으로 복사한 뒤 이름을 바꾼다(반쯤 복사된 파일을 남기지 않는다)."""
    tmp = dest.with_name(f".{dest.name}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _target_group(lib: Path, kind: str, name: str) -> Path:
    """음원 폴더에서 이 분위기·종류가 들어갈 폴더. 같은 이름(NFC, 대소문자 무시)의 폴더가 있으면 그 폴더(NFC 이름이
    먼저), 없으면 NFC 이름으로 새로 만든다."""
    base = lib / kind
    base.mkdir(parents=True, exist_ok=True)
    found = sorted((p for p in base.iterdir() if p.is_dir() and _same(p.name) == _same(name)),
                   key=lambda p: (p.name != _nfc(name), p.name))
    if found:
        return found[0]
    target = base / _nfc(name)
    target.mkdir(exist_ok=True)
    return target


def copy_bundled_music(lib: Path, source: Path | None = None) -> MusicCopy:
    """기본 음원(`source`, 안 주면 `BUNDLED_MUSIC_DIR`)을 음원 폴더 `lib`로 복사한다.

    `bgm/<분위기>/`와 `sfx/<종류>/` 바로 아래의 `.mp3`·`.wav`와 그 파일의 `.credit.txt`만 옮긴다. 폴더·파일 이름은
    NFC로 쓴다. 같은 이름(NFC, 대소문자 무시)의 파일이 있으면 덮어쓰지 않는다. 크레딧은 새로 넣는 음원의 것만
    넣고 음원보다 먼저 복사한다(음원 복사가 실패해도 다시 실행하면 이어서 넣는다)."""
    source = source if source is not None else BUNDLED_MUSIC_DIR
    result = MusicCopy()
    try:
        groups = list(_music_groups(source))
    except OSError as e:
        result.failed.append(f"{source.name}/ ({e})")
        return result
    for kind, group in groups:
        label = f"{kind}/{_nfc(group.name)}"
        try:
            files = _music_files(group)
            siblings = {_same(p.name): p for p in group.iterdir() if p.is_file()}
        except OSError as e:
            result.failed.append(f"{label}/ ({e})")
            continue
        if not files:
            continue
        try:
            target = _target_group(lib, kind, group.name)
            existing = {_same(p.name) for p in target.iterdir()}
        except OSError:
            result.failed.extend(f"{label}/{_nfc(f.name)}" for f in files)
            continue
        for src in files:
            name = _nfc(src.name)
            if _same(name) in existing:
                result.kept += 1
                continue
            credit = siblings.get(_same(src.name + CREDIT_SUFFIX))
            try:
                if credit is not None and _same(name + CREDIT_SUFFIX) not in existing:
                    _copy_file(credit, target / (name + CREDIT_SUFFIX))
                    existing.add(_same(name + CREDIT_SUFFIX))
                _copy_file(src, target / name)
            except OSError:
                result.failed.append(f"{label}/{name}")
                continue
            existing.add(_same(name))
            result.added += 1
    return result


@dataclass
class ApplyResult:
    """`apply_answers`의 결과. `errors`가 있으면 아무것도 쓰지 않았다."""

    path: Path | None
    errors: list[str] = field(default_factory=list)
    local: dict[str, Any] = field(default_factory=dict)  # 쓸(쓴) 사용자 설정
    text: str = ""  # 그 TOML 글
    changed: list[str] = field(default_factory=list)  # 답이 건드린 설정 키(`child.name` 꼴)
    created: list[Path] = field(default_factory=list)  # 새로 만든 폴더
    written: bool = False
    music: MusicCopy | None = None  # 기본 음원을 복사했으면 그 결과
    faces_error: str = ""  # 부모 사진 폴더를 만들지 못한 까닭(사진은 선택이라 적용은 성공이다)
    music_skipped: bool = False  # 음원 폴더에 이미 음원이 있어 기본 음원을 넣지 않았다


def _leaf_keys(data: Mapping[str, Any], prefix: str = "") -> list[str]:
    out: list[str] = []
    for key, value in data.items():
        name = f"{prefix}{key}"
        out.extend(_leaf_keys(value, f"{name}.") if isinstance(value, Mapping) else [name])
    return out


def _make_folders(settings: Mapping[str, Any]) -> list[Path]:
    """작업 폴더와 음원 폴더 뼈대를 만든다. 새로 만든 폴더만 돌려준다."""
    work, lib = folders(settings)
    created: list[Path] = []
    for folder in (work, *(lib / sub for sub in LIBRARY_SKELETON)):
        if not folder.is_dir():
            folder.mkdir(parents=True, exist_ok=True)
            created.append(folder)
    return created


def apply_answers(answers: Any, *, path: Path | None = None, dry_run: bool = False,
                  today: dt.date | None = None) -> ApplyResult:
    """답을 검증해 사용자 설정 파일(`path`, 안 주면 `config.local_settings_path()`)에 겹쳐 쓴다.

    순서: 답 스키마 → 추가 규칙 → 있던 설정에 겹침 → 합친 설정 검증 → 폴더 만들기 → 쓰기 → 부모 사진 폴더 만들기 →
    기본 음원 복사. 어느 검증이든 실패하면 `errors`를 채워 돌려주고 쓰지 않는다. `dry_run`이면 검증까지만 하고 폴더도 만들지 않고 음원도
    복사하지 않는다. 음원 복사는 기본 음원이 있고 음원 폴더에 음원이 하나도 없을 때만 하며, 실패해도 오류가
    아니다(`music.failed`). 부모 사진 폴더를 만들지 못한 것도 오류가 아니다(`faces_error`)."""
    path = path if path is not None else config.local_settings_path()
    result = ApplyResult(path)
    if path is None:
        result.errors.append("설정 파일: 설정 폴더를 정할 수 없습니다(환경 변수 JIANEPD_HOME에 폴더를 적으세요)")
        return result
    result.errors = schema_errors(answers)
    if not result.errors:
        result.errors = rule_errors(answers, today)
    if result.errors:
        return result
    try:
        local = settings_io.read(path)
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        result.errors.append(f"설정 파일: 있던 설정을 읽을 수 없습니다({path}): {e}")
        return result
    patch = to_settings(answers)
    result.changed = _leaf_keys(patch)
    result.local = merge_local(local, patch)
    result.errors = settings_errors(merged_settings(result.local))
    if result.errors:
        return result
    try:
        result.text = settings_io.dumps(result.local)
    except settings_io.TomlWriteError as e:
        result.errors.append(f"설정 파일: {e}")
        return result
    if dry_run:
        return result
    try:
        result.created = _make_folders(merged_settings(result.local))
    except OSError as e:
        result.errors.append(f"work_dir: 폴더를 만들 수 없습니다: {e}")
        return result
    try:
        settings_io.write(path, result.local)
    except (OSError, settings_io.TomlWriteError) as e:
        result.errors.append(f"설정 파일: 쓸 수 없습니다({path}): {e}")
        return result
    result.written = True
    try:
        result.created += faces.make_folders()
    except OSError as e:
        result.faces_error = str(e)
    if has_music(BUNDLED_MUSIC_DIR):
        lib = folders(merged_settings(result.local))[1]
        if has_music(lib):
            result.music_skipped = True
        else:
            result.music = copy_bundled_music(lib)
    return result


# ---- 상태 ----
def face_counts() -> dict[str, int]:
    """부모마다 설정 폴더에 넣은 사진 수(모두 센다. 쓰는 것은 앞 `faces.MAX_PHOTOS`장). 읽을 수 없으면 0."""
    try:
        return {who: len(photos) for who, photos in faces.reference_photos(limit=None).items()}
    except OSError:
        return dict.fromkeys(faces.PARENTS, 0)


def face_info() -> dict[str, Any]:
    """`status`에 넣는 부모 사진 정보: 폴더 경로(`faces_dir`)와 부모마다의 사진 수(`faces`)."""
    base = faces.faces_dir()
    return {"faces_dir": str(base) if base else None, "faces": face_counts()}


def face_lines(info: Mapping[str, Any]) -> list[str]:
    """`face_info`를 사람이 읽는 줄로."""
    def count(n: int) -> str:
        return f"{n}장" + (f"(이름순 앞 {faces.MAX_PHOTOS}장만 씀)" if n > faces.MAX_PHOTOS else "")

    return [f"부모 사진 폴더: {info['faces_dir'] or '(정할 수 없음)'}",
            "부모 사진(선택): " + ", ".join(f"{who} {count(n)}" for who, n in info["faces"].items())]


def status() -> dict[str, Any]:
    """설정 상태. `configured`는 설치 인터뷰의 필수 값(아이 이름·출생일)이 있고 설정 값이 틀리지 않았다는 뜻이다.
    `missing`은 사람이 읽는 항목 이름이고, 에이전트 CLI나 유튜브 로그인처럼 인터뷰 밖에서 갖출 것도 담는다."""
    from . import cli

    path = config.local_settings_path()
    out: dict[str, Any] = {"configured": False, "missing": [], "problems": [],
                           "settings_path": str(path) if path else None,
                           "settings_exists": bool(path and path.is_file()),
                           "backend": None, "work_dir": None, "upload": False, "notify": None, **face_info()}
    try:
        settings = merged_settings(settings_io.read(path) if path else {})
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        out["missing"].append(MISSING_FILE)
        out["problems"].append(str(e))
        return out
    missing, problems = out["missing"], out["problems"]
    try:
        if not profile.child_name(settings):
            missing.append(MISSING_NAME)
        if not profile.has_birth_date(settings):
            missing.append(MISSING_BIRTH)
        else:
            try:
                profile.birth_date(settings)
            except profile.ProfileError as e:
                missing.append(MISSING_BIRTH_FORMAT)
                problems.append(str(e))
    except profile.ProfileError as e:  # [child]가 표가 아님
        missing.extend([MISSING_NAME, MISSING_BIRTH])
        problems.append(str(e))
    try:
        profile.people(settings)
    except profile.ProfileError as e:
        missing.append(MISSING_PEOPLE)
        problems.append(str(e))
    bad_values = value_errors(settings)
    if bad_values:
        missing.append(MISSING_VALUES)
        problems.extend(bad_values)
    out["configured"] = not missing
    agent = cli._check_agent(settings)
    if not agent.ok:
        missing.append(agent.name)
    try:
        from . import llm

        out["backend"] = llm.backend_name(settings)
    except ValueError:
        pass
    out["work_dir"] = folders(settings)[0].as_posix()
    out["upload"] = cli.upload_enabled(settings)
    if out["upload"] and cli.upload_problem() is not None:
        missing.append(MISSING_YOUTUBE)
    out["notify"] = notify_state(settings)
    return out


def notify_state(settings: Mapping[str, Any]) -> str:
    """텔레그램 알림 상태(`settings`, `plugin`, `none`, `off`). 토큰과 대화 번호 값은 담지 않는다.
    `[notify] enabled` 값이 틀렸으면 알림을 보내지 않으므로 `off`다(오류는 `problems`에 따로 나온다)."""
    from . import notify

    try:
        return notify.telegram_state(settings)
    except ValueError:
        return "off"


def status_text(info: Mapping[str, Any]) -> str:
    lines = [
        f"설정됨: {'예' if info['configured'] else '아니오'}",
        f"빠진 항목: {', '.join(info['missing']) if info['missing'] else '없음'}",
        f"설정 파일: {info['settings_path'] or '(정할 수 없음)'}{'' if info['settings_exists'] else ' (아직 없음)'}",
        f"에이전트: {info['backend'] or '(알 수 없음)'}",
        f"작업 폴더: {info['work_dir'] or '(알 수 없음)'}",
        f"유튜브 업로드: {'켬(비공개)' if info['upload'] else '끔'}",
        *face_lines(info),
    ]
    lines.extend(f"문제: {p}" for p in info["problems"])
    if not info["configured"]:
        lines.append(f"설치 인터뷰를 먼저 진행하세요({INTERVIEW_DOC}).")
    return "\n".join(lines)


# ---- 보기 ----
def _on_off(value: Any) -> str:
    return "켬" if value is True else "끔"


def _quality(output: Mapping[str, Any]) -> str:
    size = (output.get("width"), output.get("height"))
    for name, known in QUALITY_SIZES.items():
        if size == known:
            return f"{'4K' if name == '4k' else name}({size[0]}×{size[1]})"
    return f"{size[0]}×{size[1]}"


def show_text(settings: Mapping[str, Any], path: Path | None = None) -> str:
    """지금 프로필과 옵션을 사람이 읽는 글로."""
    from . import ingest, llm, notify

    def safe(func: Any, fallback: str = "(설정 값 오류)") -> Any:
        try:
            return func()
        except (ValueError, RuntimeError):
            return fallback

    def birth() -> str:
        return profile.birth_date(settings).isoformat() if profile.has_birth_date(settings) else "(없음)"

    def length() -> str:
        v = config.length_settings(settings)
        return f"{config.duration_text(v.target_min_s)} ~ {config.duration_text(v.target_max_s)}"

    def takes() -> str:
        v = config.length_settings(settings)
        return f"{v.max_take_s:g}초(권장 장면 길이 {v.max_cut_s:g}초)"

    work, lib = folders(settings)
    edit, sound = settings.get("edit") or {}, settings.get("sound") or {}
    captions, publish = settings.get("captions") or {}, settings.get("publish") or {}
    lines = [
        f"설정 파일: {path if path else '(정할 수 없음)'}{'' if path and path.is_file() else ' (아직 없음)'}",
        "",
        "[아이]",
        f"아이 이름: {safe(lambda: profile.child_name(settings)) or '(없음)'}",
        f"출생일: {safe(birth)}",
        f"다른 이름: {safe(lambda: ', '.join(profile.nicknames(settings))) or '(없음)'}",
        "",
        "[주변 사람]",
        "관리 범위: " + (", ".join(GROUP_LABELS.get(str(g), str(g)) for g in settings.get("people_groups") or [])
                     or "(없음)"),
    ]
    for group in profile.GROUPS:
        lines.append(f"{GROUP_LABELS[group]}: "
                     f"{safe(lambda g=group: ', '.join(profile.labels(settings, g))) or '(없음)'}")
    day = safe(lambda: ingest.start_day(settings))
    mode = str(captions.get("mode") or "")
    lines += [
        "",
        "[편집 옵션]",
        f"에이전트: {safe(lambda: llm.backend_name(settings))}",
        f"자막 방식: {CAPTION_LABELS.get(mode, mode or '(없음)')}",
        f"배경음악: {_on_off(sound.get('bgm'))}",
        f"이동 구간 배속: {_on_off(edit.get('transit_speedup'))}",
        f"한 컷 최대 길이: {safe(takes)}",
        f"완성 영상 길이: {safe(length)}",
        f"한 주의 시작 요일: {WEEK_DAY_LABELS.get(day, day)}",
        f"출력 화질: {_quality(settings.get('output') or {})}",
        "",
        "[폴더]",
        f"작업 폴더: {work.as_posix()}",
        f"음원 폴더: {lib.as_posix()}",
        *face_lines(face_info()),
        "",
        "[유튜브]",
        f"비공개 업로드: {_on_off(publish.get('upload'))}",
        f"설명 편지를 보내는 사람: {publish.get('letter_from') or '(없음)'}",
        f"설명 끝 한 줄({config.PRODUCT_NAME}로 만든 영상입니다.): {_on_off(publish.get('credit', True))}",
        "",
        "[알림]",
        f"텔레그램: {safe(lambda: notify.STATE_LABELS[notify.telegram_state(settings)])}",
    ]
    return "\n".join(lines)


# ---- 명령 ----
def cmd_status(args: argparse.Namespace) -> int:
    try:
        info = status()
    except Exception as e:  # 상태 조회는 어떤 경우에도 종료 코드 0으로 답한다
        path = None
        try:
            path = config.local_settings_path()
        except Exception:
            pass
        info = {"configured": False, "missing": [MISSING_FILE], "problems": [f"{type(e).__name__}: {e}"],
                "settings_path": str(path) if path else None, "settings_exists": bool(path and path.is_file()),
                "backend": None, "work_dir": None, "upload": False, "notify": None,
                "faces_dir": None, "faces": dict.fromkeys(faces.PARENTS, 0)}
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"{config.PRODUCT_NAME} 설정 상태")
        print(status_text(info))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    path = config.local_settings_path()
    try:
        settings = merged_settings(settings_io.read(path) if path else {})
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        print(f"오류: 설정 파일을 읽을 수 없습니다({path}): {e}", file=sys.stderr)
        return 1
    print(f"{config.PRODUCT_NAME} 설정")
    print(show_text(settings, path))
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    answers_path = Path(args.answers)
    try:
        answers = json.loads(answers_path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        print(f"오류: 답 파일을 읽을 수 없습니다: {answers_path} ({e})", file=sys.stderr)
        return 2
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        print(f"오류: 답 파일이 JSON이 아닙니다: {answers_path} ({e})", file=sys.stderr)
        return 2
    result = apply_answers(answers, dry_run=args.dry_run)
    if result.errors:
        print("오류: 답을 적용하지 않았습니다. 고칠 항목:", file=sys.stderr)
        for error in result.errors:
            print(f"- {error}", file=sys.stderr)
        return 2
    changed = ", ".join(result.changed) if result.changed else "없음"
    if args.dry_run:
        print(f"검증 통과(--dry-run: 쓰지 않았습니다). 쓸 설정 파일: {result.path}")
        print(f"바꿀 항목: {changed}")
        print()
        print(result.text, end="")
        return 0
    print(f"설정을 저장했습니다: {result.path}")
    print(f"바꾼 항목: {changed}")
    for folder in result.created:
        print(f"만든 폴더: {folder.as_posix()}")
    if result.faces_error:
        print(f"경고: 부모 사진 폴더를 만들지 못했습니다(사진은 선택입니다): {result.faces_error}")
    if result.music_skipped:
        print(f"음원 폴더에 이미 음원이 있어 기본 음원을 넣지 않았습니다. 빠진 곡을 넣으려면 {MUSIC_COMMAND}")
    elif result.music is not None:
        lib = folders(merged_settings(result.local))[1]
        if result.music.added or not result.music.failed:
            print(f"음원 {result.music.added}개를 넣었습니다: {lib.as_posix()}")
        if result.music.failed:
            print(f"경고: 음원 {len(result.music.failed)}개를 넣지 못했습니다. {MUSIC_COMMAND}으로 다시 넣으세요.")
    print("다음: `jiane-pd doctor`로 도구를 점검하세요.")
    return 0


def cmd_music(args: argparse.Namespace) -> int:
    """기본 음원 가운데 음원 폴더에 없는 것만 복사한다."""
    if not has_music(BUNDLED_MUSIC_DIR):
        print(f"이 폴더에는 기본 음원(music/)이 없습니다. 직접 넣는 법: {MUSIC_DOC}", file=sys.stderr)
        return 1
    path = config.local_settings_path()
    try:
        settings = merged_settings(settings_io.read(path) if path else {})
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        print(f"오류: 설정 파일을 읽을 수 없습니다({path}): {e}", file=sys.stderr)
        return 1
    lib = folders(settings)[1]
    try:
        _make_folders(settings)  # 작업 폴더가 아직 없으면 만든다
    except OSError as e:
        print(f"오류: 폴더를 만들 수 없습니다: {e}", file=sys.stderr)
        return 1
    result = copy_bundled_music(lib)
    print(f"음원 {result.added}개를 넣었습니다: {lib.as_posix()}")
    if result.kept:
        print(f"이미 있는 {result.kept}개는 그대로 뒀습니다")
    if result.failed:
        print(f"오류: 음원 {len(result.failed)}개를 넣지 못했습니다:", file=sys.stderr)
        for name in result.failed:
            print(f"- {name}", file=sys.stderr)
        return 1
    return 0

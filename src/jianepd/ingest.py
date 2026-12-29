"""원본 수집: 입력 폴더의 영상 목록·메타데이터·촬영 시각·D+N·주차·제목 → `manifest.json`.

규칙:
- 대상: 입력 폴더 바로 아래의 `.mp4 .mov .m4v .mkv .mts .3gp`(대소문자 무관) 파일. 하위 폴더와 `_jianepd`는 보지 않는다.
  영상이 아닌 파일(사진 등)은 무시하고 개수를 manifest의 `warnings`에 남긴다(사용자 메모·편집 요청 파일은 세지 않는다).
- 촬영 시각: 형식 태그 `com.apple.quicktime.creationdate` → 형식 태그 `creation_time` → 영상 스트림 태그
  `creation_time` → 파일 수정 시각.
  태그 값에 시간대가 적혀 있으면(`Z`, `+09:00`, `+0900` 등) 설정과 관계없이 그 시간대로 해석해 설정
  `timezone`(빈 값이면 OS 시간대, `config.timezone_of`)으로 바꾼다. 시간대가 없는 값만 설정 `capture_time_is_local`을
  따른다: true(기본, 카메라 시계가 현지 시각이다)면 숫자 그대로 `timezone`의 현지 시각, false면 UTC로 보고 바꾼다.
- 폰 원본: clip마다 표시 크기(`display_width`·`display_height`, 회전 반영), 회전(`rotation`, 보여 줄 때 시계 방향으로
  돌릴 각도), HDR 여부(`hdr`), 가변 프레임 여부(`vfr`)를 적는다. `width`·`height`는 돌리기 전 크기 그대로다.
  이 칸이 없는 옛 manifest는 `load_manifest`가 회전 없음·HDR 아님·고정 프레임으로 채워 읽는다.
- D+N = (촬영일 − 출생일).days + 1 (출생일 당일이 D+1).
- 개월·일(`age_text`): 만 개월은 생일 날짜 기준(그 달에 그 날짜가 없으면 말일), `20개월 18일` 꼴. 생일 날짜 당일(남은 일수 0)은
  `만 20개월`로 쓴다(`20개월 0일`이 어색하고 `20개월`만 쓰면 일자가 빠진 것처럼 보여서).
- 주 시작일: 가장 이른 촬영일 이하의 가장 가까운 주 시작 요일(설정 `[week] start_day`, `mon`~`sun`, 기본 `mon`).
  주차 N = (주 시작일 − 출생일).days // 7.
- 아이 이름과 출생일은 프로필(`jianepd.profile`, 설정 `[child]`)에서 읽는다.
- 제목: `['YY.M.D~끝] <앞말> <아이 이름> N주차 일상`. 앞말은 설정 `[style] title_prefix`(기본 "우리", 빈 값이면
  앞말 없이). 끝 날짜는 같은 달이면 일만, 다른 달이면 `M.D`, 다른 해면 `'YY.M.D`. 영상 종류(child|adult|mixed)와
  관계없이 항상 이 형태다.
- clip 번호: 처음에는 촬영 순서대로 `c001`부터. 다시 돌릴 때 같은 원본(이름·크기)은 받은 번호를 그대로 쓰고 새
  원본은 쓰지 않은 다음 번호를 받는다. 분석 자료와 `가림.txt`·`편집요청.txt`가 번호로 원본을 가리키기 때문이다.
  그래서 번호 순서는 촬영 순서와 다를 수 있고, 촬영 순서는 늘 `clips` 목록 순서다. 준 번호는 원본이 빠져도
  manifest `sources`에 남아 다른 원본이 물려받지 않는다.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import profile
from .edit_requests import REQUEST_FILE
from .config import SettingsError, load_settings, timezone_of
from .media import MediaInfo, probe
from .workspace import FINAL_SUFFIX, WORK_DIR_NAME, Workspace

VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".mts", ".3gp")
CREATION_DATE_TAG = "com.apple.quicktime.creationdate"  # 아이폰이 적는 촬영 시각(시간대 포함)
# 주차 폴더에 두는 사용자 파일(`stages.story.MEMO_NAME`, `edit_requests.REQUEST_FILE`). 영상이 아닌 파일로 세지 않는다.
USER_FILES = ("메모.txt", REQUEST_FILE)
IGNORED_SHOWN = 3  # 경고에 이름을 보여 줄 파일 수
WEEK_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # 자리가 date.weekday() 값(월=0 … 일=6)
DEFAULT_START_DAY = "mon"
DEFAULT_TITLE_PREFIX = "우리"
WEEK_KINDS = ("child", "adult", "mixed")


class IngestError(RuntimeError):
    """원본 수집 실패(원본 없음, 출생일 없음 등)."""


# ---- 순수 함수 ----
def d_plus(captured_date: dt.date, birth_date: dt.date) -> int:
    """출생일 기준 D+N. 출생일 당일이 D+1."""
    return (_as_date(captured_date) - _as_date(birth_date)).days + 1


def _month_anchor(birth: dt.date, months: int) -> dt.date:
    """출생일에서 `months`개월 뒤의 같은 날짜. 그 달에 그 날짜가 없으면 그 달 말일."""
    import calendar

    y, m = divmod(birth.month - 1 + months, 12)
    year, month = birth.year + y, m + 1
    return dt.date(year, month, min(birth.day, calendar.monthrange(year, month)[1]))


def age_months_days(birth: dt.date, day: dt.date) -> tuple[int, int]:
    """`day`의 만 개월 수와 남은 일수. 만 개월은 생일 날짜 기준(그 달에 없으면 말일)."""
    birth, day = _as_date(birth), _as_date(day)
    if day < birth:
        raise ValueError(f"날짜가 출생일보다 이릅니다: {day} < {birth}")
    months = (day.year - birth.year) * 12 + day.month - birth.month
    if _month_anchor(birth, months) > day:
        months -= 1
    return months, (day - _month_anchor(birth, months)).days


def age_text(birth: dt.date, day: dt.date) -> str:
    """D-Day 아래 작은 글씨 `20개월 18일`(만 개월과 남은 일수). 생일 날짜 당일(남은 일수 0)은 `만 20개월`."""
    months, days = age_months_days(birth, day)
    if days == 0:
        return f"만 {months}개월"
    return f"{months}개월 {days}일"


def weekday_index(day_name: str) -> int:
    """주 시작 요일 이름(`mon`~`sun`)의 `date.weekday()` 값(월=0 … 일=6). 모르는 값이면 `SettingsError`."""
    key = str(day_name or "").strip().lower()
    if key not in WEEK_DAYS:
        raise SettingsError(f"[week] start_day는 {', '.join(WEEK_DAYS)} 중 하나여야 한다: {day_name!r}")
    return WEEK_DAYS.index(key)


def start_day(settings: Mapping[str, Any] | None) -> str:
    """설정 `[week] start_day`(`mon`~`sun`). 없거나 빈 값이면 `mon`, 모르는 값이면 `SettingsError`."""
    week = (settings or {}).get("week") or {}
    if not isinstance(week, Mapping):
        raise SettingsError(f"[week]는 표여야 한다: {week!r}")
    value = week.get("start_day")
    if value is None or str(value).strip() == "":
        return DEFAULT_START_DAY
    return WEEK_DAYS[weekday_index(str(value))]


def week_start(day: dt.date, day_name: str = DEFAULT_START_DAY) -> dt.date:
    """`day` 이하의 가장 가까운 주 시작 요일(`day_name`, `mon`~`sun`)의 날짜. `day`가 그 요일이면 그날."""
    day = _as_date(day)
    return day - dt.timedelta(days=(day.weekday() - weekday_index(day_name)) % 7)


def week_number(start: dt.date, birth_date: dt.date) -> int:
    """주차 N = floor((주 시작일 − 출생일).days / 7)."""
    return (_as_date(start) - _as_date(birth_date)).days // 7


def week_date_range(start: dt.date, end: dt.date) -> str:
    """제목 앞의 날짜 표기. 월·일은 0을 채우지 않는다. 예: `['25.6.2~8]`."""
    head = f"'{start.year % 100:02d}.{start.month}.{start.day}"
    if end.year != start.year:
        tail = f"'{end.year % 100:02d}.{end.month}.{end.day}"
    elif end.month != start.month:
        tail = f"{end.month}.{end.day}"
    else:
        tail = f"{end.day}"
    return f"[{head}~{tail}]"


def title_prefix(settings: Mapping[str, Any] | None) -> str:
    """제목 앞말(설정 `[style] title_prefix`). 키가 없으면 "우리", 빈 값이면 앞말 없이."""
    style = (settings or {}).get("style") or {}
    value = style.get("title_prefix") if isinstance(style, Mapping) else None
    return DEFAULT_TITLE_PREFIX if value is None else str(value).strip()


def week_title(start: dt.date, end: dt.date, number: int, kind: str = "child", child_name: str = "",
               prefix: str = DEFAULT_TITLE_PREFIX) -> str:
    """주간 영상 제목. 영상 종류와 관계없이 항상 `['YY.M.D~D] <앞말> <아이 이름> N주차 일상`.

    `kind`(child|adult|mixed)는 호환을 위해 받지만 제목에 영향을 주지 않는다(잘못된 값만 거른다).
    `child_name`은 프로필의 아이 이름(`profile.child_name`), `prefix`는 제목 앞말(`title_prefix`)이고
    빈 값이면 앞말 없이 쓴다.
    """
    if kind not in WEEK_KINDS:
        raise ValueError(f"kind는 {WEEK_KINDS} 중 하나: {kind}")
    parts = [week_date_range(start, end), str(prefix or "").strip(), str(child_name or "").strip(),
             f"{number}주차 일상"]
    return " ".join(p for p in parts if p)


def _as_date(value: dt.date | dt.datetime) -> dt.date:
    return value.date() if isinstance(value, dt.datetime) else value


def parse_creation_time(text: str, tz: dt.tzinfo, is_local: bool = True) -> dt.datetime | None:
    """`creation_time` 태그를 `tz` 시간대의 datetime으로. 해석할 수 없으면 None.

    시간대가 적힌 값(`Z`, `+09:00`, `+0900`)은 `is_local`과 관계없이 그 시간대로 해석해 `tz`로 바꾼다.
    시간대 없는 값은 `is_local=True`(기본)면 숫자 그대로 `tz`의 현지 시각, `False`면 UTC로 본다.
    """
    s = (text or "").split(";", 1)[0].strip()  # 같은 태그가 두 곳에 있으면 ffprobe가 `값;값`으로 준다
    if not s:
        return None
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        value = dt.datetime.fromisoformat(s.replace(" ", "T", 1))
    except ValueError:
        return None
    if value.year < 1971:  # 시계가 설정되지 않은 카메라의 0 값(1904/1970년)
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz if is_local else dt.timezone.utc)
    return value.astimezone(tz)


# ---- 원본 목록 ----
def list_sources(input_dir: str | os.PathLike[str]) -> list[Path]:
    """입력 폴더 바로 아래의 영상 파일(하위 폴더·`_jianepd`·완성본 `… 완성본.mp4` 제외). 이름순."""
    root = Path(input_dir)
    if not root.is_dir():
        raise IngestError(f"입력 폴더가 없습니다: {root}")
    out = [
        p
        for p in root.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXTS and p.name != WORK_DIR_NAME and not p.name.startswith(".")
        and not p.stem.endswith(FINAL_SUFFIX.strip())
    ]
    return sorted(out, key=lambda p: p.name.lower())


def ignored_files(input_dir: str | os.PathLike[str]) -> list[Path]:
    """입력 폴더 바로 아래의 영상이 아닌 파일(사진 등). 숨김 파일과 사용자 메모·편집 요청 파일은 뺀다. 이름순."""
    root = Path(input_dir)
    if not root.is_dir():
        return []
    out = [
        p
        for p in root.iterdir()
        if p.is_file() and p.suffix.lower() not in VIDEO_EXTS and not p.name.startswith(".") and p.name not in USER_FILES
    ]
    return sorted(out, key=lambda p: p.name.lower())


def ignored_warning(files: list[Path]) -> str | None:
    """영상이 아닌 파일을 건너뛴 경고 글. 없으면 None."""
    if not files:
        return None
    names = ", ".join(p.name for p in files[:IGNORED_SHOWN]) + (" 등" if len(files) > IGNORED_SHOWN else "")
    return f"영상이 아닌 파일 {len(files)}개를 건너뜀({names})"


def captured_at(info: MediaInfo, path: Path, tz: dt.tzinfo, is_local: bool = True) -> tuple[dt.datetime, str]:
    """촬영 시각과 출처(`creationdate_tag`|`format_tag`|`stream_tag`|`mtime`)."""
    candidates = (
        ("creationdate_tag", info.tags.get(CREATION_DATE_TAG, "")),
        ("format_tag", info.tags.get("creation_time", "")),
        ("stream_tag", info.video_tags.get("creation_time", "")),
    )
    for source, text in candidates:
        value = parse_creation_time(text, tz, is_local)
        if value is not None:
            return value, source
    mtime = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)
    return mtime.astimezone(tz), "mtime"


# ---- clip 번호 ----
def _source_name(path: str | os.PathLike[str]) -> str:
    """원본 파일 이름. 맥과 윈도우의 한글 표기(NFD·NFC)와 경로 구분자 차이를 없앤다."""
    return unicodedata.normalize("NFC", str(path).replace("\\", "/").rsplit("/", 1)[-1])


def _known_sources(previous: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """예전 manifest가 준 번호 → 원본 `{name, size, duration_s}`. `sources`가 없던 예전 manifest는 clip 목록으로
    만든다(크기를 모르므로 길이로 견준다)."""
    known: dict[str, dict[str, Any]] = {}
    for clip in (previous or {}).get("clips") or []:
        known[str(clip["id"])] = {"name": _source_name(clip["path"]), "size": None, "duration_s": clip.get("duration_s")}
    for cid, src in ((previous or {}).get("sources") or {}).items():
        known[str(cid)] = dict(src)
    return known


def assign_ids(sources: Sequence[Mapping[str, Any]], previous: Mapping[str, Any] | None = None,
               ) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """촬영 순서의 원본 `{name, size, duration_s}`마다 clip 번호와, 지금까지 준 모든 번호의 원본 기록."""
    known = _known_sources(previous)
    last = max((int(cid[1:]) for cid in known if cid[1:].isdigit()), default=0)

    def same(old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
        if old.get("name") != new["name"]:
            return False
        if old.get("size") is not None:
            return old["size"] == new["size"]
        return abs(float(old.get("duration_s") or 0) - float(new["duration_s"])) < 0.01

    ids: list[str] = []
    for src in sources:
        cid = next((c for c, old in known.items() if c not in ids and same(old, src)), None)
        if cid is None:
            last += 1
            cid = f"c{last:03d}"
        known[cid] = dict(src)
        ids.append(cid)
    return ids, dict(sorted(known.items()))


# ---- manifest ----
def build_manifest(input_dir: str | os.PathLike[str], settings: dict[str, Any] | None = None,
                   previous: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """입력 폴더를 읽어 manifest dict를 만든다(파일은 쓰지 않는다). `previous`는 이 폴더의 예전 manifest로, 같은
    원본이 받은 번호를 잇는 데 쓴다."""
    settings = settings if settings is not None else load_settings()
    try:
        birth = profile.birth_date(settings)
        child_name = profile.child_name(settings)
    except profile.ProfileError as e:
        raise IngestError(str(e)) from e
    first_day = start_day(settings)
    tz = timezone_of(settings)
    is_local = bool(settings.get("capture_time_is_local", True))

    sources = list_sources(input_dir)
    if not sources:
        raise IngestError(f"입력 폴더에 영상({'/'.join(VIDEO_EXTS)})이 없습니다: {Path(input_dir)}")

    rows = []
    for path in sources:
        info = probe(path)
        when, source = captured_at(info, path, tz, is_local)
        rows.append((when, path.name.lower(), path, info, source))
    rows.sort(key=lambda r: (r[0], r[1]))

    start = week_start(rows[0][0].date(), first_day)
    last = rows[-1][0].date()
    # 보통 주 시작일부터 7일. 원본이 그 뒤로 넘어가면 마지막 촬영일까지 넓힌다.
    end = max(start + dt.timedelta(days=6), last)
    number = week_number(start, birth)

    ids, known = assign_ids([{"name": _source_name(path), "size": path.stat().st_size,
                              "duration_s": round(info.duration_s, 3)} for _, _, path, info, _ in rows], previous)
    clips = []
    for cid, (when, _, path, info, source) in zip(ids, rows):
        day = when.date()
        clips.append(
            {
                "id": cid,
                "path": str(path.resolve()),
                "duration_s": round(info.duration_s, 3),
                "width": info.width,
                "height": info.height,
                "display_width": info.display_width,
                "display_height": info.display_height,
                "rotation": info.rotation,
                "hdr": info.hdr,
                "vfr": info.vfr,
                "fps": round(info.fps, 3),
                "codec": info.codec,
                "has_audio": info.has_audio,
                "captured_at": when.isoformat(timespec="seconds"),
                "captured_at_source": source,
                "date": day.isoformat(),
                "day_index": (day - start).days,
                "d_plus": d_plus(day, birth),
            }
        )

    return {
        "week": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "number": number,
            "title": week_title(start, end, number, "child", child_name, title_prefix(settings)),
        },
        "clips": clips,
        "sources": known,
        "warnings": [w for w in (ignored_warning(ignored_files(input_dir)),) if w],
    }


def run(input_dir: str | os.PathLike[str], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """ingest 단계: manifest를 만들어 `_jianepd/manifest.json`에 쓰고 돌려준다."""
    ws = Workspace(input_dir)
    previous = load_manifest(input_dir) if ws.manifest.is_file() else None
    manifest = build_manifest(input_dir, settings, previous)
    ws.ensure()
    tmp = ws.manifest.with_name(ws.manifest.name + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, ws.manifest)
    return manifest


def load_manifest(input_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """`_jianepd/manifest.json`을 읽는다. 폰 원본 칸이 없는 옛 manifest는 `with_clip_defaults`로 채운다."""
    return with_clip_defaults(json.loads(Workspace(input_dir).manifest.read_text(encoding="utf-8")))


def with_clip_defaults(manifest: dict[str, Any]) -> dict[str, Any]:
    """clip에 `display_width`·`display_height`·`rotation`·`hdr`·`vfr`가 없으면 채운다(그 자리에서 고쳐 돌려준다).

    없는 칸은 회전 없음(표시 크기 = `width`·`height`), HDR 아님, 고정 프레임으로 본다.
    """
    for clip in manifest.get("clips") or []:
        if not isinstance(clip, dict):
            continue
        clip.setdefault("rotation", 0)
        turned = clip["rotation"] in (90, 270)
        clip.setdefault("display_width", clip.get("height" if turned else "width", 0))
        clip.setdefault("display_height", clip.get("width" if turned else "height", 0))
        clip.setdefault("hdr", False)
        clip.setdefault("vfr", False)
    return manifest

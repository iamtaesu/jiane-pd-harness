"""프로필: 설정에서 아이와 주변 사람 정보를 꺼내는 유일한 창구, 그리고 이름·낱말에 붙이는 조사.

설정 꼴(`config/default.toml`의 기본값은 모두 빈 값이고, 설치 인터뷰가 사용자 설정에 채운다):

    [child]
    name = "하늘"
    birth_date = 2025-03-02        # TOML 날짜 또는 "YYYY-MM-DD" 문자열
    nicknames = ["늘이"]

    [[people]]
    group = "friends"              # friends | family | others
    name = "마루"
    title = "형"                   # 호칭. 빈 값이면 이름만 쓴다

- `child_name`·`birth_date`·`nicknames`·`people`·`names`·`labels`: 접근 함수. 값이 틀리면 `ProfileError`.
- `require`: 이름이나 출생일이 없으면 `ProfileMissing`(설치 인터뷰 안내).
- `name_josa`·`word_josa`: 사람 이름과 그 밖의 낱말에 조사를 붙인다.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

GROUPS = ("friends", "family", "others")
MISSING_TEXT = "아이 정보가 없습니다. 설치 인터뷰를 먼저 진행하세요"


class ProfileError(ValueError):
    """프로필 설정 값이 틀림(출생일 형식, 사람 항목의 꼴 등)."""


class ProfileMissing(ProfileError):
    """아이 이름이나 출생일이 설정에 없음."""


def _child(settings: Mapping[str, Any] | None) -> Mapping[str, Any]:
    child = (settings or {}).get("child") or {}
    if not isinstance(child, Mapping):
        raise ProfileError(f"[child]는 표여야 합니다: {child!r}")
    return child


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _texts(value: Any) -> list[str]:
    """글 목록(글 하나도 받는다). 빈 값과 겹친 값은 뺀다."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    out: list[str] = []
    for v in value:
        s = _text(v)
        if s and s not in out:
            out.append(s)
    return out


# ---- 아이 ----
def child_name(settings: Mapping[str, Any] | None) -> str:
    """아이 이름. 없으면 빈 글."""
    return _text(_child(settings).get("name"))


def has_birth_date(settings: Mapping[str, Any] | None) -> bool:
    return _child(settings).get("birth_date") not in (None, "")


def birth_date(settings: Mapping[str, Any] | None) -> dt.date:
    """출생일. TOML 날짜와 `YYYY-MM-DD` 문자열을 모두 읽는다. 없으면 `ProfileMissing`, 꼴이 틀리면 `ProfileError`."""
    value = _child(settings).get("birth_date")
    if value is None or value == "":
        raise ProfileMissing(f"{MISSING_TEXT} (출생일 [child] birth_date 없음)")
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"[child] birth_date 형식이 YYYY-MM-DD가 아닙니다: {value!r}")
    try:
        return dt.date.fromisoformat(value.strip())
    except ValueError as e:
        raise ProfileError(f"[child] birth_date 형식이 YYYY-MM-DD가 아닙니다: {value!r}") from e


def nicknames(settings: Mapping[str, Any] | None) -> list[str]:
    """평소 부르는 다른 이름. 받아쓰기 힌트에만 쓴다."""
    return _texts(_child(settings).get("nicknames"))


def require(settings: Mapping[str, Any] | None) -> None:
    """아이 이름과 출생일이 있는지 본다. 없으면 `ProfileMissing`, 출생일 꼴이 틀리면 `ProfileError`."""
    missing = [label for label, ok in (("이름", bool(child_name(settings))), ("출생일", has_birth_date(settings)))
               if not ok]
    if missing:
        raise ProfileMissing(f"{MISSING_TEXT} (빠진 것: {', '.join(missing)})")
    birth_date(settings)


# ---- 주변 사람 ----
def people(settings: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """검증한 주변 사람 목록 `[{group, name, title}]`(설정에 적힌 순). 아이 자신과 겹친 항목은 뺀다."""
    raw = (settings or {}).get("people") or []
    if isinstance(raw, Mapping) or isinstance(raw, str):
        raise ProfileError(f"people은 [[people]] 표의 목록이어야 합니다: {raw!r}")
    child = child_name(settings)
    out: list[dict[str, str]] = []
    for i, item in enumerate(raw, start=1):
        if not isinstance(item, Mapping):
            raise ProfileError(f"people {i}번째 항목이 표가 아닙니다: {item!r}")
        group, name, title = _text(item.get("group")), _text(item.get("name")), _text(item.get("title"))
        if group not in GROUPS:
            raise ProfileError(f"people {i}번째 항목의 group은 {', '.join(GROUPS)} 중 하나여야 합니다: {group!r}")
        if not name:
            raise ProfileError(f"people {i}번째 항목에 name이 없습니다")
        person = {"group": group, "name": name, "title": title}
        if name == child or person in out:
            continue
        out.append(person)
    return out


def _in_group(settings: Mapping[str, Any] | None, group: str | None) -> list[dict[str, str]]:
    if group is not None and group not in GROUPS:
        raise ProfileError(f"group은 {', '.join(GROUPS)} 중 하나여야 합니다: {group!r}")
    return [p for p in people(settings) if group is None or p["group"] == group]


def label(person: Mapping[str, Any]) -> str:
    """화면 글에 쓰는 꼴: 호칭이 있으면 "이름 호칭", 없으면 이름."""
    name, title = _text(person.get("name")), _text(person.get("title"))
    return f"{name} {title}" if title else name


def labels(settings: Mapping[str, Any] | None, group: str | None = None) -> list[str]:
    """주변 사람을 화면 글에 쓰는 꼴의 목록. `group`을 주면 그 범위만."""
    return _texts([label(p) for p in _in_group(settings, group)])


def names(settings: Mapping[str, Any] | None, group: str | None = None) -> list[str]:
    """주변 사람의 이름(호칭 없이). `group`을 주면 그 범위만."""
    return _texts([p["name"] for p in _in_group(settings, group)])


# ---- 조사 ----
# 받침 없는 꼴을 기준으로 삼고, 받침 있는 꼴로 적어도 같은 조사로 본다.
_ALIASES = {"이": "가", "은": "는", "을": "를", "과": "와", "아": "야"}
NAME_JOSA = ("가", "는", "를", "의", "와", "에게", "도", "야")
_WORD_FINAL = {"가": "이", "는": "은", "를": "을", "와": "과", "야": "아"}


def has_final(text: str) -> bool:
    """마지막 글자가 한글이고 받침이 있는지. 한글이 아니면 False."""
    s = _text(text)
    if not s:
        return False
    code = ord(s[-1])
    return 0xAC00 <= code <= 0xD7A3 and (code - 0xAC00) % 28 != 0


def _josa(josa: str) -> str:
    j = _ALIASES.get(_text(josa), _text(josa))
    if j not in NAME_JOSA:
        raise ValueError(f"모르는 조사: {josa!r} (쓸 수 있는 것: {', '.join(NAME_JOSA)})")
    return j


def name_josa(name: str, josa: str) -> str:
    """사람 이름에 조사를 붙인다.

    마지막 글자가 한글이고 받침이 있으면 이름 뒤에 "이"를 붙여 잇고(하늘이가, 하늘이의) 부르는 말은 "아"다(하늘아).
    받침이 없거나 한글이 아니면 그대로 잇고 부르는 말은 "야"다(보리가, 보리야).
    """
    name, j = _text(name), _josa(josa)
    if not has_final(name):
        return name + j
    return name + ("아" if j == "야" else "이" + j)


def word_josa(word: str, josa: str) -> str:
    """사람 이름이 아닌 말에 조사를 붙인다. 받침이 있으면 이·은·을·과, 없으면 가·는·를·와(삼촌이, 엄마 아빠가)."""
    word, j = _text(word), _josa(josa)
    return word + (_WORD_FINAL.get(j, j) if has_final(word) else j)

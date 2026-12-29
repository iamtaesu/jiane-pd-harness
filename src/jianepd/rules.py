"""편집 지침 중 코드로 잴 수 있는 글 규칙. 지시문에만 적혀 있으면 모델이 어겨도 잡는 곳이 없어 여기서 검사한다.

- `check_description(text, settings)`: 영상 설명(아이에게 보내는 편지)의 시작·끝 꼴, 금칙어, 이모지, 친구 이름.
- `check_screen_text(captions, bubbles, places, transcripts, memo, settings)`: 화면 글(포인트 자막·말풍선·장소 카드)의
  또래 호칭(사람 목록의 "이름 호칭" 꼴, 예: "누리 언니"는 뺀다. `peer_titles`가 빈 목록이면 하지 않는다), 그 clip
  받아쓰기에 없는 사람 이름(범위와 관계없이 모든 주변 사람), 이름의 틀린 꼴(`[whisper] name_fixes`의 왼쪽), 받아쓰기·메모에
  없는 음식 이름(`[rules] foods`). 대사 자막은 실제로 한 말이라 보지 않는다.
- `people(settings)`·`hotwords(settings)`: 작가에게 주는 주변 사람 목록과 받아쓰기 인식 힌트.
- `credit_line(settings)`: 유튜브 설명 맨 끝에 붙이는 한 줄("지안해PD로 만든 영상입니다."). `[publish] credit`이
  거짓이면 빈 글. 퍼블리셔가 쓴 본문이 아니라서 `check_description`의 검사 대상이 아니다.

값은 설정 `[rules]`(`description_start`, `description_end`, `description_forbidden`, `peer_titles`, `foods`)와
`[whisper] name_fixes`, 프로필(`jianepd.profile`: `[child]`, `[[people]]`)에서 읽는다. 설명의 시작·끝 말은 `[rules]`에
적은 값이 없으면 아이 이름과 보내는 사람(`[publish] letter_from`)으로 만든다(`description_start`·`description_end`:
"하늘아,", "엄마 아빠가."). 설정에 없는 값의 검사는 하지 않는다(기본
설정 `config/default.toml`은 사람 목록·이름 바로잡기·또래 호칭을 비워 두므로 사용자 설정에 적은 것만 검사한다).
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

from . import config, profile

# 이모지·그림 기호(한글·문장부호는 들지 않는다)
EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # 그림 문자·이모티콘·교통·기호 확장(국기 글자 포함)
    "☀-➿"  # 기타 기호·딩뱃(☀ ★ ✨ ❤ 등)
    "⬀-⯿"  # 화살표·별(⭐)
    "←-⇿"  # 화살표
    "⌀-⏿"  # 기술 기호(⌚ ⏰)
    "️‍⃣"  # 이모지 표시 선택자·잇는 글자·키캡
    "]"
)
JOINERS = "️‍⃣"  # 홀로는 보이지 않는 이모지 부속 글자


def _rules(settings: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return (settings or {}).get("rules") or {}


def _words(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    return [str(v).strip() for v in value if str(v).strip()]


def friends(settings: Mapping[str, Any] | None) -> list[str]:
    """친구(`group = "friends"`) 이름. 영상 설명에는 쓰지 않는다."""
    return profile.names(settings, "friends")


def people(settings: Mapping[str, Any] | None) -> dict[str, list[str]]:
    """작가에게 주는 주변 사람 목록: 범위(friends·family·others)마다 화면 글에 쓰는 꼴("이름 호칭" 또는 이름)."""
    return {group: profile.labels(settings, group) for group in profile.GROUPS}


def known_names(settings: Mapping[str, Any] | None) -> list[str]:
    """화면 글에 쓰려면 그 clip 받아쓰기에 들려야 하는 이름: 범위와 관계없이 모든 주변 사람의 이름."""
    return profile.names(settings)


def titled_labels(settings: Mapping[str, Any] | None) -> list[str]:
    """호칭이 붙은 꼴("솔 이모", "마루 형"). 이 꼴 안의 호칭은 또래 호칭 검사에서 뺀다."""
    return [profile.label(p) for p in profile.people(settings) if p["title"]]


def hotwords(settings: Mapping[str, Any] | None) -> str:
    """받아쓰기(Whisper) 인식 힌트: 아이 이름·애칭과 모든 주변 사람 이름. 없으면 빈 글."""
    child = profile.child_name(settings)
    words = ([child] if child else []) + profile.nicknames(settings) + profile.names(settings)
    seen: list[str] = []
    for w in words:
        if w not in seen:
            seen.append(w)
    return " ".join(seen)


def name_fixes(settings: Mapping[str, Any] | None) -> dict[str, str]:
    fixes = ((settings or {}).get("whisper") or {}).get("name_fixes") or {}
    return {str(k).strip(): str(v).strip() for k, v in fixes.items() if str(k).strip()}


def letter_from(settings: Mapping[str, Any] | None) -> str:
    """설명 편지를 보내는 사람(설정 `[publish] letter_from`). 설정에 없으면 빈 글."""
    publish = (settings or {}).get("publish") or {}
    value = publish.get("letter_from") if isinstance(publish, Mapping) else None
    return str(value or "").strip()


def credit_line(settings: Mapping[str, Any] | None) -> str:
    """유튜브 설명 맨 끝에 붙이는 한 줄. 설정 `[publish] credit`이 참이면 제품 이름(`config.PRODUCT_NAME`)으로 만든
    "지안해PD로 만든 영상입니다.", 거짓이면 빈 글. 키가 없으면 켠 것으로 본다. true/false가 아니면
    `config.SettingsError`."""
    publish = (settings or {}).get("publish")
    value = publish.get("credit", True) if isinstance(publish, Mapping) else True
    if not isinstance(value, bool):
        raise config.SettingsError(f"설정 [publish] credit은 true 또는 false여야 합니다: {value!r}")
    return f"{config.PRODUCT_NAME}로 만든 영상입니다." if value else ""


def description_start(settings: Mapping[str, Any] | None) -> str:
    """설명 편지의 시작 말. `[rules] description_start`에 적은 값이 있으면 그 값, 없으면 아이 이름을 부르는 말에
    쉼표를 붙인 꼴("하늘아,", "보리야,"). 아이 이름도 없으면 빈 글(검사하지 않는다)."""
    own = str(_rules(settings).get("description_start") or "").strip()
    if own:
        return own
    name = profile.child_name(settings)
    return profile.name_josa(name, "야") + "," if name else ""


def description_end(settings: Mapping[str, Any] | None) -> str:
    """설명 편지의 끝 말. `[rules] description_end`에 적은 값이 있으면 그 값, 없으면 보내는 사람(`[publish]
    letter_from`)에 조사와 마침표를 붙인 꼴("엄마 아빠가.", "삼촌이."). 보내는 사람도 없으면 빈 글(검사하지 않는다)."""
    own = str(_rules(settings).get("description_end") or "").strip()
    if own:
        return own
    sender = letter_from(settings)
    return profile.word_josa(sender, "가") + "." if sender else ""


def prompt_facts(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """지시문의 설명 규칙(`agents/_description.md`)이 가리키는 값. 단계가 프롬프트 입력으로 준다.
    작가·퍼블리셔 프롬프트의 시작 말·끝 말은 설명 검사(`check_description`)와 같은 값이다."""
    r = _rules(settings)
    return {
        "시작 말": description_start(settings),
        "끝 말": description_end(settings),
        "금칙어(쓰지 않는 말)": _words(r.get("description_forbidden")),
        "또래 호칭(또래 친구를 이렇게 부르지 않음)": _words(r.get("peer_titles")),
    }


# ---- 설명 ----
def check_description(text: str, settings: Mapping[str, Any] | None) -> list[str]:
    """설명이 어긴 규칙 목록(어기지 않으면 빈 목록)."""
    r = _rules(settings)
    body = str(text or "").strip()
    out: list[str] = []
    start = description_start(settings)
    end = description_end(settings)
    if start and not body.startswith(start):
        out.append(f"'{start}'로 시작하지 않음")
    if end and not body.endswith(end):
        out.append(f"'{end}'로 끝나지 않음")
    for word in _words(r.get("description_forbidden")):
        if word in body:
            out.append(f"금칙어 '{word}'")
    marks = {m.group(0) for m in EMOJI_RE.finditer(body)}
    if marks:
        out.append("이모지 " + ("".join(sorted(marks - set(JOINERS))) or "있음"))
    for name in friends(settings):
        if name in body:
            out.append(f"친구 이름 '{name}'(설명에는 실명을 쓰지 않음)")
    return out


# ---- 화면 글 ----
def _transcript_text(items: Any) -> str:
    if items is None:
        return ""
    if isinstance(items, str):
        return items
    parts = []
    for u in items:
        parts.append(str(u.get("text", "")) if isinstance(u, Mapping) else str(u))
    return " ".join(parts)


def _problems(text: str, heard: str, memo: str, settings: Mapping[str, Any] | None) -> list[str]:
    r = _rules(settings)
    out = []
    plain = text
    for entry in titled_labels(settings):  # 사람 목록의 호칭("누리 언니")은 또래 호칭이 아니다
        plain = plain.replace(entry, " ")
    for title in _words(r.get("peer_titles")):  # 빈 목록이면 이 검사를 하지 않는다
        if title in plain and title not in memo:  # 메모에 사실로 적힌 관계(예: 사촌 언니)는 쓸 수 있다
            out.append(f"또래 호칭 '{title}'")
    for name in known_names(settings):
        if name in text and name not in heard:
            out.append(f"받아쓰기에 없는 이름 '{name}'")
    for wrong, right in name_fixes(settings).items():
        if wrong in text:
            out.append(f"이름의 틀린 꼴 '{wrong}'(→ '{right}')")
    for food in _words(r.get("foods")):
        if food in text and food not in heard and food not in memo:
            out.append(f"받아쓰기·메모에 없는 음식 이름 '{food}'")
    return out


def check_screen_text(captions: Sequence[Mapping[str, Any]], bubbles: Sequence[Mapping[str, Any]],
                      places: Sequence[Mapping[str, Any]], transcripts: Mapping[str, Any], memo: str,
                      settings: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """화면 글 위반 `[{kind: caption|bubble|place, index, clip, t, text, problems}]`(입력 순).

    `transcripts`는 clip → 받아쓰기(발화 `{text}` 목록 또는 글). 대사 자막(`kind: dialogue`)은 실제로 한 말이라 보지 않는다.
    """
    memo = str(memo or "")
    groups: Iterable[tuple[str, Sequence[Mapping[str, Any]]]] = (
        ("caption", captions), ("bubble", bubbles), ("place", places))
    out: list[dict[str, Any]] = []
    for kind, items in groups:
        for i, item in enumerate(items):
            if kind == "caption" and item.get("kind", "point") != "point":
                continue
            text = str(item.get("text", ""))
            heard = _transcript_text(transcripts.get(item.get("clip"))) if transcripts else ""
            problems = _problems(text, heard, memo, settings)
            if problems:
                out.append({"kind": kind, "index": i, "clip": item.get("clip"), "t": item.get("t"), "text": text,
                            "problems": problems})
    return out

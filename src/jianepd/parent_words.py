"""부모 호칭 규칙 확인: 말풍선·포인트 자막의 아빠·엄마는 얼굴로 확인된 본인에게만 쓴다.

기준 사진이 있는 부모(`faces.parents_with_photos`)의 호칭만 본다. 사진이 없는 부모는 확인할 수 없으므로 제한하지 않는다.
대사 자막은 받아쓴 말 그대로라 보지 않는다. 여기서는 어긴 자막을 찾고, 작가가 다시 쓴 글을 옮기거나 자막을 통째로
뺄 뿐이다. 글자를 지우거나 바꾸지 않는다. 다시 써 달라는 요청은 작가 단계(`stages/story.py`)가 한다.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Sequence

# 부모 → 그 부모를 가리키는 말("아빠한테"처럼 붙은 말도 찾는다). "할아버지"는 아버지가 아니다
WORDS = {"아빠": re.compile(r"아빠|(?<!할)아버지"), "엄마": re.compile(r"엄마|어머니")}
KINDS = {"captions": "포인트 자막", "bubbles": "말풍선"}  # story.json의 칸 → 이름
DROP_WARNING = "부모 호칭 규칙으로 뺌"  # 뺀 자막 경고 머리말
SAME_T_S = 0.01  # 시각이 이 안이면 같은 자막(정리하며 반올림한 시각과 견준다)

ParentsOf = Callable[[str, float, float], Any]  # (clip, 시작, 끝) → 확인된 부모 목록 또는 "모름"


def mentioned(text: Any, parents: Sequence[str] = tuple(WORDS)) -> list[str]:
    """글에 든 부모 말("아빠"·"엄마") 가운데 `parents`에 든 것."""
    return [who for who, pattern in WORDS.items() if who in parents and pattern.search(str(text))]


def _checked(kind: str, item: Mapping[str, Any]) -> bool:
    return kind == "bubbles" or item.get("kind", "point") == "point"


def _section(order: Sequence[Mapping[str, Any]], clip: str, t: float) -> Mapping[str, Any] | None:
    for o in order:
        if o["clip"] == clip and float(o["start"]) - 1e-6 <= t < float(o["end"]) - 1e-6:
            return o
    return None


def violations(story: Mapping[str, Any], parents_of: ParentsOf,
               parents: Sequence[str] = tuple(WORDS)) -> list[dict[str, Any]]:
    """규칙을 어긴 말풍선·포인트 자막 `[{kind, clip, t, text, parents, start, end, confirmed}]`. 인자 `parents`(기준 사진이
    있는 부모)의 호칭만 본다. 빈 목록이면 어긴 것이 없다.

    `kind`는 `captions`·`bubbles`, `parents`는 확인되지 않았는데 쓴 부모 말, `start`·`end`는 자막이 놓인 구간(순서
    항목), `confirmed`는 그 구간의 부모 확인이다(말풍선은 `anchor`도 싣는다). 구간을 못 찾으면 확인된 부모가 없는 것으로 본다."""
    out = []
    for kind in KINDS:
        for item in story.get(kind) or []:
            words = mentioned(item["text"], parents) if _checked(kind, item) else []
            if not words:
                continue
            clip, t = str(item["clip"]), float(item["t"])
            section = _section(story.get("order") or [], clip, t)
            start, end = (float(section["start"]), float(section["end"])) if section else (t, t)
            confirmed = parents_of(clip, start, end) if section else []
            known = [] if isinstance(confirmed, str) else confirmed  # 글("모름")이면 확인된 부모가 없다
            missing = [who for who in words if who not in known]
            if missing:
                out.append({"kind": kind, "clip": clip, "t": t, "text": str(item["text"]), "parents": missing,
                            "start": start, "end": end, "confirmed": confirmed,
                            **({"anchor": item.get("anchor")} if kind == "bubbles" else {})})
    return out


def _same_place(v: Mapping[str, Any], kind: str, item: Mapping[str, Any]) -> bool:
    return (kind == v["kind"] and _checked(kind, item) and item.get("clip") == v["clip"]
            and abs(float(item["t"]) - float(v["t"])) <= SAME_T_S)


def _is_item(v: Mapping[str, Any], kind: str, item: Mapping[str, Any]) -> bool:
    return _same_place(v, kind, item) and str(item["text"]) == v["text"]


def rewrite(output: Mapping[str, Any], found: Sequence[Mapping[str, Any]], again: Mapping[str, Any]) -> dict[str, Any]:
    """작가 답 `output`에서 어긴 자막의 글만 다시 받은 답(`again`)의 같은 자리(칸·clip·시각) 글로 바꾼 사본.
    다시 받은 답에 그 자리가 없으면 그대로 둔다. 다시 받은 답의 다른 내용은 쓰지 않는다."""
    out = {**output, **{kind: [dict(x) for x in output.get(kind) or []] for kind in KINDS}}
    answers = {kind: list(again.get(kind) or []) for kind in KINDS}
    for v in found:
        kind = v["kind"]
        item = next((x for x in out[kind] if _is_item(v, kind, x)), None)
        answer = next((a for a in answers[kind] if _same_place(v, kind, a) and str(a.get("text", "")).strip()), None)
        if item is None or answer is None:
            continue
        answers[kind].remove(answer)  # 같은 자리에 둘이 있으면 차례로 짝짓는다
        item["text"] = str(answer["text"]).strip()
    return out


def drop(output: Mapping[str, Any], found: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """작가 답 `output`에서 어긴 자막을 통째로 뺀 사본."""
    return {**output, **{kind: [dict(x) for x in output.get(kind) or [] if not any(_is_item(v, kind, x) for v in found)]
                         for kind in KINDS}}


def drop_warnings(found: Sequence[Mapping[str, Any]]) -> list[str]:
    return [f"{DROP_WARNING}: {v['text']} ({KINDS[v['kind']]}, {v['clip']} {v['t']})" for v in found]

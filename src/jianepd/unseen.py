"""작가가 접촉 시트를 열어 보지 않고 쓴 포인트 자막·말풍선을 찾아, 그 장면만 다시 보고 쓴 글로 바꾼다.

작가 지시문은 순서에 넣을 장면의 시트를 열어 보라고 하지만, 시트가 많은 주에는 요약 글만 보고 쓰는 일이 있다.
무엇을 열었는지는 backend가 알려 주고(`llm.Backend.read_files`), 모르면 이 모듈을 쓰지 않는다(Codex는 하나도 열지 않은 것만 안다). 다시 써 달라는 요청은
작가 단계(`stages/story.py`)가 한다. 대사 자막은 받아쓰기로 쓰는 글이라 보지 않는다.

후보의 `sheet`는 작업 폴더 기준 경로(`sheets/c002_15.jpg`)이고 작가는 그 앞에 시트 폴더를 붙인 절대 경로를 연다.
그래서 비교는 `root`(작업 폴더)를 붙인 절대 경로로 한다(`sheet_key`). `root`가 없으면 적힌 경로 그대로 견준다(예전 꼴).

작가 호출을 나누면(`[edit] writer_split`) 이 모듈은 날짜 하나의 화면 글 답과 그날 후보에만 쓰인다. 그래서 안 본 장면은
그날 장면 안에서만 찾고, 다시 부르기도 그날 화면 글 호출만 한다(구성 호출의 대사 자막은 보지 않는다).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Collection, Mapping, Sequence, Union

from .llm import path_key

KINDS = ("captions", "bubbles")
WARNING = "작가가 화면을 보지 않고 쓴 글"  # 다시 불러도 남은 것의 경고 머리말

Root = Union[str, "os.PathLike[str]", None]  # 후보 `sheet`의 기준 폴더(작업 폴더)


def sheet_key(sheet: Any, root: Root = None) -> str:
    """시트 경로의 비교용 글(`llm.path_key`). 작업 폴더 기준 경로는 `root`를 붙인 절대 경로로 바꿔 견준다."""
    path = Path(str(sheet))
    if root is not None and not path.is_absolute():
        path = Path(root).resolve() / path
    return path_key(path)


def _scene(cands: Sequence[Mapping[str, Any]], item: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """자막·말풍선이 놓인 후보 장면(시트가 있는 것만)."""
    t = float(item["t"])
    return next((c for c in cands if c.get("sheet") and c["clip"] == item.get("clip")
                 and float(c["start"]) - 1e-6 <= t < float(c["end"]) - 1e-6), None)


def _key(cands: Sequence[Mapping[str, Any]], kind: str, item: Mapping[str, Any], root: Root = None) -> str | None:
    """화면을 보고 써야 하는 글이면 그 장면의 시트(비교용 경로)."""
    if kind == "captions" and item.get("kind", "point") != "point":
        return None
    scene = _scene(cands, item)
    return sheet_key(scene["sheet"], root) if scene else None


def _in_order(order: Sequence[Mapping[str, Any]], item: Mapping[str, Any]) -> bool:
    t = float(item["t"])
    return any(o.get("clip") == item.get("clip") and float(o["start"]) - 1e-6 <= t < float(o["end"]) for o in order)


def scenes(output: Mapping[str, Any], cands: Sequence[Mapping[str, Any]], seen: Collection[str],
           root: Root = None) -> list[dict[str, Any]]:
    """시트를 열지 않고 글을 쓴 장면 `[{key, scenes, captions, bubbles}]`(시트 하나가 한 줄, 후보 차례).
    순서 밖이라 어차피 빠질 글은 세지 않는다. `seen`은 작가가 연 파일(절대 경로의 `path_key`)."""
    order = output.get("order") or []
    rows: dict[str, dict[str, Any]] = {}
    for kind in KINDS:
        for item in output.get(kind) or []:
            key = _key(cands, kind, item, root)
            if key is None or key in seen or not _in_order(order, item):
                continue
            rows.setdefault(key, {"key": key, "captions": [], "bubbles": []})[kind].append(item)
    out = []
    for c in cands:
        key = sheet_key(c["sheet"], root) if c.get("sheet") else ""
        if key not in rows:
            continue
        row = rows[key]
        if "scenes" not in row:
            row["scenes"] = []
            out.append(row)
        row["scenes"].append(c)
    return out


def count(rows: Sequence[Mapping[str, Any]]) -> int:
    return sum(len(r["captions"]) + len(r["bubbles"]) for r in rows)


def merge(output: Mapping[str, Any], cands: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
          again: Mapping[str, Any], seen: Collection[str], root: Root = None) -> dict[str, Any]:
    """작가 답 `output`에서, 이번에 시트를 연 장면(`rows` 중 `seen`에 든 것)의 포인트 자막·말풍선을 다시 쓴 답(`again`)의
    글로 바꾼 사본. 다시 쓴 답에 그 장면의 글이 하나도 없으면 원래 글을 두고, 포인트 자막만 없으면 원래 포인트 자막을
    둔다(장면마다 포인트 자막이 있어야 한다). 다시 쓴 답의 다른 내용은 쓰지 않는다(다시 쓴 답은 두 칸만 받는다)."""
    out = {**output, **{kind: list(output.get(kind) or []) for kind in KINDS}}
    order = output.get("order") or []
    for row in rows:
        if row["key"] not in seen:
            continue
        new = {kind: [dict(x) for x in again.get(kind) or []
                      if _key(cands, kind, x, root) == row["key"] and _in_order(order, x)]
               for kind in KINDS}
        if not any(new.values()):
            continue
        for kind in KINDS:
            if kind == "captions" and not new[kind]:
                continue
            out[kind] = [x for x in out[kind] if not any(x is old for old in row[kind])] + new[kind]
    return out

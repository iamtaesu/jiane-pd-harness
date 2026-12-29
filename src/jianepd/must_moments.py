"""편집 필수 지침의 "반드시 넣을 순간".

지침
1. 아이 혹은 어른이 웃는 장면은 반드시 넣는다(`laughter`).
2. 아이가 적극적으로 움직이거나 행동하는 장면은 반드시 넣는다(`action`).
3. 아이와 어른이 대화하는 장면은 반드시 넣는다(`dialogue`).
4. 친구들과 가까운 위치에서 어울리는 장면은 반드시 넣는다(`friends`).

장면 전체가 아니라 장면마다 **핵심 순간**을 반드시 넣는다. 길게 늘어지는 나머지는 작가가 줄인다.

순간 찾기
- 프리뷰어 창 판정: `laughter`가 true면 웃음, 어른만 나오는 창이 아니고 `action`이 true면 적극적 행동,
  어른만 나오는 창이 아니고 `dialogue`가 true면 대화, `friends_close`가 true면 친구와 어울림(선택 칸이라
  없는 예전 창은 아님). 순간 시각은 그 종류가 붙은 `moments`(`kind`) → 첫 순간 →
  창의 쓸 것 있는 가운데 순서로 고른다.
- 웃음 신호: 프리뷰어는 소리를 듣지 못하므로, 오디오 웃음 확률(`signals` `per_second.laughter`)이
  `LAUGH_SIGNAL_MIN` 이상인 초도 웃음 순간으로 본다(어른 웃음도 지침 1에 든다). 그 초가 이동 창이거나 제외 창이면 뺀다.
- 범위는 순간 앞 `BEFORE_S`초 ~ 뒤 `AFTER_S`초(원본 길이로 자름). 같은 clip에서 `MERGE_GAP_S`초 안으로 붙은
  범위는 하나로 합치고 종류를 모은다.
- 제외 판정 창(`sensitive == "exclude"`)은 순간을 만들지 않는다.

우선순위: 완성 영상 길이 상한(설정 `[edit] target_max_s`)을 넘어 줄여야 할 때만 쓴다. 친구와 어울림 > 웃음 > 대화 > 행동(`PRIORITY`). 여러 종류가 붙은 순간은 가장 높은 것.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

KINDS = ("friends", "laughter", "dialogue", "action")
PRIORITY = {"friends": 4, "laughter": 3, "dialogue": 2, "action": 1}  # 클수록 마지막까지 남긴다
KIND_LABEL = {"friends": "친구와 어울림", "laughter": "웃음", "action": "적극적 행동", "dialogue": "대화"}
BEFORE_S = 2.0  # 순간 앞
AFTER_S = 4.0  # 순간 뒤
MERGE_GAP_S = 3.0  # 같은 clip에서 이 간격 안이면 합친다
LAUGH_SIGNAL_MIN = 0.2  # 오디오 웃음 확률 기준(실측으로 정한 값)


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def window_kinds(w: Mapping[str, Any]) -> list[str]:
    """창 판정에서 지침에 드는 종류(`KINDS` 순서). 제외 창·이동 창은 없음."""
    if w.get("sensitive") == "exclude" or w.get("transit"):
        return []
    adult_only = bool(w.get("adult_only"))
    out = []
    if w.get("friends_close"):  # 선택 칸: 없는 예전 창은 지금과 같다
        out.append("friends")
    if w.get("laughter"):
        out.append("laughter")
    if w.get("dialogue") and not adult_only:
        out.append("dialogue")
    if w.get("action") and not adult_only:
        out.append("action")
    return out


def moment_time(w: Mapping[str, Any], kind: str) -> tuple[float, str]:
    """그 종류의 순간 시각과 설명: `kind`가 붙은 순간 → 첫 순간 → 창의 쓸 것 있는 가운데."""
    moments = [m for m in (w.get("moments") or []) if isinstance(m, Mapping) and m.get("t") is not None]
    for m in moments:
        if m.get("kind") == kind:
            return float(m["t"]), str(m.get("what") or "")
    if moments:
        return float(moments[0]["t"]), str(moments[0].get("what") or "")
    s = float(w["start"]) + float(w.get("dead_head_s") or 0)
    e = float(w["end"]) - float(w.get("dead_tail_s") or 0)
    if e <= s:
        s, e = float(w["start"]), float(w["end"])
    return (s + e) / 2, ""


def _window_at(windows: Sequence[Mapping[str, Any]], t: float) -> Mapping[str, Any] | None:
    for w in windows:
        if float(w["start"]) - 1e-6 <= t < float(w["end"]) + 1e-6:
            return w
    return None


def raw_moments(scenes: Iterable[Mapping[str, Any]], laughter_by_clip: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
                ) -> list[dict[str, Any]]:
    """합치기 전 순간 목록 `{clip, t, kind, what}`."""
    windows = list(scenes)
    by_clip: dict[str, list[Mapping[str, Any]]] = {}
    for w in windows:
        by_clip.setdefault(str(w["clip"]), []).append(w)
    out: list[dict[str, Any]] = []
    for w in windows:
        for kind in window_kinds(w):
            t, what = moment_time(w, kind)
            out.append({"clip": str(w["clip"]), "t": _r(t), "kind": kind, "what": what or str(w.get("summary") or "")})
    for clip, rows in (laughter_by_clip or {}).items():
        for p in rows:
            if float(p.get("laughter") or 0) < LAUGH_SIGNAL_MIN:
                continue
            t = float(p["t"]) + 0.5  # 그 초의 가운데
            w = _window_at(by_clip.get(str(clip), []), t)
            if w is None or w.get("sensitive") == "exclude" or w.get("transit"):
                continue
            out.append({"clip": str(clip), "t": _r(t), "kind": "laughter",
                        "what": f"웃음 소리(신호 {float(p['laughter']):.2f})"})
    return out


def build(scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]], durations: Mapping[str, float],
          laughter_by_clip: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> list[dict[str, Any]]:
    """반드시 넣을 순간 `{clip, start, end, kinds, priority, why}`(clip·시작 순). `durations`는 clip별 원본 길이."""
    rows = list(scenes.get("windows", [])) if isinstance(scenes, Mapping) else list(scenes)
    items = []
    for m in raw_moments(rows, laughter_by_clip):
        if m["clip"] not in durations:
            continue
        dur = float(durations[m["clip"]] or 0)
        s = max(0.0, m["t"] - BEFORE_S)
        e = m["t"] + AFTER_S
        if dur:
            e = min(e, dur)
        if e - s <= 1e-6:
            continue
        items.append({**m, "start": s, "end": e})
    items.sort(key=lambda x: (x["clip"], x["start"]))
    merged: list[dict[str, Any]] = []
    for it in items:
        last = merged[-1] if merged else None
        if last and last["clip"] == it["clip"] and it["start"] <= last["end"] + MERGE_GAP_S:
            last["end"] = max(last["end"], it["end"])
            if it["kind"] not in last["kinds"]:
                last["kinds"].append(it["kind"])
            if it["what"] and it["what"] not in last["whats"]:
                last["whats"].append(it["what"])
            continue
        merged.append({"clip": it["clip"], "start": it["start"], "end": it["end"], "kinds": [it["kind"]],
                       "whats": [it["what"]] if it["what"] else []})
    out = []
    for m in merged:
        kinds = [k for k in KINDS if k in m["kinds"]]
        label = "·".join(KIND_LABEL[k] for k in kinds)
        why = f"편집 지침({label})" + (f": {' / '.join(m['whats'][:2])}" if m["whats"] else "")
        out.append({"clip": m["clip"], "start": _r(m["start"]), "end": _r(m["end"]), "kinds": kinds,
                    "priority": max(PRIORITY[k] for k in kinds), "why": why})
    return out


def total_s(moments: Iterable[Mapping[str, Any]]) -> float:
    return _r(sum(float(m["end"]) - float(m["start"]) for m in moments))


__all__ = ["AFTER_S", "BEFORE_S", "KINDS", "KIND_LABEL", "LAUGH_SIGNAL_MIN", "MERGE_GAP_S", "PRIORITY",
           "build", "moment_time", "raw_moments", "total_s", "window_kinds"]

"""편집 요청 파일 `편집요청.txt`: 빼기와 넣기.

주차 폴더의 `편집요청.txt` 줄 문법(`#` 뒤는 주석):
- `빼기 <clip 또는 원본 파일 이름> <시작>-<끝|end>`: 그 원본 범위를 작가 후보·작가 순서에서 빼고, 편집 규칙의 제외
  구간(`edl.Rules.exclude`)에도 넣는다.
- `넣기 <clip 또는 원본 파일 이름> <시작>-<끝>`: plan의 꼭 넣을 장면(`must_include`)과 같은 길로 처리한다(작가 후보에 꼭 넣고, 작가
  순서에 없으면 넣고, 길이를 줄일 때 보호한다).
시각은 원본 초(소수 가능) 또는 `M:SS`·`H:MM:SS`다. 읽지 못한 줄은 경고(작가 단계 `warnings`)와 결과 기록에 남긴다.
빼기와 넣기가 겹치면 빼기가 이긴다(그 넣기는 결과가 "못 함"이 될 수 있다).

결과: 편집 단계가 줄마다 `{line, text, kind, result: 반영됨|못 함, reason}`을 `edl.json`의 `request_notes`에 적고,
완료 알림에 요약한다(`notice_text`).

명령 `jiane-pd request "<폴더>" 빼기|넣기 <완성본 시각 범위>`(`run`): `locate`로 원본 범위를 구해 줄을 더하고 쓴 줄과
"다음 start는 story부터 다시 만든다"를 출력한다. `편집요청.txt`는 story 단계 입력 해시에 들어 있어 다음 start가
story부터 다시 돈다.

빠른 길(`fast_cut`): 바뀐 입력이 `편집요청.txt`뿐이고, 빼기 줄만 있으며, 빼는 범위가 각 구간의
통째 또는 앞·뒤 끝이고, 뺀 뒤 전체 길이가 `target_min_s` 이상이면 pipeline이 `edl.json`에서 바로 잘라 내고
(`request_notes`의 줄마다 `fast: true`) `sound`부터 다시 한다(작가·편집자를 부르지 않음). 그 밖에는 story부터.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

REQUEST_FILE = "편집요청.txt"
EXCLUDE, INCLUDE = "빼기", "넣기"
KINDS = (EXCLUDE, INCLUDE)
DONE, FAILED = "반영됨", "못 함"
WARN_PREFIX = "편집 요청"
NOTICE_FAILED_MAX = 5  # 완료 알림에 적는 "못 함" 줄 수
MERGE_GAP_S = 0.05  # 명령: 같은 clip의 이웃 행(겹침에 걸친 두 구간 등)은 이 간격 안이면 한 줄로 합친다
EPS = 1e-6

_TIME = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$")


class RequestError(ValueError):
    """편집 요청 명령을 처리할 수 없다(종류·범위 오류, 편집 전, 원본 구간 없음)."""


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def _seconds(text: str) -> float | None:
    """원본 초: 소수 초 또는 `M:SS`·`H:MM:SS`. 못 읽으면 None."""
    s = str(text).strip()
    m = _TIME.match(s)
    if not m:
        return None
    parts = [p for p in m.groups() if p is not None]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    return sec


# ---- 읽기 ----
def clip_names(manifest: Mapping[str, Any]) -> tuple[dict[str, Mapping[str, Any]], dict[str, str]]:
    """(clip id → clip, 원본 파일 이름·확장자 없는 이름(소문자) → clip id)."""
    clips = {str(c["id"]): c for c in manifest.get("clips", [])}
    by_name: dict[str, str] = {}
    for cid, c in clips.items():
        p = Path(str(c.get("path") or ""))
        if p.name:
            by_name[p.name.lower()] = cid
            by_name[p.stem.lower()] = cid
    return clips, by_name


def parse_requests(text: str, manifest: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`편집요청.txt` 내용을 읽는다.

    돌려주는 값: (요청 `[{line, kind, clip, start, end, text}]`, 읽지 못한 줄 `[{line, text, reason}]`).
    `kind`는 `빼기`·`넣기`, `text`는 주석을 뺀 줄 글이다. `end`(또는 `끝`)는 빼기에만 쓸 수 있고 원본 끝이 된다.
    끝은 원본 길이로 자른다.
    """
    clips, by_name = clip_names(manifest)
    reqs: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    for n, raw in enumerate(str(text).splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue

        def fail(reason: str) -> None:
            bad.append({"line": n, "text": line, "reason": reason})

        parts = line.split()
        if parts[0] not in KINDS:
            fail(f"줄 앞은 {EXCLUDE} 또는 {INCLUDE}여야 함")
            continue
        if len(parts) != 3 or "-" not in parts[2]:
            fail(f"'{parts[0]} <clip 또는 원본 파일 이름> <시작>-<끝>' 꼴이 아님")
            continue
        kind, name, rng = parts
        cid = name if name in clips else by_name.get(name.lower())
        if cid is None:
            fail(f"모르는 clip·원본 파일 이름 {name}")
            continue
        a, _, b = rng.partition("-")
        dur = float(clips[cid].get("duration_s") or 0)
        start = _seconds(a) if a.strip() else 0.0
        to_end = b.strip().lower() in ("end", "끝")
        if to_end and kind == INCLUDE:
            fail("넣기는 끝 시각을 초로 적어야 함(end를 쓸 수 없음)")
            continue
        end = (dur or None) if to_end else _seconds(b)
        if start is None or end is None:
            fail(f"시각을 읽지 못함: {rng}")
            continue
        if dur:
            end = min(end, dur)
        if end <= start + EPS:
            fail(f"끝이 시작보다 앞이거나 원본 길이({dur:g}초) 밖")
            continue
        reqs.append({"line": n, "kind": kind, "clip": cid, "start": _r(start), "end": _r(end), "text": line})
    return reqs, bad


def read_requests(input_dir: str | os.PathLike[str], manifest: Mapping[str, Any]
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """주차 폴더 `편집요청.txt`를 읽는다(없으면 빈 값). 돌려주는 값은 `parse_requests`와 같다."""
    path = Path(input_dir) / REQUEST_FILE
    if not path.is_file():
        return [], []
    return parse_requests(path.read_text(encoding="utf-8-sig"), manifest)


def bad_warnings(bad: Iterable[Mapping[str, Any]]) -> list[str]:
    """읽지 못한 줄의 경고 글."""
    return [f"{WARN_PREFIX}: {REQUEST_FILE} {b['line']}줄을 읽지 못함({b['reason']}): {b['text']}" for b in bad]


# ---- 반영에 쓰는 값 ----
def exclude_ranges(reqs: Iterable[Mapping[str, Any]]) -> dict[str, list[tuple[float, float]]]:
    """빼기 요청의 clip별 원본 범위."""
    out: dict[str, list[tuple[float, float]]] = {}
    for r in reqs:
        if r["kind"] == EXCLUDE:
            out.setdefault(str(r["clip"]), []).append((float(r["start"]), float(r["end"])))
    return out


def must_items(reqs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """넣기 요청을 꼭 넣을 장면(`plan.must_include`와 같은 꼴 `{clip, start, end, why}`)으로."""
    return [{"clip": str(r["clip"]), "start": _r(r["start"]), "end": _r(r["end"]),
             "why": f"{WARN_PREFIX} {r['line']}줄(사용자)"} for r in reqs if r["kind"] == INCLUDE]


def prompt_facts(reqs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """작가 프롬프트에 줄 요청 목록."""
    return [{"요청": r["kind"], "clip": r["clip"], "start": r["start"], "end": r["end"]} for r in reqs]


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return min(a1, b1) - max(a0, b0)


def subtract(start: float, end: float, ranges: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """`start~end`에서 `ranges`를 뺀 조각들."""
    pieces = [(float(start), float(end))]
    for a, b in sorted(ranges):
        nxt = []
        for s, e in pieces:
            if _overlap(s, e, a, b) <= EPS:
                nxt.append((s, e))
                continue
            if a > s + EPS:
                nxt.append((s, a))
            if b < e - EPS:
                nxt.append((b, e))
        pieces = nxt
    return pieces


def cut_ranges(items: Sequence[Mapping[str, Any]], excl: Mapping[str, Sequence[tuple[float, float]]],
               min_len: float, label: str, warnings: list[str] | None = None) -> list[dict[str, Any]]:
    """`items`(`{clip, start, end, ...}`)에서 빼기 범위를 잘라 낸다. 남은 조각 중 `min_len`보다 짧은 것은 버린다.
    바뀐 항목은 `warnings`에 남긴다(`label`은 "작가 후보"·"순서" 같은 이름)."""
    out: list[dict[str, Any]] = []
    for it in items:
        ranges = excl.get(str(it["clip"])) or []
        s, e = float(it["start"]), float(it["end"])
        pieces = subtract(s, e, ranges) if ranges else [(s, e)]
        if pieces == [(s, e)]:
            out.append(dict(it))
            continue
        kept = [(a, b) for a, b in pieces if b - a >= min_len - EPS]
        if warnings is not None:
            left = ", ".join(f"{_r(a)}~{_r(b)}" for a, b in kept) or "없음"
            warnings.append(f"{WARN_PREFIX}: 빼기 범위를 {label}에서 뺌: {it['clip']} {_r(s)}~{_r(e)} → 남은 범위 {left}")
        for a, b in kept:
            out.append({**it, "start": _r(a), "end": _r(b)})
    return out


# ---- 빠른 길 ----
FAST_NOTE = "빠른 길(작가·편집자 다시 부르지 않음)"
FAST_DROP = "편집 요청 빼기(빠른 길)로 통째 뺌"


def fast_cut(edl: Any, reqs: Sequence[Mapping[str, Any]], rules: Any) -> tuple[Any, str]:
    """`request` 빠른 길: 빼기 줄만 있고, 빼는 범위가 각 구간의 통째 또는 앞·뒤 끝이며,
    뺀 뒤 전체 길이가 `rules.min_s`(설정 `target_min_s`) 이상이면 `edl`에서 바로 잘라 낸다.

    자른 뒤 `edl.fix`와 같은 전환·램프·`total_s` 정리(`_normalize_transitions`, `_fill_ramps`, `total_duration`)를
    다시 거친다. 순수 함수다(파일을 읽거나 쓰지 않는다). 돌려주는 값: (잘라 낸 새 `edl.EDL`, 한 일 요약) 또는
    조건을 벗어나면 (None, 까닭).
    """
    from . import edl as edl_mod

    if not reqs:
        return None, "편집 요청 줄이 없음"
    if any(r.get("kind") != EXCLUDE for r in reqs):
        return None, f"{INCLUDE} 줄이 있음"
    data = edl if isinstance(edl, edl_mod.EDL) else {k: v for k, v in dict(edl).items() if k in edl_mod.EDL.model_fields}
    model = edl_mod.as_edl(data)
    excl = exclude_ranges(reqs)
    overlays_in = edl_mod._overlay_keys(model.segments)
    segs: list[Any] = []
    drops: list[dict[str, Any]] = []
    trimmed = removed = 0
    for seg in model.segments:
        ranges = excl.get(str(seg.clip)) or []
        pieces = subtract(seg.src_in, seg.src_out, ranges) if ranges else [(seg.src_in, seg.src_out)]
        if pieces == [(seg.src_in, seg.src_out)]:
            segs.append(seg)
            continue
        if not pieces:
            edl_mod._drop(drops, seg, FAST_DROP)
            removed += 1
            continue
        if len(pieces) > 1:
            return None, f"빼기 범위가 구간 {seg.id} 한가운데에 있음"
        a, b = pieces[0]
        segs.append(edl_mod.sub_segment(seg, a, b))
        trimmed += 1
    if not trimmed and not removed:
        return None, "편집 결과에 뺄 범위가 없음"
    if not segs:
        return None, "구간이 하나도 남지 않음"
    edl_mod._normalize_transitions(segs, rules)
    edl_mod._fill_ramps(segs)
    for i, seg in enumerate(segs):
        prev = segs[i - 1] if i else None
        if prev is not None and seg.transition_in != "none" and edl_mod.same_scene(prev, seg):
            return None, f"구간 {prev.id}·{seg.id}가 같은 장면으로 붙음"
        if seg.transition_in != "none" and seg.computed_out < rules.min_visible_need(segs, i, bool(model.outro)) - EPS:
            return None, f"구간 {seg.id}가 너무 짧아짐"
        seg.out_duration = seg.computed_out
    model.segments = segs
    model.total_s = edl_mod.total_duration(model, rules)
    if rules.min_s is not None and model.total_s < float(rules.min_s) - EPS:
        return None, f"뺀 뒤 전체 길이 {model.total_s:g}초가 최소(target_min_s {float(rules.min_s):g}초)보다 짧음"
    drops += edl_mod._lost_overlays(overlays_in, segs, {d["segment"] for d in drops})
    model.dropped = list(model.dropped) + drops
    model.warnings = list(model.warnings) + edl_mod.dropped_warnings(drops)
    return model, f"구간 {trimmed}개 다듬고 {removed}개 뺌, 전체 {model.total_s:g}초"


# ---- 결과 ----
def results(reqs: Sequence[Mapping[str, Any]], bad: Sequence[Mapping[str, Any]],
            segments: Sequence[Any]) -> list[dict[str, Any]]:
    """줄마다 결과 `{line, text, kind, result, reason}`(줄 순서). `segments`는 편집 결과 구간(`edl.Segment`)."""
    segs = [(str(s.clip), float(s.src_in), float(s.src_out), str(s.id)) for s in segments]
    excl = exclude_ranges(reqs)
    out: list[dict[str, Any]] = []
    for b in bad:
        out.append({"line": b["line"], "text": b["text"], "kind": "", "result": FAILED,
                    "reason": f"줄을 읽지 못함: {b['reason']}"})
    for r in reqs:
        clip, a, b_ = str(r["clip"]), float(r["start"]), float(r["end"])
        hits = [(sid, _overlap(s0, s1, a, b_)) for c, s0, s1, sid in segs if c == clip and _overlap(s0, s1, a, b_) > EPS]
        note = {"line": r["line"], "text": r["text"], "kind": r["kind"]}
        if r["kind"] == EXCLUDE:
            if hits:
                note.update(result=FAILED, reason=f"편집 결과 구간 {', '.join(h[0] for h in hits)}에 아직 남음")
            else:
                note.update(result=DONE, reason="편집 결과에 그 범위가 없음")
        else:
            shown = sum(h[1] for h in hits)
            if hits:
                share = shown / max(b_ - a, EPS)
                tail = "" if share >= 1 - 1e-3 else f", {share:.0%}만 들어감"
                note.update(result=DONE, reason=f"구간 {', '.join(h[0] for h in hits)}{tail}")
            elif any(_overlap(x0, x1, a, b_) > EPS for x0, x1 in excl.get(clip, [])):
                note.update(result=FAILED, reason="빼기 요청과 겹쳐 빠짐")
            else:
                note.update(result=FAILED, reason="편집 결과에 없음(편집 규칙·길이 조정으로 빠짐)")
        out.append(note)
    return sorted(out, key=lambda x: x["line"])


def notice_text(notes: Sequence[Mapping[str, Any]]) -> str:
    """완료 알림에 붙일 요약(요청이 없으면 빈 글): 반영 수와 "못 함" 줄(`NOTICE_FAILED_MAX`개까지)."""
    if not notes:
        return ""
    failed = [n for n in notes if n.get("result") != DONE]
    fast = f" — {FAST_NOTE}" if any(n.get("fast") for n in notes) else ""
    lines = [f"• 편집 요청: {len(notes)}줄 중 {len(notes) - len(failed)}줄 반영{fast}"]
    for n in failed[:NOTICE_FAILED_MAX]:
        lines.append(f"  - 못 함 {n.get('line')}줄 {n.get('text')}: {n.get('reason')}")
    if len(failed) > NOTICE_FAILED_MAX:
        lines.append(f"  - 외 {len(failed) - NOTICE_FAILED_MAX}줄")
    return "\n".join(lines)


def notice_from_edl(edl_path: str | os.PathLike[str]) -> str:
    """`edl.json`의 `request_notes`로 만든 알림 요약(파일이 없거나 못 읽으면 빈 글)."""
    path = Path(edl_path)
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return ""
    return notice_text(data.get("request_notes") or [])


# ---- 명령 ----
def _num(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") or "0"


def _floor2(x: float) -> float:
    return math.floor(round(x * 100, 6)) / 100


def _ceil2(x: float) -> float:
    return math.ceil(round(x * 100, 6)) / 100


def plan_lines(ws: Any, kind: str, t0: float, t1: float, settings: Mapping[str, Any] | None = None) -> list[str]:
    """완성본 범위를 `편집요청.txt` 줄로 바꾼다(아직 쓰지 않는다). 겹침에 걸친 같은 clip 조각은 한 줄로 합친다."""
    from . import locate

    if kind not in KINDS:
        raise RequestError(f"요청 종류는 {EXCLUDE} 또는 {INCLUDE}입니다: {kind}")
    if not ws.edl.is_file():
        raise RequestError("edl.json이 없어(아직 편집 전) 완성본 시각을 원본으로 바꿀 수 없습니다. "
                           f"{REQUEST_FILE}({ws.input_dir / REQUEST_FILE})에 원본 기준으로 직접 적으면 "
                           "다음 start에 반영됩니다")
    rows = [r for r in locate.to_source(ws, t0, t1, settings=settings) if r.get("clip")]
    if not rows:
        raise RequestError("그 범위에는 원본 장면이 없습니다(인트로·아웃트로이거나 완성본 길이 밖)")
    merged: list[dict[str, Any]] = []
    for r in rows:
        a, b = float(r["src_start"]), float(r["src_end"])
        fa, fb = float(r["final_start"]), float(r["final_end"])
        prev = next((m for m in merged if m["clip"] == r["clip"]
                     and a <= m["end"] + MERGE_GAP_S and b >= m["start"] - MERGE_GAP_S), None)
        if prev is not None:
            prev.update(start=min(prev["start"], a), end=max(prev["end"], b),
                        f0=min(prev["f0"], fa), f1=max(prev["f1"], fb))
            continue
        merged.append({"clip": r["clip"], "file": r.get("file") or "", "start": a, "end": b, "f0": fa, "f1": fb})
    out = []
    for m in merged:
        s, e = _floor2(m["start"]), _ceil2(m["end"])
        if e - s < 0.01:
            continue
        when = f"{locate.fmt_time(m['f0'])}-{locate.fmt_time(m['f1'])}"
        src = f", {m['file']}" if m["file"] else ""
        out.append(f"{kind} {m['clip']} {_num(s)}-{_num(e)}  # 완성본 {when}{src}")
    if not out:
        raise RequestError("그 범위에서 원본 구간을 구하지 못했습니다(범위가 너무 짧음)")
    return out


def append_lines(input_dir: str | os.PathLike[str], lines: Sequence[str]) -> tuple[Path, list[int]]:
    """`편집요청.txt`에 줄을 더하고 (경로, 더한 줄 번호들)을 돌려준다."""
    path = Path(input_dir) / REQUEST_FILE
    old = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    start = len(old)
    path.write_text("".join(r + "\n" for r in [*old, *lines]), encoding="utf-8")
    return path, [start + 1 + i for i in range(len(lines))]


NEXT_START = ("다음 start는 story부터 다시 만듭니다(작가부터 다시 써서 요청을 반영합니다). 빼기 줄만 있고 구간의 통째·"
              "앞뒤 끝을 빼는 것이면 빠른 길로 edl.json에서 바로 잘라 sound부터 다시 만듭니다.")


def run(folder: str | os.PathLike[str], kind: str, when: str, *, settings: Mapping[str, Any] | None = None,
        echo: Callable[[str], None] = print) -> list[str]:
    """명령 본체. 오류는 `RequestError`·`locate.LocateError`로 올린다. 더한 줄을 돌려준다."""
    from . import locate
    from .config import load_settings
    from .workspace import Workspace

    settings = load_settings() if settings is None else settings
    if kind not in KINDS:
        raise RequestError(f"요청 종류는 {EXCLUDE} 또는 {INCLUDE}입니다: {kind}")
    t0, t1 = locate.parse_range(when)
    if t1 is None or t1 <= t0:
        raise RequestError(f"완성본 시각 범위 A-B를 주세요(예: 5:00-5:30): {when}")
    ws = Workspace(folder)
    lines = plan_lines(ws, kind, t0, t1, settings)
    path, numbers = append_lines(ws.input_dir, lines)
    echo(f"{path.name}에 {len(lines)}줄을 더했습니다:")
    for n, text in zip(numbers, lines):
        echo(f"  {n}줄: {text}")
    basis = locate.basis_note(ws)
    if basis:
        echo(basis)
    echo(NEXT_START)
    return lines

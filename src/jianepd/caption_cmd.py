"""자막 고치기 명령 `jiane-pd caption`.

자막 한 줄을 고치려고 story부터 다시 돌리면(작가가 전부 다시 씀) 한 시간 넘게 걸린다. 이 명령은 Claude를 부르지
않고 지금 편집본의 자막·말풍선 하나를 고친다.

1. 완성본 시각 ±1.5초(`WINDOW_S`) 안에 떠 있는 자막·말풍선을 찾는다(시간표는 `locate`와 같다). 여럿이면 번호
   목록을 보여 주고 `--pick 번호`를 받는다. 고칠 옵션 없이 부르면 목록만 보여 준다.
2. `--text "새 글"`(글 바꾸기), `--delete`(지우기), `--move <초>`(완성본 기준으로 그 초만큼 옮기기, 음수면 앞당김)를
   `edl.json`(구간 기준 시각)과 `story.json`(clip 원본 시각) 양쪽에 반영한다. story에도 반영해야 다음에 edit부터
   다시 만들어도 사라지지 않는다(edit는 story의 같은 clip·글 항목에서 시각을 다시 계산한다).
3. render의 끝남 표시를 지워(`pipeline.after_caption_edit`) 다음 `start`가 render부터 이어 가게 한다.
4. 고친 기록을 `_jianepd/manual_edits.json`의 `captions`에 남기고, 완료 알림에 "손으로 고친 자막 N개"를 붙인다
   (`pipeline.notice_extras` → `notice_line`).
5. 이야기를 다시 써도 고친 자막은 이어진다. 작가에게 고친 글을 사실로 알려 주고(`writer_facts`), 작가 답에서 같은 장면의
   글을 고친 글로 바꾸고(`carry`), edit 단계는 `edl.json`을 쓰기 직전에 `reapply`로 한 번 더 맞춘다. 같은 자막을 여러 번
   고쳤으면 마지막 것만 본다(`net_edits`). 기록마다 `applied`를 남기고, 완료 알림은 적용된 기록만 센다. 그 장면이 이번 판에
   없어 적용하지 못한 기록은 "다시 적용 못 한 자막 N개(글: …)"로 따로 알린다.
6. 이 명령은 지금 `edl.json`을 직접 고치므로, 지금 완성본이 유튜브에 올라간 판이 아니면(완성본 지문
   `publish.final_signature`가 `upload.json`의 `final_sig`와 다르면) 사용자가 본 시각과 지금 판의 시각이 어긋날 수
   있어 멈춘다(`StaleError`, 명령 종료 코드 1). `--current`일 때만 지금 판 기준으로 고친다.
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import edl as edl_mod
from . import graphics, locate
from .stages.plan import read_json, write_json
from .workspace import Workspace

WINDOW_S = 1.5  # 요청 시각 앞뒤로 이만큼 안에 떠 있는 자막·말풍선을 찾는다
BUBBLE_SHOW_S = 2.5  # 말풍선이 떠 있는 시간(render.BUBBLE_SHOW_S와 같은 값)
END_MARGIN_S = 0.3  # 옮긴 시각은 구간 끝에서 이만큼 앞이어야 한다(edit.sync_story_times와 같은 기준)
MANUAL_EDITS = "manual_edits.json"
KIND_NAMES = {"caption": "자막", "bubble": "말풍선"}


class CaptionError(ValueError):
    """고칠 대상을 고를 수 없거나 옵션이 잘못됐다."""


STALE_MESSAGE = "유튜브에 올라간 판과 지금 편집 목록이 다릅니다. 지금 판 기준으로 고치려면 --current"


class StaleError(CaptionError):
    """지금 완성본이 유튜브에 올라간 판이 아니다(`--current` 없이는 고치지 않는다)."""


def differs_from_upload(ws: Workspace) -> bool:
    """올린 기록(`upload.json`의 영상 ID)이 있고 지금 완성본 지문이 그때 지문과 다른가. 올린 적이 없으면 False.
    완성본이 없으면 올라간 판인지 알 수 없으므로 다른 것으로 본다. 지문이 없는 예전 기록은 publish와 같은 규칙
    (`is_remade`: 완성본 수정 시각 > `uploaded_at`)."""
    from .stages import publish

    if not ws.upload.is_file():
        return False
    try:
        done = read_json(ws.upload)
    except (OSError, ValueError):
        return False
    if not isinstance(done, Mapping) or not done.get("video_id"):
        return False
    if not ws.final_video.is_file():
        return True
    return publish.is_remade(done, ws.final_video)


@dataclass
class Hit:
    """완성본 시각 근처에 떠 있는 자막·말풍선 하나."""

    no: int
    kind: str  # caption | bubble
    seg_index: int
    item_index: int
    segment: str
    clip: str
    final_t: float  # 완성본 시각
    t: float  # 구간 기준 시각(edl)
    src_t: float  # 원본 시각
    text: str
    caption_kind: str = ""  # 자막이면 point | dialogue

    def label(self) -> str:
        what = KIND_NAMES[self.kind]
        if self.kind == "caption":
            what = "대사 자막" if self.caption_kind == "dialogue" else "포인트 자막"
        return (f"{self.no}. [{what}] 완성본 {locate.fmt_time(self.final_t)} ({self.segment}, {self.clip} 원본 "
                f"{self.src_t:.2f}초): {self.text}")


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def _ws(ws: Workspace | str | os.PathLike[str]) -> Workspace:
    return ws if isinstance(ws, Workspace) else Workspace(ws)


def manual_edits_path(ws: Workspace) -> Path:
    return ws.root / MANUAL_EDITS


# ---- 찾기 ----
def find(ws: Workspace | str | os.PathLike[str], t: float, *, window: float = WINDOW_S,
         settings: Mapping[str, Any] | None = None) -> list[Hit]:
    """완성본 시각 `t` ±`window`초 안에 떠 있는 자막·말풍선(완성본 시각 순, 번호는 1부터)."""
    edl, tl, _ = locate._load(_ws(ws), settings)
    lo, hi = float(t) - window, float(t) + window
    found: list[Hit] = []
    for si, (seg, (start, _end)) in enumerate(zip(edl.segments, tl.segments)):
        for kind, items in (("caption", seg.captions), ("bubble", seg.bubbles)):
            for ii, it in enumerate(items):
                at = start + float(it.t)
                shown = graphics.caption_duration(it.text, it.kind, it.dur) if kind == "caption" else BUBBLE_SHOW_S
                if at <= hi and at + shown >= lo:
                    found.append(Hit(0, kind, si, ii, seg.id, seg.clip, _r(at), _r(it.t),
                                     _r(seg.src_at(float(it.t))), it.text,
                                     it.kind if kind == "caption" else ""))
    found.sort(key=lambda h: (h.final_t, h.kind))
    for n, h in enumerate(found, 1):
        h.no = n
    return found


def format_hits(hits: list[Hit]) -> str:
    return "\n".join(h.label() for h in hits)


# ---- story 항목 ----
def story_index(story: Mapping[str, Any], hit: Hit) -> int | None:
    """같은 clip·글의 story 항목 중 원본 시각이 가장 가까운 것의 번호(edit.sync_story_times와 같은 짝짓기)."""
    items = story.get("captions" if hit.kind == "caption" else "bubbles") or []
    cands = [(abs(float(it.get("t", 0)) - hit.src_t), i) for i, it in enumerate(items)
             if it.get("clip") == hit.clip and str(it.get("text", "")).strip() == hit.text.strip()]
    return min(cands)[1] if cands else None


# ---- 고치기 ----
def resolve_action(text: str | None, delete: bool, move: float | None) -> str | None:
    given = [name for name, on in (("text", text is not None), ("delete", delete), ("move", move is not None)) if on]
    if len(given) > 1:
        raise CaptionError("--text, --delete, --move 중 하나만 주세요")
    if text is not None and not text.strip():
        raise CaptionError("--text가 비었습니다(지우려면 --delete)")
    return given[0] if given else None


def pick_hit(hits: list[Hit], pick: int | None) -> Hit:
    if pick is not None:
        if not 1 <= pick <= len(hits):
            raise CaptionError(f"--pick {pick}: 1~{len(hits)} 중에서 고르세요")
        return hits[pick - 1]
    if len(hits) > 1:
        raise CaptionError(f"이 시각 근처에 {len(hits)}개가 있습니다. --pick 번호로 고르세요")
    return hits[0]


def apply_edit(ws: Workspace, hit: Hit, action: str, *, text: str | None = None,
               move: float | None = None) -> dict[str, Any]:
    """`edl.json`과 `story.json`에 고친 내용을 쓰고 기록 한 건을 돌려준다(아직 manual_edits에 쓰지 않는다)."""
    raw = read_json(ws.edl)
    attr = "captions" if hit.kind == "caption" else "bubbles"
    seg = raw["segments"][hit.seg_index]
    items = seg.get(attr) or []
    item = items[hit.item_index]
    model = edl_mod.timing(seg)  # 시간 환산은 Segment 한 곳에서(램프 반영)
    src_out = model.src_out

    story: dict[str, Any] | None = read_json(ws.story) if ws.story.is_file() else None
    si = story_index(story, hit) if story is not None else None
    s_items = (story.get(attr) or []) if story is not None else []

    record: dict[str, Any] = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                              "action": action, "kind": hit.kind, "segment": hit.segment, "clip": hit.clip,
                              "final_t": hit.final_t, "src_t": hit.src_t, "text": hit.text,
                              "item": {k: item[k] for k in ("kind", "who", "anchor", "sfx") if item.get(k)}}
    if action == "text":
        assert text is not None
        item["text"] = text.strip()
        if si is not None:
            s_items[si]["text"] = text.strip()
        record["new_text"] = text.strip()
    elif action == "delete":
        del items[hit.item_index]
        if si is not None:
            del s_items[si]
    elif action == "move":
        assert move is not None
        new_t = _r(float(item["t"]) + float(move))
        new_src = _r(model.src_at(new_t))
        if new_t < 0 or new_src >= src_out - END_MARGIN_S:
            limit = _r(model.out_at(src_out - END_MARGIN_S))
            raise CaptionError(f"{move:+g}초 옮기면 구간({hit.segment}) 밖입니다(구간 안 시각 0~{limit}초, 지금 "
                               f"{item['t']}초). 다른 구간으로는 옮길 수 없습니다")
        item["t"] = new_t
        if si is not None:
            s_items[si]["t"] = new_src  # edit가 다시 돌아도 out_at(원본)으로 같은 자리에 온다
        record.update(move_s=float(move), new_final_t=_r(hit.final_t + float(move)), new_src_t=new_src)
    else:
        raise CaptionError(f"알 수 없는 고치기: {action}")
    if action == "move":
        items.sort(key=lambda x: float(x.get("t", 0)))  # 구간 안 시각 순(story 순서는 건드리지 않는다)
    record["story"] = si is not None
    record["applied"] = True  # 지금 판에 바로 반영했다(edit가 다시 돌면 `reapply`가 다시 적는다)

    write_json(ws.edl, raw)
    if story is not None and si is not None:
        write_json(ws.story, story)
    return record


def load_manual_edits(ws: Workspace) -> dict[str, Any]:
    path = manual_edits_path(ws)
    if not path.is_file():
        return {"captions": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {"captions": []}
    return data if isinstance(data, dict) else {"captions": []}


def add_manual_edit(ws: Workspace, record: Mapping[str, Any]) -> int:
    """기록 한 건을 더하고 손으로 고친 자막 수를 돌려준다."""
    data = load_manual_edits(ws)
    data.setdefault("captions", []).append(dict(record))
    write_json(manual_edits_path(ws), data)
    return len(data["captions"])


def manual_caption_count(ws: Workspace) -> int:
    return len(load_manual_edits(ws).get("captions") or [])


def _applied(record: Mapping[str, Any]) -> bool:
    return record.get("applied", True) is not False  # 칸이 없는 예전 기록은 적용된 것으로 본다


# ---- 이야기·편집을 다시 만들 때 이어 주기 ----
REAPPLY_WINDOW_S = 1.0  # 기록의 원본 시각과 이만큼 안의 항목만 짝으로 본다
CARRY_WINDOW_S = 3.0  # 작가가 새로 쓴 글 중 이만큼 안의 것을 고친 자막의 자리로 본다
CARRY_SAME_S = 7.5  # 고친 글과 똑같은 글은 이만큼 안에 있으면 같은 자막으로 본다
CARRY_SIMILAR = 0.5  # 고치기 전·뒤 글과 이만큼 비슷하면 종류가 달라도 그 자막을 다시 쓴 것으로 본다
DELETE_SIMILAR = 0.8  # 지운 글과 이만큼 비슷한 글은 다시 쓴 것으로 보고 지운다


def net_edits(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """기록을 자막 하나에 한 건으로 줄인다(고친 글을 또 고쳤으면 마지막 상태). 기록 차례.

    `{kind, clip, text(처음 글), src_t(처음 시각), new_text, new_t, moved, deleted, item, records(기록 번호)}`."""
    out: list[dict[str, Any]] = []
    for i, r in enumerate(records):
        text, t = str(r.get("text", "")).strip(), float(r.get("src_t") or 0.0)
        e = next((e for e in out if not e["deleted"] and e["kind"] == r.get("kind") and e["clip"] == r.get("clip")
                  and e["new_text"] == text and abs(e["new_t"] - t) <= REAPPLY_WINDOW_S), None)
        if e is None:
            e = {"kind": r.get("kind"), "clip": r.get("clip"), "text": text, "src_t": t, "new_text": text, "new_t": t,
                 "moved": False, "deleted": False, "item": dict(r.get("item") or {}), "records": []}
            out.append(e)
        e["records"].append(i)
        if r.get("action") == "text":
            e["new_text"] = str(r.get("new_text", "")).strip()
        elif r.get("action") == "delete":
            e["deleted"] = True
        elif r.get("action") == "move":
            e["new_t"], e["moved"] = float(r.get("new_src_t", t)), True
    return out


def _unused(e: Mapping[str, Any], dialogue: bool) -> bool:
    """자막 방식 `point`(`dialogue`가 거짓)라 이어 주지 않는, 고친 대사 자막인가."""
    return not dialogue and not e["deleted"] and e["kind"] == "caption" and e["item"].get("kind") == "dialogue"


def writer_facts(ws: Workspace, *, dialogue: bool = True) -> list[dict[str, Any]]:
    """작가에게 사실로 줄, 사용자가 직접 고친 자막 목록(없으면 빈 목록). `dialogue`가 거짓이면(자막 방식 `point`) 고친
    대사 자막은 뺀다."""
    out = []
    for e in net_edits(load_manual_edits(ws).get("captions") or []):
        if _unused(e, dialogue):
            continue
        row = {"칸": KIND_NAMES.get(str(e["kind"]), "자막"), "clip": e["clip"], "t": _r(e["new_t"]), "원래 글": e["text"]}
        if e["deleted"]:
            out.append({**row, "지운 글": True})
        elif e["new_text"] != e["text"]:
            out.append({**row, "고친 글": e["new_text"]})
    return out


def _similar(text: Any, *others: str) -> float:
    return max(difflib.SequenceMatcher(None, str(text).strip(), o).ratio() for o in others)


def carry(ws: Workspace, story: dict[str, Any], *, dialogue: bool = True) -> None:
    """작가가 새로 쓴 `story`에 사용자가 고친 자막을 이어 준다(파일은 쓰지 않는다).

    고친 글이 이미 있으면 시각만 고친 자리로 맞추고, 없으면 같은 자리에 새로 쓴 글을 고친 글로 바꾸고, 그것도 없으면
    더한다. 지운 글과 비슷한 글은 뺀다. 순서에 없는 장면은 건드리지 않는다. 시각만 옮긴 자막은 같은 글이 있을 때만 옮긴다.
    `dialogue`가 거짓이면(자막 방식 `point`) 고친 대사 자막은 잇지 않는다."""
    order = story.get("order") or []
    changed = False
    for e in net_edits(load_manual_edits(ws).get("captions") or []):
        clip, t = e["clip"], e["new_t"]
        if _unused(e, dialogue) or not any(o["clip"] == clip and float(o["start"]) - 1e-6 <= t < float(o["end"]) for o in order):
            continue
        attr = "captions" if e["kind"] == "caption" else "bubbles"
        items = story.setdefault(attr, [])
        near = sorted((x for x in items if x.get("clip") == clip and abs(float(x["t"]) - t) <= CARRY_SAME_S),
                      key=lambda x: abs(float(x["t"]) - t))
        close = [x for x in near if abs(float(x["t"]) - t) <= CARRY_WINDOW_S]
        if e["deleted"]:
            gone = [x for x in close if _similar(x["text"], e["new_text"]) >= DELETE_SIMILAR]
            story[attr] = [x for x in items if not any(x is g for g in gone)]
            continue
        same = next((x for x in near if str(x["text"]).strip() == e["new_text"]), None)
        if same is None and e["new_text"] == e["text"]:
            continue  # 시각만 옮겼는데 그 글이 이번 이야기에 없다
        kind = e["item"].get("kind") or "point"
        if same is None:
            alike = [x for x in close if _similar(x["text"], e["text"], e["new_text"]) >= CARRY_SIMILAR]
            alike.sort(key=lambda x: -_similar(x["text"], e["text"], e["new_text"]))
            same = next(iter(alike + [x for x in close if attr == "bubbles" or x.get("kind", "point") == kind]), None)
        if same is None:
            same = {"clip": clip, "t": t, "text": e["new_text"]}
            same.update({"kind": kind} if attr == "captions" else
                        {"anchor": int(e["item"].get("anchor") or 5), "sfx": str(e["item"].get("sfx") or "")})
            if e["item"].get("who"):
                same["who"] = e["item"]["who"]
            items.append(same)
        same.update(text=e["new_text"], t=_r(t))
        changed = True
    if changed:
        first = {str(o["clip"]): i for i, o in reversed(list(enumerate(order)))}
        for attr in ("captions", "bubbles"):
            if story.get(attr):
                story[attr].sort(key=lambda x: (first.get(str(x["clip"]), len(order)), float(x["t"])))


def _match(edl: edl_mod.EDL, e: Mapping[str, Any]) -> tuple[edl_mod.Segment, list[Any], Any] | None:
    """같은 clip·종류에서 글이 고치기 전이나 뒤 글이고 원본 시각이 ±`REAPPLY_WINDOW_S` 안인 항목 중 가장 가까운 것
    (구간, 항목 목록, 항목)."""
    best: tuple[float, edl_mod.Segment, list[Any], Any] | None = None
    for seg in edl.segments:
        if seg.clip != e["clip"]:
            continue
        items = getattr(seg, "captions" if e["kind"] == "caption" else "bubbles")
        for it in items:
            if it.text.strip() not in (e["text"], e["new_text"]):
                continue
            src = float(seg.src_at(float(it.t)))
            d = min(abs(src - e["src_t"]), abs(src - e["new_t"]))
            if d <= REAPPLY_WINDOW_S + 1e-6 and (best is None or d < best[0]):
                best = (d, seg, items, it)
    return best[1:] if best else None


def reapply_edit(edl: edl_mod.EDL, e: Mapping[str, Any]) -> bool:
    """고친 자막 한 건(`net_edits`)을 `edl`에 다시 적용한다(이미 적용된 상태면 그대로 True). 못 하면 False.

    짝이 없으면(편집자가 뺐거나 다시 쓴 이야기) 고친 글은 그 시각이 든 구간에 넣는다. 지우기는 짝이 없으면 이 판에 그 글이
    이미 없으므로 적용된 것으로 본다. 시각만 옮긴 자막은 짝이 있어야 한다."""
    hit = _match(edl, e)
    if e["deleted"]:
        if hit is not None:
            hit[1].remove(hit[2])
        return True
    room = lambda s: s.src_in - 1e-3 <= e["new_t"] < s.src_out - END_MARGIN_S  # noqa: E731
    if hit is None:
        seg = next((s for s in edl.segments if s.clip == e["clip"] and room(s)), None)
        if seg is None or e["new_text"] == e["text"]:
            return False
        at, extra = _r(max(0.0, seg.out_at(e["new_t"]))), {k: v for k, v in e["item"].items() if k != "anchor"}
        if e["kind"] == "caption":
            items: list[Any] = seg.captions
            items.append(edl_mod.Caption(t=at, text=e["new_text"], **extra))
        else:
            items = seg.bubbles
            items.append(edl_mod.Bubble(t=at, text=e["new_text"], anchor=int(e["item"].get("anchor") or 5), **extra))
    else:
        seg, items, it = hit
        if e["moved"]:
            if not room(seg):
                return False  # 옮길 자리가 이 판의 구간 밖
            it.t = _r(seg.out_at(e["new_t"]))
        it.text = e["new_text"]
    items.sort(key=lambda x: float(x.t))
    return True


def reapply(ws: Workspace, edl: edl_mod.EDL, *, dialogue: bool = True) -> dict[str, Any] | None:
    """`manual_edits.json`의 자막 수정을 `edl`(edit 단계가 `edl.json`을 쓰기 직전의 모델)에 다시 적용하고, 기록마다
    `applied`를 적어 저장한다. 기록이 없으면 None, 있으면 적용·못 한 수.
    `dialogue`가 거짓이면(자막 방식 `point`) 고친 대사 자막은 되살리지 않고 적용하지 못한 것으로 적는다."""
    data = load_manual_edits(ws)
    records = data.get("captions") or []
    if not records:
        return None
    for e in net_edits(records):
        done = not _unused(e, dialogue) and reapply_edit(edl, e)
        for i in e["records"]:
            records[i]["applied"] = done
    write_json(manual_edits_path(ws), data)
    missed = [str(r.get("text", "")) for r in records if not r["applied"]]
    return {"applied": len(records) - len(missed), "missed": missed}


def notice_line(ws: Workspace) -> str:
    """완료 알림에 붙일 경고 줄(고친 것이 없으면 빈 글). 이번 판에 실제로 적용된 기록만 세고, 다시 적용 못 한
    기록은 따로 알린다."""
    records = load_manual_edits(ws).get("captions") or []
    done = [r for r in records if _applied(r)]
    missed = [str(r.get("text", "")) for r in records if not _applied(r)]
    lines = []
    if done:
        lines.append(f"• 경고: 손으로 고친 자막 {len(done)}개(caption 명령, _jianepd/{MANUAL_EDITS})")
    if missed:
        lines.append(f"• 경고: 다시 적용 못 한 자막 {len(missed)}개(글: {', '.join(missed)})")
    return "\n".join(lines)


# ---- 명령 ----
def run(folder: str | os.PathLike[str], when: str, *, text: str | None = None, delete: bool = False,
        move: float | None = None, pick: int | None = None, current: bool = False,
        settings: Mapping[str, Any] | None = None, echo: Callable[[str], None] = print) -> dict[str, Any] | None:
    """명령 본체. 고쳤으면 기록 한 건, 목록만 보여 줬으면 None. 오류는 `CaptionError`·`locate.LocateError`.
    지금 완성본이 올라간 판과 다르면 `current`가 아닐 때 `StaleError`."""
    from . import launcher, pipeline
    from .config import load_settings

    settings = load_settings() if settings is None else settings
    action = resolve_action(text, delete, move)
    ws = Workspace(folder)
    t = locate.parse_time(when)
    if differs_from_upload(ws):
        if not current:
            raise StaleError(STALE_MESSAGE)
        echo("지금 편집 목록(edl.json) 기준으로 찾습니다(유튜브에 올라간 판과 다름, --current).")
    hits = find(ws, t, settings=settings)
    if not hits:
        raise CaptionError(f"완성본 {locate.fmt_time(t)} ±{WINDOW_S:g}초 안에 떠 있는 자막·말풍선이 없습니다")
    if action is None:
        echo(format_hits(hits))
        if pick is not None:
            pick_hit(hits, pick)
        echo('고치려면 --text "새 글", --delete, --move <초> 중 하나를 주세요'
             + (" (여럿이면 --pick 번호)" if len(hits) > 1 else ""))
        return None
    if pick is None and len(hits) > 1:
        echo(format_hits(hits))
    hit = pick_hit(hits, pick)
    busy = launcher.busy_message(ws)
    if busy:
        raise CaptionError(busy)
    record = apply_edit(ws, hit, action, text=text, move=move)
    count = add_manual_edit(ws, record)
    pipeline.after_caption_edit(ws)

    what = KIND_NAMES[hit.kind]
    if action == "text":
        echo(f"{what}를 고쳤습니다: {hit.text} → {record['new_text']}")
    elif action == "delete":
        echo(f"{what}를 지웠습니다: {hit.text}")
    else:
        echo(f"{what}를 옮겼습니다: 완성본 {locate.fmt_time(hit.final_t)} → {locate.fmt_time(record['new_final_t'])}"
             f" (원본 {hit.src_t:.2f} → {record['new_src_t']:.2f}초): {hit.text}")
    echo("edl.json" + (", story.json" if record["story"] else "") + "에 반영했습니다.")
    if not record["story"]:
        echo("주의: story.json에서 같은 항목을 찾지 못해 edl.json만 고쳤습니다. edit부터 다시 만들면 사라질 수 있습니다.")
    echo(f"손으로 고친 자막은 모두 {count}개입니다({manual_edits_path(ws)}).")
    echo("다음 start는 render부터 이어 갑니다(작가·편집자를 다시 부르지 않습니다).")
    return record

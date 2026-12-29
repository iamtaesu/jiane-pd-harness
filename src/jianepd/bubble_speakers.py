"""말풍선 담당(말한 사람 찾기): 얼굴 검출기가 찾은 얼굴에 번호 상자를 그린 사진을 Claude(`speaker` 역할)에게 보여 주고
말한 사람의 얼굴 번호나 머리 위치를 받는다.

얼굴 크기·위치 규칙(`render.pick_speaker`)만으로는 아이와 어른을 가리지 못하는 장면이 있다(아이가
뒤돌아 있어 어른 얼굴만 잡히거나, 화면 가장자리에 잘린 어른 얼굴이 아이보다 작게 잡히는 경우).

- `resolve`: 모든 구간의 말풍선마다 `HEAD_SAMPLE_S` 프레임에서 얼굴을 찾고, 얼굴이 처음 보인 프레임(없으면 첫
  프레임)을 `render/speakers/<열쇠>.jpg`로 그려 `BATCH`개씩 묶어 `PARALLEL_CALLS`개 묶음까지 동시에 묻는다
  (`agents.run_parallel`, 한도 기다림 알림은 하나씩). 부모 기준 사진이 있을 때만 말풍선마다 그 원본 구간과 겹치는
  프리뷰 창에서 확인한 부모(`story.item_parents`, `scenes.json`이 없거나 옛 주차면 "모름")를 `parents`로 싣는다.
  결과는 구간 번호(0부터) → 말풍선마다 `render.bubble_overlays`의 `heads` 칸(`(머리 상자, 모든 얼굴 상자)` 또는
  `(None, 상자들, 뺀 이유)`).
  사진과 물어보는 좌표는 원본 프레임 기준이고, 돌려주는 상자는 출력 화면 좌표다(`fit`: 화면 비율이 다른 원본은
  화면 가운데에 놓인다).
- 답은 `render/speakers.json`에 열쇠(clip, 프레임 시각, 말한 사람, 얼굴 상자)로 남겨 같은 말풍선은 다시 묻지
  않는다. 캐시 파일은 모든 묶음이 끝난 뒤 한 번 쓴다. `speaker` 지시문·스키마가 바뀌면(`agents.role_digest`) 다시
  묻는다. 항목마다 말풍선 자리(`ref`: `bubble_ref(구간 id, 순서)`)도 남겨 검수가 그 말풍선의 답만 지울 수 있다(`forget`).
- 말풍선 담당이 연 사진(`on_reads`)에 그 말풍선 사진이 없으면, 그 답은 이번 회차에는 쓰되 캐시에 남기지
  않아 다음에 다시 묻는다(사진을 안 보고 짐작한 답이 굳지 않게). 연 파일을 모르면(backend가 알 수 없음) 캐시한다.
- 검수가 말풍선 위치를 반려하면(`fix_by: speaker`) `hints`(`ref` → 검수 의견)로 그 말풍선을 의견과 함께 다시 묻는다.
- 답이 없거나 호출이 실패하면 그 말풍선은 `render.pick_speaker`로 고른다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import statistics
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont

from . import agents, claude, fit, graphics, ingest, llm, profile
from . import faces as parent_photos  # 이 파일의 `faces`는 화면에서 찾은 얼굴 상자다
from .config import load_settings
from . import render as render_mod

ROLE = "speaker"
BATCH = 12  # 한 번에 묻는 말풍선 수
PARALLEL_CALLS = agents.PARALLEL_CALLS  # 동시에 부르는 묶음 수(묶음끼리 서로의 답을 보지 않는다)
IMAGE_W = 1280  # 물어볼 사진 폭
CACHE_NAME = "speakers.json"
SCENES_NAME = "scenes.json"  # 작업 폴더(`render/`의 부모)의 프리뷰 결과
IMAGES_DIR = "speakers"
DROP_NOT_VISIBLE = "말한 사람이 화면에 없음"
TASK = "말풍선마다 사진을 열어 보고 말한 사람의 얼굴 상자 번호(`face`)나 머리 위치(`head`)를 답하라."
REVIEW_TASK = ("`review`(검수 의견)가 있는 말풍선은 지난번 답으로 붙인 말풍선이 말한 사람에게서 떨어졌다는 검수자 "
               "의견이다. 사진을 다시 열어 보고 그 의견을 참고해 말한 사람을 다시 고른다.")
BOX_COLORS = ((255, 64, 64), (64, 160, 255), (60, 200, 90), (255, 170, 0), (200, 80, 255), (0, 210, 210))


def bubble_ref(segment: str, index: int) -> str:
    """말풍선 자리(편집 목록의 구간 id와 그 구간 `bubbles`의 순서). 검수가 이 자리로 캐시 답을 지우고 의견을 단다."""
    return f"{segment}#{int(index)}"


def item_key(clip: str, look_t: float, who: str, faces: Sequence[Mapping[str, float]]) -> str:
    boxes = [[round(float(f[k]), 3) for k in ("x", "y", "w", "h")] for f in faces]
    raw = json.dumps([clip, round(float(look_t), 2), who, boxes], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _font(size: int) -> Any:
    try:
        return ImageFont.truetype(str(graphics.BUBBLE_FONT), size)
    except OSError:
        return ImageFont.load_default()


def draw_sheet(frame_bgr: Any, faces: Sequence[Mapping[str, float]], path: Path) -> Path:
    """프레임에 얼굴 번호 상자(1부터)와 가장자리 눈금(0.1 간격)을 그려 JPEG로 쓴다."""
    rgb = frame_bgr[:, :, ::-1]
    img = Image.fromarray(rgb).convert("RGB")
    h = int(round(img.height * IMAGE_W / img.width))
    img = img.resize((IMAGE_W, h), Image.LANCZOS)
    W, H = img.size
    d = ImageDraw.Draw(img)
    small = _font(max(12, H // 40))
    for i in range(1, 10):  # 눈금: 위·왼쪽 가장자리
        x, y = W * i / 10, H * i / 10
        d.line([(x, 0), (x, H // 60)], fill=(255, 255, 0), width=2)
        d.line([(0, y), (W // 100, y)], fill=(255, 255, 0), width=2)
        d.text((x + 3, 2), f"{i / 10:.1f}", fill=(255, 255, 0), font=small, stroke_width=2, stroke_fill=(0, 0, 0))
        d.text((W // 100 + 3, y - small.size // 2), f"{i / 10:.1f}", fill=(255, 255, 0), font=small,
               stroke_width=2, stroke_fill=(0, 0, 0))
    big = _font(max(18, H // 18))
    for n, f in enumerate(faces, 1):
        c = BOX_COLORS[(n - 1) % len(BOX_COLORS)]
        x0, y0 = f["x"] * W, f["y"] * H
        x1, y1 = x0 + f["w"] * W, y0 + f["h"] * H
        d.rectangle([x0, y0, x1, y1], outline=c, width=max(3, H // 180))
        d.text((x0 + 4, max(0, y0 - big.size - 4)), str(n), fill=c, font=big, stroke_width=3, stroke_fill=(0, 0, 0))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=88)
    return path


PROMPT_KEYS = ("id", "image", "text", "who", "anchor", "faces")
MONTHS_KEY = "child_months"  # 그 장면을 찍은 날 아이의 만 개월 수(모르면 넣지 않는다)
PARENTS_KEY = "parents"  # 그 장면에서 기준 사진으로 확인한 부모(기준 사진이 없으면 넣지 않는다)


def child_months(clip: Mapping[str, Any], settings: Mapping[str, Any] | None) -> int | None:
    """clip을 찍은 날(`date`) 아이의 만 개월 수. 출생일이나 촬영일을 모르면 None."""
    try:
        birth = profile.birth_date(settings)
        day = dt.date.fromisoformat(str(clip.get("date") or "")[:10])
    except (profile.ProfileError, ValueError):
        return None
    if day < birth:
        return None
    return ingest.age_months_days(birth, day)[0]


def build_prompt(items: Sequence[Mapping[str, Any]]) -> str:
    """말풍선 담당 프롬프트. 항목에 `child_months`(지시문이 아이의 몸집을 가늠하는 데 쓴다)나 `parents`(장면의 부모)가
    있으면 함께 주고, 검수 의견(`review`)이 있으면 그 의견도 싣는다."""
    rows = []
    for it in items:
        row = {k: it[k] for k in PROMPT_KEYS}
        if it.get(MONTHS_KEY) is not None:
            row[MONTHS_KEY] = int(it[MONTHS_KEY])
        if PARENTS_KEY in it:
            row[PARENTS_KEY] = it[PARENTS_KEY]
        if it.get("review"):
            row["review"] = it["review"]
        rows.append(row)
    task = TASK + (" " + REVIEW_TASK if any(it.get("review") for it in items) else "")
    return agents.compose_prompt(task, {"말풍선(bubbles)": rows})


def _head_from_point(point: Sequence[float], faces: Sequence[Mapping[str, float]], aspect: float) -> list[float]:
    """머리 가운데 점(비율)에서 머리 상자(비율). 크기는 그 프레임 얼굴 높이의 가운데값, 얼굴이 없으면 `HEAD_GUESS_H`."""
    hh = statistics.median([float(f["h"]) for f in faces]) if faces else graphics.HEAD_GUESS_H
    hw = hh / aspect
    x, y = float(point[0]), float(point[1])
    return [x - hw / 2, y - hh / 2, hw, hh]


def _read_cache(path: Path, digest: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, Mapping) or data.get("prompt") != digest:
        return {}
    items = data.get("items")
    return dict(items) if isinstance(items, Mapping) else {}


def write_cache(path: Path, digest: str, items: Mapping[str, Any]) -> None:
    """`render/speakers.json`을 쓴다(임시 파일에 쓰고 바꿔 넣어 반쯤 쓴 파일이 남지 않게)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"prompt": digest, "items": dict(items)}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def scene_parents(scenes: Any, clip: str, start: float, end: float) -> list[str] | str:
    """말풍선이 떠 있는 원본 구간과 겹치는 프리뷰 창에서 기준 사진으로 확인한 부모(`story.item_parents`).
    `scenes.json`이 없거나 `people` 칸이 없는 옛 주차면 "모름"."""
    from .stages import story

    if not scenes:
        return story.PARENTS_UNKNOWN
    return story.item_parents(scenes, clip, start, end)


def _read_scenes(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def forget(render_dir: str | os.PathLike[str], refs: Sequence[str]) -> int:
    """`render/speakers.json`에서 말풍선 자리 `refs`의 답을 지우고 지운 수를 돌려준다(파일이 없거나 못 읽으면 0)."""
    path = Path(render_dir) / CACHE_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, dict):
        return 0
    wanted = set(refs)
    drop = [k for k, v in items.items() if isinstance(v, Mapping) and v.get("ref") in wanted]
    for k in drop:
        del items[k]
    if drop:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(drop)


def resolve(render_dir: str | os.PathLike[str], edl: Any, clips: Mapping[str, Mapping[str, Any]], detector: Any, *,
            call: Callable[..., Mapping[str, Any]] | None = None, settings: Mapping[str, Any] | None = None,
            log: Callable[[str], None] | None = None, hints: Mapping[str, str] | None = None,
            **call_kwargs: Any) -> dict[int, list[tuple]]:
    """구간 번호(0부터) → 말풍선마다 `heads` 칸. 말풍선이 없는 구간은 넣지 않는다.

    `hints`(`bubble_ref` → 검수 의견)에 든 말풍선은 캐시에 답이 있어도 의견을 실어 다시 묻는다."""
    if detector is None:  # 얼굴 검출기가 없으면 렌더가 작가의 칸으로 놓는다
        return {}
    render_dir = Path(render_dir)
    call = call or agents.run
    profile_settings = settings if settings is not None else load_settings()
    digest = agents.role_digest(ROLE, profile_settings)
    out_size = graphics.output_size(profile_settings)  # 좌표를 맞출 출력 화면(가로, 세로)
    cache_path = render_dir / CACHE_NAME
    saved = _read_cache(cache_path, digest)
    hints = dict(hints or {})
    with_parents = bool(parent_photos.parents_with_photos())  # 기준 사진이 없으면 부모 정보를 싣지 않는다
    scenes = _read_scenes(render_dir.parent / SCENES_NAME) if with_parents else None  # 작업 폴더의 프리뷰 결과
    fresh: dict[str, dict[str, Any]] = {}  # 사진을 안 보고 낸 답: 이번 회차에만 쓰고 캐시하지 않는다
    entries: list[dict[str, Any]] = []
    todo: list[dict[str, Any]] = []
    for si, seg in enumerate(edl.segments):
        if not seg.bubbles:
            continue
        clip = clips.get(seg.clip)
        if clip is None:
            continue
        months = child_months(clip, profile_settings)
        samples = render_mod.bubble_face_frames(seg, clip["path"], detector, keep_images=True)
        for k, (b, per) in enumerate(zip(seg.bubbles, samples)):
            look = next((p for p in per if p[1]), per[0] if per else (0.0, [], None))
            t, faces, image = look
            who = getattr(b, "who", "child") or "child"
            boxes = [[f["x"], f["y"], f["w"], f["h"]] for _, fs, _ in per for f in fs]
            first = next((fs for _, fs, _ in per if fs), [])
            aspect = 16 / 9
            src_size = None  # 원본 프레임 크기(가로, 세로). 얼굴·머리 좌표를 출력 화면 좌표로 바꾸는 데 쓴다
            shown = next((p[2] for p in per if p[2] is not None), None)
            if image is not None:
                aspect = image.shape[1] / image.shape[0]
            if shown is not None:
                src_size = (shown.shape[1], shown.shape[0])
            key = item_key(seg.clip, t, who, faces)
            ref = bubble_ref(seg.id, k)
            hint = str(hints.get(ref) or "").strip()
            if hint:  # 검수가 위치를 반려한 말풍선: 옛 답을 버리고 의견과 함께 다시 묻는다
                saved.pop(key, None)
            entry = {"si": si, "k": k, "key": key, "faces": faces, "boxes": boxes, "first": first,
                     "anchor": int(b.anchor), "who": who, "aspect": aspect, "src_size": src_size}
            entries.append(entry)
            if key not in saved and image is not None and all(it["id"] != key for it in todo):
                img_path = draw_sheet(image, faces, render_dir / IMAGES_DIR / f"{key}.jpg")
                times = [p[0] for p in per] or [t]
                # 절대 경로를 슬래시로: JSON이 역슬래시를 `\\`로 바꾸지 않아 에이전트가 그대로 연다
                todo.append({"id": key, "image": img_path.resolve().as_posix(), "text": str(b.text), "who": who,
                             "anchor": int(b.anchor), "faces": len(faces), "ref": ref,
                             **({MONTHS_KEY: months} if months is not None else {}),
                             **({PARENTS_KEY: scene_parents(scenes, seg.clip, min(times), max(times))}
                                if with_parents else {}),
                             **({"review": hint} if hint else {})})
            elif hint:  # 열쇠가 같은 앞 말풍선이 이미 물을 목록에 있으면 의견만 싣는다
                for it in todo:
                    if it["id"] == key:
                        it.setdefault("review", hint)
        del samples
    call_kwargs = agents.wait_once(call_kwargs)  # 함께 한도에 걸려도 알림은 하나씩만

    def ask(batch: list[dict[str, Any]]) -> tuple[Mapping[str, Any], set[str] | None] | None:
        """묶음 하나를 묻는다. 실패하면 None(그 묶음은 얼굴 크기 규칙으로)."""
        opened: list[set[str] | None] = []
        try:
            out = call(ROLE, build_prompt(batch), add_dirs=[render_dir], settings=settings, on_reads=opened.append,
                       **call_kwargs)
        except claude.ClaudeAuthError:  # 구독이 아닌 인증: 규칙으로 넘어가지 않고 멈춘다(남은 묶음도 부르지 않는다)
            raise
        except claude.ClaudeError as e:
            if log is not None:
                log(f"말풍선 담당 호출 실패, 얼굴 크기 규칙으로 고름: {e}")
            return None
        return out, (opened[-1] if opened else None)  # None: 연 파일을 모름(캐시한다)

    groups = [todo[n:n + BATCH] for n in range(0, len(todo), BATCH)]
    asked = unseen = 0
    for batch, got in agents.run_parallel(ask, groups, PARALLEL_CALLS):
        if got is None:
            continue
        out, seen = got
        asked += 1
        by_id = {it["id"]: it for it in batch}
        for ans in out.get("bubbles") or []:
            it = by_id.get(ans.get("id"))
            if it is None:
                continue
            if seen is not None and llm.path_key(it["image"]) not in seen:
                fresh[it["id"]] = dict(ans)
                unseen += 1
                continue
            saved[it["id"]] = {**ans, "ref": it["ref"]}
    if asked:  # 모든 묶음이 끝난 뒤 한 번만 쓴다(동시에 부른 묶음끼리 파일을 덮지 않게)
        write_cache(cache_path, digest, saved)
    result: dict[int, list[tuple]] = {}
    counts = {"claude": 0, "rule": 0, "off": 0}
    for e in entries:
        ans = saved.get(e["key"]) or fresh.get(e["key"])
        head: Any = None

        def on_screen(box: Sequence[float], size: Any = e["src_size"]) -> list[float]:
            # 원본 프레임 좌표 → 출력 화면 좌표(화면 비율이 같은 원본은 값이 그대로다)
            return fit.to_output_box(box, size, out_size)

        boxes = [on_screen(b) for b in e["boxes"]]
        if ans is not None and not ans.get("visible", True):
            counts["off"] += 1
            result.setdefault(e["si"], []).append((None, boxes, DROP_NOT_VISIBLE))
            continue
        if ans is not None:
            face = int(ans.get("face") or 0)
            if 1 <= face <= len(e["faces"]):
                f = e["faces"][face - 1]
                head = [f["x"], f["y"], f["w"], f["h"]]
            elif ans.get("head"):
                head = _head_from_point(ans["head"], e["faces"], e["aspect"])
        if head is not None:
            counts["claude"] += 1
            head = on_screen(head)
        else:
            counts["rule"] += 1  # 칸(anchor)은 출력 화면 기준이라 출력 좌표의 얼굴로 고른다
            head = render_mod.pick_speaker(fit.faces_to_output(e["first"], e["src_size"], out_size),
                                           e["anchor"], e["who"])
        result.setdefault(e["si"], []).append((head, boxes))
    if log is not None and entries:
        log(f"말풍선 말한 사람: {len(entries)}개 중 Claude {counts['claude']}개, 얼굴 규칙 {counts['rule']}개, "
            f"화면에 없어 뺌 {counts['off']}개 (새로 물은 호출 {asked}번"
            + (f", 사진을 안 보고 답해 캐시하지 않음 {unseen}개" if unseen else "") + ")")
    return result

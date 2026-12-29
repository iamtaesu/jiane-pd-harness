"""편집표(`plan.py`) 읽기와 검사.

영상마다 다른 것(편집표, 아이 이름, 얼굴 사진)은 작업 폴더 `<폴더>/_jianepd/event/`에만 두고 저장소에 넣지 않는다.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import unicodedata
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import graphics
from ..config import load_settings, rate_str
from ..ingest import load_manifest
from ..workspace import Workspace

DIR_NAME = "event"  # `_jianepd` 안의 이벤트 영상 폴더
CARDS = ("TITLE", "DAY", "END")  # 원본이 아니라 cards.py가 그리는 화면(DAY1, DAY2 …)
WIPE = 0.36  # 장면 전환(색 띠) 반쪽 길이. 다음 구간이 wipe면 이 구간 끝 0.36초가 덮인다
MIN_SHOW = 1.2  # 자막·말풍선이 떠 있어야 하는 최소 시간(초)
SFX = ("ding", "count", "spark", "tada", "fail", "slide", "boing", "splash", "horn", "run", "siren", "whoosh",
       "shutter", "drum", "stamp", "pop", "pop2", "swish")
BAD_NAME = '\\/:*?"<>|'  # 파일 이름에 쓸 수 없는 글자(Windows 포함)


class EventError(RuntimeError):
    """이벤트 영상을 만들 수 없다(빠진 준비, 만들기 실패)."""


class PlanError(EventError):
    """편집표가 틀렸다. 고칠 곳을 모두 적는다."""


def is_card(clip: str) -> bool:
    return clip.startswith(CARDS)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", str(text))


def plan_key(meta: Mapping[str, Any], segs: Sequence[Mapping[str, Any]]) -> str:
    """편집표 내용의 지문. 파일 이름만 바꾼 것은 같은 편집으로 본다. `prepare`로 값을 채우기 전에 부른다."""
    body = [{k: v for k, v in meta.items() if k != "file"}, segs]
    return hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def same_key(path: Path, key: str) -> bool:
    """`path`에 적어 둔 지문이 `key`와 같은가(파일이 없으면 아니다)."""
    return path.is_file() and path.read_text(encoding="utf-8") == key


class EventFolder:
    """원본 폴더 하나. 분석 결과는 주간 영상과 같은 `_jianepd/`에서 읽고, 편집은 `_jianepd/event/`에 둔다."""

    def __init__(self, folder: str | Path, settings: Mapping[str, Any] | None = None):
        self.ws = Workspace(folder)
        self.dir = self.ws.input_dir
        if not self.ws.manifest.is_file():
            raise EventError(f'원본을 아직 읽지 않았습니다. 먼저 `uv run jiane-pd stage ingest "{self.dir}"`를 실행하세요')
        self.settings = dict(settings) if settings is not None else load_settings()
        self.edit = self.ws.root / DIR_NAME
        self.edit.mkdir(parents=True, exist_ok=True)
        self.clips = {c["id"]: c for c in load_manifest(self.dir)["clips"]}
        self.size = graphics.output_size(self.settings)
        self.rate = rate_str(float((self.settings.get("output") or {}).get("fps") or 29.97))
        self.fps = float(Fraction(self.rate))

    @property
    def export_key(self) -> Path:
        """내보낸 완성본을 만든 편집표의 지문. 올리기 전에 지금 편집표와 견준다."""
        return self.edit / "full/export.key"

    def frames(self, sec: float) -> int:
        return int(round(sec * self.fps))

    def date(self, clip: str) -> str:
        y, m, d = self.clips[clip]["date"].split("-")
        return f"'{y[2:]}.{m}.{d}"

    def music(self) -> dict[str, Path]:
        """음원 폴더의 배경음악: `분위기/파일 이름`(NFC) → 실제 파일."""
        from ..stages.sound import library_files, scan_library

        lib = scan_library(self.settings.get("library_dir"))
        return {nfc(rel.split("/", 1)[1]): Path(lib["root"]) / rel for rel in library_files(lib, "bgm")}

    def plan(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        path = self.edit / "plan.py"
        if not path.is_file():
            raise EventError(f"편집표가 없습니다: {path}")
        spec = importlib.util.spec_from_file_location("event_plan", path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
            return mod.META, mod.S
        except Exception as e:  # 편집표는 사람이 쓰는 파이썬 파일이다: 무엇이 틀렸는지만 알린다
            raise PlanError(f"편집표를 읽지 못했습니다({path}): {type(e).__name__}: {e}") from e


def missing_glyphs(text: str) -> str:
    """두 글꼴(Jua, Pretendard)에 모두 없는 글자(이모지 등). 그리면 네모로 나온다."""
    return "".join(ch for ch in str(text) if not ch.isspace()
                   and not graphics.has_glyph(graphics.BUBBLE_FONT, ch)
                   and not graphics.has_glyph(graphics.GLYPH_FALLBACK_FONT, ch))


def _check_meta(meta: Mapping[str, Any], segs: Sequence[Mapping[str, Any]], clips: Mapping[str, Any]) -> list[str]:
    """영상 정보(`META`)에서 빠졌거나 틀린 것."""
    used = {g["clip"] for g in segs}
    need = ["file", "kids"]
    if "TITLE" in used:
        need += ["title", "sub", "title_date"]
    if "END" in used:
        need += ["pola", "end_text"]
    errors = [f"META에 '{k}'가 없습니다" for k in need if k not in meta]
    if any(ch in BAD_NAME for ch in str(meta.get("file", ""))):
        errors.append(f"META['file']에 파일 이름으로 쓸 수 없는 글자가 있습니다({BAD_NAME})")
    if "title" in need and len(meta.get("title", ("", ""))) != 2:
        errors.append("META['title']은 두 줄이어야 합니다")
    errors += [f"META['days']에 '{d}'가 없습니다" for d in sorted(used) if d.startswith("DAY") and d not in meta.get("days", {})]
    if "END" in used and "pola" in meta and not meta["pola"]:
        errors.append("META['pola']에 마무리 사진이 하나도 없습니다")
    if len(meta.get("pola", [])) > 8:
        errors.append("META['pola']의 마무리 사진은 8장까지입니다")
    for row in meta.get("pola", []):
        name, clip, t = row[:3]
        if clip not in clips or not 0 <= t <= clips[clip]["duration_s"]:
            errors.append(f"마무리 사진 '{name}': 원본에 없는 clip이거나 시각입니다({clip} {t}초)")
    texts = [*meta.get("kids", {}), *meta.get("title", []), meta.get("sub", ""), meta.get("title_date", ""),
             meta.get("end_text", ""), *(t for d in meta.get("days", {}).values() for t in d),
             *(r[0] for r in meta.get("pola", []))]
    return errors + [f"글꼴에 없는 글자 {bad}: '{t}'" for t in texts if (bad := missing_glyphs(t))]


def prepare(meta: Mapping[str, Any], segs: list[dict[str, Any]], clips: Mapping[str, Any], fps: float = 30000 / 1001,
            music: Mapping[str, Any] | None = None) -> int:
    """구간마다 길이·시작·상황 카드·자막 색 번호를 채우고 편집표를 검사한다. 전체 프레임 수를 돌려준다.

    `music`(`EventFolder.music()`)을 주면 편집표의 곡이 음원 폴더에 있는지도 본다."""
    if not segs:
        raise PlanError("편집표에 구간이 없습니다")
    frames = lambda sec: int(round(sec * fps))
    start = 0
    card = None
    wipes = -1
    caps = 0
    errors = _check_meta(meta, segs, clips)
    kids = meta.get("kids", {})
    for i, g in enumerate(segs):
        name = f"#{i} {g['clip']}"
        if not g["a"] < g["b"]:
            errors.append(f"{name}: 시작이 끝보다 늦습니다")
        n, fz = frames((g["b"] - g["a"]) / g.get("sp", 1)), frames(g.get("fz", 0))
        g.update(i=i, n=n + fz, body=n, t0=start)
        start += n + fz
        if "card" in g:
            card, g["newcard"] = g["card"], True
        g["cardtext"] = card
        if g.get("wipe"):
            wipes += 1
            g["wk"] = wipes
        g["capk"] = list(range(caps, caps + len(g.get("caps", []))))
        caps += len(g["capk"])
        if "fzcap" in g:
            g["fck"] = caps
            caps += 1
        if music is not None and g.get("bgm", "off") != "off" and nfc(g["bgm"]) not in music:
            errors.append(f"{name}: 음원 폴더에 없는 곡입니다: {g['bgm']}(`uv run jiane-pd event music`으로 목록을 보세요)")
        for k in [k for _, k in g.get("sfx", [])] + ([g["fzsfx"]] if "fzsfx" in g else []):
            if k not in SFX:
                errors.append(f"{name}: 없는 효과음입니다: {k}")
        if is_card(g["clip"]):
            continue
        if g["clip"] not in clips:
            errors.append(f"{name}: 원본에 없는 clip입니다")
            continue
        if g["a"] < 0 or g["b"] > clips[g["clip"]]["duration_s"] + 0.01:
            errors.append(f"{name}: 원본 길이({clips[g['clip']]['duration_s']:.1f}초)를 넘습니다")
        x, y, w = g.get("crop") or (0, 0, 1)
        if x < 0 or y < 0 or w <= 0 or x + w > 1.0001 or y + w > 1.0001:
            errors.append(f"{name}: crop이 화면을 벗어납니다")
        nxt = segs[i + 1] if i + 1 < len(segs) else None
        # 다음 구간이 색 띠로 덮으며 들어오면, 끝 정지 화면이 없을 때 자막이 그 전에 끝나야 한다
        cover = WIPE * g.get("sp", 1) if nxt and nxt.get("wipe") and not fz else 0
        texts = [g.get("card") or "", g.get("fzcap", ""), *g.get("nm", ())[1:]]
        for kind, rows in (("자막", g.get("caps", [])), ("말풍선", g.get("bubs", []))):
            for r in rows:
                text = r[2] if kind == "자막" else r[3]
                texts.append(text)
                if not (g["a"] <= r[0] < r[1] <= g["b"] + 0.01):
                    errors.append(f"{name}: {kind} '{text}'이 구간을 벗어납니다")
                elif r[1] > g["b"] - cover + 0.01:
                    errors.append(f"{name}: {kind} '{text}'이 장면 전환에 잘립니다({g['b'] - cover:.2f}초 전에 끝내세요)")
                if (r[1] - r[0]) / g.get("sp", 1) < MIN_SHOW:
                    errors.append(f"{name}: {kind} '{text}'이 {MIN_SHOW}초보다 짧습니다")
                if kind == "말풍선" and r[2] not in kids:
                    errors.append(f"{name}: 말풍선 이름 '{r[2]}'이 META['kids']에 없습니다")
        errors += [f"{name}: 글꼴에 없는 글자 {bad}: '{t}'" for t in texts if (bad := missing_glyphs(t))]
        if "nm" in g and g["nm"][0] not in kids:
            errors.append(f"{name}: 소개 이름 '{g['nm'][0]}'이 META['kids']에 없습니다")
        if "nm" in g and not fz:
            errors.append(f"{name}: 소개 띠(nm)는 멈추는 시간(fz)과 함께 써야 보입니다")
    for clip, a, b, why in meta.get("must", []):
        got = sum(max(0, min(b, g["b"]) - max(a, g["a"])) for g in segs if g["clip"] == clip)
        if got < (b - a) * 0.9:
            errors.append(f"꼭 넣을 장면 '{why}'({clip} {a}~{b}초)이 {got:.1f}초만 들어갔습니다")
    if errors:
        raise PlanError("편집표를 고쳐 주세요:\n- " + "\n- ".join(errors))
    return start


def screen_time(meta: Mapping[str, Any], segs: Sequence[Mapping[str, Any]]) -> tuple[dict[str, int], float]:
    """아이별 말풍선 수와, `must`에 적은 장면이 모두 몇 초 들어갔는지."""
    bubs = {k: sum(b[2] == k for g in segs for b in g.get("bubs", [])) for k in meta["kids"]}
    must = sum(max(0, min(b, g["b"]) - max(a, g["a"]))
               for c, a, b, _ in meta.get("must", []) for g in segs if g["clip"] == c)
    return bubs, must

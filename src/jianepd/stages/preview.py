"""프리뷰 단계: 15초 창마다 장면을 판정해 `scenes.json`을 쓰고, 민감 창의 가림/제외를 확정한다.

흐름
1. manifest의 clip마다 창 목록(`proxy.windows`)과 `signals/<clip>.json`을 읽어 창별 신호 요약을 만든다.
2. 미리 거르기: 창의 모든 초가 어둡거나(`DARK_BRIGHTNESS` 미만), 모든 초가 무음이면서 정지
   (`SILENCE_LUFS` 미만 + `STATIC_MOTION` 미만)인 창은 프리뷰어에 보내지 않고 낮은 점수로 바로 기록한다.
3. 남은 창을 촬영 순서대로 `BATCH_SIZE`(12)개씩 묶어 접촉 시트 경로와 신호 요약을 프리뷰어에게 보낸다.
   답에서 빠진 창은 한 번 더 모아 묻고, 그래도 없으면 점수 0(`source: "missing"`)으로 기록한다.
   묶음 응답은 `preview/batch_<n>.json`에 남겨, 끊긴 뒤 다시 실행하면 같은 묶음은 다시 묻지 않는다. 프리뷰어
   지시문·스키마(`agents.role_digest`)나 얼굴 기준 사진(`faces.fingerprint`)이 바뀌었으면 저장된 답을 버리고
   다시 묻는다. 기준 사진이 있으면 부모별 한 줄로 붙인 모음 한 장(`faces.reference_board`,
   `preview/faces_<지문>.jpg`, 한 번만 만든다)의 경로를 함께 보내 아이의 아빠·엄마가 나온 창을 알아보게 한다.
   창 목록에는 9칸의 원본 시각(`sheet_times`)을 주어 순간 시각 `t`를 그 값 그대로 쓰게 한다.
4. 판정에 신호 요약을 합쳐 `scenes.json`을 쓴다. `counts`의 `moments_missing`(판정이 true인데 그 종류 순간이 없는
   창 수)·`moments_dropped`(창 밖이거나 시각이 숫자가 아니라 버린 순간 수)로 프리뷰어가 지시를 지키는지 본다.
5. clip마다 `bath_or_undressed` 창에서 화면 전체 트랙이 덮지 않는 시각을 분석용 사본에서 5fps로 다시 보며
   정중앙 재검출(`sensitive.detect_with_center`)을 하고, 찾은 상자를 기존 표본과 합쳐 트랙을 다시 만든 뒤
   `sensitive.resolve`로 확정해 `sensitive/<clip>.json`에 `covers`(가림 트랙), `exclude`(늘 빈 목록),
   `flagged`(창별 덮는 비율·찾았는지), `center_scan`(정중앙 재검출 결과)을 더한다.

`scenes.json` 형식: `{windows: [창], counts: {...}}`. 창은 프리뷰어 판정 항목
(`clip, start, end, child_main, adult_only, transit, bath_or_undressed, scenery, action, laughter,
dialogue, highlight, summary`)에 `friends_close`(친구와 가까이 어울리는가, 선택 칸이라 예전 창에는 없음),
`people`(얼굴 기준 사진으로 확인된 부모, `"아빠"`·`"엄마"`의 목록. 사진이 있는 부모만 판정한다. 사진을 보고 판정했는데 아무도 없으면 `[]`, 사진이
없었거나 프리뷰어가 판정하지 않은 창·예전 창에는 칸이 없음 = 모름),
`moments`(가장 좋은 순간 `[{t, what, kind?}]`, 0~3개. kind는 친구와 어울림·웃음·적극적 행동·대화 중 무엇의 순간인지), `dead_head_s`·`dead_tail_s`
(창 앞뒤에서 쓸 것이 없는 초), `source`(previewer|prefilter|missing), `sheet`(작업 폴더 기준 경로),
`signals`(창 신호 요약), `sensitive`(민감 창이면 찾아 가리면 cover, 못 찾으면 노출 없음 none, 아니면 null)를 더한 것이다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .. import agents, faces, proxy
from .. import sensitive as sensitive_mod
from ..audio_signals import SILENCE_LUFS
from ..config import load_settings
from ..media import MediaError
from ..workspace import Workspace

ROLE = "previewer"
PARALLEL_CALLS = agents.PARALLEL_CALLS  # 동시에 부르는 프리뷰어 수(묶음끼리 서로 보지 않는다)
BATCH_SIZE = 12  # 한 호출에 보내는 접촉 시트 수(최대)
DARK_BRIGHTNESS = 0.08  # 평균 밝기(0~1)가 이보다 낮은 초는 어둡다
STATIC_MOTION = 0.02  # 움직임 크기(0~1)가 이보다 작은 초는 정지
MATCH_TOL_S = 0.5  # 프리뷰어 답의 start가 창 시작과 이만큼 안에서 맞으면 같은 창
MAX_TEXTS = 5  # 창 요약에 넣는 받아쓰기 수
MAX_TEXT_LEN = 60
MAX_MOMENTS = 3  # 창마다 남기는 순간 수
MOMENT_TEXT_LEN = 20  # 순간 설명 글자 수
MAX_DEAD_S = 7.5  # 창 앞뒤 쓸 것 없는 초의 최대
JUDGE_KEYS = ("child_main", "adult_only", "transit", "bath_or_undressed", "scenery", "action", "laughter", "dialogue")
OPTIONAL_JUDGE_KEY = "friends_close"  # 친구와 가까이 어울림(선택 칸)
PEOPLE_KEY = "people"  # 기준 사진으로 확인된 부모(칸이 없으면 모름)
TASK = (
    "아래 창마다 접촉 시트 이미지를 Read 도구로 열어 보고 판정해 줘. 받은 창은 하나도 빠뜨리지 말고 "
    "clip·start·end를 그대로 써서 하나씩 답해. 신호 요약은 코드가 잰 사실이니 근거로 함께 써."
)

Caller = Callable[..., dict[str, Any]]


class PreviewError(RuntimeError):
    """preview 단계 실패(앞 단계 결과 없음 등)."""


def _r(x: float) -> float:
    return round(float(x), 3)


def _mean(vals: Sequence[float]) -> float:
    return round(sum(vals) / len(vals), 3) if vals else 0.0


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


# ---- 신호 ----
def window_rows(signals: Mapping[str, Any], start: float, end: float) -> list[Mapping[str, Any]]:
    """창 `[start, end)`에 드는 초별 신호 행."""
    return [p for p in signals.get("per_second", []) if start - 1e-6 <= float(p["t"]) < end - 1e-6]


def _overlap(ranges: Iterable[Sequence[float]], start: float, end: float) -> float:
    return sum(max(0.0, min(end, float(e)) - max(start, float(s))) for s, e in ranges)


def _is_silent(p: Mapping[str, Any]) -> bool:
    return float(p.get("loudness_lufs", -70.0)) < SILENCE_LUFS


def summarize(signals: Mapping[str, Any], start: float, end: float) -> dict[str, Any]:
    """창 하나의 신호 요약(프리뷰어에게 주는 사실이자 scenes.json의 `signals`)."""
    rows = window_rows(signals, start, end)
    length = max(end - start, 1e-6)

    def col(key: str, default: float = 0.0) -> list[float]:
        return [float(p.get(key, default)) for p in rows]

    utt = [u for u in signals.get("utterances", []) if float(u["end"]) > start and float(u["start"]) < end]
    speech_s = _overlap(((u["start"], u["end"]) for u in utt), start, end)
    return {
        "seconds": len(rows),
        "speech": _mean(col("speech")),
        "laughter": _mean(col("laughter")),
        "laughter_max": round(max(col("laughter"), default=0.0), 3),
        "child_voice": _mean(col("child_voice")),
        "noise": _mean(col("noise")),
        "motion": _mean(col("motion")),
        "pan": _mean(col("pan")),
        "blur": _mean(col("blur")),
        "brightness": _mean(col("brightness")),
        "silent_ratio": round(sum(_is_silent(p) for p in rows) / len(rows), 3) if rows else 1.0,
        "speech_ratio": round(min(1.0, speech_s / length), 3),
        "transit_ratio": round(min(1.0, _overlap(signals.get("transit_candidates", []), start, end) / length), 3),
        "scene_cuts": sum(1 for t in signals.get("scene_cuts", []) if start <= float(t) < end),
        "utterances": len(utt),
        "texts": [str(u.get("text", ""))[:MAX_TEXT_LEN] for u in utt[:MAX_TEXTS] if u.get("text")],
    }


def prefilter_reason(rows: Sequence[Mapping[str, Any]]) -> str | None:
    """프리뷰어에 보낼 필요 없는 창이면 이유(`dark` | `silent_static`), 아니면 None."""
    if not rows:
        return None
    if all(float(p.get("brightness", 1.0)) < DARK_BRIGHTNESS for p in rows):
        return "dark"
    if all(_is_silent(p) and float(p.get("motion", 1.0)) < STATIC_MOTION for p in rows):
        return "silent_static"
    return None


PREFILTER_SCORE = {"dark": 0, "silent_static": 1}
PREFILTER_TEXT = {"dark": "신호로 거름: 화면이 어두움", "silent_static": "신호로 거름: 소리 없이 멈춘 화면"}


def blank_judgement(highlight: int, summary: str) -> dict[str, Any]:
    return {**dict.fromkeys(JUDGE_KEYS, False), "highlight": int(highlight), "summary": summary}


# ---- 창 목록 ----
def collect_windows(ws: Workspace, manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    """manifest의 모든 창 `{clip, start, end, sheet, signals, prefilter}`(촬영 순서)."""
    out = []
    for clip in manifest.get("clips", []):
        cid = clip["id"]
        sig_path = ws.signals(cid)
        if not sig_path.is_file():
            raise PreviewError(f"signals 파일이 없습니다(signals 단계 먼저): {sig_path}")
        signals = _read_json(sig_path)
        for s, e in proxy.windows(clip):
            out.append({
                "clip": cid,
                "start": _r(s),
                "end": _r(e),
                "sheet": proxy.sheet_path(ws, cid, s),
                "signals": summarize(signals, s, e),
                "prefilter": prefilter_reason(window_rows(signals, s, e)),
            })
    return out


def ensure_sheets(ws: Workspace, manifest: Mapping[str, Any], wins: Sequence[Mapping[str, Any]]) -> None:
    """프리뷰어에게 보낼 창의 시트가 없으면 그 clip의 시트를 만든다."""
    need = {w["clip"] for w in wins if not Path(w["sheet"]).is_file()}
    for clip in manifest.get("clips", []):
        if clip["id"] in need:
            proxy.make_sheets(ws, clip)


def batches(items: Sequence[Any], size: int = BATCH_SIZE) -> list[list[Any]]:
    if size < 1:
        raise ValueError("묶음 크기는 1 이상")
    return [list(items[i:i + size]) for i in range(0, len(items), size)]


def build_prompt(batch: Sequence[Mapping[str, Any]], photos: Mapping[str, Sequence[Path]] | None = None,
                 board: str | os.PathLike[str] | None = None) -> str:
    """묶음 하나의 프롬프트. 창 목록에는 9칸의 원본 시각 `sheet_times`를 준다(칸 라벨 `m:ss`를 초로 바꾸는 일을
    모델에 맡기지 않는다). `photos`(`faces.reference_photos`)에 사진이 있을 때만 "기준 사진"(모음 한 장
    `board`의 절대 경로, 사진이 있는 부모, 원본 사진 지문)을 더한다. 낱장 사진 경로는 주지 않는다."""
    listing = [{"clip": w["clip"], "start": w["start"], "end": w["end"], "sheet": str(Path(w["sheet"]).resolve()),
                "sheet_times": proxy.sheet_times(w["start"], w["end"])}  # 순간 `t`에 그대로 쓸 9칸 시각
               for w in batch]
    facts = [{"clip": w["clip"], "start": w["start"], **w["signals"]} for w in batch]
    inputs: dict[str, Any] = {}
    if photos and any(photos.values()):
        if board is None:
            raise ValueError("기준 사진이 있으면 모음 그림(board)도 줘야 합니다")
        inputs["기준 사진"] = {"모음": str(Path(board).resolve()),
                              "부모": [who for who in faces.PARENTS if photos.get(who)],
                              "지문": faces.fingerprint(photos)}
    return agents.compose_prompt(TASK, {**inputs, "창 목록": listing, "신호 요약": facts})


def refine_people(value: Any, parents: Sequence[str] = faces.PARENTS) -> list[str]:
    """프리뷰어가 적은 사람 중 `parents`(기준 사진이 있는 부모)만 중복 없이 남긴다(없으면 빈 목록)."""
    return [who for who in parents if who in value] if isinstance(value, list) else []


def match(batch: Sequence[Mapping[str, Any]], output: Mapping[str, Any],
          parents: Sequence[str] = ()) -> dict[int, dict[str, Any]]:
    """프리뷰어 답을 묶음의 창 번호에 맞춘다. 맞는 창이 없는 답·중복 답은 버린다. `people`은 기준 사진이 있는
    부모(`parents`)가 있을 때만, 그 부모만 남긴다. `moments_dropped`는 창 밖이거나 시각이 숫자가
    아니라 버린 순간 수다(`counts`에만 쓰고 scenes.json 창에는 남기지 않는다)."""
    found: dict[int, dict[str, Any]] = {}
    for item in output.get("windows", []):
        for i, w in enumerate(batch):
            if i not in found and item.get("clip") == w["clip"] and abs(float(item.get("start", -1e9)) - w["start"]) <= MATCH_TOL_S:
                found[i] = {k: item[k] for k in (*JUDGE_KEYS, "highlight", "summary")}
                if OPTIONAL_JUDGE_KEY in item:  # 선택 칸: 있을 때만 옮긴다
                    found[i][OPTIONAL_JUDGE_KEY] = bool(item[OPTIONAL_JUDGE_KEY])
                if parents:
                    found[i][PEOPLE_KEY] = refine_people(item.get(PEOPLE_KEY), parents)
                moments, dropped = refine_moments_counted(item.get("moments"), w["start"], w["end"])
                found[i].update(moments=moments, moments_dropped=dropped,
                                dead_head_s=refine_dead(item.get("dead_head_s")),
                                dead_tail_s=refine_dead(item.get("dead_tail_s")))
                break
    return found


MOMENT_KINDS = ("friends", "laughter", "action", "dialogue")  # 순간의 종류(편집 필수 지침, 선택)
# 판정 칸 → 그 판정의 핵심 순간 종류(true인데 그 종류 순간이 없으면 `counts.moments_missing`에 센다)
KIND_OF_JUDGE = {"friends_close": "friends", "laughter": "laughter", "action": "action", "dialogue": "dialogue"}


def refine_moments(moments: Any, start: float, end: float) -> list[dict[str, Any]]:
    """프리뷰어가 남긴 순간을 다듬는다: 창 `[start, end]` 밖의 시각은 버리고, 시각을 가장 가까운 시트 칸
    시각으로 맞춘다. 같은 칸으로 모인 순간은 앞의 것만 두고, 글은 `MOMENT_TEXT_LEN`자로 자르며 최대 `MAX_MOMENTS`개.
    종류(`kind`: friends·laughter·action·dialogue)는 그 넷 중 하나일 때만 남긴다."""
    return refine_moments_counted(moments, start, end)[0]


def refine_moments_counted(moments: Any, start: float, end: float) -> tuple[list[dict[str, Any]], int]:
    """`refine_moments`와 같고, 시각이 숫자가 아니거나 창 밖이라 버린 순간 수를 함께 돌려준다."""
    cells = proxy.sheet_times(start, end)
    out: list[dict[str, Any]] = []
    dropped = 0
    for m in moments if isinstance(moments, list) else []:
        if not isinstance(m, Mapping):
            continue
        try:
            t = float(m.get("t"))
        except (TypeError, ValueError):
            dropped += 1
            continue
        what = str(m.get("what") or "").strip()[:MOMENT_TEXT_LEN]
        if not what:
            continue
        if not start - 1e-6 <= t <= end + 1e-6:  # NaN도 여기서 버린다
            dropped += 1
            continue
        cell = min(cells, key=lambda c: abs(c - t))
        if any(o["t"] == cell for o in out):
            continue
        kind = m.get("kind")
        out.append({"t": cell, "what": what, **({"kind": kind} if kind in MOMENT_KINDS else {})})
        if len(out) >= MAX_MOMENTS:
            break
    return sorted(out, key=lambda o: o["t"]), dropped


def missing_kinds(judgement: Mapping[str, Any]) -> list[str]:
    """판정이 true인데 그 종류(`KIND_OF_JUDGE`)의 순간이 없는 종류 목록."""
    have = {m.get("kind") for m in judgement.get("moments") or [] if isinstance(m, Mapping)}
    return [kind for key, kind in KIND_OF_JUDGE.items() if judgement.get(key) and kind not in have]


def refine_dead(value: Any) -> float:
    """창 앞뒤 쓸 것 없는 초를 0~`MAX_DEAD_S`로 맞춘다(없거나 숫자가 아니면 0)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return _r(min(MAX_DEAD_S, max(0.0, v))) if v == v else 0.0


def _key(w: Mapping[str, Any]) -> list[Any]:
    return [w["clip"], w["start"], w["end"]]


def ask(ws: Workspace, name: str, batch: Sequence[Mapping[str, Any]], call: Caller, *,
        photos: Mapping[str, Sequence[Path]] | None = None, board: Path | None = None,
        **call_kwargs: Any) -> dict[int, dict[str, Any]]:
    """묶음 하나를 프리뷰어에게 묻는다. 같은 창 목록이고 프리뷰어 지시문·스키마(`agents.role_digest`)와 기준 사진
    (`faces.fingerprint`)도 같은 저장된 답(`preview/<name>.json`)이 있으면 그것을 쓴다. 판정 기준이나 사진이 바뀌면
    다시 묻는다(해시가 없는 예전 답도). 사진이 있는데 `board`(모음 그림)를 안 주면 여기서 만든다."""
    photos = photos or {}
    cache = ws.root / "preview" / f"{name}.json"
    keys = [_key(w) for w in batch]
    digest = agents.role_digest(ROLE)
    marks = faces.fingerprint(photos)
    parents = faces.parents_with_photos(photos)
    if marks:
        digest = f"{digest}+{marks}"
    if cache.is_file():
        saved = _read_json(cache)
        if saved.get("windows") == keys and saved.get("prompt") == digest:
            return match(batch, saved["output"], parents)
    if marks and board is None:
        board = faces.reference_board(photos, ws.root / "preview")
    # 모음 그림은 작업 폴더 안에 있어 원래 사진 폴더는 열어 주지 않는다
    output = call(ROLE, build_prompt(batch, photos, board), add_dirs=[ws.root], **call_kwargs)
    _write_json(cache, {"windows": keys, "prompt": digest, "output": output})
    return match(batch, output, parents)


def make_scene(w: Mapping[str, Any], judgement: Mapping[str, Any], source: str, ws: Workspace) -> dict[str, Any]:
    try:
        sheet = Path(w["sheet"]).resolve().relative_to(ws.root.resolve()).as_posix()
    except ValueError:
        sheet = str(w["sheet"])
    return {
        "clip": w["clip"], "start": w["start"], "end": w["end"],
        **{k: bool(judgement[k]) for k in JUDGE_KEYS},
        **({OPTIONAL_JUDGE_KEY: bool(judgement[OPTIONAL_JUDGE_KEY])} if OPTIONAL_JUDGE_KEY in judgement else {}),
        **({PEOPLE_KEY: refine_people(judgement[PEOPLE_KEY])} if PEOPLE_KEY in judgement else {}),
        "highlight": int(judgement["highlight"]),
        "summary": str(judgement["summary"]),
        "moments": [dict(m) for m in judgement.get("moments") or []],
        "dead_head_s": float(judgement.get("dead_head_s") or 0.0),
        "dead_tail_s": float(judgement.get("dead_tail_s") or 0.0),
        "source": source,
        "sheet": sheet,
        "signals": dict(w["signals"]),
        "sensitive": None,
    }


# ---- 민감 ----
def center_scan(ws: Workspace, clip: Mapping[str, Any], data: Mapping[str, Any],
                windows: Sequence[Sequence[float]], get_detector: Callable[[], Any]) -> dict[str, Any]:
    """민감 창에서 화면 전체 트랙이 덮지 않는 시각을 분석용 사본에서 `RESCAN_FPS`로 다시 보며 정중앙 재검출한다.

    결과 `{fps, windows, frames, detections: [{t, boxes}]}`(찾은 표본만). 같은 창 목록으로 이미 한 결과가
    `data["center_scan"]`에 있으면 그대로 쓴다(없던 작업 폴더에서는 새로 계산한다).
    """
    wins = [[_r(s), _r(e)] for s, e in windows]
    saved = data.get("center_scan")
    if isinstance(saved, Mapping) and saved.get("windows") == wins and saved.get("fps") == sensitive_mod.RESCAN_FPS:
        return dict(saved)
    duration = float(clip.get("duration_s") or 0.0) or None
    times = sensitive_mod.uncovered_times(data.get("tracks") or [], wins, duration)
    hits: list[dict[str, Any]] = []
    if times:
        try:
            proxy_path = proxy.make_proxy(ws, clip)
            samples = sensitive_mod.scan_video(proxy_path, get_detector(), times, center=True)
        except (proxy.ProxyError, sensitive_mod.SensitiveError, MediaError) as e:
            raise PreviewError(f"{clip['id']} 민감 창 정중앙 재검출 실패: {e}") from e
        hits = [s for s in samples if s["boxes"]]
    return {"fps": sensitive_mod.RESCAN_FPS, "windows": wins, "frames": len(times), "detections": hits}


def resolve_sensitive(ws: Workspace, manifest: Mapping[str, Any], scenes: list[dict[str, Any]],
                      detector: sensitive_mod.Detector | None = None) -> dict[str, dict[str, Any]]:
    """clip마다 민감 창을 정중앙 재검출과 `sensitive.resolve`로 확정해 `sensitive/<clip>.json`에 더하고,
    창에 cover(생식기를 찾아 가림)/none(못 찾음 = 노출 없음)을 적는다. 창을 빼지는 않는다.

    검출기는 다시 볼 시각이 있을 때만 쓰고, 안 주면 그때 NudeNet을 만든다.
    """
    box: dict[str, Any] = {"det": detector}

    def get_detector() -> Any:
        if box["det"] is None:
            box["det"] = sensitive_mod.NudeNetDetector()
        return box["det"]

    results = {}
    for clip in manifest.get("clips", []):
        cid = clip["id"]
        path = ws.sensitive(cid)
        if not path.is_file():
            raise PreviewError(f"sensitive 파일이 없습니다(sensitive 단계 먼저): {path}")
        data = _read_json(path)
        if "tracks" not in data:
            raise PreviewError(f"sensitive 파일에 tracks가 없습니다: {path}")
        flagged = [sc for sc in scenes if sc["clip"] == cid and sc["bath_or_undressed"]]
        wins = [(sc["start"], sc["end"]) for sc in flagged]
        scan = center_scan(ws, clip, data, wins, get_detector)
        tracks = data["tracks"]
        if scan["detections"]:  # 새로 찾은 상자를 기존 표본과 합쳐 트랙을 다시 만든다
            duration = float(clip.get("duration_s") or 0.0) or None
            tracks = sensitive_mod.build_tracks(list(data.get("detections") or []) + scan["detections"], duration)
        res = sensitive_mod.resolve(tracks, wins)
        for sc, win in zip(flagged, res["windows"]):
            sc["sensitive"] = "cover" if win["found"] else "none"
        data.update(covers=res["covers"], exclude=res["exclude"], flagged=res["windows"], center_scan=scan)
        sensitive_mod.write_result(ws, cid, data)
        results[cid] = res
    return results


# ---- 단계 ----
def run(
    input_dir: str | os.PathLike[str],
    manifest: Mapping[str, Any] | None = None,
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    batch_size: int = BATCH_SIZE,
    detector: sensitive_mod.Detector | None = None,
    **call_kwargs: Any,
) -> dict[str, Any]:
    """preview 단계를 실행하고 `scenes.json` 내용을 돌려준다.

    `call`은 역할 호출 함수(기본 `agents.run`), `detector`는 민감 창 정중앙 재검출용(안 주면 필요할 때 NudeNet), 나머지 인자(`on_wait`, `wait` 등)는 그대로 넘긴다.
    """
    ws = Workspace(input_dir)
    if manifest is None:
        if not ws.manifest.is_file():
            raise PreviewError(f"manifest.json이 없습니다(ingest 먼저): {ws.manifest}")
        manifest = _read_json(ws.manifest)
    if settings is None:
        settings = load_settings()
    call = call or agents.run
    photos = faces.reference_photos()
    # 모음 그림은 동시에 묻기 전에 한 번만 만든다(같은 지문이면 이미 있는 것을 쓴다)
    board = faces.reference_board(photos, ws.root / "preview")
    call_kwargs = {"settings": settings, "photos": photos, "board": board, **call_kwargs}

    wins = collect_windows(ws, manifest)
    todo = [w for w in wins if not w["prefilter"]]
    ensure_sheets(ws, manifest, todo)

    judged: dict[int, tuple[dict[str, Any], str]] = {}
    for i, w in enumerate(wins):
        if w["prefilter"]:
            judged[i] = (blank_judgement(PREFILTER_SCORE[w["prefilter"]], PREFILTER_TEXT[w["prefilter"]]), "prefilter")

    index = {id(w): i for i, w in enumerate(wins)}
    call_kwargs = agents.wait_once(call_kwargs)  # 함께 한도에 걸려도 알림은 하나씩만

    def ask_all(name: str, windows_: Sequence[Mapping[str, Any]]) -> int:
        """묶음들을 `PARALLEL_CALLS`개씩 동시에 묻는다. 하나가 실패하면 남은 묶음은 부르지 않는다(끝난 묶음의 답은
        파일로 남아 다시 실행할 때 쓴다)."""
        groups = list(enumerate(batches(windows_, batch_size), start=1))
        done = agents.run_parallel(lambda ng: ask(ws, f"{name}_{ng[0]:03d}", ng[1], call, **call_kwargs), groups,
                                   PARALLEL_CALLS)
        for (_, g), answers in done:
            for j, jd in answers.items():
                judged[index[id(g[j])]] = (jd, "previewer")
        return len(groups)

    calls = ask_all("batch", todo)
    calls += ask_all("retry", [w for w in todo if index[id(w)] not in judged])

    scenes = []
    for i, w in enumerate(wins):
        jd, source = judged.get(i, (blank_judgement(0, "프리뷰 판정 없음"), "missing"))
        scenes.append(make_scene(w, jd, source, ws))

    resolve_sensitive(ws, manifest, scenes, detector)

    counts = {
        "windows": len(scenes),
        "prefiltered": sum(sc["source"] == "prefilter" for sc in scenes),
        "previewed": sum(sc["source"] == "previewer" for sc in scenes),
        "missing": sum(sc["source"] == "missing" for sc in scenes),
        # 판정이 true인데 그 종류 순간이 없는 창 수, 창 밖·숫자 아님으로 버린 순간 수(프리뷰어가 지시를 지키는지 본다)
        "moments_missing": sum(bool(missing_kinds(sc)) for sc in scenes if sc["source"] == "previewer"),
        "moments_dropped": sum(int(jd.get("moments_dropped") or 0) for jd, src in judged.values() if src == "previewer"),
        "calls": calls,
        "sensitive_cover": sum(sc["sensitive"] == "cover" for sc in scenes),
        "sensitive_none": sum(sc["sensitive"] == "none" for sc in scenes),
    }
    result = {"windows": scenes, "counts": counts}
    _write_json(ws.scenes, result)
    return result

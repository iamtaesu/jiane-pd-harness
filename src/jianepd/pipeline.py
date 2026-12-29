"""단계 실행 순서와 이어서 실행.

`make(input_dir, ...)`는 단계 순서(`workspace.STAGES`)대로 단계를 실행한다.

- 끝난 단계 건너뛰기: `state.json`의 `stages.<단계>`에 `done`, `input_hash`, `run_id`를 적는다.
  입력 해시는 사슬이다: `sha256(단계 이름 + 앞 단계 run_id + 단계 관련 설정)`(ingest는 원본 파일 이름·크기·
  수정 시각도, plan은 `메모.txt`, story는 `메모.txt`·`편집요청.txt`, edit는 `가림.txt`의 내용 해시도, preview는 얼굴 기준 사진이 있으면 그 지문도 넣는다). 앞 단계가 다시 돌면 run_id가 바뀌어 뒤 단계가 모두 다시 돈다. 관련 설정이 바뀌면
  그 단계부터 다시 돈다. `--from`으로 준 단계부터는 끝났어도 다시 돈다. `cover --apply`는 가림만 고친 뒤
  `after_cover_apply`로 edit 해시를 맞추고 render 기록을 지워 render부터 이어 가게 한다. `caption`은 자막만
  고친 뒤 `after_caption_edit`로 render 기록을 지운다. story·edit 기록에는 넣은 사용자 파일 내용 해시(`files`)도
  남긴다. `make`는 단계를 돌기 전에 `fast_request`로 `request` 빼기의 빠른 길을 본다: 바뀐 것이 `편집요청.txt`뿐이고
  `edit_requests.fast_cut` 조건에 맞으면 `edl.json`을 바로 잘라 내고 edit의 run_id를 바꿔 sound부터 다시 돈다.
- 실행 중 `state.json` 최상위: `status`(running|done|failed), `pid`, `started_at`, `current_stage`,
  `stage_started_at`, `waiting_until`(한도 대기 중이면 재개 예정 시각, 아니면 null), `last_error`,
  `finished_at`, `result`(완료 요약), `options`.
- 로그: `_jianepd/logs/run.log`(단계 시작·건너뜀·끝·오류와 traceback).
- 실행 정보: `make`를 시작할 때 `state.json`의 `run`과 그 실행의 `run.log` 첫 줄에 커밋(짧은 해시, git이 없으면
  빈 값), 미커밋 파일 수, 지시문·스키마 내용 해시, 쓰는 모델(설정이 비었으면 "CLI 기본")을 적는다.
- 고정: 시작할 때 단계 모듈을 한꺼번에 import하고(`load_stage_modules`) 지시문·스키마를 읽어 고정한다
  (`agents.freeze`, 지시문 사본은 `_jianepd/run/agents/`). 실행 중에 저장소 파일이 바뀌어도 섞이지 않는다.
- 알림: 어느 단계든 예외면 텔레그램 실패 알림 후 종료 코드 1, 성공이면 완료 알림(있을 때만 검수자의 사소한
  지적·빠진 말풍선 수·미커밋 코드 표시를 붙인다). Claude 한도 대기를
  시작하면 `notify.LimitWaitNotifier`가 대기 알림(같은 대기에는 한 번)을 보낸다.

`run_stage(input_dir, name, ...)`는 한 단계만(끝났어도) 실행한다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import json
import os
import subprocess
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import agents, faces, notify
from .config import REPO_ROOT, load_settings, timezone_of
from .workspace import STAGES, Workspace

UPLOAD_STAGE = "publish"
LAST_LOCAL_STAGE = STAGES[STAGES.index(UPLOAD_STAGE) - 1]  # 업로드 없이 끝까지 갔을 때의 마지막 단계(검수)
NOTHING_CHANGED = "바뀐 입력이 없어 다시 만들지 않았습니다"

# 단계마다 입력 해시에 넣는 설정 키(최상위). 바뀌면 그 단계부터 다시 돈다.
STAGE_SETTINGS: dict[str, tuple[str, ...]] = {
    "ingest": ("child", "timezone", "capture_time_is_local", "week"),  # 주 시작 요일이 바뀌면 주차·제목부터
    "proxy": (),
    "signals": ("whisper", "child", "people"),  # 아이·사람 이름은 받아쓰기 힌트
    "sensitive": (),
    "preview": ("agent", "models"),  # 에이전트 backend나 모델이 바뀌면 프리뷰부터(`CALL_ONLY_KEYS`는 뺀다)
    "plan": ("edit", "child", "style"),  # 제목 앞말(style.title_prefix)과 카드 길이
    "story": ("edit", "child", "people", "captions", "rules"),  # 자막 방식·글 규칙이 바뀌면 작가부터
    "edit": ("edit",),
    "sound": ("library_dir", "output", "sound"),
    "render": ("output", "render", "edit", "style"),
    "qa": ("qa", "output", "edit", "style"),
    "publish": (),
}

# 결과를 바꾸지 않아 입력 해시에서 빼는 `[agent]` 키
CALL_ONLY_KEYS = frozenset({"timeout_s", "role_timeout_s", "reuse_same_input"})

CLI_DEFAULT_MODEL = "CLI 기본"
RUN_COPY_DIR = "run"  # `_jianepd/run/agents/`: 이번 실행이 쓰는 지시문 사본

# 단계 함수가 쓰는 모듈. 실행을 시작할 때 한꺼번에 import한다(실행 중에 고친 코드가 섞이지 않게).
STAGE_MODULES: tuple[str, ...] = (
    "ingest", "proxy", "audio_signals", "video_signals", "sensitive", "speech_align", "edl", "graphics",
    "audio_mix", "render", "media", "youtube",
    "stages.preview", "stages.plan", "stages.story", "stages.edit", "stages.sound", "stages.qa", "stages.publish",
)


class PipelineError(RuntimeError):
    """단계 이름이 잘못됐거나 실행 범위가 비었다."""


def check_settings(settings: Mapping[str, Any]) -> None:
    """실행을 시작하기 전에 설정 값을 확인한다. 자막 방식(`[captions] mode`)이 틀리면 `StageError`로, 컷 길이·완성
    영상 길이(`[edit]`)·주 시작 요일(`[week] start_day`)·에이전트(`[agent] backend`)가 틀리면 `config.SettingsError`로 멈춘다. 줄여 쓰는
    값(`max_cut_s`)은 경고로 알린다."""
    from . import config, ingest, llm
    from .stages import story

    llm.backend_name(settings)  # 모르는 에이전트 backend 이름이면 `config.SettingsError`
    story.captions_mode(settings)
    ingest.start_day(settings)
    for warning in config.length_settings(settings).warnings:
        print(f"설정 경고: {warning}", flush=True)


def load_stage_modules() -> None:
    for name in STAGE_MODULES:
        importlib.import_module(f"{__package__}.{name}")


# ---- 실행 정보 ----
def git_info(root: str | os.PathLike[str] = REPO_ROOT) -> dict[str, Any]:
    """`{commit: 짧은 해시, dirty: 미커밋 파일 수}`. git이 없거나 저장소가 아니면 `{commit: "", dirty: 0}`.
    `start`가 띄운 커밋 사본(`.git` 없음)에서는 환경 변수 `JIANEPD_CODE_COMMIT`의 해시를 쓴다(미커밋 0)."""

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=20)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    commit = (git("rev-parse", "--short", "HEAD") or "").strip()
    if not commit:
        return {"commit": os.environ.get("JIANEPD_CODE_COMMIT", "").strip(), "dirty": 0}
    status = git("status", "--porcelain") or ""
    return {"commit": commit, "dirty": sum(1 for ln in status.splitlines() if ln.strip())}


def run_info(settings: Mapping[str, Any], prompts_hash: str | None = None) -> dict[str, Any]:
    """이번 실행의 코드·지시문·에이전트 backend·모델 정보."""
    from . import llm

    info = git_info()
    models: dict[str, Any] = {"preview": agents.base_model("previewer", settings) or CLI_DEFAULT_MODEL,
                              "default": agents.base_model("pd", settings) or CLI_DEFAULT_MODEL}
    roles = agents.role_models(settings)
    if roles:
        models["roles"] = roles
    return {"commit": info["commit"], "dirty": int(info["dirty"]),
            "prompts_hash": prompts_hash if prompts_hash is not None else agents.content_hash(settings),
            "backend": llm.backend_name(settings), "models": models, "pid": os.getpid(), "at": _iso(_now())}


def run_info_line(info: Mapping[str, Any]) -> str:
    models = info.get("models") or {}
    return (f"실행 정보: 커밋 {info.get('commit') or '(없음)'}, 미커밋 {info.get('dirty', 0)}개, "
            f"지시문·스키마 {info.get('prompts_hash', '')}, "
            f"에이전트 {info.get('backend') or '(모름)'}, "
            f"모델 프리뷰어 {models.get('preview', CLI_DEFAULT_MODEL)}·나머지 {models.get('default', CLI_DEFAULT_MODEL)}"
            + "".join(f"·{r} {m}" for r, m in (models.get("roles") or {}).items()))


def call_record_line(role: str, info: Mapping[str, Any]) -> str:
    """에이전트 호출 하나의 run.log 기록(시작 이벤트의 실제 모델 포함)."""
    model = info.get("model") or "(모름)"
    asked = info.get("requested_model") or CLI_DEFAULT_MODEL
    parts = [f"{info.get('label') or '에이전트'} {role} 호출 {info.get('attempt', 1)}번째: 모델 {model}(요청 {asked})",
             f"{float(info.get('elapsed_s') or 0):.1f}초", f"종료 코드 {info.get('returncode')}"]
    if info.get("cache_off"):
        parts.append("캐시 끔")
    if info.get("timed_out"):
        parts.append("제한 시간 넘김")
    if info.get("unsupported_model"):
        parts.append("계정이 지원하지 않는 모델(쓸 수 있는 모델로 바꿔 부름)")
    if info.get("log"):
        parts.append(f"기록 {Path(str(info['log'])).name}")
    return ", ".join(parts)


# ---- 시각 ----
def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).astimezone()


def _iso(when: dt.datetime | float | None) -> str | None:
    if when is None:
        return None
    if not isinstance(when, dt.datetime):
        when = dt.datetime.fromtimestamp(float(when), dt.timezone.utc).astimezone()
    return when.isoformat(timespec="seconds")


# ---- 실행 범위 ----
def check_stage(name: str | None) -> str | None:
    if name is not None and name not in STAGES:
        raise PipelineError(f"알 수 없는 단계: {name} (가능: {', '.join(STAGES)})")
    return name


def select_stages(from_stage: str | None = None, until: str | None = None, upload: bool = True) -> list[str]:
    """실행할 단계 목록(`workspace.STAGES` 순서). `until`은 그 단계까지 포함. `upload=False`면 publish를 뺀다."""
    check_stage(from_stage)
    check_stage(until)
    stages = list(STAGES)
    end = stages.index(until) + 1 if until else len(stages)
    selected = stages[:end]
    if not upload:
        selected = [s for s in selected if s != UPLOAD_STAGE]
    if from_stage and from_stage not in selected:
        raise PipelineError(f"--from {from_stage}가 실행 범위({', '.join(selected) or '없음'}) 밖입니다")
    if not selected:
        raise PipelineError("실행할 단계가 없습니다")
    return selected


# ---- 입력 해시 ----
def source_signature(input_dir: str | os.PathLike[str]) -> list[list[Any]]:
    """원본 파일 이름·크기·수정 시각(ingest 입력)."""
    from .ingest import list_sources

    out = []
    for p in list_sources(input_dir):
        st = p.stat()
        out.append([p.name, st.st_size, st.st_mtime_ns])
    return out


def stage_input_files(stage: str) -> tuple[str, ...]:
    """단계 입력 해시에 내용 해시를 넣는 주차 폴더의 사용자 파일. 고치면 그 단계부터 다시 돈다."""
    if stage == "plan":
        from .stages.story import MEMO_NAME

        return (MEMO_NAME,)  # PD도 메모를 사실로 따른다(메모를 고치면 plan부터 다시)
    if stage == "story":
        from .stages.story import MEMO_NAME, REQUEST_NAME

        return (MEMO_NAME, REQUEST_NAME)
    if stage == "edit":
        from .stages.edit import COVER_FILE

        return (COVER_FILE,)
    return ()


def file_digest(path: Path) -> str:
    """파일 내용 해시(없으면 빈 값)."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.is_file() else ""


def stage_files(ws: Workspace, stage: str) -> dict[str, str]:
    """단계 입력 해시에 넣는 사용자 파일의 내용 해시 `{이름: 해시}`(없는 단계는 빈 dict)."""
    return {n: file_digest(ws.input_dir / n) for n in stage_input_files(stage)}


def stage_hash(ws: Workspace, stage: str, settings: Mapping[str, Any], state: Mapping[str, Any] | None = None,
               files: Mapping[str, str] | None = None) -> str:
    """단계 입력 해시(사슬). 앞 단계 기록이 없으면 앞 단계 run_id는 빈 값으로 본다. `files`를 주면 사용자 파일
    내용 해시 대신 그 값을 쓴다(무엇이 바뀌었는지 가리려고)."""
    state = state if state is not None else ws.load_state()
    i = STAGES.index(stage)
    prev = ""
    if i > 0:
        prev = str(((state.get("stages") or {}).get(STAGES[i - 1]) or {}).get("run_id") or "")
    picked = {k: settings.get(k) for k in STAGE_SETTINGS.get(stage, ())}
    if isinstance(picked.get("render"), Mapping):
        # 렌더 캐시를 켜고 끄는 것만으로 render가 다시 돌지 않게(캐시는 결과를 바꾸지 않는다)
        picked["render"] = {k: v for k, v in picked["render"].items() if k != "cache"}
    if isinstance(picked.get("agent"), Mapping):
        picked["agent"] = {k: v for k, v in picked["agent"].items() if k not in CALL_ONLY_KEYS}
    data: dict[str, Any] = {
        "stage": stage,
        "prev": prev,
        "settings": picked,
    }
    if stage == "ingest":
        data["sources"] = source_signature(ws.input_dir)
    if stage == "preview":
        marks = faces.fingerprint(faces.reference_photos())
        if marks:  # 사진이 없으면 넣지 않는다(예전에 끝난 주차의 해시가 그대로다)
            data["faces"] = marks
    names = stage_input_files(stage)
    if names:
        data["files"] = dict(files) if files is not None else stage_files(ws, stage)
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def is_stage_done(ws: Workspace, stage: str, settings: Mapping[str, Any]) -> bool:
    state = ws.load_state()
    return ws.is_done(stage, stage_hash(ws, stage, settings, state))


def mark_stage_done(ws: Workspace, stage: str, input_hash: str, seconds: float,
                    files: Mapping[str, str] | None = None) -> None:
    """끝남 기록. `files`(입력 해시에 넣은 사용자 파일 내용 해시)가 있으면 같이 남긴다(빠른 길이 무엇이 바뀌었는지
    가리는 데 쓴다)."""
    state = ws.load_state()
    entry = {"done": True, "input_hash": input_hash, "run_id": uuid.uuid4().hex[:12],
             "finished_at": _iso(_now()), "seconds": round(seconds, 1)}
    if files:
        entry["files"] = dict(files)
    state["stages"][stage] = entry
    ws.save_state(state)


def fast_request(ws: Workspace, settings: Mapping[str, Any]) -> str | None:
    """`request` 빼기의 빠른 길. story 기록 뒤로 바뀐 입력이 `편집요청.txt`뿐이고 edit가
    끝난 채이며 `edit_requests.fast_cut`의 조건에 맞으면 `edl.json`에서 바로 잘라 내고(`request_notes` 줄마다
    `fast: true`), story·edit 기록의 입력 해시를 지금 값으로 맞춘 뒤 edit의 run_id를 바꿔 sound부터 입력 해시
    사슬이 무효가 되게 한다. 탔으면 한 일 요약, 아니면 None(그때는 지금처럼 story부터 다시 돈다)."""
    from . import edit_requests
    from . import edl as edl_mod
    from . import intro as intro_mod
    from .stages.edit import scene_change_finder
    from .stages.plan import read_json, write_json
    from .stages.story import REQUEST_NAME

    state = ws.load_state()
    stages = state["stages"]
    story_e, edit_e = stages.get("story") or {}, stages.get("edit") or {}
    if not (story_e.get("done") and edit_e.get("done") and ws.edl.is_file() and ws.manifest.is_file()):
        return None
    now_hash = stage_hash(ws, "story", settings, state)
    old_files = story_e.get("files")
    if now_hash == story_e.get("input_hash") or not isinstance(old_files, Mapping) or REQUEST_NAME not in old_files:
        return None
    # 편집요청.txt만 예전 내용 해시로 되돌렸을 때 예전 해시와 같아야 한다(메모·설정·앞 단계가 바뀌었으면 story부터)
    files = {**stage_files(ws, "story"), REQUEST_NAME: str(old_files[REQUEST_NAME])}
    if stage_hash(ws, "story", settings, state, files=files) != story_e.get("input_hash"):
        return None
    if edit_e.get("input_hash") != stage_hash(ws, "edit", settings, state):
        return None
    manifest = read_json(ws.manifest)
    reqs, bad = edit_requests.read_requests(ws.input_dir, manifest)
    if bad:
        return None
    plan = read_json(ws.plan) if ws.plan.is_file() else None
    raw = read_json(ws.edl)
    rules = edl_mod.Rules.from_settings(intro_mod.settings_for_edl(settings, raw), plan=plan,
                                        manifest=manifest)  # 장소는 구간의 `place`
    rules.scene_change = scene_change_finder(ws, rules.scene_change_pixel_diff)  # edit 단계와 같은 전환이 나오게
    cut, why = edit_requests.fast_cut(raw, reqs, rules)
    if cut is None:
        return None
    notes = [{**n, "fast": True} for n in edit_requests.results(reqs, [], cut.segments)]
    write_json(ws.edl, {**raw, **cut.to_json_dict(), "request_notes": notes})
    story_e["input_hash"] = now_hash
    story_e["files"] = stage_files(ws, "story")
    edit_e["run_id"] = uuid.uuid4().hex[:12]  # sound부터 입력 해시 사슬이 바뀐다
    edit_e["finished_at"] = _iso(_now())
    edit_e["fast_request"] = True
    ws.save_state(state)
    return why


def after_cover_apply(ws: Workspace, settings: Mapping[str, Any]) -> dict[str, Any]:
    """`cover --apply`로 `edl.json`의 가림만 고친 뒤: edit 기록의 입력 해시를 지금 `가림.txt` 기준으로 맞추고
    (run_id는 그대로라 sound는 끝난 채로 남는다) render의 끝남 표시를 지운다. 다음 `start`는 render부터 이어 간다.
    돌려주는 값: `{edit_hash: 새 해시 또는 None(edit 기록 없음), render_cleared: bool}`."""
    state = ws.load_state()
    stages = state["stages"]
    entry = stages.get("edit")
    new_hash = None
    if entry and entry.get("done"):
        new_hash = stage_hash(ws, "edit", settings, state)
        entry["input_hash"] = new_hash
    cleared = stages.pop("render", None) is not None
    ws.save_state(state)
    return {"edit_hash": new_hash, "render_cleared": cleared}


def after_caption_edit(ws: Workspace) -> bool:
    """`caption` 명령으로 `edl.json`·`story.json`의 자막만 고친 뒤: render의 끝남 표시를 지운다. story·edit
    입력 해시에는 두 파일 내용이 들어가지 않아 그대로 끝난 채이고, 다음 `start`는 render부터 이어 간다.
    render 기록이 있어서 지웠으면 True."""
    state = ws.load_state()
    cleared = state["stages"].pop("render", None) is not None
    ws.save_state(state)
    return cleared


# ---- 로그 ----
class RunLog:
    """`_jianepd/logs/run.log`에 한 줄씩 덧붙이고 화면에도 보여 준다."""

    def __init__(self, path: Path, echo: bool = True):
        self.path = Path(path)
        self.echo = echo
        self._lock = threading.Lock()  # 동시에 부른 호출이 함께 적는다

    def __call__(self, message: str, stage: str | None = None) -> None:
        line = f"{_iso(_now())} [{stage or '-'}] {message}"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        if self.echo:
            print(line, flush=True)

    def block(self, text: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(text.rstrip() + "\n")


# ---- 외부 의존(테스트에서 가짜로 바꾼다) ----
@dataclass
class Services:
    """단계가 쓰는 모델·외부 서비스. None이면 진짜 구현(Whisper·AST·NudeNet·YouTube·텔레그램·agents.run)."""

    call: Callable[..., dict[str, Any]] | None = None
    transcriber: Any = None
    tagger: Any = None
    vad: Any = None  # 말소리 구간 `(audio, sr) -> [(시작, 끝)]`. None이면 Silero VAD(`speech_align.speech_spans`)
    detector: Any = None
    uploader: Any = None
    notifier: Any = None
    wait: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.time
    extra: dict[str, Any] = field(default_factory=dict)

    def get_notifier(self) -> Any:
        if self.notifier is None:
            self.notifier = notify.default_notifier()
        return self.notifier

    def get_detector(self) -> Any:
        if self.detector is None:
            from .sensitive import NudeNetDetector

            self.detector = NudeNetDetector()  # 모델은 처음 검출할 때 읽는다
        return self.detector


@dataclass
class Context:
    ws: Workspace
    settings: dict[str, Any]
    services: Services
    call_kwargs: dict[str, Any]

    @property
    def input_dir(self) -> Path:
        return self.ws.input_dir

    def agent_kwargs(self) -> dict[str, Any]:
        kw = dict(self.call_kwargs)
        if self.services.call is not None:
            kw["call"] = self.services.call
        return kw


# ---- 단계 ----
def _ingest(ctx: Context) -> Any:
    from . import ingest

    return ingest.run(ctx.input_dir, ctx.settings)


def _proxy(ctx: Context) -> Any:
    from . import proxy

    return proxy.run(ctx.input_dir)


def _signals(ctx: Context) -> Any:
    from . import audio_signals, video_signals

    video_signals.run(ctx.input_dir)
    return audio_signals.run(ctx.input_dir, transcriber=ctx.services.transcriber, tagger=ctx.services.tagger,
                             settings=ctx.settings, vad=ctx.services.vad)


def _sensitive(ctx: Context) -> Any:
    from . import sensitive

    return sensitive.run(ctx.input_dir, detector=ctx.services.get_detector())


def _preview(ctx: Context) -> Any:
    from .stages import preview

    return preview.run(ctx.input_dir, settings=ctx.settings, detector=ctx.services.get_detector(), **ctx.agent_kwargs())


def _plan(ctx: Context) -> Any:
    from .stages import plan

    return plan.run(ctx.input_dir, settings=ctx.settings, **ctx.agent_kwargs())


def _story(ctx: Context) -> Any:
    from .stages import story

    return story.run(ctx.input_dir, settings=ctx.settings, **ctx.agent_kwargs())


def _edit(ctx: Context) -> Any:
    from .stages import edit

    return edit.run(ctx.input_dir, settings=ctx.settings, **ctx.agent_kwargs())


def _sound(ctx: Context) -> Any:
    from .stages import sound

    return sound.run(ctx.input_dir, settings=ctx.settings, **ctx.agent_kwargs())


def _render(ctx: Context) -> Any:
    from . import bubble_speakers
    from . import edl as edl_mod
    from . import render as render_mod
    from .stages.plan import load_json_file

    ws = ctx.ws
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    edl = load_json_file(ws.edl, "edl.json", "edit")
    audio_plan = load_json_file(ws.audio_plan, "audio_plan.json", "sound")
    model = edl_mod.as_edl({k: v for k, v in edl.items() if k in edl_mod.EDL.model_fields})
    cache = False if ctx.services.extra.get("no_cache") else None  # None: 설정 [render] cache
    detector = ctx.services.get_detector()
    log = RunLog(ws.logs_dir / "run.log", echo=False)
    heads = bubble_speakers.resolve(ws.render_dir, model, {c["id"]: c for c in manifest.get("clips", [])}, detector,
                                    settings=ctx.settings, log=lambda m: log(m, "render"), **ctx.agent_kwargs())
    segs = render_mod.render_segments(ws.render_dir, model, manifest, settings=ctx.settings,
                                      detector=detector, cache=cache, heads=heads)
    result = render_mod.render_final(ws.render_dir, model, segs, audio_plan=audio_plan, settings=ctx.settings,
                                     week=manifest.get("week") or {}, final_path=ws.final_video, cache=cache)
    note = result.cache_note  # "구간 N개 중 M개 다시 씀"
    RunLog(ws.logs_dir / "run.log", echo=False)(f"렌더 캐시: {note}", "render")
    if render_mod.match_color_enabled(ctx.settings):
        log(getattr(segs, "color_note", ""), "render")
    for warning in getattr(result, "duck_warnings", None) or []:  # 말소리 구간을 몰라 BGM을 덕킹하지 않은 clip
        log(warning, "render")
    for warning in getattr(result, "intro_warnings", None) or []:  # 작가 인트로 장면을 못 써 대신 고름
        log(warning, "render")
    after = RENDER_DONE_NEXT if ctx.services.extra.get("upload", True) else RENDER_DONE_NEXT_LOCAL
    _notify_render_done(ctx, result.path, result.duration_s, f"{after} ({note})")
    return result


RENDER_DONE_NEXT = "이어서 자동 검수 → 비공개 업로드"
RENDER_DONE_NEXT_LOCAL = "이어서 자동 검수(업로드 안 함)"


def _notify_render_done(ctx: Context, path: Any, duration_s: float, note: str = "") -> None:
    """완성본이 나오면 검수 전에 알린다. 알림 실패는 무시한다."""
    try:
        ctx.services.get_notifier().send(notify.render_done_message(path, duration_s, note))
    except Exception:  # noqa: BLE001 - 알림 실패가 하네스를 멈추지 않게
        pass


SKIP_QA_NOTE = "사용자가 편집본을 이미 확인해 검수를 건너뜀(--qa skip)"
QA_MODES = ("full", "auto", "skip")
QA_MODE_LINES = {
    "full": "• 검수 모드: full(자동 검사 + 검수자)",
    "auto": "• 검수 모드: auto(자동 검사만, 검수자·다시 만들기 없음)",
    "skip": "• 검수 모드: skip(검수 건너뜀)",
}


def resolve_qa_mode(ws: Workspace, requested: str | None = None, *, skip_qa: bool = False,
                    upload: bool = True) -> str:
    """이번 실행의 검수 모드. 기본값은 여기서만 정한다: 이미 한 번 완성한 주차의 다시 만들기면 `auto`, 처음이면 `full`.

    완성했는지는 `upload.json`의 `video_id`(올린 기록)로 안다. 업로드를 끈 실행(`upload=False`)은 올린 기록이 없을 수
    있으므로 `state.json`의 qa 끝남 기록으로도 본다. 이 기록은 검수를 통과했을 때만 생기고, 고쳐서 입력 해시가
    달라지거나 다시 만든 판이 검수에 떨어져도 남는다. `skip_qa`(`--skip-qa`)는 `skip`과 같다."""
    if skip_qa:
        return "skip"
    if requested:
        if requested not in QA_MODES:
            raise ValueError(f"알 수 없는 검수 모드: {requested} (full·auto·skip)")
        return requested
    try:
        up = json.loads(ws.upload.read_text(encoding="utf-8")) if ws.upload.is_file() else {}
    except (OSError, ValueError):
        up = {}
    if isinstance(up, Mapping) and up.get("video_id"):
        return "auto"
    return "auto" if not upload and ws.is_done("qa") else "full"


def qa_mode_line(qa: Mapping[str, Any]) -> str:
    """완료 알림에 붙일 이번 검수 모드 한 줄(`qa.json`의 `mode`, 예전 skip 기록은 `skipped`)."""
    mode = qa.get("mode") or ("skip" if qa.get("skipped") else None)
    return QA_MODE_LINES.get(str(mode), "") if mode else ""


def _qa(ctx: Context) -> Any:
    from .media import probe
    from .stages import qa

    mode = ctx.services.extra.get("qa_mode") or resolve_qa_mode(
        ctx.ws, skip_qa=bool(ctx.services.extra.get("skip_qa")),
        upload=bool((ctx.settings.get("publish") or {}).get("upload")))
    if mode == "skip":
        # 사용자가 이미 검수한 영상을 고쳐 다시 만들 때: 검수 없이 업로드로 넘긴다
        from .stages.plan import write_json

        result = {"mode": "skip", "passed": True, "skipped": True, "note": SKIP_QA_NOTE, "checks": [],
                  "agent_review": None, "sensitive_review": [], "final": str(ctx.ws.final_video), "history": []}
        write_json(ctx.ws.qa, result)
        return result
    if mode == "auto":
        return qa.run(ctx.input_dir, settings=ctx.settings, detector=ctx.services.get_detector(), mode="auto")

    def rebuilder(input_dir: Any, *, review: Any, **kw: Any) -> Any:
        path = qa.rebuild(input_dir, review=review, **kw)
        try:
            dur = probe(path).duration_s
        except Exception:  # noqa: BLE001
            dur = 0.0
        _notify_render_done(ctx, path, dur, f"검수 {review.get('round')}회차 반려 의견으로 다시 만듦 → 다시 검수")
        return path

    def rerenderer(input_dir: Any, **kw: Any) -> Any:
        path = qa.rerender(input_dir, **kw)
        try:
            dur = probe(path).duration_s
        except Exception:  # noqa: BLE001
            dur = 0.0
        _notify_render_done(ctx, path, dur, "검수 반려의 자막·말풍선만 고쳐 다시 렌더함 → 다시 검수")
        return path

    return qa.run(ctx.input_dir, settings=ctx.settings, detector=ctx.services.get_detector(), rebuilder=rebuilder,
                  rerenderer=rerenderer, mode="full", **ctx.agent_kwargs())


def failure_text(stage: str, error: BaseException, log_path: Any) -> str:
    """실패 알림 글. 검수 실패면 편집자가 `edl.json`에 적은 메모(`editor_notes`)를 한 줄 붙인다."""
    text = notify.failure_message(stage, error, log_path)
    result = getattr(error, "result", None)
    notes = result.get("editor_notes") if isinstance(result, Mapping) else None
    if notes:
        text += f"\n• 편집자 메모: {notify.one_line(str(notes), limit=notify.ERROR_LINE_MAX)}"
    return text


def _publish(ctx: Context) -> Any:
    from .stages import publish

    return publish.run(ctx.input_dir, settings=ctx.settings, uploader=ctx.services.uploader, **ctx.agent_kwargs())


STAGE_FUNCS: dict[str, Callable[[Context], Any]] = {
    "ingest": _ingest, "proxy": _proxy, "signals": _signals, "sensitive": _sensitive, "preview": _preview,
    "plan": _plan, "story": _story, "edit": _edit, "sound": _sound, "render": _render, "qa": _qa,
    "publish": _publish,
}
assert tuple(STAGE_FUNCS) == STAGES


# ---- 한도 대기 ----
class WaitTracker:
    """`claude.call`의 `wait`를 감싸 대기하는 동안 `state.json`의 `waiting_until`을 적고 끝나면 지운다."""

    def __init__(self, ws: Workspace, wait: Callable[[float], None], clock: Callable[[], float], log: RunLog):
        self.ws, self._wait, self.clock, self.log = ws, wait, clock, log
        self.stage = ""

    def __call__(self, seconds: float) -> None:
        until = self.clock() + max(0.0, float(seconds))
        self.ws.update_state(waiting_until=_iso(until))
        self.log(f"사용 한도 대기 {seconds:.0f}초(재개 예정 {_iso(until)})", self.stage)
        try:
            self._wait(seconds)
        finally:
            self.ws.update_state(waiting_until=None)

    def pause(self, seconds: float) -> None:
        """서버의 일시적 실패 뒤 잠깐 쉬기. 한도 대기가 아니므로 `waiting_until`을 적지 않는다."""
        self.log(f"에이전트 서버의 일시적 실패, {seconds:.0f}초 쉬고 다시 부름", self.stage)
        self._wait(seconds)


# ---- 실행 ----
@dataclass
class Outcome:
    ok: bool
    ran: list[str]
    skipped: list[str]
    failed_stage: str | None = None
    error: BaseException | None = None
    result: dict[str, Any] | None = None

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 1


def _context(ws: Workspace, settings: dict[str, Any], services: Services, log: RunLog) -> tuple[Context, WaitTracker,
                                                                                              notify.LimitWaitNotifier]:
    tracker = WaitTracker(ws, services.wait, services.clock, log)
    waiter = notify.LimitWaitNotifier(services.get_notifier(), clock=services.clock, tz=timezone_of(settings))
    kw = {"wait": tracker, "on_wait": waiter, "clock": services.clock,
          "on_call": lambda role, info: log(call_record_line(role, info), tracker.stage or None)}
    return Context(ws, settings, services, kw), tracker, waiter


def _execute(ctx: Context, stage: str, tracker: WaitTracker, waiter: notify.LimitWaitNotifier, log: RunLog) -> None:
    ws = ctx.ws
    input_hash = stage_hash(ws, stage, ctx.settings)
    files = stage_files(ws, stage)
    tracker.stage = waiter.stage = stage
    ws.update_state(current_stage=stage, stage_started_at=_iso(_now()), waiting_until=None)
    log("시작", stage)
    t0 = time.monotonic()
    STAGE_FUNCS[stage](ctx)
    seconds = time.monotonic() - t0
    mark_stage_done(ws, stage, input_hash, seconds, files)
    log(f"끝 ({seconds:.1f}초)", stage)


def _fail(ws: Workspace, stage: str, error: BaseException, log: RunLog) -> None:
    log(f"실패: {notify.one_line(error)}", stage)
    log.block("".join(traceback.format_exception(type(error), error, error.__traceback__)))
    ws.update_state(status="failed", current_stage=stage, waiting_until=None, finished_at=_iso(_now()),
                    last_error={"stage": stage, "message": notify.one_line(error), "at": _iso(_now())})


def _start_state(ws: Workspace, options: Mapping[str, Any], run: Mapping[str, Any] | None = None) -> None:
    extra = {"run": dict(run)} if run is not None else {}
    ws.update_state(status="running", pid=os.getpid(), started_at=_iso(_now()), current_stage=None,
                    stage_started_at=None, waiting_until=None, finished_at=None, last_error=None, result=None,
                    options=dict(options), **extra)


def summary(ws: Workspace, uploaded: bool = True) -> dict[str, Any]:
    """완료 요약: 업로드했으면 upload.json(제목·링크·길이·경고), 아니면 최종 영상(경로·길이)·제목과 검수 결과.

    `uploaded=False`(이번 실행에 publish가 없음)면 예전 실행이 남긴 upload.json을 읽지 않는다. 방금 만든 완성본은
    올라가지 않았으므로 옛 링크를 결과로 보여 주지 않는다."""
    out: dict[str, Any] = {}
    if uploaded and ws.upload.is_file():
        up = json.loads(ws.upload.read_text(encoding="utf-8"))
        out.update({k: up.get(k) for k in ("title", "url", "video_id", "duration_s", "warnings", "short")})
        if up.get("reuploaded") and up.get("superseded"):
            out["reuploaded"] = True
            out["superseded"] = up["superseded"]
    else:
        if ws.final_video.is_file():
            out["final"] = str(ws.final_video)
            try:  # 업로드가 없으면 upload.json의 길이가 없으므로 완성본에서 잰다(못 재면 길이 없이)
                from .media import probe

                out["duration_s"] = round(probe(ws.final_video).duration_s, 3)
            except Exception:  # noqa: BLE001
                pass
        if ws.plan.is_file():
            out["title"] = json.loads(ws.plan.read_text(encoding="utf-8")).get("title")
    if ws.qa.is_file():
        out["qa_passed"] = json.loads(ws.qa.read_text(encoding="utf-8")).get("passed")
    return out


def upload_done_message(result: Mapping[str, Any]) -> str:
    """업로드 완료 알림. 다시 만든 완성본을 새로 올렸으면 새 링크와 이전 영상 정리 안내를 붙인다."""
    url = str(result.get("url") or "")
    text = notify.done_message(result.get("title") or "", float(result.get("duration_s") or 0), url,
                               result.get("warnings") or [])
    old = list(result.get("superseded") or []) if result.get("reuploaded") else []
    if old:
        prev = old[-1].get("url") or old[-1].get("video_id") or "알 수 없음"
        text += f"\n• 다시 만든 영상입니다. 새 링크: {url}\n• 이전 영상({prev})은 유튜브에서 직접 지워 주세요"
    return text


def local_done_message(result: Mapping[str, Any], warnings: Iterable[str] = ()) -> str:
    """업로드 없이 끝까지(검수까지) 간 실행의 완료 알림: "완성 (업로드 안 함)"과 완성본 파일 경로, 꼭 볼 곳·참고."""
    return notify.local_done_message(result.get("title"), result.get("final"), result.get("duration_s"), warnings)


def partial_done_message(last_stage: str, result: Mapping[str, Any]) -> str:
    return notify.card("✅", f"완료: {last_stage} 단계까지 (업로드 안 함)",
                       [("제목", result.get("title")), ("최종 영상", result.get("final"))])


def notice_extras(ws: Workspace, run: Mapping[str, Any] | None, doubt_listed: bool | None = None) -> str:
    """완료 알림 끝에 붙일 줄: 검수자의 사소한 지적, 빠진 말풍선 수, 미커밋 코드 표시, 편집 요청 결과 요약
    (`edl.json`의 `request_notes`), 손으로 고친 자막 수(`manual_edits.json`), 작가·편집 경고 요약
    (`story.json`·`edl.json`의 `warnings`)(있을 때만). `doubt_listed`는 `stage_warnings_notice`에 넘긴다."""
    from . import caption_cmd, edit_requests
    from .stages import publish

    qa: dict[str, Any] = {}
    if ws.qa.is_file():
        try:
            qa = json.loads(ws.qa.read_text(encoding="utf-8"))
        except ValueError:
            qa = {}
    run = run or {}
    extras = notify.done_extras(publish.minor_notes(qa), publish.dropped_bubble_count(ws, qa),
                                int(run.get("dirty") or 0), str(run.get("commit") or ""))
    return "\n".join(x for x in (qa_mode_line(qa), edit_requests.notice_from_edl(ws.edl),
                                  caption_cmd.notice_line(ws), stage_warnings_notice(ws, doubt_listed), extras) if x)


STAGE_WARNINGS_SHOWN = 3  # 완료 알림에 그대로 보여 줄 작가·편집 경고 줄 수(나머지는 개수만)


def stage_warnings_notice(ws: Workspace, doubt_listed: bool | None = None) -> str:
    """작가(`story.json`)·편집(`edl.json`)의 `warnings`(코드가 고치거나 뺀 것 중 사용자가 볼 것) 요약.
    없거나 못 읽으면 빈 글. 의심 대사 경고는 알림의 "참고"(확인할 대사)에 이미 있으면 빼고 센다.
    이미 있는지는 `doubt_listed`, 주지 않으면 `upload.json`의 경고로 안다."""
    from .stages import publish, story

    def read(path: Path) -> dict[str, Any]:
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except ValueError:
            return {}

    listed = doubt_listed if doubt_listed is not None else any(str(w).startswith(publish.DOUBT_LABEL) for w in read(ws.upload).get("warnings") or [])
    lines: list[str] = []
    for path in (ws.story, ws.edl):
        lines += [notify.one_line(str(w)) for w in (read(path).get("warnings") or [])
                  if str(w).strip() and not (listed and str(w).startswith(story.DOUBT_WARNING))]
    if not lines:
        return ""
    out = [f"• 작가·편집 경고 {len(lines)}개(_jianepd/story.json·edl.json의 warnings):"]
    out += [f"  - {w}" for w in lines[:STAGE_WARNINGS_SHOWN]]
    if len(lines) > STAGE_WARNINGS_SHOWN:
        out.append(f"  - 외 {len(lines) - STAGE_WARNINGS_SHOWN}개")
    return "\n".join(out)


def with_extras(text: str, extras: str) -> str:
    return f"{text}\n{extras}" if extras else text


def make(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    from_stage: str | None = None,
    until: str | None = None,
    upload: bool = True,
    services: Services | None = None,
    echo: bool = True,
    skip_qa: bool = False,
    cache: bool = True,
    qa: str | None = None,
) -> Outcome:
    """단계를 순서대로 실행한다. 실패하면 실패 알림, 성공하면 완료 알림을 보낸다.

    `qa`는 검수 모드(`full`·`auto`·`skip`, None이면 `resolve_qa_mode`의 기본값). `skip_qa`는 `qa="skip"`과
    같다(사용자가 편집본을 이미 확인한 다시 만들기용).
    `cache=False`(`--no-cache`)면 이번 실행의 렌더는 구간·묶음 캐시를 쓰지 않고 모두 새로 만든다.
    """
    stages = select_stages(from_stage, until, upload)
    settings = settings if settings is not None else load_settings()
    check_settings(settings)
    services = services or Services()
    services.extra["upload"] = UPLOAD_STAGE in stages  # 렌더 완료 알림의 "다음 할 일" 글에 쓴다
    if not cache:
        services.extra["no_cache"] = True
    ws = Workspace(input_dir)
    ws.ensure()
    qa_mode = resolve_qa_mode(ws, qa, skip_qa=skip_qa or bool(services.extra.get("skip_qa")),
                              upload=upload)
    services.extra["qa_mode"] = qa_mode
    skip_qa = qa_mode == "skip"
    if skip_qa:
        services.extra["skip_qa"] = True
    log = RunLog(ws.logs_dir / "run.log", echo=echo)
    notifier = services.get_notifier()
    ctx, tracker, waiter = _context(ws, settings, services, log)

    # 코드·지시문·스키마를 지금 것으로 고정한다(실행 중에 파일이 바뀌어도 섞이지 않게)
    load_stage_modules()
    snapshot = agents.freeze(ws.root / RUN_COPY_DIR / "agents", settings)
    try:
        info = run_info(settings, snapshot.digest)
        _start_state(ws, {"from": from_stage, "until": until, "upload": upload, "skip_qa": skip_qa,
                          "qa": qa_mode}, run=info)
        log(run_info_line(info))  # 이 실행의 run.log 첫 줄
        return _make_stages(ws, stages, from_stage, settings, ctx, tracker, waiter, log, notifier, info)
    finally:
        agents.unfreeze()


def _make_stages(ws: Workspace, stages: list[str], from_stage: str | None, settings: dict[str, Any], ctx: Context,
                 tracker: WaitTracker, waiter: notify.LimitWaitNotifier, log: RunLog, notifier: Any,
                 info: Mapping[str, Any]) -> Outcome:
    log(f"make 시작: {ws.input_dir} (단계 {stages[0]}~{stages[-1]}, pid {os.getpid()})")
    forced = set(stages[stages.index(from_stage):]) if from_stage else set()
    ran: list[str] = []
    skipped: list[str] = []
    stage = stages[0]
    try:
        if "story" in stages and "edit" in stages and not forced & {"story", "edit"}:
            stage = "edit"  # 빠른 길에서 난 오류는 edit 단계 실패로 알린다
            fast = fast_request(ws, settings)
            if fast:
                log(f"편집 요청 빠른 길: {fast} → sound부터 다시", "edit")
        for stage in stages:
            if stage not in forced and is_stage_done(ws, stage, settings):
                log("이미 끝남, 건너뜀", stage)
                skipped.append(stage)
                continue
            _execute(ctx, stage, tracker, waiter, log)
            ran.append(stage)
    except Exception as e:  # 어느 단계든 실패하면 알리고 멈춘다
        _fail(ws, stage, e, log)
        notifier.send(failure_text(stage, e, ws.logs_dir / "run.log"))
        return Outcome(False, ran, skipped, stage, e)

    uploading = UPLOAD_STAGE in stages
    result = summary(ws, uploaded=uploading)
    ws.update_state(status="done", current_stage=None, stage_started_at=None, waiting_until=None,
                    finished_at=_iso(_now()), result=result)
    log(f"make 끝: 실행 {len(ran)}개, 건너뜀 {len(skipped)}개")
    if not ran:
        log(NOTHING_CHANGED)
        log("모든 단계가 이미 끝나 알림을 보내지 않습니다")
    elif stages[-1] == UPLOAD_STAGE and result.get("url"):
        # 방금 쓴 upload.json(summary)으로 만든다
        notifier.send(with_extras(upload_done_message(result), notice_extras(ws, info)))
    elif not uploading and stages[-1] == LAST_LOCAL_STAGE:
        from .stages import publish

        doubt = publish.local_doubtful_warning(ws, settings)
        notifier.send(with_extras(local_done_message(result, publish.local_warnings(ws, doubt)),
                                  notice_extras(ws, info, doubt_listed=bool(doubt))))
    else:  # 예전에 올린 기록(upload.json)이 있어도 이 알림에는 "참고"가 없다
        notifier.send(with_extras(partial_done_message(stages[-1], result),
                                  notice_extras(ws, info, doubt_listed=False)))
    return Outcome(True, ran, skipped, result=result)


def run_stage(
    input_dir: str | os.PathLike[str],
    name: str,
    *,
    settings: dict[str, Any] | None = None,
    services: Services | None = None,
    echo: bool = True,
    cache: bool = True,
) -> Outcome:
    """한 단계만 실행한다(끝났어도 다시). 완료·실패 텔레그램은 보내지 않는다(한도 대기 알림은 보낸다).
    `cache=False`(`--no-cache`)면 렌더 캐시를 쓰지 않는다."""
    check_stage(name)
    settings = settings if settings is not None else load_settings()
    check_settings(settings)
    services = services or Services()
    if not cache:
        services.extra["no_cache"] = True
    ws = Workspace(input_dir)
    ws.ensure()
    log = RunLog(ws.logs_dir / "run.log", echo=echo)
    ctx, tracker, waiter = _context(ws, settings, services, log)
    _start_state(ws, {"stage": name})
    load_stage_modules()
    agents.freeze(ws.root / RUN_COPY_DIR / "agents", settings)
    try:
        _execute(ctx, name, tracker, waiter, log)
    except Exception as e:
        _fail(ws, name, e, log)
        return Outcome(False, [], [], name, e)
    finally:
        agents.unfreeze()
    ws.update_state(status="done", current_stage=None, stage_started_at=None, waiting_until=None,
                    finished_at=_iso(_now()))
    return Outcome(True, [name], [])


def required_missing(checks: Sequence[Any]) -> list[str]:
    """doctor 점검 중 빠진 필수 항목 이름(인코더는 libx265로 대신하고 작업 폴더는 필수가 아니다)."""
    from .cli import OPTIONAL_CHECKS

    return [c.name for c in checks if not c.ok and c.name not in OPTIONAL_CHECKS]

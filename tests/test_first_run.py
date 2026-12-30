"""설치 흐름 리허설: 새로 받은 사람의 순서를 명령줄(`cli.main`)로 처음부터 끝까지 밟는다.

빈 설정 폴더(임시 `JIANEPD_HOME`)에서 `setup status`(미설정) → 절차서(`docs/agent/setup-interview.md`)의 예시 답으로
`setup apply` → `setup status`(설정됨) → `doctor` → 합성 영상 폴더로 `make`(업로드 끔)를 가짜 Claude로, 같은 것을
`agent`만 `codex`로 바꿔 가짜 Codex로 끝까지 돌린다. 한 번은 인터뷰의 다른 선택(포인트 자막만, 배경음악 끔, 배속 끔,
한 컷 30초)과 세로 영상을 섞어 돌린다.

절차서의 예시 답에서 바꾸는 것은 둘뿐이다.
- `work_dir`: 예시의 `~/Movies/jiane-pd`는 진짜 홈 폴더라 임시 폴더로 바꾼다.
- 시험용 값(`TEST_ONLY`): 합성 영상이 짧고 렌더를 빨리 끝내려고 `apply`가 쓴 설정 파일에 덧붙인다. 인터뷰가 묻는
  값이 아니다(시간대는 기대값이 이 기기의 시간대에 기대지 않게 적는다).

진짜 `claude`·`codex`, 유튜브, 텔레그램, 받아쓰기 모델은 부르지 않는다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import FIXTURES_DIR
from jianepd import claude, cli, codex, config, llm, render, settings_io, workspace
from jianepd import edl as edl_mod
from jianepd.media import probe, run_ffmpeg
from jianepd.stages import story
from helpers import example_answers
from jianepd.workspace import STAGES, Workspace
from helpers import FakeUploader, _seg, _window, calls, respond, respond_writer, services

pytestmark = pytest.mark.e2e

FAKES = {"claude": FIXTURES_DIR / "fake_claude.py", "codex": FIXTURES_DIR / "fake_codex.py"}
BIN_ENV = {"claude": claude.CLAUDE_BIN_ENV, "codex": codex.CODEX_BIN_ENV}
DIR_ENV = {"claude": "JIANEPD_FAKE_CLAUDE_DIR", "codex": "JIANEPD_FAKE_CODEX_DIR"}
ROLES = ("previewer", "pd", "writer", "writer_screen", "editor", "sound", "qa", "publisher")
# 표본 출생일 2025-03-02, 월요일 시작 주(2026-11-16~22)의 수·목요일 원본. 주차 89, 수요일 D+627, 목요일 D+628.
WEEK_NO = 89
DDAY = {"c001": 627, "c002": 628}
HEARD = "하늘아 안녕"  # 가짜 받아쓰기가 들었다고 하는 말(대사 자막 글)
TEST_ONLY = {
    "timezone": "Asia/Seoul",
    "edit": {"target_min_s": 10, "target_max_s": 600, "target_tolerance_s": 30},
    "render": {"scale": 0.25, "segment_encoders": ["libx264"]},
    "qa": {"max_rounds": 1},
}


@pytest.fixture(scope="module", autouse=True)
def _fast_sw_encoders():
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(render.ENCODER_BASE, "libx264", ["-c:v", "libx264", "-preset", "ultrafast"])
        mp.setitem(render.ENCODER_BASE, "libx265",
                   ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error"])
        yield


class Newcomer:
    """저장소를 막 받은 사람: 빈 설정 폴더와 가짜 도구만 있고, 모든 일을 명령줄로 한다."""

    def __init__(self, tmp_path: Path, monkeypatch, capsys):
        self.tmp, self.mp, self.capsys = tmp_path, monkeypatch, capsys
        self.home = tmp_path / "설정 폴더"
        self.work = tmp_path / "작업 폴더"
        monkeypatch.delenv(config.SETTINGS_ENV, raising=False)  # conftest의 표본 설정을 쓰지 않는다
        monkeypatch.setenv(config.HOME_ENV, str(self.home))
        self.services = services(uploader=FakeUploader())
        monkeypatch.setattr(cli, "default_services", lambda: self.services)
        self.responses: Path | None = None

    def use_agent(self, backend: str) -> Path:
        """고른 에이전트의 가짜 CLI만 둔다. 다른 쪽은 없는 파일이라 잘못 부르면 실패한다."""
        self.responses = self.tmp / f"responses-{backend}"
        self.responses.mkdir()
        for name in FAKES:
            self.mp.setenv(BIN_ENV[name], str(FAKES[name] if name == backend else self.tmp / f"없는-{name}"))
        self.mp.setenv(DIR_ENV[backend], str(self.responses))
        return self.responses

    def run(self, *argv: str) -> tuple[int, str, str]:
        self.capsys.readouterr()
        code = cli.main(list(argv))
        got = self.capsys.readouterr()
        return code, got.out, got.err

    def status(self) -> dict:
        code, out, _ = self.run("setup", "status", "--json")
        assert code == 0
        return json.loads(out)

    def apply(self, answers: dict) -> str:
        path = self.tmp / "answers.json"  # 저장소 밖 임시 폴더
        path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.run("setup", "apply", "--answers", str(path), "--dry-run")
        assert code == 0, err
        code, out, err = self.run("setup", "apply", "--answers", str(path))
        assert code == 0, err
        path.unlink()
        return out

    def add_test_only_settings(self) -> None:
        path = config.local_settings_path()
        data = settings_io.read(path)
        for key, value in TEST_ONLY.items():
            if isinstance(value, dict):
                data.setdefault(key, {}).update(value)
            else:
                data[key] = value
        settings_io.write(path, data)

    def add_song(self) -> Path:
        """`apply`가 만든 음원 폴더 뼈대에 배경음악 한 곡을 넣는다(음원 안내 문서대로 한 사용자)."""
        mood = self.work / "_library" / "bgm" / "밝음"
        assert mood.is_dir()
        song = mood / "song.wav"
        run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=60", "-ac", "2", str(song)])
        return song

    def week_folder(self, media_factory, *, portrait: bool = False, name: str = "89주차") -> Path:
        """작업 폴더 아래 주차 폴더: 40초 대화 장면(가로)과 20초 이동 장면(가로 또는 세로)."""
        folder = self.work / name
        talk = media_factory.make_clip(40.0, (640, 360), "2026-11-18T01:00:00Z", audio="speech_like", motion="pan",
                                       name="talk")
        walk = media_factory.make_clip(20.0, (640, 360), "2026-11-19T01:00:00Z", audio="silence", motion="pan",
                                       name="walk", portrait=portrait)
        media_factory.copy_to(talk, folder / "talk.mp4")
        media_factory.copy_to(walk, folder / "walk.mp4")
        return folder


@pytest.fixture
def newcomer(tmp_path, monkeypatch, capsys) -> Newcomer:
    return Newcomer(tmp_path, monkeypatch, capsys)


def agent_answers(folder: Path) -> None:
    """가짜 에이전트의 답. 인터뷰 선택과 관계없이 같은 답을 준다: 대사 자막 하나, 4배속 이동 구간 하나, 조각 둘로 적은
    40초 대화 장면. 선택(포인트 자막만·배속 끔·한 컷 30초)에 맞추는 것은 코드의 몫이다."""
    from jianepd.proxy import windows

    rows = [_window("c001", a, b, dialogue=True, summary=f"c001 {a:g}초 하늘 이야기") for a, b in windows(40.0)]
    rows += [_window("c002", a, b, transit=True, action=False, laughter=False, highlight=3,
                     summary=f"c002 {a:g}초 공원으로 이동") for a, b in windows(20.0)]
    respond(folder, "previewer", {"windows": rows})
    respond(folder, "pd", {"target_s": 60, "per_day_s": {"2026-11-18": 40, "2026-11-19": 20},
                           "video_kind": "child", "title": "아무 제목", "notes": "수요일 거실, 목요일 공원."})
    letter = "하늘아, 이번 주도 신나게 놀았지. 엄마 아빠가."
    respond_writer(folder, {
        "order": [{"clip": "c001", "start": 0, "end": 40, "role": "highlight"},
                  {"clip": "c002", "start": 0, "end": 20, "role": "connector"}],
        "captions": [{"clip": "c001", "t": 0.5, "text": HEARD, "kind": "dialogue"},
                     {"clip": "c001", "t": 10.0, "text": "까르르 웃음 폭발", "kind": "point"}],
        "bubbles": [],
        "places": [{"clip": "c001", "t": 0, "text": "거실"}, {"clip": "c002", "t": 0, "text": "동네 공원"}],
        "description": letter,
        "chapters": [{"clip": "c001", "t": 0, "title": "수요일 거실"}, {"clip": "c002", "t": 0, "title": "목요일 공원"}],
    })
    respond(folder, "editor", {
        "segments": [
            _seg("s1", "c001", 0.0, 20.0, dday=DDAY["c001"], tr="fade_black",
                 captions=[{"t": 0.5, "text": HEARD, "kind": "dialogue"},
                           {"t": 10.0, "text": "까르르 웃음 폭발", "kind": "point"}]),
            _seg("s2", "c001", 20.0, 40.0, dday=DDAY["c001"]),
            _seg("s3", "c002", 0.0, 20.0, speed=4.0, dday=DDAY["c002"], score=3),
        ],
        "intro": "generated", "outro": "generated", "total_s": 45.0, "notes": "",
    })
    respond(folder, "sound", {"segments": [], "loudness_lufs": -14})
    respond(folder, "qa", {"passed": True, "summary": "문제 없음", "issues": []})
    respond(folder, "publisher", {"thumbnail_frame": "없는 경로.jpg", "thumbnail_reason": "웃는 얼굴",
                                  "description": letter})


def prompt_of(responses: Path, role: str, n: int = 1) -> str:
    return json.loads((responses / ".calls" / f"{role}.{n}.json").read_text(encoding="utf-8"))["stdin"]


def caption_mode_in(prompt: str) -> str:
    """작가 프롬프트의 "자막 방식" 절 첫 줄(방식 이름)."""
    found = re.search(rf"^## {re.escape(story.CAPTIONS_MODE_KEY)}\s+(\S+)$", prompt, re.M)
    assert found, "작가 프롬프트에 자막 방식 절이 없다"
    return found.group(1)


def load_edl(ws: Workspace) -> tuple[dict, edl_mod.EDL]:
    raw = json.loads(ws.edl.read_text(encoding="utf-8"))
    return raw, edl_mod.EDL.model_validate({k: v for k, v in raw.items() if k in edl_mod.EDL.model_fields})


def cut_lengths(model: edl_mod.EDL) -> list[float]:
    return [sum(s.computed_out for s in cut) for cut in edl_mod.cuts(model)]


def dialogue_captions(raw: dict) -> list[dict]:
    return [c for s in raw["segments"] for c in s["captions"] if c["kind"] == "dialogue"]


def first_steps(nc: Newcomer, backend: str, **over) -> dict:
    """미설정 확인 → 예시 답 적용 → 설정됨 확인 → doctor. 적용한 답을 돌려준다."""
    nc.use_agent(backend)
    before = nc.status()
    assert before["configured"] is False and before["settings_exists"] is False
    assert before["missing"][:2] == ["아이 이름", "출생일"]
    assert Path(before["settings_path"]) == nc.home / "settings.toml"
    code, out, _ = nc.run("setup", "status")
    assert code == 0 and "설치 인터뷰를 먼저 진행하세요" in out and "docs/agent/setup-interview.md" in out
    # 설정 전에도 doctor는 돈다(절차서 1단계). 아이 정보가 빠졌다고 알려 준다.
    code, out, _ = nc.run("doctor")
    assert code == 0 and cli.CHILD_CHECK in out.split("빠진 항목:")[1]

    answers = {**example_answers(), "work_dir": str(nc.work), **over}
    out = nc.apply(answers)
    assert "설정을 저장했습니다" in out and "jiane-pd doctor" in out
    if backend != answers["agent"]:  # 절차서 "나중에 설정 바꾸기": 바꿀 키만 담은 부분 답
        nc.apply({"agent": backend})
    after = nc.status()
    assert after["configured"] is True and after["missing"] == [] and after["problems"] == []
    assert after["backend"] == backend and after["upload"] is False
    assert after["work_dir"] == nc.work.as_posix()
    for sub in ("bgm/행복", "bgm/밝음", "bgm/잔잔", "sfx/pop"):
        assert (nc.work / "_library" / sub).is_dir()
    code, out, _ = nc.run("setup", "show")
    assert code == 0 and "아이 이름: 하늘" in out and "마루 형" in out and "솔 이모" in out and "바다 선생님" in out

    # doctor: 필수 항목이 모두 있고 --strict도 통과한다. 고른 에이전트의 CLI를 보고, 업로드는 쓰지 않는다고 보여 준다.
    code, out, _ = nc.run("doctor", "--strict")
    assert code == 0, out
    rows = {line.split("  ")[0].strip(): line for line in out.splitlines()}
    assert str(FAKES[backend]) in rows[cli.agent_check_name(backend)]
    assert "있음" in rows[cli.CHILD_CHECK] and str(nc.work) in rows[cli.WORK_DIR_CHECK]
    assert cli.YOUTUBE_UNUSED in rows[cli.YOUTUBE_CHECK]
    missing = out.split("빠진 항목:")[1].splitlines()[0] if "빠진 항목:" in out else ""
    assert not {x.strip() for x in missing.split(",") if x.strip()} - set(cli.OPTIONAL_CHECKS)
    return answers


def make(nc: Newcomer, folder: Path) -> Workspace:
    code, out, err = nc.run("make", str(folder))
    assert code == 0, (out[-2000:], err)
    ws = Workspace(folder)
    assert ws.root.name == workspace.WORK_DIR_NAME == "_jianepd" and ws.root.parent == folder
    assert ws.final_video.is_file() and probe(ws.final_video).duration_s > 10
    state = ws.load_state()
    assert state["status"] == "done"
    # 업로드를 껐다: publish 단계를 돌리지 않고 완성본 경로만 알린다.
    assert all(state["stages"][s]["done"] for s in STAGES if s != "publish") and "publish" not in state["stages"]
    assert nc.services.uploader.uploads == [] and not ws.upload.exists()
    assert "완성 (업로드 안 함)" in nc.services.notifier.sent[-1]
    assert str(ws.final_video) in nc.services.notifier.sent[-1]
    code, out, _ = nc.run("status", str(folder))
    assert code == 0 and "완성 (업로드 안 함)" in out and str(ws.final_video) in out
    # 영상 절차서(`docs/agent/make-video.md` 4절)가 읽으라고 한 결과 값: 제목, 길이, 검수 결과, 최종 영상 경로.
    code, out, _ = nc.run("status", str(folder), "--json")
    info = json.loads(out)
    assert code == 0 and info["state"] == "done" and info["done_count"] == info["total"] == len(STAGES) - 1
    result = info["result"]
    assert result["final"] == str(ws.final_video) and result["url"] is None and result["qa_passed"] is True
    assert result["title"] == json.loads(ws.plan.read_text(encoding="utf-8"))["title"]
    assert result["duration"] and result["duration_s"] == pytest.approx(probe(ws.final_video).duration_s, abs=0.01)
    assert "길이" in nc.services.notifier.sent[-1]
    return ws


@pytest.mark.parametrize("backend", ["claude", "codex"])
def test_first_run_end_to_end(newcomer, media_factory, backend):
    """예시 답 그대로(자막 full, 배경음악·배속 켬, 한 컷 45초) 가짜 Claude와 가짜 Codex로 끝까지."""
    nc = newcomer
    first_steps(nc, backend)
    nc.add_test_only_settings()
    song = nc.add_song()
    folder = nc.week_folder(media_factory)
    agent_answers(nc.responses)
    ws = make(nc, folder)

    # 고른 에이전트만 불렀다. 호출 기록 파일 이름과 run.log 첫 줄에 그 이름이 있다.
    other = "codex" if backend == "claude" else "claude"
    assert all(calls(nc.responses, r) >= 1 for r in ROLES if r != "publisher")
    assert calls(nc.responses, "publisher") == 0  # 업로드를 껐으니 퍼블리셔도 부르지 않는다
    assert list(ws.logs_dir.glob(f"{backend}_writer_*.jsonl")) and not list(ws.logs_dir.glob(f"{other}_*.jsonl"))
    assert llm.backend_name(config.load_settings()) == backend
    assert backend in (ws.logs_dir / "run.log").read_text(encoding="utf-8").splitlines()[0]

    # 제목: 표본 이름과 주차(월요일 시작 주).
    plan = json.loads(ws.plan.read_text(encoding="utf-8"))
    assert plan["title"] == f"['26.11.16~22] 우리 하늘 {WEEK_NO}주차 일상"
    manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    assert manifest["week"]["number"] == WEEK_NO and manifest["week"]["start"] == "2026-11-16"

    # 작가 프롬프트: 표본 사람 라벨(호칭이 있으면 "이름 호칭")과 아이 이름, 예시 답의 자막 방식.
    prompt = prompt_of(nc.responses, "writer")
    for label in ("도토리", "마루 형", "솔 이모", "바다 선생님", "하늘"):
        assert label in prompt, label
    assert caption_mode_in(prompt) == "full"
    assert "{{" not in prompt
    if backend == "codex":  # 지시문을 프롬프트 앞에 붙인다(이름 자리표시가 채워진 글)
        assert "[역할 지시문]" in prompt and "[요청]" in prompt and "하늘이" in prompt

    # 예시 답의 선택대로: 대사 자막이 남고, 이동 구간은 배속, 40초 장면은 한 컷(한 컷 45초), 배속 구간에 배경음악.
    raw, model = load_edl(ws)
    assert [c["text"] for c in dialogue_captions(raw)] == [HEARD]
    assert HEARD in (ws.render_dir / "subs.ass").read_text(encoding="utf-8")
    by_clip = {s["clip"]: s for s in raw["segments"]}
    assert by_clip["c002"]["speed"] > 1
    assert [s["clip"] for s in raw["segments"]] == ["c001", "c002"] and max(cut_lengths(model)) > 30
    assert max(cut_lengths(model)) <= 45 + 1e-6
    plan_of = {p["segment"]: p for p in json.loads(ws.audio_plan.read_text(encoding="utf-8"))["segments"]}
    assert plan_of[by_clip["c002"]["id"]]["bgm"]["file"].endswith(song.name)

    # 다시 실행하면 모든 단계를 건너뛴다(에이전트를 다시 부르지 않는다).
    before = {r: calls(nc.responses, r) for r in ROLES}
    code, _, err = nc.run("make", str(folder))
    assert code == 0, err
    assert {r: calls(nc.responses, r) for r in ROLES} == before

    # 에이전트를 바꿔도 끝난 단계를 다시 만들지 않는다(바꾼 쪽을 한 번도 부르지 않는다).
    nc.mp.setenv(BIN_ENV[other], str(FAKES[other]))
    nc.apply({"agent": other})
    code, _, err = nc.run("make", str(folder))
    assert code == 0, err
    assert load_edl(ws)[0] == raw and not list(ws.logs_dir.glob(f"{other}_*.jsonl"))


def test_first_run_other_choices_and_portrait(newcomer, media_factory):
    """인터뷰의 다른 선택(포인트 자막만, 배경음악 끔, 배속 끔, 한 컷 30초)과 세로 영상 하나를 섞어 끝까지."""
    nc = newcomer
    answers = first_steps(nc, "claude", captions="point", bgm=False, transit_speedup=False, max_take_s=30)
    assert answers["captions"] == "point"
    code, out, _ = nc.run("setup", "show")
    assert code == 0 and "(point)" in out and "배경음악: 끔" in out and "이동 구간 배속: 끔" in out
    assert "한 컷 최대 길이: 30초" in out
    nc.add_test_only_settings()
    nc.add_song()  # 음원이 있어도 깔지 않아야 한다
    folder = nc.week_folder(media_factory, portrait=True)
    agent_answers(nc.responses)  # 에이전트는 대사 자막·4배속·40초 장면을 그대로 낸다
    ws = make(nc, folder)

    manifest = json.loads(ws.manifest.read_text(encoding="utf-8"))
    shapes = {c["id"]: (c["display_width"], c["display_height"]) for c in manifest["clips"]}
    assert shapes == {"c001": (640, 360), "c002": (360, 640)}
    final = probe(ws.final_video)
    assert final.width > final.height  # 세로 원본이 섞여도 완성본은 가로

    # 작가·편집자에게 준 값: 자막 방식 point, 이동 배속 1, 한 컷 30초.
    writer_prompt = prompt_of(nc.responses, "writer")
    assert caption_mode_in(writer_prompt) == "point"
    editor_prompt = prompt_of(nc.responses, "editor")
    assert re.search(r'"transit_speed": 1(\.0)?\b(?!\.)', editor_prompt), "이동 배속 값이 1이어야 한다"
    assert re.search(r'"max_take_s": 30(\.0)?\b(?!\.)', editor_prompt)

    # 결과: 대사 자막 없음(포인트 자막은 남는다), 배속 구간 없음, 컷은 30초 이하, 배경음악 없음.
    story = json.loads(ws.story.read_text(encoding="utf-8"))
    assert not [c for c in story["captions"] if c["kind"] == "dialogue"]
    raw, model = load_edl(ws)
    assert dialogue_captions(raw) == []
    assert "까르르 웃음 폭발" in [c["text"] for s in raw["segments"] for c in s["captions"]]
    subs = (ws.render_dir / "subs.ass").read_text(encoding="utf-8")
    assert HEARD not in subs and "까르르 웃음 폭발" in subs
    assert all(s["speed"] == 1 for s in raw["segments"])
    assert all(not s.get("ramp_in_s") and not s.get("ramp_out_s") for s in raw["segments"])
    lengths = cut_lengths(model)
    assert lengths and max(lengths) <= 30 + 1e-6, lengths
    assert max(s["out_duration"] for s in raw["segments"]) <= 30 + 1e-6
    assert {s["clip"] for s in raw["segments"]} == {"c001", "c002"}
    audio_plan = json.loads(ws.audio_plan.read_text(encoding="utf-8"))
    assert audio_plan["segments"] and all(p["bgm"] is None for p in audio_plan["segments"])
    for key in ("intro", "outro"):
        assert not (audio_plan.get(key) or {}).get("bgm"), audio_plan.get(key)
    assert "song.wav" not in json.dumps(audio_plan, ensure_ascii=False)
    qa_result = json.loads(ws.qa.read_text(encoding="utf-8"))
    assert qa_result["passed"], qa_result["checks"]

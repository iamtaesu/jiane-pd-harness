"""이벤트 영상(`jianepd.event`): 꼭 넣을 장면, 출처 표기와 두 번 올리기 막기, 합성 영상으로 끝까지 만들기."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from PIL import Image

from jianepd import cli, config
from jianepd.event import plan, prep, publish
from jianepd.ingest import list_sources
from jianepd.media import probe, run_ffmpeg

CLIPS = {"c001": {"duration_s": 20.0, "date": "2026-10-17"}, "c002": {"duration_s": 10.0, "date": "2026-10-18"},
         "c003": {"duration_s": 10.0, "date": "2026-10-18"}}
META = {"file": "시험", "kids": {"하늘": (1, 2, 3), "도토리": (4, 5, 6)}, "end_text": "안녕", "pola": [("하늘", "c001", 1, 0, 0, .5)]}


def seg(clip="c001", a=0, b=5, **k):
    return dict(clip=clip, a=a, b=b, **k)


def problems(segs, meta=META, **k):
    with pytest.raises(plan.PlanError) as e:
        plan.prepare(copy.deepcopy(meta), segs, CLIPS, **k)
    return str(e.value)


def test_must_scenes_are_required():
    meta = {**META, "must": [("c001", 4, 10, "도토리 등장")]}
    assert "도토리 등장" in problems([seg()], meta)
    segs = [seg(), seg(a=5, b=10)]
    plan.prepare(meta, segs, CLIPS)
    segs[0]["bubs"] = [(1, 3, "도토리", "안녕", (0, 0), (0, 0))]
    assert plan.screen_time(meta, segs) == ({"하늘": 0, "도토리": 1}, 6)


class FakeUploader:
    def __init__(self):
        self.calls = []

    def upload(self, video, *, title, description, on_progress=None):
        self.calls.append((video.name, title, description))
        return "abc"

    def set_thumbnail(self, video_id, image):
        self.calls.append(("thumb", image.name))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """manifest만 있는 원본 폴더와 곡 하나가 든 음원 폴더."""
    lib = tmp_path / "lib"
    (lib / "bgm/행복").mkdir(parents=True)
    (lib / "bgm/행복/곡.mp3").write_bytes(b"x")
    (lib / "bgm/행복/곡.mp3.credit.txt").write_text("곡 - 만든 사람", encoding="utf-8")
    local = tmp_path / "settings.toml"
    local.write_text(f'library_dir = "{lib.as_posix()}"\n[output]\ncodec = "libx264"\nbit_depth = 8\n', encoding="utf-8")
    monkeypatch.setenv("JIANEPD_SETTINGS", str(local))
    src = tmp_path / "키즈카페"
    (src / "_jianepd/event").mkdir(parents=True)
    return src


def write_plan(src: Path, text: str) -> None:
    (src / "_jianepd/event/plan.py").write_text(text, encoding="utf-8")


def write_manifest(src: Path, clips: list[dict]) -> None:
    (src / "_jianepd/manifest.json").write_text(json.dumps({"clips": clips}), encoding="utf-8")


def test_publish_adds_credits_and_stops_second_upload(folder):
    write_manifest(folder, [{"id": "c001", "duration_s": 5, "date": "2026-10-17", "width": 640, "height": 360}])
    write_plan(folder, "META={'file':'시험','kids':{}}\nS=[dict(clip='c001',a=0,b=2,bgm='행복/곡.mp3')]")
    w = plan.EventFolder(folder)
    fake = FakeUploader()
    with pytest.raises(plan.EventError, match="event export"):
        publish.run(w, "제목", uploader=fake)
    (folder / "시험 완성본.mp4").write_bytes(b"x")
    w.export_key.parent.mkdir()
    w.export_key.write_text(plan.plan_key(*w.plan()), encoding="utf-8")
    publish.run(w, "제목", "설명", uploader=fake)
    name, title, text = fake.calls[0]
    assert (name, title) == ("시험 완성본.mp4", "제목")
    assert text.startswith("설명\n\n음원\n곡 - 만든 사람") and text.endswith("지안해PD로 만든 영상입니다.")
    with pytest.raises(plan.EventError, match="이미 올렸습니다"):
        publish.run(w, "제목", uploader=fake)
    publish.run(w, "['26.10.17 ~ 18] 제목", again=True, uploader=fake)
    assert len(fake.calls) == 2 and fake.calls[1][1] == "['26.10.17~18] 제목"
    assert json.loads((w.edit / "upload.json").read_text(encoding="utf-8"))["title"] == "['26.10.17~18] 제목"


PLAN = """
META = dict(file='시험', kids={'하늘': (200, 80, 80)}, end_text='안녕…', pola=[('하늘', 'c002', 1.0, .3, .1, .6)])
S = [dict(clip='c001', a=0, b=2, card='시작', bgm='off', caps=[(.2, 1.5, '자막…')]),
     dict(clip='c002', a=0, b=2, wipe=1, fz=.5, fzcap='찰칵', bubs=[(.5, 1.9, '하늘', '안녕', (.5, .5), (.3, .3), (.6, .5))]),
     dict(clip='END', a=0, b=1)]
"""


@pytest.fixture
def filmed(folder, media_factory, monkeypatch):
    """가로 원본(소리 있음)과 세로 원본(소리 없음)을 분석까지 마친 폴더."""
    with open(config.local_settings_path(), "a", encoding="utf-8") as f:
        f.write('width = 1280\nheight = 720\n[child]\nname = "하늘"\nbirth_date = 2025-03-02\n')
    a = media_factory.make_clip(4, (640, 360), "2026-10-17T03:00:00Z", audio="tone", motion="pan")
    b = media_factory.make_clip(4, (640, 360), "2026-10-18T03:00:00Z", audio=None, motion="static", portrait=True)
    (folder / "a.mp4").write_bytes(Path(a).read_bytes())
    (folder / "b.mp4").write_bytes(Path(b).read_bytes())
    assert cli.main(["stage", "ingest", str(folder)]) == 0
    assert cli.main(["stage", "proxy", str(folder)]) == 0
    (folder / "_jianepd/signals").mkdir(exist_ok=True)
    for c in ("c001", "c002"):
        (folder / f"_jianepd/signals/{c}.json").write_text(json.dumps({"speech_spans": [[1, 2]] if c == "c001" else []}))
    write_plan(folder, PLAN)
    return folder


@pytest.mark.media
def test_event_video_end_to_end(filmed, capsys):
    """분석 → 시트 → 미리보기 → 완성본 → 내보내기. 고치지 않은 구간은 다시 만들지 않고, 완성본은 원본으로 읽히지 않는다."""
    edit, arg = filmed / "_jianepd/event", str(filmed)
    assert cli.main(["event", "preview", arg]) == 1  # prep을 빼먹으면 렌더 전에 알린다
    assert "event prep" in capsys.readouterr().err
    assert cli.main(["event", "prep", arg]) == 0
    assert (edit / "sheets/all_00.jpg").is_file() and (edit / "wav/c001.wav").is_file()
    assert not (edit / "wav/c002.wav").exists()  # 소리 없는 원본
    assert cli.main(["event", "prep", arg, "--grid", "c001:0-2"]) == 0
    assert (edit / "sheets/grid_c001_000.jpg").is_file()
    assert cli.main(["event", "preview", arg]) == 0, capsys.readouterr().err
    info = probe(edit / "pre/final.mp4")
    assert (info.width, info.height, info.has_audio) == (960, 540, True)
    assert abs(info.duration_s - 5.5) < 0.1
    assert cli.main(["event", "sheets", arg, "--segments", "1"]) == 0
    assert (edit / "sheets/p00.jpg").is_file()

    write_plan(filmed, PLAN.replace("찰칵", "하나 둘"))
    capsys.readouterr()
    assert cli.main(["event", "preview", arg]) == 0
    out = capsys.readouterr().out
    assert "구간 1 c002" in out and "구간 0 c001" not in out and "화면: END" in out

    assert cli.main(["event", "build", arg]) == 0, capsys.readouterr().err
    assert cli.main(["event", "export", arg]) == 0, capsys.readouterr().err
    done, share = filmed / "시험 완성본.mp4", filmed / "시험 공유용 완성본.mp4"
    assert probe(done).width == 1280 and probe(share).width == 1920
    assert [p.name for p in list_sources(filmed)] == ["a.mp4", "b.mp4"]
    # 세로 원본은 눌리지 않고 흐린 배경 위에 놓인다: 미리보기와 완성본의 같은 순간이 비슷하다
    shots = []
    for n, video in enumerate((edit / "pre/video.mp4", edit / "full/video.mp4")):
        shot = filmed / f"_jianepd/shot{n}.png"
        run_ffmpeg(["-v", "error", "-ss", "2.45", "-i", str(video), "-frames:v", "1", "-vf", "scale=96:54", str(shot)])
        shots.append(list(Image.open(shot).convert("L").tobytes()))
    assert sum(abs(x - y) for x, y in zip(*shots)) / len(shots[0]) < 6

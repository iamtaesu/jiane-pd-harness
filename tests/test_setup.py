"""`jiane-pd setup apply`: 첫 설치, 바꾼 값만 저장, 틀린 답 알려 주기."""

from __future__ import annotations

import datetime as dt
import json
import tomllib
from pathlib import Path

import pytest

from conftest import FIXTURES_DIR
from jianepd import cli, config, profile, settings_io, setup_cmd

# 설계의 예와 같은 가상 값.
FULL_ANSWERS = {
    "agent": "claude",
    "child": {"name": "하늘", "birth_date": "2025-03-02", "nicknames": ["늘이"]},
    "people_groups": ["friends", "family", "others"],
    "people": [
        {"group": "friends", "name": "도토리", "title": ""},
        {"group": "friends", "name": "마루", "title": "형"},
        {"group": "family", "name": "솔", "title": "이모"},
        {"group": "others", "name": "바다", "title": "선생님"},
    ],
    "captions": "full",
    "bgm": True,
    "transit_speedup": True,
    "max_take_s": 45,
    "length": {"min_minutes": 10, "max_minutes": 15},
    "week_start": "mon",
    "quality": "1080p",
    "work_dir": "~/Movies/jiane-pd",
    "youtube": {"upload": False, "letter_from": "엄마 아빠", "credit": True},
}


def answers_file(tmp_path: Path, answers, name: str = "answers.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
    return path


def run_apply(tmp_path: Path, answers, *flags: str) -> int:
    return cli.main(["setup", "apply", "--answers", str(answers_file(tmp_path, answers)), *flags])


@pytest.fixture
def work(tmp_path, monkeypatch) -> Path:
    """답의 `work_dir`로 쓸 임시 폴더(아직 없음)와 가짜 에이전트 CLI."""
    monkeypatch.setenv("JIANEPD_CLAUDE_BIN", str(FIXTURES_DIR / "fake_claude.py"))
    return tmp_path / "작업 폴더"


@pytest.fixture(autouse=True)
def _no_bundled_music(tmp_path, monkeypatch) -> None:
    """이 저장소 폴더에 기본 음원(`music/`)이 있어도 테스트가 그것을 복사하지 않게 한다(복사는 test_setup_music.py)."""
    monkeypatch.setattr(setup_cmd, "BUNDLED_MUSIC_DIR", tmp_path / "묶음 음원 없음" / "music")


def first_answers(work: Path, **over) -> dict:
    return {**FULL_ANSWERS, "work_dir": str(work), **over}


def test_first_install(no_settings, work, tmp_path, capsys):
    assert run_apply(tmp_path, first_answers(work)) == 0
    out = capsys.readouterr().out
    assert str(no_settings) in out and "만든 폴더" in out
    local = tomllib.loads(no_settings.read_text(encoding="utf-8"))
    assert local == {
        "people_groups": ["friends", "family", "others"],
        "people": FULL_ANSWERS["people"],
        "work_dir": str(work),
        "agent": {"backend": "claude"},
        "child": {"name": "하늘", "birth_date": dt.date(2025, 3, 2), "nicknames": ["늘이"]},
        "captions": {"mode": "full"},
        "sound": {"bgm": True},
        "edit": {"transit_speedup": True, "max_take_s": 45, "max_cut_s": 30, "target_min_s": 600,
                 "target_max_s": 900},
        "week": {"start_day": "mon"},
        "output": {"width": 1920, "height": 1080},
        "publish": {"upload": False, "letter_from": "엄마 아빠", "credit": True},
    }
    # 하네스가 읽는 설정에 그대로 이어진다.
    merged = setup_cmd.merged_settings(local)
    assert profile.child_name(merged) == "하늘" and profile.birth_date(merged) == dt.date(2025, 3, 2)
    assert profile.labels(merged) == ["도토리", "마루 형", "솔 이모", "바다 선생님"]
    assert config.length_settings(merged).max_cut_s == 30
    assert merged["output"]["fps"] == 29.97  # 답에 없는 기본값은 그대로


def test_partial_answers_change_only_given_keys(work, tmp_path):
    # 표본 설정(conftest)이 이미 있는 상태: 주 시작 요일 금요일, 사람 넷.
    path = config.local_settings_path()
    before = settings_io.read(path)
    assert run_apply(tmp_path, {"captions": "point", "youtube": {"upload": True}, "agent": "codex"}) == 0
    after = settings_io.read(path)
    assert after["captions"] == {"mode": "point"}
    assert after["publish"] == {"upload": True}  # letter_from은 답에 없어 적지 않는다(기본값을 쓴다)
    assert after["agent"] == {"backend": "codex"}
    for key in ("child", "people", "people_groups", "week", "timezone"):
        assert after[key] == before[key]
    assert "edit" not in after and "output" not in after and "work_dir" not in after


def test_unknown_keys_are_kept(no_settings, work, tmp_path):
    no_settings.write_text(
        'my_note = "내가 적은 \\"메모\\""\n'
        "timezone = \"Asia/Seoul\"\n\n"
        "[notify]\ntelegram_chat_id = \"12345\"\n\n"
        "[edit]\ntransit_speed = 8\nmax_take_s = 90\n\n"
        "[whisper.name_fixes]\n\"늘히\" = \"늘이\"\n\n"
        "[custom.deep]\nvalues = [1, 2.5]\nsince = 2026-01-02\n\n"
        "[[people]]\ngroup = \"friends\"\nname = \"마루\"\ntitle = \"형\"\n\n"
        "[[extra_list]]\nname = \"하나\"\n\n[[extra_list]]\nname = \"둘\"\n",
        encoding="utf-8")
    before = settings_io.read(no_settings)
    answers = {k: v for k, v in first_answers(work).items() if k not in ("people", "max_take_s")}
    assert run_apply(tmp_path, answers) == 0
    after = settings_io.read(no_settings)
    for key in ("my_note", "timezone", "notify", "whisper", "custom", "extra_list", "people"):
        assert after[key] == before[key]
    # 같은 표 안에서도 답이 건드리지 않은 키는 그대로다.
    assert after["edit"] == {"transit_speed": 8, "max_take_s": 90, "transit_speedup": True, "target_min_s": 600,
                             "target_max_s": 900}
    assert after["child"]["name"] == "하늘"


def test_all_errors_are_listed_by_item(no_settings, work, tmp_path, capsys):
    assert run_apply(tmp_path, first_answers(work, agent="x", captions="y", week_start="z")) == 2
    lines = [line for line in capsys.readouterr().err.splitlines() if line.startswith("- ")]
    assert [line.split(":")[0] for line in lines] == ["- agent", "- captions", "- week_start"]


def test_broken_existing_settings_exit_2(no_settings, work, tmp_path, capsys):
    no_settings.write_text("이건 = = TOML이 아니다\n", encoding="utf-8")
    assert run_apply(tmp_path, first_answers(work)) == 2
    assert "있던 설정을 읽을 수 없습니다" in capsys.readouterr().err
    assert no_settings.read_text(encoding="utf-8") == "이건 = = TOML이 아니다\n"

"""끝난 주차의 중간 파일 정리(`clean`): 먼저 보여 주고 `--apply`일 때만 지운다. 작은 가짜 파일로."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from jianepd import cleanup, cli
from jianepd.workspace import Workspace


def _week(root: Path, name: str = "90주차", segments: int = 2) -> Workspace:
    ws = Workspace(root / name)
    (ws.render_dir / "tmp" / "dday").mkdir(parents=True)
    for rel, size in {"tmp/stage1_1.mov": 50, "tmp/dday/0.png": 5, "assembled.mov": 30, "assembled.loudnorm.json": 1,
                      "seg_1.mp4": 10, "seg_1.key.json": 1, "seg_1.bubbles.json": 1, "seg_2.mp4": 10,
                      "seg_3.mp4": 7, "seg_3.key.json": 1}.items():
        (ws.render_dir / rel).write_bytes(b"x" * size)
    (ws.input_dir / "원본.mp4").write_bytes(b"x")
    ws.final_video.write_bytes(b"x")
    ws.edl.write_text(json.dumps({"segments": [{}] * segments}), encoding="utf-8")
    ws.mark_done("render")
    return ws


def _files(ws: Workspace) -> set[str]:
    return {p.relative_to(ws.input_dir).as_posix() for p in ws.input_dir.rglob("*") if p.is_file()}


def test_clean_shows_first_and_deletes_only_with_apply(tmp_path, capsys):
    ws = _week(tmp_path)
    before = _files(ws)
    assert cli.main(["clean", str(ws.input_dir)]) == 0
    assert "아직 지우지 않았습니다" in capsys.readouterr().out and _files(ws) == before
    assert cleanup.leftovers(ws).total == 50 + 5 + 30 + 7  # 지금 편집 목록(구간 2개)에 없는 seg_3 포함
    assert cli.main(["clean", str(ws.input_dir), "--apply"]) == 0
    assert _files(ws) == {"원본.mp4", "90주차 완성본.mp4", "_jianepd/edl.json", "_jianepd/state.json",
                          "_jianepd/render/assembled.loudnorm.json", "_jianepd/render/seg_1.mp4",
                          "_jianepd/render/seg_1.key.json", "_jianepd/render/seg_1.bubbles.json", "_jianepd/render/seg_2.mp4"}
    assert cli.main(["clean", str(ws.input_dir)]) == 0 and "없습니다" in capsys.readouterr().out
    assert cli.main(["clean", str(ws.input_dir), "--all", "--apply"]) == 0
    left = _files(ws)
    assert not any(f.endswith("seg_1.mp4") or f.endswith("seg_2.mp4") for f in left)
    assert "_jianepd/render/seg_1.bubbles.json" in left and "90주차 완성본.mp4" in left and "원본.mp4" in left


def test_clean_refuses_running_and_unfinished(tmp_path, capsys):
    ws = _week(tmp_path)
    before = _files(ws)
    ws.update_state(status="running", pid=os.getpid())
    assert cli.main(["clean", str(ws.input_dir), "--apply"]) == 1 and "만드는 중" in capsys.readouterr().err
    ws.update_state(status="done")
    found = cleanup.leftovers(ws)
    ws.clear_stage("render")  # 자막을 고친 뒤 아직 다시 만들지 않음
    with pytest.raises(cleanup.CleanError):
        cleanup.remove(ws, found)
    ws.mark_done("render")
    ws.final_video.unlink()
    assert cli.main(["clean", str(ws.input_dir), "--apply"]) == 1 and "완성본이 없어" in capsys.readouterr().err
    assert _files(ws) == before - {"90주차 완성본.mp4"}

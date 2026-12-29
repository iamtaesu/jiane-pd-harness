"""입력 폴더 안의 작업 폴더(`_jianepd`) 경로와 `state.json`.

모든 중간·결과 파일은 입력 폴더의 `_jianepd\\` 아래에 둔다. `state.json`에는 단계별
완료 여부와 입력 해시를 적어, 다시 실행하면 끝난 단계를 건너뛸 수 있게 한다.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WORK_DIR_NAME = "_jianepd"

# 단계 순서.
STAGES: tuple[str, ...] = (
    "ingest",
    "proxy",
    "signals",
    "sensitive",
    "preview",
    "plan",
    "story",
    "edit",
    "sound",
    "render",
    "qa",
    "publish",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# 완성본 파일 이름 꼬리: `<주차 폴더>/<폴더 이름> 완성본.mp4`. ingest는 이 꼬리의 영상을 원본으로 읽지 않는다.
FINAL_SUFFIX = " 완성본"


_STATE_LOCK = threading.Lock()


class Workspace:
    """입력 폴더 하나의 작업 폴더."""

    def __init__(self, input_dir: str | os.PathLike[str]):
        self.input_dir = Path(input_dir).resolve()
        self.root = self.input_dir / WORK_DIR_NAME

    # ---- 경로 ----
    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

    @property
    def proxy_dir(self) -> Path:
        return self.root / "proxy"

    @property
    def frames_dir(self) -> Path:
        return self.root / "frames"

    @property
    def sheets_dir(self) -> Path:
        return self.root / "sheets"

    @property
    def signals_dir(self) -> Path:
        return self.root / "signals"

    @property
    def sensitive_dir(self) -> Path:
        return self.root / "sensitive"

    @property
    def scenes(self) -> Path:
        return self.root / "scenes.json"

    @property
    def plan(self) -> Path:
        return self.root / "plan.json"

    @property
    def story(self) -> Path:
        return self.root / "story.json"

    @property
    def edl(self) -> Path:
        return self.root / "edl.json"

    @property
    def audio_plan(self) -> Path:
        return self.root / "audio_plan.json"

    @property
    def render_dir(self) -> Path:
        return self.root / "render"

    @property
    def final_video(self) -> Path:
        """완성본. 찾기 쉽게 작업 폴더가 아니라 주차 폴더 바로 아래에 둔다."""
        return self.input_dir / f"{self.input_dir.name}{FINAL_SUFFIX}.mp4"

    @property
    def subs(self) -> Path:
        return self.render_dir / "subs.ass"

    @property
    def qa(self) -> Path:
        return self.root / "qa.json"

    @property
    def thumbnail(self) -> Path:
        return self.root / "thumbnail.jpg"

    @property
    def upload(self) -> Path:
        return self.root / "upload.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    def proxy(self, clip: str) -> Path:
        return self.proxy_dir / f"{clip}.mp4"

    def frames(self, clip: str) -> Path:
        return self.frames_dir / clip

    def signals(self, clip: str) -> Path:
        return self.signals_dir / f"{clip}.json"

    def sensitive(self, clip: str) -> Path:
        return self.sensitive_dir / f"{clip}.json"

    def segment(self, n: int) -> Path:
        return self.render_dir / f"seg_{n}.mp4"

    def ensure(self) -> Path:
        """작업 폴더를 만든다."""
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    # ---- state.json ----
    def load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"stages": {}}
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        data.setdefault("stages", {})
        return data

    def save_state(self, state: dict[str, Any]) -> None:
        self.ensure()
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def update_state(self, **fields: Any) -> dict[str, Any]:
        """state.json의 최상위 항목(현재 단계 등)을 고친다."""
        with _STATE_LOCK:  # 동시에 부른 프리뷰어들이 함께 한도 대기를 적을 수 있다
            state = self.load_state()
            state.update(fields)
            self.save_state(state)
            return state

    def mark_done(self, stage: str, input_hash: str | None = None) -> None:
        state = self.load_state()
        state["stages"][stage] = {"done": True, "input_hash": input_hash, "finished_at": _now_iso()}
        self.save_state(state)

    def clear_stage(self, stage: str) -> None:
        state = self.load_state()
        if state["stages"].pop(stage, None) is not None:
            self.save_state(state)

    def is_done(self, stage: str, input_hash: str | None = None) -> bool:
        """단계가 끝났는지. `input_hash`를 주면 기록된 해시와 같을 때만 끝난 것으로 본다."""
        entry = self.load_state()["stages"].get(stage)
        if not entry or not entry.get("done"):
            return False
        if input_hash is not None and entry.get("input_hash") != input_hash:
            return False
        return True

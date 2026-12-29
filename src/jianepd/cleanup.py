"""끝난 주차의 렌더 중간 파일 정리(`clean`)와 새로 만들기 전 용량 안내.

- 지우는 것: `_jianepd/render`의 묶음 파일(`tmp/`), 최종 합치기 파일(`assembled.mov`, 예전 판은 `.mp4`), 지금 편집 목록에 없는 구간 파일.
  `everything`이면 남은 구간 파일도 지운다. 모두 다음 렌더가 다시 만드는 파일이다.
- 남기는 것: 원본, 완성본, 편집 목록·장면 판정·받아쓰기·업로드 기록, 구간 옆의 작은 기록(`seg_N.bubbles.json`,
  `assembled.loudnorm.json`: 검수가 읽는다).
- 만드는 중이거나 완성본이 없거나 렌더가 끝나지 않은 주차는 지우지 않는다.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import launcher, render
from .workspace import WORK_DIR_NAME, Workspace

LOW_DISK_GB = 100.0  # 남은 용량이 이보다 적으면 start가 알린다(한 주의 원본·중간 파일·완성본이 수십 GB)
SUGGEST_MIN_GB = 1.0  # 이만큼도 줄지 않는 주차는 정리를 권하지 않는다


class CleanError(RuntimeError):
    """정리할 수 없는 주차(만드는 중, 완성 전 등)."""


@dataclass
class Leftovers:
    """정리하면 지울 것과 크기(바이트)."""
    items: list[tuple[str, list[Path], int]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(size for _, _, size in self.items)


def _size(path: Path) -> int:
    if path.is_dir() and not path.is_symlink():
        return sum(f.lstat().st_size for f in path.rglob("*") if not f.is_dir())
    return path.lstat().st_size


def gb(size: float) -> str:
    return f"{size / 1e9:.1f}GB"


def blocked(ws: Workspace) -> str | None:
    """지금 정리하면 안 되는 까닭(없으면 None)."""
    state = launcher.read_state(ws)
    if launcher.is_running(state):
        return "지금 이 영상을 만드는 중이라 정리할 수 없습니다"
    if not ws.final_video.is_file():
        return f"완성본이 없어 정리하지 않습니다({ws.final_video.name})"
    if not ((state.get("stages") or {}).get("render") or {}).get("done"):
        return "고친 것이 아직 완성본에 들어가지 않아(렌더가 끝나지 않음) 정리하지 않습니다"
    return None


def leftovers(ws: Workspace, everything: bool = False) -> Leftovers:
    """정리하면 지울 파일 묶음. 파일은 지우지 않는다."""
    out = Leftovers()

    def add(label: str, paths: list[Path]) -> None:
        found = [p for p in paths if p.exists()]
        size = sum(_size(p) for p in found)
        if size:
            out.items.append((label, found, size))

    add("묶음 파일", [ws.render_dir / "tmp"])
    add("최종 합치기 파일", [ws.render_dir / "assembled.mov", ws.render_dir / "assembled.mp4"])
    segments = {p for p in ws.render_dir.glob("seg_*.mp4") if p.stem[4:].isdigit()}
    count = len(json.loads(ws.edl.read_text(encoding="utf-8")).get("segments") or []) if ws.edl.is_file() else 0
    used = {p for p in segments if int(p.stem[4:]) <= count} if count else segments
    add("쓰지 않는 구간 파일", sorted(segments - used))
    if everything:
        add("구간 파일", sorted(used))
    return out


def remove(ws: Workspace, found: Leftovers) -> int:
    """`leftovers`가 찾은 것을 지우고 지운 바이트 수를 돌려준다. 만드는 중이거나 완성 전이면 `CleanError`."""
    why = blocked(ws)
    if why:
        raise CleanError(why)
    freed = 0
    for _, paths, size in found.items:
        for p in paths:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                render.drop_key(p)
                p.unlink()
        freed += size
    return freed


def other_weeks(folder: str | os.PathLike[str]) -> list[tuple[Path, int]]:
    """같은 작업 폴더에서 정리할 수 있는 다른 주차와 줄어드는 바이트(큰 것부터)."""
    here = Path(folder).resolve()
    out = []
    for p in here.parent.iterdir():
        if p == here or not (p / WORK_DIR_NAME / "render").is_dir():
            continue
        ws = Workspace(p)
        size = leftovers(ws).total
        if size >= SUGGEST_MIN_GB * 1e9 and blocked(ws) is None:
            out.append((p, size))
    return sorted(out, key=lambda x: -x[1])


def disk_notice(folder: str | os.PathLike[str]) -> str | None:
    """남은 용량이 `LOW_DISK_GB`보다 적으면 정리할 주차까지 알려 주는 글, 넉넉하면 None. 막지는 않는다."""
    try:
        free = shutil.disk_usage(folder).free
        if free >= LOW_DISK_GB * 1e9:
            return None
        weeks = other_weeks(folder)
    except (OSError, ValueError):
        return None
    lines = [f"경고: 남은 용량이 {gb(free)}입니다. 한 주를 만드는 데 많게는 90GB쯤 들어 도중에 멈출 수 있습니다."]
    lines += [f'  정리하면 {gb(size)} 줄어듦: jiane-pd clean "{p}" --apply' for p, size in weeks]
    return "\n".join(lines)

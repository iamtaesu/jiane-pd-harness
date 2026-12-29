"""그래픽(하드웨어) HEVC 인코더 자동 탐지.

설정 `output.codec = "auto"`일 때 이 기기에서 쓸 인코더를 고른다.
- 후보: Windows `hevc_nvenc` → `hevc_qsv` → `hevc_amf`, Mac `hevc_videotoolbox`, 그 밖 `hevc_nvenc` → `hevc_qsv`.
  마지막은 늘 소프트웨어 `libx265`다(시험하지 않는다. 앞 후보가 모두 실패하면 이것을 쓴다).
- 후보마다 짧은 시험 인코딩(`trial_encode`)을 해 처음 성공한 것을 고른다.
- 결과는 설정 폴더(`config.app_dir()`)의 `encoder.json`에 ffmpeg 경로·OS와 함께 저장해 다음 실행에 쓴다
  (`resolve`). ffmpeg 경로나 OS가 달라지면 다시 탐지한다. `doctor`는 늘 다시 탐지한다(`refresh=True`).
- `output.codec`에 인코더 이름을 직접 적으면 이 모듈을 부르지 않는다(`config.resolve_platform`).

시험 인코딩 함수(`probe`)는 바꿔 끼울 수 있다(테스트는 가짜를 쓴다).
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

SOFTWARE = "libx265"
PLATFORM_CANDIDATES: dict[str, tuple[str, ...]] = {
    "win32": ("hevc_nvenc", "hevc_qsv", "hevc_amf"),
    "darwin": ("hevc_videotoolbox",),
}
OTHER_CANDIDATES: tuple[str, ...] = ("hevc_nvenc", "hevc_qsv")
STORE_NAME = "encoder.json"
TRIAL_TIMEOUT_S = 60

# 시험 인코딩 함수: (ffmpeg 경로, 인코더 이름) → 실패 이유(성공이면 None)
Probe = Callable[[str, str], "str | None"]

# 이 프로세스에서 이미 정한 결과((ffmpeg 경로, OS) → Detection). 설정을 읽을 때마다 파일을 다시 읽지 않는다.
_MEMO: dict[tuple[str, str], "Detection"] = {}


@dataclass
class Detection:
    """탐지 결과. `tried`는 시험한 후보와 실패 이유(성공은 None)를 시험한 차례로 담는다."""

    codec: str
    tried: list[tuple[str, str | None]] = field(default_factory=list)
    ffmpeg: str = ""
    platform: str = ""
    saved: bool = False  # 저장된 결과를 다시 쓴 것인가(이번에 시험하지 않음)

    @property
    def hardware(self) -> bool:
        return self.codec != SOFTWARE

    def summary(self) -> str:
        """doctor에 보여 줄 한 줄: 시도한 후보와 고른 것."""
        tried = ", ".join(f"{name} {'성공' if err is None else '실패'}" for name, err in self.tried) or "없음"
        note = "" if self.hardware else "(그래픽 인코더 없음, 느림)"
        return f"시도: {tried} → 선택: {self.codec}{note}"


def candidates(platform: str | None = None) -> tuple[str, ...]:
    """이 OS에서 차례로 볼 인코더. 마지막은 늘 `libx265`."""
    return (*PLATFORM_CANDIDATES.get(platform or sys.platform, OTHER_CANDIDATES), SOFTWARE)


def trial_encode(ffmpeg: str, codec: str) -> str | None:
    """`codec`으로 0.2초짜리 검은 화면을 인코딩해 본다. 성공이면 None, 실패면 이유 한 줄."""
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2:r=30",
        "-c:v", codec, "-pix_fmt", "yuv420p", "-f", "null", "-",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=TRIAL_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"실행 실패: {e}"
    if r.returncode == 0:
        return None
    return (r.stderr.strip().splitlines() or ["알 수 없는 오류"])[-1][:120]


def detect(ffmpeg: str | None, platform: str | None = None, *, probe: Probe | None = None) -> Detection:
    """후보를 차례로 시험해 처음 성공한 것을 고른다. 모두 실패하거나 ffmpeg가 없으면 `libx265`."""
    plat = platform or sys.platform
    result = Detection(codec=SOFTWARE, ffmpeg=ffmpeg or "", platform=plat)
    if not ffmpeg:
        return result
    probe = probe or trial_encode
    for name in candidates(plat)[:-1]:
        error = probe(ffmpeg, name)
        result.tried.append((name, error))
        if error is None:
            result.codec = name
            break
    return result


def store_path() -> Path | None:
    """탐지 결과 파일(설정 폴더의 `encoder.json`). 설정 폴더를 정할 수 없으면 None."""
    from .config import app_dir

    base = app_dir()
    return base / STORE_NAME if base else None


def load_saved(ffmpeg: str, platform: str | None = None, path: Path | None = None) -> Detection | None:
    """저장된 결과. 파일이 없거나 깨졌거나, ffmpeg 경로·OS가 다르거나, 모르는 인코더면 None."""
    plat = platform or sys.platform
    path = path if path is not None else store_path()
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("ffmpeg") != ffmpeg or data.get("platform") != plat:
        return None
    codec = data.get("codec")
    if codec not in candidates(plat):
        return None
    tried = [(str(t.get("name")), t.get("error")) for t in data.get("tried") or [] if isinstance(t, dict)]
    return Detection(codec=codec, tried=tried, ffmpeg=ffmpeg, platform=plat, saved=True)


def save(result: Detection, path: Path | None = None) -> Path | None:
    """탐지 결과를 저장한다. 쓸 수 없으면 조용히 넘어간다(다음 실행에 다시 탐지할 뿐이다)."""
    path = path if path is not None else store_path()
    if path is None:
        return None
    data = {"codec": result.codec, "ffmpeg": result.ffmpeg, "platform": result.platform,
            "tried": [{"name": name, "error": error} for name, error in result.tried]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return None
    return path


def resolve(ffmpeg: str | None, platform: str | None = None, *, probe: Probe | None = None,
            refresh: bool = False) -> Detection:
    """`auto`일 때 쓸 인코더: 저장된 결과가 있으면 그것, 없으면 탐지해 저장한다.

    `refresh=True`(doctor)면 저장된 결과를 보지 않고 다시 탐지해 덮어쓴다.
    ffmpeg가 없으면 시험할 수 없으므로 `libx265`를 돌려주고 저장하지 않는다."""
    plat = platform or sys.platform
    if not ffmpeg:
        return detect(None, plat)
    key = (ffmpeg, plat)
    if not refresh:
        found = _MEMO.get(key) or load_saved(ffmpeg, plat)
        if found is not None:
            _MEMO[key] = found
            return found
    result = detect(ffmpeg, plat, probe=probe)
    save(result)
    _MEMO[key] = result
    return result

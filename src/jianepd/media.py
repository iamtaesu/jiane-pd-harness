"""ffmpeg·ffprobe 공통 호출과 영상 정보 읽기.

모든 모듈은 ffmpeg/ffprobe를 직접 부르지 않고 이 모듈의 `run_ffmpeg`·`run_ffprobe`·`probe`를 쓴다.
실패하면 표준 오류의 끝부분을 담은 `MediaError`를 던진다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

from .config import find_tool

STDERR_TAIL_CHARS = 2000


# ffmpeg 식 해석기는 중첩 깊이에 한도가 있어 `a+b+c+…`를 한 줄로 늘어놓으면 항이 약 98개를 넘을 때
# "Cannot allocate memory"로 필터를 열지 못한다(긴 영상의 BGM 덕킹 식). 균형 잡힌 괄호로 묶으면
# 깊이가 log로 줄어 3000항도 통과한다. 이만큼 이하는 읽기 쉽게 한 줄로 둔다.
FLAT_SUM_TERMS = 32


def sum_expr(terms: Sequence[str]) -> str:
    """ffmpeg 식 항들의 합. 항이 많으면 둘로 나눠 괄호로 묶기를 되풀이해 해석기 깊이 한도를 넘지 않게 한다."""
    terms = [str(t) for t in terms]
    if not terms:
        return "0"
    if len(terms) <= FLAT_SUM_TERMS:
        return "+".join(terms)
    mid = len(terms) // 2
    return f"({sum_expr(terms[:mid])})+({sum_expr(terms[mid:])})"


class MediaError(RuntimeError):
    """ffmpeg/ffprobe 실행 실패. `stderr_tail`에 표준 오류 끝부분이 있다."""

    def __init__(self, message: str, *, cmd: Sequence[str] = (), returncode: int | None = None, stderr_tail: str = ""):
        self.cmd = list(cmd)
        self.returncode = returncode
        self.stderr_tail = stderr_tail
        full = message
        if stderr_tail:
            full = f"{message}\n--- stderr (끝부분) ---\n{stderr_tail}"
        super().__init__(full)


def _tail(text: str | None, limit: int = STDERR_TAIL_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "…" + text[-limit:]


@lru_cache(maxsize=None)
def tool_path(name: str) -> str:
    """ffmpeg/ffprobe 실행 파일 경로. 못 찾으면 MediaError."""
    p = find_tool(name)
    if not p:
        raise MediaError(f"{name}를 찾지 못했습니다(설정 tools.{name}나 PATH 확인. `jiane-pd doctor`가 설치 방법을 알려 줍니다)")
    return p


def _run(name: str, args: Sequence[str], timeout: float | None) -> subprocess.CompletedProcess[str]:
    cmd = [tool_path(name), *[str(a) for a in args]]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as e:
        err = e.stderr.decode("utf-8", "replace") if isinstance(e.stderr, bytes) else e.stderr
        raise MediaError(f"{name} 제한 시간 {timeout}초 초과", cmd=cmd, stderr_tail=_tail(err)) from e
    except OSError as e:
        raise MediaError(f"{name} 실행 실패: {e}", cmd=cmd) from e
    if r.returncode != 0:
        raise MediaError(
            f"{name} 종료 코드 {r.returncode}", cmd=cmd, returncode=r.returncode, stderr_tail=_tail(r.stderr)
        )
    return r


HW_DECODE_EXTS = (".mp4", ".mov")


def hw_decode(args: Sequence[str], platform: str | None = None) -> list[str]:
    """Mac이면 영상 입력(mp4·mov)마다 하드웨어로 풀게 하는 인자를 넣는다(못 푸는 형식은 ffmpeg가 CPU로 푼다).
    다른 OS에서는 그대로 돌려준다."""
    out = [str(a) for a in args]
    if (platform or sys.platform) != "darwin":
        return out
    for i in range(len(out) - 2, -1, -1):
        if out[i] == "-i" and out[i + 1].lower().endswith(HW_DECODE_EXTS):
            out[i:i] = ["-hwaccel", "videotoolbox"]
    return out


def planar_prefix(path: str | os.PathLike[str], platform: str | None = None) -> str:
    """`hw_decode`가 하드웨어로 푸는 영상이면 필터 맨 앞에 붙일 글(아니면 빈 글). 하드웨어로 푼 화면(nv12·p010)을
    boxblur가 잘못 읽어 세로 원본의 흐린 배경이 초록색으로 깨지므로, 맞춤 필터(`fit`) 앞에서 평면 형식으로 바꾼다."""
    args = ["-i", str(path)]
    return "format=yuv420p|yuv420p10le," if hw_decode(args, platform) != args else ""


def run_ffmpeg(args: Sequence[str], *, timeout: float | None = None, overwrite: bool = True) -> subprocess.CompletedProcess[str]:
    """ffmpeg를 실행한다. 앞에 `-hide_banner -nostdin`(과 `overwrite`면 `-y`)를 붙인다."""
    base = ["-hide_banner", "-nostdin"] + (["-y"] if overwrite else ["-n"])
    return _run("ffmpeg", [*base, *args], timeout)


def grab_bmp(path: str, t: float, *, timeout: float = 120) -> bytes:
    """영상의 `t`초 프레임 한 장을 BMP로 읽는다(Mac은 하드웨어로 풀어 4K에서 OpenCV보다 몇 배 빠르다). 못 읽으면 빈 값."""
    args = hw_decode(["-ss", f"{max(0.0, t):.3f}", "-i", str(path)])
    r = subprocess.run([find_tool("ffmpeg"), "-v", "error", "-nostdin", *args, "-frames:v", "1", "-an", "-c:v", "bmp",
                        "-pix_fmt", "bgr24", "-f", "image2pipe", "-"], capture_output=True, timeout=timeout)
    return r.stdout if r.returncode == 0 else b""


def run_ffprobe(args: Sequence[str], *, timeout: float | None = 120) -> str:
    """ffprobe를 실행하고 표준 출력을 돌려준다."""
    return _run("ffprobe", ["-hide_banner", *args], timeout).stdout


def _parse_rate(text: str | None) -> float:
    if not text or text in ("0/0", "N/A"):
        return 0.0
    try:
        return float(Fraction(text))
    except (ValueError, ZeroDivisionError):
        return 0.0


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


HDR_TRANSFERS = ("smpte2084", "arib-std-b67")  # PQ(HDR10·Dolby Vision), HLG
VFR_TOLERANCE = 0.002 # 평균 프레임 속도와 기준 프레임 속도가 이 비율 넘게 다르면 가변 프레임으로 본다


def stream_rotation(video: Mapping[str, Any] | None) -> int:
    """ffprobe 영상 스트림 dict의 회전 메타데이터: 보여 줄 때 시계 방향으로 돌릴 각도(0·90·180·270).

    표시 행렬(`side_data_list`의 `rotation`, 반시계 방향 각도)을 먼저 보고, 없으면 옛 `rotate` 태그(시계 방향)를 본다.
    90도 단위가 아닌 값은 가장 가까운 90도 단위로 맞춘다. 읽지 못하면 0.
    """
    video = video or {}
    for side in video.get("side_data_list") or []:
        if isinstance(side, Mapping) and side.get("rotation") is not None:
            value = _float(side.get("rotation"))
            if value is not None:
                return int(round(-value / 90.0)) % 4 * 90
    value = _float(_lower_keys(video.get("tags")).get("rotate"))
    if value is not None:
        return int(round(value / 90.0)) % 4 * 90
    return 0


def display_size(video: Mapping[str, Any] | None) -> tuple[int, int]:
    """ffprobe 영상 스트림 dict의 표시 크기(회전을 반영한 가로·세로). 90·270도면 가로와 세로를 바꾼다."""
    video = video or {}
    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    return (h, w) if stream_rotation(video) in (90, 270) else (w, h)


def is_hdr(video: Mapping[str, Any] | None) -> bool:
    """ffprobe 영상 스트림 dict가 HDR인가: 전송 특성(`color_transfer`)이 `smpte2084`나 `arib-std-b67`."""
    return str((video or {}).get("color_transfer") or "").strip().lower() in HDR_TRANSFERS


def is_vfr(video: Mapping[str, Any] | None) -> bool:
    """ffprobe 영상 스트림 dict가 가변 프레임인가: 평균 프레임 속도(`avg_frame_rate`)와 기준 프레임 속도
    (`r_frame_rate`)가 `VFR_TOLERANCE` 비율 넘게 다르다. 둘 중 하나라도 읽지 못하면 False."""
    video = video or {}
    avg, base = _parse_rate(video.get("avg_frame_rate")), _parse_rate(video.get("r_frame_rate"))
    if avg <= 0 or base <= 0:
        return False
    return abs(avg - base) / base > VFR_TOLERANCE


@dataclass
class MediaInfo:
    path: str
    duration_s: float
    width: int
    height: int
    fps: float
    codec: str
    has_audio: bool
    audio_codec: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    tags: dict[str, str] = field(default_factory=dict)  # 형식(format) 태그
    video_tags: dict[str, str] = field(default_factory=dict)  # 첫 영상 스트림 태그
    rotation: int = 0  # 보여 줄 때 시계 방향으로 돌릴 각도(0·90·180·270). `width`·`height`는 돌리기 전 크기다
    color_transfer: str = ""  # 전송 특성(`bt709`, `smpte2084`, `arib-std-b67` …). 없으면 빈 값
    avg_fps: float = 0.0  # 평균 프레임 속도(`avg_frame_rate`). 못 읽으면 0
    base_fps: float = 0.0  # 기준 프레임 속도(`r_frame_rate`). 못 읽으면 0
    hdr: bool = False  # `is_hdr` 결과
    vfr: bool = False  # `is_vfr` 결과

    @property
    def display_width(self) -> int:
        """표시 가로(회전 반영)."""
        return self.height if self.rotation in (90, 270) else self.width

    @property
    def display_height(self) -> int:
        """표시 세로(회전 반영)."""
        return self.width if self.rotation in (90, 270) else self.height

    @property
    def creation_time(self) -> str | None:
        """`creation_time` 원문. 형식 태그 → 영상 스트림 태그 순. 없으면 None."""
        return self.tags.get("creation_time") or self.video_tags.get("creation_time")


def _lower_keys(d: dict[str, Any] | None) -> dict[str, str]:
    return {str(k).lower(): str(v) for k, v in (d or {}).items()}


def probe(path: str | Path) -> MediaInfo:
    """영상 파일의 길이·해상도·fps·코덱·오디오 유무·태그와 회전·전송 특성·평균/기준 프레임 속도를 읽는다.

    영상 스트림이 없으면 MediaError."""
    path = Path(path)
    if not path.is_file():
        raise MediaError(f"파일이 없습니다: {path}")
    out = run_ffprobe(["-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    try:
        data = json.loads(out)
    except json.JSONDecodeError as e:
        raise MediaError(f"ffprobe 출력 해석 실패: {path}", stderr_tail=_tail(out)) from e
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    if video is None:
        raise MediaError(f"영상 스트림이 없습니다: {path}")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = _float(fmt.get("duration")) or _float(video.get("duration")) or 0.0
    fps = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(video.get("r_frame_rate"))
    return MediaInfo(
        path=str(path),
        duration_s=duration,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=fps,
        codec=str(video.get("codec_name") or ""),
        has_audio=audio is not None,
        audio_codec=str(audio.get("codec_name")) if audio else None,
        sample_rate=int(audio["sample_rate"]) if audio and audio.get("sample_rate") else None,
        channels=int(audio["channels"]) if audio and audio.get("channels") else None,
        tags=_lower_keys(fmt.get("tags")),
        video_tags=_lower_keys(video.get("tags")),
        rotation=stream_rotation(video),
        color_transfer=str(video.get("color_transfer") or "").strip().lower(),
        avg_fps=_parse_rate(video.get("avg_frame_rate")),
        base_fps=_parse_rate(video.get("r_frame_rate")),
        hdr=is_hdr(video),
        vfr=is_vfr(video),
    )

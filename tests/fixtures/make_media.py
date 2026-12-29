"""테스트용 합성 영상 생성기(ffmpeg lavfi).

아이가 나오는 실제 원본 대신 쓴다. 화면은 색 막대(static) 또는 옆으로 흐르는 무늬(pan, 카메라 이동 흉내),
소리는 말소리 흉내(speech_like)·백색소음(noise)·무음(silence)·사인파(tone) 중 하나, 그리고 `creation_time` 태그를 넣는다.

폰 원본 흉내: `rotation`(회전 메타데이터, 보여 줄 때 시계 방향으로 돌릴 각도), `portrait`(세로로 찍힌 화면: 가로·세로를
바꿔 만든다), `tags`(형식 태그, 예: `com.apple.quicktime.creationdate`). 확장자는 `out_path`(생성기는 `ext`)로 정한다.

직접 실행도 된다: `python tests/fixtures/make_media.py out.mp4 5 --audio tone --motion pan`
폰 원본: `python tests/fixtures/make_media.py out.mov 5 --rotation 90 --tag com.apple.quicktime.creationdate=2026-11-20T23:30:00+0900`
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Mapping

if __name__ == "__main__":  # 직접 실행할 때 src를 import 경로에 넣는다.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from jianepd.media import run_ffmpeg

AUDIO_KINDS = ("speech_like", "noise", "silence", "tone")
MOTION_KINDS = ("static", "pan")
DEFAULT_SIZE = (640, 360)
SAMPLE_RATE = 48000
ROTATIONS = (0, 90, 180, 270)
MOV_EXTS = (".mp4", ".mov", ".m4v", ".3gp")  # mov 계열 컨테이너(`-movflags`를 받는다)
PAN_SPEED = 0.005  # 프레임당 화면 너비 비율(30fps에서 초당 15%)

# 말소리 흉내: 120~220Hz 사이를 오르내리는 기본음과 배음, 초당 4음절 정도의 진폭 변화,
# 2초 중 0.5초는 쉼(발화 사이 간격).
_SPEECH_EXPR = (
    "(0.5*sin(2*PI*(160+50*sin(2*PI*0.7*t))*t)"
    "+0.25*sin(4*PI*(160+50*sin(2*PI*0.7*t))*t)"
    "+0.12*sin(6*PI*(160+50*sin(2*PI*0.7*t))*t))"
    "*(0.55+0.45*sin(2*PI*4*t))*gt(mod(t\\,2)\\,0.5)"
)


def format_creation_time(value: dt.datetime | str | None) -> str | None:
    """`creation_time` 태그 문자열(UTC, `...Z`). 시간대 없는 datetime은 UTC로 본다. 문자열은 그대로."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    value = value.astimezone(dt.timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def _video_source(seconds: float, size: tuple[int, int], fps: int, motion: str) -> str:
    w, h = size
    if motion == "static":
        return f"smptebars=size={w}x{h}:rate={fps}:duration={seconds}"
    # 한 장짜리 무늬를 만들어 반복하고 scroll로 옆으로 흘린다(화면 전체가 같은 방향으로 이동).
    texture = (
        "r='128+100*sin(X/9)*cos(Y/13)':"
        "g='128+90*sin((X+Y)/17)':"
        "b='128+80*cos(X/23-Y/7)'"
    )
    return (
        f"nullsrc=size={w}x{h}:rate={fps},format=rgb24,geq={texture},"
        f"trim=end_frame=1,loop=loop=-1:size=1:start=0,setpts=N/({fps}*TB),"
        f"scroll=horizontal={PAN_SPEED},trim=duration={seconds},format=yuv420p"
    )


def _audio_source(seconds: float, audio: str) -> str:
    if audio == "tone":
        return f"sine=frequency=440:sample_rate={SAMPLE_RATE}:duration={seconds},volume=0.5"
    if audio == "noise":
        return f"anoisesrc=color=white:amplitude=0.3:sample_rate={SAMPLE_RATE}:duration={seconds}:seed=7"
    if audio == "silence":
        return f"anullsrc=channel_layout=stereo:sample_rate={SAMPLE_RATE},atrim=duration={seconds}"
    return f"aevalsrc=exprs='{_SPEECH_EXPR}':sample_rate={SAMPLE_RATE}:duration={seconds}"


def make_clip(
    out_path: str | Path,
    seconds: float = 3.0,
    size: tuple[int, int] = DEFAULT_SIZE,
    creation_time: dt.datetime | str | None = None,
    audio: str | None = "tone",
    motion: str = "static",
    fps: int = 30,
    rotation: int = 0,
    portrait: bool = False,
    tags: Mapping[str, str] | None = None,
) -> Path:
    """합성 영상 하나를 만든다(H.264 + AAC 48kHz 스테레오). `audio=None`이면 소리 스트림 없음.

    - `rotation`: 회전 메타데이터(0·90·180·270, 보여 줄 때 시계 방향으로 돌릴 각도). 화소는 `size` 그대로 두고
      표시 행렬만 적는다(폰을 세워 찍은 원본처럼 640x360에 90도면 표시 크기가 360x640).
    - `portrait`: 세로 화면. `size`의 가로·세로를 바꿔 화소 자체를 세로로 만든다(회전 메타데이터 없음).
    - `tags`: 형식 태그(이름 → 값). mov 계열(`.mp4 .mov .m4v`)에서는 `com.apple.quicktime.creationdate` 같은
      이름도 그대로 적힌다. 이때 ffprobe는 `creation_time`을 `값;값`처럼 두 번 겹쳐 보여 준다.
    """
    if rotation not in ROTATIONS:
        raise ValueError(f"rotation은 {ROTATIONS} 중 하나: {rotation}")
    if portrait:
        size = (min(size), max(size))
    tags = dict(tags or {})
    if audio is not None and audio not in AUDIO_KINDS:
        raise ValueError(f"audio는 {AUDIO_KINDS} 중 하나: {audio}")
    if motion not in MOTION_KINDS:
        raise ValueError(f"motion은 {MOTION_KINDS} 중 하나: {motion}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    mov = out.suffix.lower() in MOV_EXTS
    args = ["-f", "lavfi", "-i", _video_source(seconds, size, fps, motion)]
    if audio is not None:
        args += ["-f", "lavfi", "-i", _audio_source(seconds, audio)]
    args += ["-map", "0:v:0"]
    if audio is not None:
        args += ["-map", "1:a:0", "-c:a", "aac", "-b:a", "128k", "-ar", str(SAMPLE_RATE), "-ac", "2"]
    args += [
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-r", str(fps),
        "-t", str(seconds), "-map_metadata", "-1",
    ]
    tag = format_creation_time(creation_time)
    if tag:
        args += ["-metadata", f"creation_time={tag}"]
    for key, value in tags.items():
        args += ["-metadata", f"{key}={value}"]
    flags = (["-movflags", "+faststart+use_metadata_tags" if tags else "+faststart"] if mov else [])
    if not rotation:
        run_ffmpeg([*args, *flags, str(out)], timeout=300)
        return out
    # 회전 메타데이터: 먼저 그대로 만들고, 화소를 건드리지 않는 복사로 표시 행렬만 붙인다.
    # `-display_rotation`은 반시계 방향 각도라 부호를 바꿔 준다.
    plain = out.with_name(out.stem + ".plain" + out.suffix)
    run_ffmpeg([*args, *flags, str(plain)], timeout=300)
    try:
        run_ffmpeg(["-display_rotation", str(-rotation), "-i", str(plain), "-map", "0", "-c", "copy",
                    "-map_metadata", "0", *flags, str(out)], timeout=300)
    finally:
        plain.unlink(missing_ok=True)
    return out


class MediaFactory:
    """같은 인자로 다시 부르면 캐시 폴더의 파일을 그대로 돌려주는 생성기."""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def make_clip(
        self,
        seconds: float = 3.0,
        size: tuple[int, int] = DEFAULT_SIZE,
        creation_time: dt.datetime | str | None = None,
        audio: str | None = "tone",
        motion: str = "static",
        fps: int = 30,
        name: str | None = None,
        rotation: int = 0,
        portrait: bool = False,
        tags: Mapping[str, str] | None = None,
        ext: str = ".mp4",
    ) -> Path:
        tag = format_creation_time(creation_time)
        key = json.dumps([seconds, list(size), tag, audio, motion, fps], ensure_ascii=False)
        if rotation or portrait or tags or ext != ".mp4":  # 기본값이면 예전과 같은 캐시 이름
            key += json.dumps([rotation, portrait, sorted((tags or {}).items()), ext], ensure_ascii=False)
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        out = self.cache_dir / f"{name or 'clip'}_{digest}{ext}"
        if not out.is_file():
            tmp = out.with_name(out.stem + ".part" + ext)
            make_clip(tmp, seconds, size, creation_time, audio, motion, fps, rotation, portrait, tags)
            tmp.replace(out)
        return out

    def copy_to(self, src: Path, dest: str | Path) -> Path:
        """캐시 파일을 다른 폴더(예: 입력 폴더)에 복사한다. 테스트가 원본 이름을 정할 때 쓴다."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return dest


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="합성 영상 만들기")
    p.add_argument("out")
    p.add_argument("seconds", type=float)
    p.add_argument("--size", default="640x360")
    p.add_argument("--creation-time")
    p.add_argument("--audio", default="tone", choices=[*AUDIO_KINDS, "none"])
    p.add_argument("--motion", default="static", choices=MOTION_KINDS)
    p.add_argument("--rotation", type=int, default=0, choices=ROTATIONS, help="회전 메타데이터(시계 방향 각도)")
    p.add_argument("--portrait", action="store_true", help="세로 화면(가로·세로를 바꿔 만든다)")
    p.add_argument("--tag", action="append", default=[], metavar="이름=값",
                   help="형식 태그. 여러 번 쓸 수 있다(예: com.apple.quicktime.creationdate=2026-11-20T23:30:00+0900)")
    a = p.parse_args()
    w, h = (int(x) for x in a.size.lower().split("x"))
    extra = dict(t.split("=", 1) for t in a.tag)
    make_clip(a.out, a.seconds, (w, h), a.creation_time, None if a.audio == "none" else a.audio, a.motion,
              rotation=a.rotation, portrait=a.portrait, tags=extra)

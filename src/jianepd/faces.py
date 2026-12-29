"""얼굴 기준 사진: 아이의 아빠·엄마를 알아볼 때 쓰는 사진의 목록과 지문.

사진은 사용자가 기기의 설정 폴더(`config.app_dir()`) 아래 `faces/아빠/`, `faces/엄마/`에 넣는다. 저장소에는 두지 않는다.
폴더가 없거나 비면 사진이 없는 것이다. 사진이 있는 부모만 판정하며, 자막·말풍선에 부모를 맞게 쓰는 데에만 쓴다.
프리뷰어에게는 사진을 낱장으로 주지 않고 부모별 한 줄로 붙인 모음 한 장(`reference_board`)을 준다. 모음 그림은 작업
폴더에 두므로 Claude와 Codex 모두 작업 폴더만 열면 볼 수 있다.
"""

from __future__ import annotations

import hashlib
import os
import unicodedata
from pathlib import Path
from typing import Mapping, Sequence

from PIL import Image, ImageOps

from . import proxy
from .config import app_dir

FOLDER_NAME = "faces"
PARENTS = ("아빠", "엄마")
PHOTO_SUFFIXES = (".jpg", ".jpeg", ".png")
MAX_PHOTOS = 8  # 부모마다 쓰는 사진 수(이름순 앞에서부터)
BOARD_CELL = 240  # 모음 그림의 사진 칸(정사각형 한 변, 얼굴을 알아볼 수 있게 240px 이상)


class FacesError(RuntimeError):
    """기준 사진을 읽을 수 없다."""


def _is_photo(path: Path) -> bool:
    # 점으로 시작하는 파일은 맥이 만드는 부속 파일(`._a.jpg`)이라 사진이 아니다
    return path.suffix.lower() in PHOTO_SUFFIXES and not path.name.startswith(".") and path.is_file()


def faces_dir() -> Path | None:
    """기준 사진 폴더(부를 때마다 지금 설정 폴더에서 찾는다). 설정 폴더를 정할 수 없으면 None."""
    base = app_dir()
    return base / FOLDER_NAME if base is not None else None


def _nfc(name: str) -> str:
    # 한글 이름의 자모 표기(NFC·NFD)는 기기나 옮긴 방법에 따라 다르다
    return unicodedata.normalize("NFC", name)


def reference_photos(root: str | os.PathLike[str] | None = None,
                     limit: int | None = MAX_PHOTOS) -> dict[str, list[Path]]:
    """부모 → 기준 사진(이름순 앞 `limit`장, None이면 모두). 폴더가 없으면 빈 목록. `root`를 안 주면 `faces_dir()`."""
    base = Path(root) if root is not None else faces_dir()
    folders = [d for d in base.iterdir() if d.is_dir()] if base is not None and base.is_dir() else []
    out: dict[str, list[Path]] = {}
    for parent in PARENTS:
        photos = [p for d in folders if _nfc(d.name) == parent for p in d.iterdir() if _is_photo(p)]
        photos.sort(key=lambda p: _nfc(p.name))
        out[parent] = photos[:limit]
    return out


def make_folders() -> list[Path]:
    """부모마다 사진을 넣을 폴더를 만들고 새로 만든 것만 돌려준다. 있던 폴더(이름은 NFC로 비교)는 그대로 둔다.
    설정 폴더를 정할 수 없으면 아무것도 만들지 않는다. 만들지 못하면 OSError."""
    base = faces_dir()
    if base is None:
        return []
    base.mkdir(parents=True, exist_ok=True)
    existing = {_nfc(d.name) for d in base.iterdir() if d.is_dir()}
    created = [base / parent for parent in PARENTS if parent not in existing]
    for folder in created:
        folder.mkdir()
    return created


def parents_with_photos(photos: Mapping[str, Sequence[Path]] | None = None) -> list[str]:
    """기준 사진이 있는 부모(`PARENTS` 순서). 이 부모만 판정하고 호칭 규칙을 적용한다. `photos`를 안 주면 지금 사진."""
    photos = reference_photos() if photos is None else photos
    return [who for who in PARENTS if photos.get(who)]


def fingerprint(photos: Mapping[str, Sequence[Path]]) -> str:
    """`reference_photos` 결과의 지문(누구의 사진인지와 파일 내용, 16자). 사진이 없으면 빈 문자열."""
    if not any(photos.values()):
        return ""
    h = hashlib.sha256()
    for parent in sorted(photos):
        for path in photos[parent]:
            h.update(f"{parent}\0".encode("utf-8"))
            h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()[:16]


def board_path(out_dir: str | os.PathLike[str], photos: Mapping[str, Sequence[Path]]) -> Path:
    """모음 그림 경로 `<out_dir>/faces_<지문>.jpg`."""
    return Path(out_dir) / f"faces_{fingerprint(photos)}.jpg"


def reference_board(photos: Mapping[str, Sequence[Path]], out_dir: str | os.PathLike[str]) -> Path | None:
    """기준 사진을 부모별 한 줄(`PARENTS` 순서, 사진이 있는 부모만)로 붙이고 칸마다 아래에 "아빠"·"엄마"
    라벨을 단 모음 한 장을 만든다. 지문이 이름에 들어가므로 이미 있으면 다시 만들지 않는다. 사진이 없으면 None.

    사진은 비율을 지켜 `BOARD_CELL` 정사각형 칸에 넣고 남는 곳은 검게 둔다(잘라 내면 얼굴이 빠질 수 있다).
    읽을 수 없는 사진이 있으면 FacesError. 사진이 바뀌거나 없어지면 예전 모음 그림은 지운다(뺀 얼굴 사진이 남지 않게).
    라벨은 접촉 시트와 같은 글꼴·그리기(`proxy._draw_label`)를 쓴다."""
    rows = [(who, list(photos.get(who) or [])) for who in PARENTS if photos.get(who)]
    out = board_path(out_dir, photos)
    for old in Path(out_dir).glob("faces_*.jpg"):
        if not rows or old.name != out.name:
            old.unlink(missing_ok=True)
    if not rows:
        return None
    if out.is_file():
        return out
    font = proxy._font()
    cell = BOARD_CELL
    board = Image.new("RGB", (cell * max(len(files) for _, files in rows), cell * len(rows)), (0, 0, 0))
    for r, (who, files) in enumerate(rows):
        for c, path in enumerate(files):
            try:
                with Image.open(path) as im:
                    tile = ImageOps.pad(ImageOps.exif_transpose(im).convert("RGB"), (cell, cell),
                                        Image.Resampling.BILINEAR, color=(0, 0, 0))
            except (OSError, ValueError, SyntaxError) as e:  # 이름만 바꾼 HEIC, 깨진 파일 등
                raise FacesError(f"부모 사진을 읽을 수 없습니다. JPG나 PNG로 다시 저장하거나 빼 주세요: {path}") from e
            proxy._draw_label(tile, who, font, "bottom")
            board.paste(tile, (c * cell, r * cell))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.jpg")
    board.save(tmp, "JPEG", quality=90)
    os.replace(tmp, out)
    return out

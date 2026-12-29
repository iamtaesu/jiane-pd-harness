"""완성본을 유튜브에 비공개로 올린다. 사용자가 올려 달라고 했을 때만 쓴다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import rules, youtube
from ..stages.publish import build_description
from ..stages.sound import scan_library
from ..workspace import FINAL_SUFFIX
from .plan import EventError, EventFolder, nfc, plan_key, same_key


def credits(w: EventFolder, segs: list[dict[str, Any]]) -> list[str]:
    """편집표가 쓴 곡의 크레딧 글(곡 옆의 `.credit.txt`). 같은 글은 한 번만."""
    found = {nfc(rel.split("/", 1)[1]): text for rel, text in scan_library(w.settings.get("library_dir"))["credits"].items()}
    used = [nfc(g["bgm"]) for g in segs if g.get("bgm", "off") != "off"]
    return list(dict.fromkeys(found[f] for f in used if found.get(f)))


def run(w: EventFolder, title: str, desc: str = "", again: bool = False, uploader: Any = None) -> str:
    """올리고 링크를 돌려준다. 이미 올렸으면 `again`일 때만 새로 올리고, 이전 영상은 기록의 `superseded`에 남긴다."""
    title = youtube.clean_title(title)
    meta, segs = w.plan()
    video: Path = w.dir / f"{meta['file']}{FINAL_SUFFIX}.mp4"
    record = w.edit / "upload.json"
    if not video.is_file():
        raise EventError(f'올릴 완성본이 없습니다: {video}. 먼저 `uv run jiane-pd event export "{w.dir}"`를 실행하세요')
    if not same_key(w.export_key, plan_key(meta, segs)):
        raise EventError("완성본이 지금 편집표로 만든 것이 아니라 올리지 않았습니다. "
                         f'`uv run jiane-pd event build "{w.dir}"`와 `uv run jiane-pd event export "{w.dir}"`를 차례로 실행하세요')
    old = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else None
    if old and not again:
        raise EventError(f"이미 올렸습니다: {old['url']}(새로 올리려면 --again)")
    text = build_description(desc, [], credits(w, segs), rules.credit_line(w.settings))
    if uploader is None:
        uploader = youtube.YouTubeUploader(**youtube.publish_options(w.settings))
        uploader.check_credentials()
        print("채널:", youtube.channel_title(), flush=True)
    vid = uploader.upload(video, title=title, description=text,
                          on_progress=lambda q: print(f"{q * 100:.0f}%", end=" ", flush=True))
    url = youtube.video_url(vid)
    before = [*old.pop("superseded", []), old] if old else []  # 다시 올렸으면 직접 지울 이전 영상
    done = {"video_id": vid, "url": url, "title": title, **({"superseded": before} if before else {})}
    record.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    print("\n비공개로 올렸습니다:", url)
    if before:
        print("유튜브에서 직접 지울 이전 영상:", ", ".join(v["url"] for v in before))
    still = w.edit / "title.jpg"
    try:
        if still.is_file():
            uploader.set_thumbnail(vid, still)
    except Exception as e:  # 썸네일 실패는 업로드 실패가 아니다
        print("썸네일을 넣지 못했습니다:", e)
    return url

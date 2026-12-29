"""공통 pytest fixture."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(FIXTURES_DIR) not in sys.path:
    sys.path.insert(0, str(FIXTURES_DIR))

from make_media import MediaFactory  # noqa: E402


# 표본 프로필(가상 값). 모든 테스트의 사용자 설정이다. 출생일에 기대는 기대값(D+N·주차·개월)은 이 날짜로 계산한다.
SAMPLE_CHILD_NAME = "하늘"
SAMPLE_BIRTH = "2025-03-02"
# 주 시작 요일은 금요일로 적어 둔다(기본값은 월요일). 주차·제목·날짜 범위 기대값이 금요일 시작 주로 계산돼 있다.
SAMPLE_SETTINGS_TOML = f"""\
people_groups = ["friends", "family", "others"]
timezone = "Asia/Seoul"

[child]
name = "{SAMPLE_CHILD_NAME}"
birth_date = {SAMPLE_BIRTH}
nicknames = ["늘이"]

[[people]]
group = "friends"
name = "도토리"
title = ""

[[people]]
group = "friends"
name = "마루"
title = "형"

[[people]]
group = "family"
name = "솔"
title = "이모"

[[people]]
group = "others"
name = "바다"
title = "선생님"

[week]
start_day = "fri"
"""


@pytest.fixture(autouse=True)
def _isolate_user_settings(monkeypatch, tmp_path_factory):
    """사용자 폴더의 실제 설정·유튜브 토큰·텔레그램 설정을 읽지 않게 하고, 표본 프로필이 든 사용자 설정을 준다.

    - `JIANEPD_SETTINGS`: 표본 프로필(`SAMPLE_SETTINGS_TOML`)이 든 임시 설정 파일. 테스트가 필요하면 다시 바꾼다.
      설정이 없는 상태를 보는 테스트는 `no_settings` fixture를 쓴다.
      시간대는 `Asia/Seoul`로 적어 두어 기대값이 이 기기의 시간대에 기대지 않는다.
    - 설정 폴더: `JIANEPD_HOME`을 임시 폴더로 돌린다. OS별 기본 위치를 보는 테스트는 이 변수를 지우고 본다.
    - 기기별 설정 폴더: Windows `APPDATA`, Linux `XDG_CONFIG_HOME`, Mac은 홈 폴더(`Path.home()`)를 임시 폴더로.
      홈 폴더를 바꾸므로 텔레그램 플러그인 폴더(`~/.claude/channels/telegram`)와 Mac 기본 작업 폴더도 임시 폴더다.
    환경 변수 HOME은 그대로 둔다(외부 도구의 캐시·인증을 흔들지 않으려고). 띄운 하위 프로세스는 설정을 읽지 않는다.
    """
    from jianepd import setup_cmd
    from jianepd.stages import preview, story

    monkeypatch.setattr(preview, "PARALLEL_CALLS", 1)  # 가짜 에이전트는 부른 차례로 답을 고른다
    monkeypatch.setattr(story, "PARALLEL_CALLS", 1)
    root = tmp_path_factory.mktemp("user")
    # `setup apply`가 저장소의 음원(`music/`, 약 60MB)을 테스트마다 복사하지 않게 한다. 필요한 테스트는 다시 바꾼다.
    monkeypatch.setattr(setup_cmd, "BUNDLED_MUSIC_DIR", root / "묶음 음원 없음" / "music")
    home = root / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("APPDATA", str(root / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))
    monkeypatch.setenv("JIANEPD_HOME", str(root / "jianepd-home"))
    sample = root / "sample-settings.toml"
    sample.write_text(SAMPLE_SETTINGS_TOML, encoding="utf-8")
    monkeypatch.setenv("JIANEPD_SETTINGS", str(sample))
    return root


@pytest.fixture
def no_settings(monkeypatch, _isolate_user_settings):
    """사용자 설정이 없는 상태(설치 인터뷰 전): `JIANEPD_SETTINGS`가 없는 파일을 가리킨다."""
    path = _isolate_user_settings / "no-settings.toml"
    monkeypatch.setenv("JIANEPD_SETTINGS", str(path))
    return path


@pytest.fixture(scope="session")
def media_factory(tmp_path_factory) -> MediaFactory:
    """합성 영상 생성기. `media_factory.make_clip(seconds, size, creation_time, audio=..., motion=...)`.

    만든 파일은 세션 임시 폴더에 캐시해 같은 인자면 다시 만들지 않는다.
    """
    return MediaFactory(tmp_path_factory.mktemp("media_cache"))


def pytest_collection_modifyitems(config, items):
    """합성 영상(`media_factory`)을 쓰는 테스트에 `media` 마커를 붙인다.

    fixture를 거쳐 간접으로 쓰는 경우도 `item.fixturenames`에 잡힌다.
    `-m "not media and not e2e"`로 순수 로직만 빠르게 돈다.
    """
    for item in items:
        if "media_factory" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.media)

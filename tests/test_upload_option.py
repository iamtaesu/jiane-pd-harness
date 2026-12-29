"""유튜브 업로드는 선택 사항이고 기본은 끔이다."""

from __future__ import annotations

from conftest import SAMPLE_SETTINGS_TOML
from jianepd import cli, config


def use_settings(monkeypatch, tmp_path, upload: bool | None) -> None:
    """표본 프로필에 `[publish] upload`를 더한 사용자 설정. `None`이면 적지 않는다(저장소 기본값)."""
    text = SAMPLE_SETTINGS_TOML
    if upload is not None:
        text += f"\n[publish]\nupload = {'true' if upload else 'false'}\n"
    path = tmp_path / "settings.toml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("JIANEPD_SETTINGS", str(path))


def test_default_is_off(monkeypatch, tmp_path):
    assert config.load_settings()["publish"]["upload"] is False  # 저장소 기본값
    assert not cli.upload_enabled(config.load_settings())
    use_settings(monkeypatch, tmp_path, True)
    assert cli.upload_enabled(config.load_settings())
    # true라고 적은 것만 켠 것으로 본다
    for value in ({}, None, {"publish": {}}, {"publish": {"upload": "yes"}}, {"publish": {"upload": 1}}):
        assert not cli.upload_enabled(value)

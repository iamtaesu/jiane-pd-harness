"""설정 폴더 위치(OS별)."""

from pathlib import Path

from jianepd import config


def test_app_dir_per_os(monkeypatch, tmp_path):
    """설정 폴더 이름은 `jianepd`: Windows `%APPDATA%`, Mac `~/Library/Application Support`, 그 밖 `$XDG_CONFIG_HOME`."""
    monkeypatch.delenv("JIANEPD_HOME", raising=False)
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config.APP_NAME == "jianepd"
    assert config.app_dir("win32") == tmp_path / "Roaming" / "jianepd"
    assert config.app_dir("darwin") == home / "Library" / "Application Support" / "jianepd"
    assert config.app_dir("linux") == tmp_path / "xdg" / "jianepd"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert config.app_dir("linux") == home / ".config" / "jianepd"

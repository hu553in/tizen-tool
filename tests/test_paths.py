from pathlib import Path

import pytest

from tizen_tool import paths


def test_working_directory_resolves_symlinks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_dir = tmp_path / "real-work"
    real_dir.mkdir()
    symlink_dir = tmp_path / "link-work"
    symlink_dir.symlink_to(real_dir, target_is_directory=True)

    monkeypatch.chdir(symlink_dir)

    assert paths.working_directory() == real_dir.resolve()


def test_home_and_cache_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_home = tmp_path / "real-home"
    real_home.mkdir()
    symlink_home = tmp_path / "link-home"
    symlink_home.symlink_to(real_home, target_is_directory=True)

    monkeypatch.setenv("HOME", str(symlink_home))

    resolved_home = real_home.resolve()
    assert paths.home_directory() == resolved_home
    assert paths.cache_root() == resolved_home / ".tizen-tool"

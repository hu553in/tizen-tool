import os
from pathlib import Path

import pytest

ISOLATED_ENV_VARS = frozenset(
    {
        "TIZEN_VERSION",
        "REQUIRED_PACKAGES",
        "CACHE_DIR",
        "PROFILES_DIR",
        "PROFILE",
        "TV_IP",
        "BUILD_SRC_DIR",
        "SRC_DIR",
        "BUILDIGNORE_FILE",
        "BUILD_IGNORE_FILE",
        "INSTALL_PACKAGE_FILE",
        "RESIGN_PACKAGE_FILE",
        "PACKAGE_FILE",
        "BUILD_REBUILD",
        "INSTALL_REBUILD",
        "RESIGN_REBUILD",
        "REBUILD",
        "TIZEN_INSTALLER_SHA256",
        "REQUIRED_PACKAGES_JSON",
    }
)


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for name in list(os.environ):
        if name.upper() in ISOLATED_ENV_VARS:
            monkeypatch.delenv(name, raising=False)

    home_dir = tmp_path / "home"
    work_dir = tmp_path / "work"
    home_dir.mkdir()
    work_dir.mkdir()

    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.chdir(work_dir)
    return work_dir

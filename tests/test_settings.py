import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from tizen_tool import paths, settings
from tizen_tool.errors import ToolError


def test_resolve_working_path_handles_relative_absolute_and_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    work_dir = tmp_path / "project"
    home_dir = tmp_path / "user-home"
    work_dir.mkdir()
    home_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.chdir(work_dir)

    assert settings.resolve_working_path("app/src") == (work_dir / "app" / "src").resolve()
    assert settings.resolve_working_path(tmp_path / "abs") == (tmp_path / "abs").resolve()
    assert settings.resolve_working_path("~/profiles") == (home_dir / "profiles").resolve()


def test_resolve_cli_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home_dir = tmp_path / "cli-home"
    home_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))

    assert settings.resolve_cli_path(None) is None
    assert (
        settings.resolve_cli_path(Path("relative/app")) == (Path.cwd() / "relative/app").resolve()
    )
    assert settings.resolve_cli_path(Path("~/cache")) == (home_dir / "cache").resolve()


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("192.168.1.100", "192.168.1.100:26101"),
        ("  living-room-tv.local  ", "living-room-tv.local:26101"),
        ("192.168.1.100:1", "192.168.1.100:1"),
        ("192.168.1.100:65535", "192.168.1.100:65535"),
        ("::1", "[::1]:26101"),
        ("2001:db8::42", "[2001:db8::42]:26101"),
        ("[::1]", "[::1]:26101"),
        ("[2001:db8::42]:26200", "[2001:db8::42]:26200"),
    ],
)
def test_normalize_tv_serial_valid(raw_value: str, expected: str) -> None:
    assert settings.normalize_tv_serial(raw_value) == expected


@pytest.mark.parametrize(
    ("raw_value", "expected_fragment"),
    [
        ("", "must not be empty"),
        ("   ", "must not be empty"),
        ("[::1", "missing a closing bracket"),
        ("[not-ipv6]:26101", "invalid IPv6 address"),
        ("[::1]26101", "must use [IPv6]:port"),
        ("[::1]:abc", "must use a numeric port"),
        ("[::1]:0", "range 1-65535"),
        ("[::1]:65536", "range 1-65535"),
        ("not:valid:ipv6", "must be host, host:port, IPv4, or [IPv6]:port"),
        (":26101", "must use host:port"),
        ("192.168.1.10:abc", "must use a numeric port"),
        ("192.168.1.10:0", "range 1-65535"),
        ("192.168.1.10:65536", "range 1-65535"),
    ],
)
def test_normalize_tv_serial_rejects_invalid(raw_value: str, expected_fragment: str) -> None:
    with pytest.raises(ValueError, match=re.escape(expected_fragment)):
        settings.normalize_tv_serial(raw_value)


@pytest.mark.parametrize(
    ("version", "expected"), [("3.7", (3, 7)), ("3.7.0", (3, 7, 0)), (" 10.0 ", (10, 0))]
)
def test_parse_tizen_version_valid(version: str, expected: tuple[int, ...]) -> None:
    assert settings.parse_tizen_version(version) == expected


@pytest.mark.parametrize("version", ["", "   ", "3.a", "10.0-beta", "3..7", "v10.0"])
def test_parse_tizen_version_rejects_non_numeric(version: str) -> None:
    with pytest.raises(ValueError, match="numeric dotted version"):
        settings.parse_tizen_version(version)


def test_common_settings_validates_version_packages_and_cache_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TIZEN_VERSION", " 10.0 ")
    monkeypatch.setenv("REQUIRED_PACKAGES", '["pkg-a", " pkg-b ", "pkg-a", "  "]')
    monkeypatch.setenv("CACHE_DIR", "")

    loaded = settings.load_settings(settings.CommonSettings)

    assert loaded.tizen_version == "10.0"
    assert loaded.image_tag == "tizen-studio:10.0"
    assert loaded.required_packages == ["pkg-a", "pkg-b"]
    assert loaded.cache_dir == paths.cache_root()


@pytest.mark.parametrize("version", ["3.6", "3.6.9", "2.4"])
def test_common_settings_rejects_tizen_version_below_3_7(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setenv("TIZEN_VERSION", version)
    monkeypatch.setenv("REQUIRED_PACKAGES", '["pkg-a"]')

    with pytest.raises(ToolError, match=r"3\.7 or newer"):
        settings.load_settings(settings.CommonSettings)


@pytest.mark.parametrize(
    ("raw_packages", "expected_fragment"),
    [
        ("not-json", "JSON array of package names"),
        ('["", "   "]', "must list at least one package"),
        ("[]", "must list at least one package"),
        ('{"pkg": true}', "valid list"),
    ],
)
def test_common_settings_rejects_invalid_required_packages(
    monkeypatch: pytest.MonkeyPatch, raw_packages: str, expected_fragment: str
) -> None:
    monkeypatch.setenv("TIZEN_VERSION", "10.0")
    monkeypatch.setenv("REQUIRED_PACKAGES", raw_packages)

    with pytest.raises(ToolError, match=expected_fragment):
        settings.load_settings(settings.CommonSettings)


def test_load_settings_precedence_dotenv_env_and_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    work_dir = tmp_path / "precedence"
    work_dir.mkdir()
    src_from_dotenv = work_dir / "dotenv-src"
    src_from_env = work_dir / "env-src"
    src_from_cli = work_dir / "cli-src"
    profiles_dir = work_dir / "profiles"
    ignore_file = work_dir / ".buildignore"
    for directory in (src_from_dotenv, src_from_env, src_from_cli, profiles_dir):
        directory.mkdir()
    ignore_file.write_text("*.log\n", encoding="utf-8")

    (work_dir / ".env").write_text(
        "\n".join(
            [
                'TIZEN_VERSION="8.0"',
                "REQUIRED_PACKAGES='[\"dotenv-pkg\"]'",
                'PROFILES_DIR="./profiles"',
                'PROFILE="dotenv-profile"',
                'SRC_DIR="./dotenv-src"',
                'BUILD_IGNORE_FILE="./.buildignore"',
                'CACHE_DIR="./cache"',
                "REBUILD=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(work_dir)

    from_dotenv = settings.load_settings(settings.BuildSettings)
    assert from_dotenv.tizen_version == "8.0"
    assert from_dotenv.required_packages == ["dotenv-pkg"]
    assert from_dotenv.profile == "dotenv-profile"
    assert from_dotenv.src_dir == src_from_dotenv.resolve()
    assert from_dotenv.buildignore_file == ignore_file.resolve()
    assert from_dotenv.cache_dir == (work_dir / "cache").resolve()
    assert from_dotenv.rebuild is True

    monkeypatch.setenv("TIZEN_VERSION", "9.0")
    monkeypatch.setenv("BUILD_SRC_DIR", str(src_from_env))
    monkeypatch.setenv("BUILDIGNORE_FILE", "")
    monkeypatch.setenv("BUILD_REBUILD", "false")

    from_env = settings.load_settings(settings.BuildSettings, profile=None, rebuild=None)
    assert from_env.tizen_version == "9.0"
    assert from_env.src_dir == src_from_env.resolve()
    assert from_env.buildignore_file is None
    assert from_env.rebuild is False
    assert from_env.profile == "dotenv-profile"

    from_cli = settings.load_settings(
        settings.BuildSettings,
        tizen_version="10.0",
        src_dir=src_from_cli,
        required_packages=[" cli-pkg ", "cli-pkg"],
        profile="cli-profile",
        rebuild=True,
    )
    assert from_cli.tizen_version == "10.0"
    assert from_cli.src_dir == src_from_cli.resolve()
    assert from_cli.required_packages == ["cli-pkg"]
    assert from_cli.profile == "cli-profile"
    assert from_cli.rebuild is True


def test_load_settings_tracks_dynamic_cwd_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first_dir = tmp_path / "dir-a"
    second_dir = tmp_path / "dir-b"
    first_dir.mkdir()
    second_dir.mkdir()
    (first_dir / ".env").write_text(
        'TIZEN_VERSION="8.0"\nREQUIRED_PACKAGES=\'["pkg-a"]\'\n', encoding="utf-8"
    )
    (second_dir / ".env").write_text(
        'TIZEN_VERSION="10.0"\nREQUIRED_PACKAGES=\'["pkg-b"]\'\n', encoding="utf-8"
    )

    monkeypatch.chdir(first_dir)
    first_loaded = settings.load_settings(settings.CommonSettings)
    assert first_loaded.tizen_version == "8.0"
    assert first_loaded.required_packages == ["pkg-a"]

    monkeypatch.chdir(second_dir)
    second_loaded = settings.load_settings(settings.CommonSettings)
    assert second_loaded.tizen_version == "10.0"
    assert second_loaded.required_packages == ["pkg-b"]


def test_install_and_resign_settings_aliases_and_wgt_validation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wgt_file = tmp_path / "app.WGT"
    wgt_file.write_bytes(b"pkg")
    non_wgt_file = tmp_path / "app.zip"
    non_wgt_file.write_bytes(b"zip")
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    monkeypatch.setenv("TIZEN_VERSION", "10.0")
    monkeypatch.setenv("REQUIRED_PACKAGES", '["tv-pkg"]')
    monkeypatch.setenv("PACKAGE_FILE", str(wgt_file))
    monkeypatch.setenv("TV_IP", "192.168.1.50")
    monkeypatch.setenv("REBUILD", "true")

    install_cfg = settings.load_settings(settings.InstallSettings)
    assert install_cfg.package_file == wgt_file.resolve()
    assert install_cfg.tv_ip == "192.168.1.50:26101"
    assert install_cfg.rebuild is True

    monkeypatch.setenv("PROFILES_DIR", str(profiles_dir))
    monkeypatch.setenv("PROFILE", "signing-profile")
    monkeypatch.setenv("RESIGN_REBUILD", "false")

    resign_cfg = settings.load_settings(settings.ResignSettings)
    assert resign_cfg.package_file == wgt_file.resolve()
    assert resign_cfg.profiles_dir == profiles_dir.resolve()
    assert resign_cfg.profile == "signing-profile"
    assert resign_cfg.rebuild is False

    override_wgt = tmp_path / "override.wgt"
    override_wgt.write_bytes(b"pkg-override")
    monkeypatch.setenv("RESIGN_PACKAGE_FILE", str(override_wgt))
    resign_override_cfg = settings.load_settings(settings.ResignSettings)
    assert resign_override_cfg.package_file == override_wgt.resolve()

    with pytest.raises(ToolError, match=r"must point to a \.wgt file"):
        settings.load_settings(settings.InstallSettings, package_file=non_wgt_file)

    with pytest.raises(ToolError, match=r"must point to a \.wgt file"):
        settings.load_settings(settings.ResignSettings, package_file=non_wgt_file)


def test_signing_settings_rejects_empty_profiles_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIZEN_VERSION", "10.0")
    monkeypatch.setenv("REQUIRED_PACKAGES", '["tv-pkg"]')
    monkeypatch.setenv("PROFILES_DIR", "")
    monkeypatch.setenv("PROFILE", "dev")

    with pytest.raises(ToolError, match="Invalid configuration:"):
        settings.load_settings(settings.SigningSettings)


def test_format_validation_error_with_and_without_location() -> None:
    exc = ValidationError.from_exception_data(
        "Example",
        [
            {"type": "value_error", "loc": ("tv_ip",), "input": "", "ctx": {"error": "bad tv"}},
            {"type": "value_error", "loc": (), "input": {}, "ctx": {"error": "root error"}},
        ],
    )

    formatted = settings.format_validation_error(exc)

    assert formatted == (
        "Invalid configuration:\n- tv_ip: Value error, bad tv\n- Value error, root error"
    )

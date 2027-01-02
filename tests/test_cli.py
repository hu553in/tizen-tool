import runpy
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tizen_tool import cli
from tizen_tool.errors import ToolError
from tizen_tool.settings import BuildSettings, InstallSettings, ResignSettings

runner = CliRunner()


def test_cli_no_args_prints_help(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "120")
    result = runner.invoke(cli.app, [])

    assert "Build, re-sign, and install Tizen web packages" in result.output
    assert "build" in result.output
    assert "install" in result.output
    assert "resign" in result.output
    assert "get-lan-ips" in result.output


def test_get_lan_ips_command_prints_grouped_interfaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli, "get_lan_ips", lambda: [("en0", ["10.0.0.2", "192.168.1.5"]), ("en1", ["172.16.0.9"])]
    )

    result = runner.invoke(cli.app, ["get-lan-ips"])

    assert result.exit_code == 0
    assert result.output == "en0: 10.0.0.2, 192.168.1.5\nen1: 172.16.0.9\n"


def test_build_command_wires_cli_options_and_env_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    src_dir = tmp_path / "app"
    profiles_dir = tmp_path / "profiles"
    cache_dir = tmp_path / "cache"
    ignore_file = tmp_path / ".buildignore"
    src_dir.mkdir()
    profiles_dir.mkdir()
    ignore_file.write_text("*.log\n", encoding="utf-8")

    monkeypatch.setenv("TIZEN_VERSION", "8.0")
    monkeypatch.setenv("REQUIRED_PACKAGES", '["env-pkg"]')
    monkeypatch.setenv("REBUILD", "false")

    captured: list[BuildSettings] = []
    monkeypatch.setattr(cli, "execute_build", captured.append)

    result = runner.invoke(
        cli.app,
        [
            "build",
            str(src_dir),
            str(ignore_file),
            "--rebuild",
            "--tizen-version",
            "10.0",
            "--cache-dir",
            str(cache_dir),
            "--required-package",
            "pkg-1",
            "--required-package",
            "pkg-2",
            "--profiles-dir",
            str(profiles_dir),
            "--profile",
            "release",
        ],
    )

    assert result.exit_code == 0
    assert len(captured) == 1
    cfg = captured[0]
    assert cfg.src_dir == src_dir.resolve()
    assert cfg.buildignore_file == ignore_file.resolve()
    assert cfg.rebuild is True
    assert cfg.tizen_version == "10.0"
    assert cfg.cache_dir == cache_dir.resolve()
    assert cfg.required_packages == ["pkg-1", "pkg-2"]
    assert cfg.profiles_dir == profiles_dir.resolve()
    assert cfg.profile == "release"


def test_install_command_uses_env_fallbacks_and_cli_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pkg_file = tmp_path / "app.wgt"
    pkg_file.write_bytes(b"wgt")

    monkeypatch.setenv("TIZEN_VERSION", "10.0")
    monkeypatch.setenv("REQUIRED_PACKAGES", '["tv-pkg"]')
    monkeypatch.setenv("INSTALL_PACKAGE_FILE", str(pkg_file))
    monkeypatch.setenv("TV_IP", "192.168.1.20")
    monkeypatch.setenv("INSTALL_REBUILD", "true")

    captured: list[InstallSettings] = []
    monkeypatch.setattr(cli, "execute_install", captured.append)

    result = runner.invoke(cli.app, ["install", "--no-rebuild", "--tv-ip", "192.168.1.40"])

    assert result.exit_code == 0
    assert len(captured) == 1
    cfg = captured[0]
    assert cfg.package_file == pkg_file.resolve()
    assert cfg.tv_ip == "192.168.1.40:26101"
    assert cfg.rebuild is False


def test_resign_command_wires_arguments_and_reports_invalid_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pkg_file = tmp_path / "app.wgt"
    pkg_file.write_bytes(b"wgt")
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    monkeypatch.setenv("TIZEN_VERSION", "10.0")
    monkeypatch.setenv("REQUIRED_PACKAGES", '["tv-pkg"]')

    captured: list[ResignSettings] = []
    monkeypatch.setattr(cli, "execute_resign", captured.append)

    result = runner.invoke(
        cli.app, ["resign", str(pkg_file), "--profiles-dir", str(profiles_dir), "--profile", "dev"]
    )

    assert result.exit_code == 0
    assert len(captured) == 1
    assert captured[0].package_file == pkg_file.resolve()
    assert captured[0].profiles_dir == profiles_dir.resolve()
    assert captured[0].profile == "dev"

    bad_result = runner.invoke(cli.app, ["resign", str(pkg_file)])
    assert isinstance(bad_result.exception, ToolError)
    assert "Invalid configuration:" in str(bad_result.exception)


def test_format_called_process_error_quotes_shell_arguments() -> None:
    exc = subprocess.CalledProcessError(
        returncode=2, cmd=["docker", "build", Path("/path with spaces/dir")]
    )

    assert (
        cli.format_called_process_error(exc)
        == "Command failed with exit code 2: docker build '/path with spaces/dir'"
    )


def test_main_handles_success_and_error_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "app", lambda: None)
    assert cli.main() == 0
    assert capsys.readouterr().err == ""

    def raise_tool_error() -> None:
        raise ToolError("bad config")

    monkeypatch.setattr(cli, "app", raise_tool_error)
    assert cli.main() == 1
    assert capsys.readouterr().err == "bad config\n"

    def raise_called_process_error() -> None:
        raise subprocess.CalledProcessError(returncode=42, cmd=["docker", "run"])

    monkeypatch.setattr(cli, "app", raise_called_process_error)
    assert cli.main() == 42
    assert capsys.readouterr().err == "Command failed with exit code 42: docker run\n"

    def raise_os_error() -> None:
        raise OSError("executable not found")

    monkeypatch.setattr(cli, "app", raise_os_error)
    assert cli.main() == 1
    assert capsys.readouterr().err == "Failed to run external command: executable not found\n"


def test_python_module_entrypoint_exits_with_main_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "main", lambda: 5)

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("tizen_tool", run_name="__main__")

    assert exc_info.value.code == 5

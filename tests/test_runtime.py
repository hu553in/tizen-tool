import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from tizen_tool import runtime
from tizen_tool.errors import ToolError


@dataclass(frozen=True)
class FakeIP:
    ip: str | tuple[str, int, int]


@dataclass(frozen=True)
class FakeAdapter:
    nice_name: str
    ips: list[FakeIP]


def test_logging_helpers_format_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    runtime.log_step("Doing work")
    runtime.log_success("Finished work")

    assert capsys.readouterr().out == "==> Doing work\nOK: Finished work\n"


def test_run_executes_command_with_cwd_and_check_modes(tmp_path: Path) -> None:
    work_dir = tmp_path / "sub"
    work_dir.mkdir()

    ok_result = runtime.run(
        [sys.executable, "-c", "import os; print(os.getcwd())"], cwd=work_dir, capture_output=True
    )
    assert Path(ok_result.stdout.strip()).resolve() == work_dir.resolve()

    unchecked = runtime.run(
        [sys.executable, "-c", "raise SystemExit(7)"], check=False, capture_output=True
    )
    assert unchecked.returncode == 7

    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        runtime.run([sys.executable, "-c", "raise SystemExit(7)"])
    assert exc_info.value.returncode == 7


def test_require_command_checks_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime.shutil, "which", lambda name: f"/usr/bin/{name}")
    runtime.require_command("docker")

    monkeypatch.setattr(runtime.shutil, "which", lambda _name: None)
    with pytest.raises(ToolError, match="Required command is not installed or not in PATH"):
        runtime.require_command("docker")


def test_ensure_ignored_directory_creates_preserves_and_wraps_errors(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b"
    runtime.ensure_ignored_directory(target)

    ignore_file = target / ".gitignore"
    assert ignore_file.read_text(encoding="utf-8") == "*\n"

    ignore_file.write_text("custom\n", encoding="utf-8")
    runtime.ensure_ignored_directory(target)
    assert ignore_file.read_text(encoding="utf-8") == "custom\n"

    blocking_file = tmp_path / "not-a-dir"
    blocking_file.write_text("content", encoding="utf-8")
    with pytest.raises(ToolError, match="Failed to prepare directory"):
        runtime.ensure_ignored_directory(blocking_file)


def test_get_lan_ips_filters_deduplicates_and_sorts(monkeypatch: pytest.MonkeyPatch) -> None:
    adapters = [
        FakeAdapter(
            nice_name="lo0", ips=[FakeIP("127.0.0.1"), FakeIP(("::1", 0, 0)), FakeIP("8.8.8.8")]
        ),
        FakeAdapter(
            nice_name="en0",
            ips=[
                FakeIP("192.168.1.20"),
                FakeIP("10.0.0.5"),
                FakeIP("192.168.1.20"),
                FakeIP(("fe80::1", 0, 4)),
                FakeIP("1.1.1.1"),
            ],
        ),
        FakeAdapter(nice_name="en1", ips=[FakeIP("172.16.0.12")]),
    ]
    monkeypatch.setattr(runtime.ifaddr, "get_adapters", lambda: adapters)

    assert runtime.get_lan_ips() == [
        ("en0", ["10.0.0.5", "192.168.1.20"]),
        ("en1", ["172.16.0.12"]),
    ]


def test_get_lan_ips_raises_when_no_private_ipv4_found(monkeypatch: pytest.MonkeyPatch) -> None:
    adapters = [
        FakeAdapter(nice_name="lo0", ips=[FakeIP("127.0.0.1")]),
        FakeAdapter(nice_name="eth0", ips=[FakeIP("8.8.8.8"), FakeIP(("2001:db8::1", 0, 0))]),
    ]
    monkeypatch.setattr(runtime.ifaddr, "get_adapters", lambda: adapters)

    with pytest.raises(ToolError, match="No private LAN IPv4 addresses were found"):
        runtime.get_lan_ips()

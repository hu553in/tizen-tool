import hashlib
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tizen_tool.resources import install_tizen_studio as installer

SAMPLE_SHOW_PKGS_OUTPUT = """\
Package Name                             Version    Status
-----------------------------------------------------------
  i  Baseline-SDK                        10.0.1     Installed
  n  TV-Samsung_Public_6.0               6.0.0      Not installed
  u  NativeCLI                           10.0.2     Update available
  ni Certificate-Manager                 2.0.0      Not installed
"""


def test_getenv_required_returns_stripped_or_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAMPLE_VAR", "  value  ")
    assert installer.getenv_required("SAMPLE_VAR") == "value"

    monkeypatch.setenv("SAMPLE_VAR", "   ")
    with pytest.raises(SystemExit, match="SAMPLE_VAR is required"):
        installer.getenv_required("SAMPLE_VAR")


def test_normalize_sha256_validates_hex_digest() -> None:
    upper = "ABCDEF01" * 8
    assert installer.normalize_sha256(f"  {upper}  ") == upper.lower()

    with pytest.raises(SystemExit, match="64-character hexadecimal SHA-256"):
        installer.normalize_sha256("abcd")

    with pytest.raises(SystemExit, match="64-character hexadecimal SHA-256"):
        installer.normalize_sha256("g" * 64)


def test_output_formatting_and_parse_show_packages() -> None:
    assert installer.normalize_output("  out \n", " err ") == "out\nerr"
    assert installer.normalize_output("", "   ") == ""
    assert installer.format_output("") == "no diagnostic output"
    assert installer.format_output("detail") == "detail"

    assert installer.parse_show_packages(SAMPLE_SHOW_PKGS_OUTPUT) == {
        "Baseline-SDK": "i",
        "TV-Samsung_Public_6.0": "n",
        "NativeCLI": "u",
        "Certificate-Manager": "ni",
    }


def test_run_executes_explicit_command() -> None:
    result = installer.run([sys.executable, "-c", "print('ok')"], capture_output=True)
    assert result.stdout.strip() == "ok"


def test_show_packages_handles_success_failure_and_unparseable_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        installer,
        "run",
        lambda _args, **_kwargs: subprocess.CompletedProcess(
            args=["pm"], returncode=0, stdout=SAMPLE_SHOW_PKGS_OUTPUT, stderr=""
        ),
    )
    assert installer.show_packages()["TV-Samsung_Public_6.0"] == "n"

    monkeypatch.setattr(
        installer,
        "run",
        lambda _args, **_kwargs: subprocess.CompletedProcess(
            args=["pm"], returncode=1, stdout="", stderr="network unreachable"
        ),
    )
    with pytest.raises(SystemExit, match="network unreachable"):
        installer.show_packages()

    monkeypatch.setattr(
        installer,
        "run",
        lambda _args, **_kwargs: subprocess.CompletedProcess(
            args=["pm"], returncode=0, stdout="Header only\n", stderr=""
        ),
    )
    with pytest.raises(SystemExit, match="Failed to parse"):
        installer.show_packages()


def test_validate_required_package_ids_and_install_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        installer,
        "show_packages",
        lambda: {"TV-Samsung_Public_6.0": "i", "NativeCLI": "u", "Other": "n"},
    )
    installer.validate_required_package_ids(["TV-Samsung_Public_6.0", "NativeCLI"])

    with pytest.raises(SystemExit, match="Unknown Tizen package IDs: Missing-A, Missing-B"):
        installer.validate_required_package_ids(["Missing-B", "TV-Samsung_Public_6.0", "Missing-A"])

    installer.validate_install_result(
        "TV-Samsung_Public_6.0",
        subprocess.CompletedProcess(args=["pm"], returncode=0, stdout="", stderr=""),
    )
    installer.validate_install_result(
        "NativeCLI", subprocess.CompletedProcess(args=["pm"], returncode=0, stdout="", stderr="")
    )

    with pytest.raises(SystemExit, match="exited with code 2"):
        installer.validate_install_result(
            "Other", subprocess.CompletedProcess(args=["pm"], returncode=2, stdout="", stderr="")
        )

    with pytest.raises(SystemExit, match=r"status: n"):
        installer.ensure_package_installed("Other")

    with pytest.raises(SystemExit, match=r"status: missing"):
        installer.ensure_package_installed("Absent")


@pytest.mark.parametrize(
    ("raw_json", "expected_fragment"),
    [
        ("{bad", "must be valid JSON"),
        ('{"pkg": 1}', "JSON array of non-empty strings"),
        ('[""]', "JSON array of non-empty strings"),
        ("[123]", "JSON array of non-empty strings"),
    ],
)
def test_load_required_packages_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch, raw_json: str, expected_fragment: str
) -> None:
    monkeypatch.setenv("REQUIRED_PACKAGES_JSON", raw_json)

    with pytest.raises(SystemExit, match=expected_fragment):
        installer.load_required_packages()


def test_verify_bundled_installer_checks_existence_and_checksum(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    installer_file = tmp_path / "installer.bin"
    monkeypatch.setattr(installer, "INSTALLER_PATH", installer_file)

    with pytest.raises(SystemExit, match="Bundled installer is missing"):
        installer.verify_bundled_installer("a" * 64)

    payload = b"tizen-installer-binary"
    installer_file.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    installer.verify_bundled_installer(digest)

    with pytest.raises(SystemExit, match="checksum mismatch"):
        installer.verify_bundled_installer("0" * 64)


def test_main_orchestrates_verification_install_and_packages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    installer_file = tmp_path / "installer.bin"
    package_manager = tmp_path / "package-manager-cli.bin"
    payload = b"verified-installer"
    installer_file.write_bytes(payload)
    installer_file.chmod(0o644)
    digest = hashlib.sha256(payload).hexdigest()

    monkeypatch.setattr(installer, "INSTALLER_PATH", installer_file)
    monkeypatch.setattr(installer, "PACKAGE_MANAGER_PATH", package_manager)
    monkeypatch.setenv("TIZEN_INSTALLER_SHA256", digest.upper())
    monkeypatch.setenv("REQUIRED_PACKAGES_JSON", '["TV-Samsung_Public_6.0", "NativeCLI"]')

    installed_packages: set[str] = set()
    recorded_commands: list[list[str]] = []

    def fake_run(
        args: list[str], *, check: bool = True, capture_output: bool = False
    ) -> subprocess.CompletedProcess[str]:
        recorded_commands.append(args)
        if args[0] == str(installer_file):
            assert check is True
            assert capture_output is False
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")
        if args[1] == "show-pkgs":
            lines = [
                f"  {'i' if pkg in installed_packages else 'n'}  {pkg}  1.0  desc"
                for pkg in ("TV-Samsung_Public_6.0", "NativeCLI")
            ]
            return subprocess.CompletedProcess(
                args=args, returncode=0, stdout="\n".join(lines), stderr=""
            )
        if args[1] == "install":
            installed_packages.add(args[2])
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="ok", stderr="")
        raise AssertionError(f"Unexpected command: {args}")

    monkeypatch.setattr(installer, "run", fake_run)

    assert installer.main() == 0
    assert installer_file.stat().st_mode & stat.S_IXUSR
    assert recorded_commands == [
        [str(installer_file), "--accept-license", "Y", "/home/tizen/tizen-studio"],
        [str(package_manager), "show-pkgs", "--tree"],
        [str(package_manager), "install", "TV-Samsung_Public_6.0", "--accept-license"],
        [str(package_manager), "show-pkgs", "--tree"],
        [str(package_manager), "install", "NativeCLI", "--accept-license"],
        [str(package_manager), "show-pkgs", "--tree"],
    ]

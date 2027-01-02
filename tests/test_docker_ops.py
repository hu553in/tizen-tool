import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from tizen_tool import docker_ops
from tizen_tool.bundled_resources import build_context_fingerprint, resource_bytes
from tizen_tool.errors import ToolError
from tizen_tool.installer_cache import CachedInstaller
from tizen_tool.settings import BuildSettings, CommonSettings, InstallSettings, ResignSettings


def make_common_settings(tmp_path: Path) -> CommonSettings:
    return CommonSettings(
        tizen_version="10.0",
        required_packages=["TV-Samsung_Public_6.0", "NativeCLI"],
        cache_dir=tmp_path / "cache",
    )


def write_profiles_xml(profiles_dir: Path, profile_name: str = "dev") -> None:
    profiles_dir.mkdir(parents=True, exist_ok=True)
    (profiles_dir / "profiles.xml").write_text(
        f'<profiles><profile name="{profile_name}"/></profiles>', encoding="utf-8"
    )


def test_expected_image_labels_uses_compact_json_and_fingerprint(tmp_path: Path) -> None:
    cfg = make_common_settings(tmp_path)

    labels = docker_ops.expected_image_labels(cfg)

    assert labels == {
        docker_ops.IMAGE_LABEL_REQUIRED_PACKAGES: '["TV-Samsung_Public_6.0","NativeCLI"]',
        docker_ops.IMAGE_LABEL_BUILD_CONTEXT: build_context_fingerprint(),
        docker_ops.IMAGE_LABEL_VERSION: "10.0",
    }


def test_inspect_image_labels_handles_missing_null_non_dict_and_mixed_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run_returning(returncode: int, stdout: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["docker"], returncode=returncode, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(docker_ops, "run", lambda _args, **_kwargs: run_returning(1, ""))
    assert docker_ops.inspect_image_labels("tizen-studio:10.0") is None

    for raw in ("", "null", "[]"):
        monkeypatch.setattr(
            docker_ops, "run", lambda _args, stdout=raw, **_kwargs: run_returning(0, stdout)
        )
        assert docker_ops.inspect_image_labels("tizen-studio:10.0") == {}

    mixed_json = json.dumps({"valid": "yes", "count": 3, "nested": {"a": "b"}})
    monkeypatch.setattr(docker_ops, "run", lambda _args, **_kwargs: run_returning(0, mixed_json))
    assert docker_ops.inspect_image_labels("tizen-studio:10.0") == {"valid": "yes"}

    monkeypatch.setattr(
        docker_ops, "run", lambda _args, **_kwargs: run_returning(0, "{broken-json")
    )
    with pytest.raises(ToolError, match="Failed to parse Docker image labels"):
        docker_ops.inspect_image_labels("tizen-studio:10.0")


def test_should_rebuild_image_decision_matrix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = make_common_settings(tmp_path)
    expected = docker_ops.expected_image_labels(cfg)

    def fail_inspect(_tag: str) -> dict[str, str] | None:
        raise AssertionError("inspect should not be called when force_rebuild is True")

    monkeypatch.setattr(docker_ops, "inspect_image_labels", fail_inspect)
    assert docker_ops.should_rebuild_image(cfg, force_rebuild=True) is True

    monkeypatch.setattr(docker_ops, "inspect_image_labels", lambda _tag: None)
    assert docker_ops.should_rebuild_image(cfg, force_rebuild=False) is True

    monkeypatch.setattr(
        docker_ops, "inspect_image_labels", lambda _tag: {**expected, "unrelated.label": "ignored"}
    )
    assert docker_ops.should_rebuild_image(cfg, force_rebuild=False) is False

    stale = {**expected, docker_ops.IMAGE_LABEL_VERSION: "9.0"}
    monkeypatch.setattr(docker_ops, "inspect_image_labels", lambda _tag: stale)
    assert docker_ops.should_rebuild_image(cfg, force_rebuild=False) is True


def test_ensure_image_fails_when_docker_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = make_common_settings(tmp_path)
    monkeypatch.setenv("PATH", "")

    with pytest.raises(ToolError, match="docker"):
        docker_ops.ensure_image(cfg, force_rebuild=False)


def test_ensure_image_reuses_matching_image_without_building(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = make_common_settings(tmp_path)
    monkeypatch.setattr(docker_ops, "require_command", lambda _cmd: None)
    monkeypatch.setattr(docker_ops, "should_rebuild_image", lambda *_args, **_kwargs: False)

    def fail_build(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("docker build should not run when image is up to date")

    monkeypatch.setattr(docker_ops, "run", fail_build)
    monkeypatch.setattr(docker_ops, "ensure_cached_installer", fail_build)

    docker_ops.ensure_image(cfg, force_rebuild=False)

    assert (cfg.cache_dir / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_ensure_image_prepares_build_context_runs_docker_build_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = make_common_settings(tmp_path)
    installer_path = tmp_path / "cached.bin"
    installer_payload = b"installer-bytes"
    installer_path.write_bytes(installer_payload)
    cached = CachedInstaller(installer_path=installer_path, sha256="a" * 64)

    monkeypatch.setattr(docker_ops, "require_command", lambda _cmd: None)
    monkeypatch.setattr(docker_ops, "should_rebuild_image", lambda *_args, **_kwargs: True)
    seen_installer_cache: list[tuple[str, Path]] = []

    def fake_ensure_cached_installer(version: str, cache_root: Path) -> CachedInstaller:
        seen_installer_cache.append((version, cache_root))
        return cached

    monkeypatch.setattr(docker_ops, "ensure_cached_installer", fake_ensure_cached_installer)

    recorded_args: list[str] = []
    observed_build_dir: Path | None = None

    def fake_run(args: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal observed_build_dir
        recorded_args.extend(args)
        build_dir = Path(args[-1])
        observed_build_dir = build_dir
        assert (build_dir / "Dockerfile").read_bytes() == resource_bytes("Dockerfile")
        assert (build_dir / "install_tizen_studio.py").read_bytes() == resource_bytes(
            "install_tizen_studio.py"
        )
        assert (build_dir / "installer.bin").read_bytes() == installer_payload
        return subprocess.CompletedProcess(args=list(args), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(docker_ops, "run", fake_run)

    docker_ops.ensure_image(cfg, force_rebuild=True)

    assert observed_build_dir is not None
    assert not observed_build_dir.exists()
    assert seen_installer_cache == [("10.0", cfg.cache_dir / "installers")]
    assert recorded_args == [
        "docker",
        "build",
        "--pull",
        "--no-cache",
        "--progress=plain",
        "-t",
        "tizen-studio:10.0",
        "--platform",
        "linux/amd64",
        "--build-arg",
        "TIZEN_VERSION=10.0",
        "--build-arg",
        'REQUIRED_PACKAGES_JSON=["TV-Samsung_Public_6.0","NativeCLI"]',
        "--build-arg",
        f"TIZEN_INSTALLER_SHA256={'a' * 64}",
        "--build-arg",
        f"BUILD_CONTEXT_FINGERPRINT={build_context_fingerprint()}",
        str(observed_build_dir),
    ]


def test_ensure_image_wraps_context_preparation_oserror(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = make_common_settings(tmp_path)
    missing_installer = CachedInstaller(
        installer_path=tmp_path / "does-not-exist.bin", sha256="c" * 64
    )
    monkeypatch.setattr(docker_ops, "require_command", lambda _cmd: None)
    monkeypatch.setattr(docker_ops, "should_rebuild_image", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        docker_ops, "ensure_cached_installer", lambda _version, _cache_root: missing_installer
    )

    with pytest.raises(ToolError, match="Failed to prepare Docker build context"):
        docker_ops.ensure_image(cfg, force_rebuild=True)


def test_docker_run_tizen_builds_expected_command(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[str] = []

    def fake_run(args: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        recorded.extend(args)
        return subprocess.CompletedProcess(args=list(args), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(docker_ops, "run", fake_run)

    docker_ops.docker_run_tizen(
        "tizen-studio:10.0",
        docker_args=["-v", "/src:/dst:ro"],
        script="build.sh",
        script_args=["my-profile"],
    )

    assert recorded == [
        "docker",
        "run",
        "--rm",
        "--platform",
        "linux/amd64",
        "-v",
        "/src:/dst:ro",
        "tizen-studio:10.0",
        "bash",
        "-euo",
        "pipefail",
        "-c",
        resource_bytes("build.sh").decode("utf-8"),
        "bash",
        "my-profile",
    ]


def test_find_exactly_one_wgt(tmp_path: Path) -> None:
    with pytest.raises(ToolError, match="found: 0"):
        docker_ops.find_exactly_one_wgt(tmp_path)

    first = tmp_path / "app.wgt"
    first.write_bytes(b"wgt-1")
    assert docker_ops.find_exactly_one_wgt(tmp_path) == first

    (tmp_path / "second.wgt").write_bytes(b"wgt-2")
    with pytest.raises(ToolError, match="found: 2"):
        docker_ops.find_exactly_one_wgt(tmp_path)


def test_execute_build_validates_profile_copies_filtered_tree_and_writes_dist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    src_dir = tmp_path / "app"
    profiles_dir = tmp_path / "profiles"
    cache_dir = tmp_path / "cache"
    src_dir.mkdir()
    (src_dir / "index.html").write_text("<h1>Hello</h1>", encoding="utf-8")
    (src_dir / "skip.tmp").write_text("ignored", encoding="utf-8")
    buildignore = src_dir / ".buildignore"
    buildignore.write_text("*.tmp\n", encoding="utf-8")
    write_profiles_xml(profiles_dir, "release")

    cfg = BuildSettings(
        tizen_version="10.0",
        required_packages=["TV-Samsung_Public_6.0"],
        cache_dir=cache_dir,
        profiles_dir=profiles_dir,
        profile="release",
        src_dir=src_dir,
        buildignore_file=buildignore,
        rebuild=True,
    )

    ensure_calls: list[bool] = []
    monkeypatch.setattr(
        docker_ops,
        "ensure_image",
        lambda _cfg, *, force_rebuild: ensure_calls.append(force_rebuild),
    )

    def fake_docker_run(
        image_tag: str, *, docker_args: Sequence[str], script: str, script_args: Sequence[str] = ()
    ) -> None:
        assert image_tag == "tizen-studio:10.0"
        assert script == "build.sh"
        assert list(script_args) == ["release"]
        package_mount = docker_args[1]
        assert package_mount.endswith(":/package")
        assert docker_args[3] == f"{profiles_dir.resolve()}:/profiles:ro"

        package_temp_dir = Path(package_mount.removesuffix(":/package"))
        assert (package_temp_dir / "index.html").is_file()
        assert not (package_temp_dir / "skip.tmp").exists()
        assert not (package_temp_dir / ".buildignore").exists()

        build_out = package_temp_dir / "build"
        build_out.mkdir()
        (build_out / "MyApp.wgt").write_bytes(b"signed-wgt")

    monkeypatch.setattr(docker_ops, "docker_run_tizen", fake_docker_run)

    docker_ops.execute_build(cfg)

    assert ensure_calls == [True]
    assert (src_dir / "dist" / "MyApp.wgt").read_bytes() == b"signed-wgt"
    assert (src_dir / "dist" / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_execute_build_fails_before_docker_when_profile_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    src_dir = tmp_path / "app"
    profiles_dir = tmp_path / "profiles"
    src_dir.mkdir()
    write_profiles_xml(profiles_dir, "other")

    cfg = BuildSettings(
        tizen_version="10.0",
        required_packages=["TV-Samsung_Public_6.0"],
        cache_dir=tmp_path / "cache",
        profiles_dir=profiles_dir,
        profile="missing",
        src_dir=src_dir,
    )

    def fail_ensure(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("ensure_image should not run when profile validation fails")

    monkeypatch.setattr(docker_ops, "ensure_image", fail_ensure)

    with pytest.raises(ToolError, match="Profile 'missing' is not present"):
        docker_ops.execute_build(cfg)


def test_execute_install_mounts_package_dir_readonly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pkg_dir = tmp_path / "packages"
    pkg_dir.mkdir()
    pkg_file = pkg_dir / "MyApp.wgt"
    pkg_file.write_bytes(b"wgt")

    cfg = InstallSettings(
        tizen_version="10.0",
        required_packages=["TV-Samsung_Public_6.0"],
        cache_dir=tmp_path / "cache",
        package_file=pkg_file,
        tv_ip="192.168.1.99",
        rebuild=False,
    )

    captured: dict[str, object] = {}
    monkeypatch.setattr(docker_ops, "ensure_image", lambda *_args, **_kwargs: None)

    def fake_docker_run(
        image_tag: str, *, docker_args: Sequence[str], script: str, script_args: Sequence[str] = ()
    ) -> None:
        captured["image_tag"] = image_tag
        captured["docker_args"] = list(docker_args)
        captured["script"] = script
        captured["script_args"] = list(script_args)

    monkeypatch.setattr(docker_ops, "docker_run_tizen", fake_docker_run)

    docker_ops.execute_install(cfg)

    resolved_dir = str(pkg_dir.resolve())
    assert captured == {
        "image_tag": "tizen-studio:10.0",
        "docker_args": ["-v", f"{resolved_dir}:{resolved_dir}:ro", "-w", resolved_dir],
        "script": "install.sh",
        "script_args": ["MyApp.wgt", "192.168.1.99:26101", resolved_dir],
    }


def test_execute_resign_prepares_resigned_dir_and_mounts_volumes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pkg_dir = tmp_path / "packages"
    profiles_dir = tmp_path / "profiles"
    pkg_dir.mkdir()
    pkg_file = pkg_dir / "MyApp.wgt"
    pkg_file.write_bytes(b"wgt")
    write_profiles_xml(profiles_dir, "release")

    cfg = ResignSettings(
        tizen_version="10.0",
        required_packages=["TV-Samsung_Public_6.0"],
        cache_dir=tmp_path / "cache",
        profiles_dir=profiles_dir,
        profile="release",
        package_file=pkg_file,
        rebuild=False,
    )

    captured: dict[str, object] = {}
    monkeypatch.setattr(docker_ops, "ensure_image", lambda *_args, **_kwargs: None)

    def fake_docker_run(
        image_tag: str, *, docker_args: Sequence[str], script: str, script_args: Sequence[str] = ()
    ) -> None:
        captured["image_tag"] = image_tag
        captured["docker_args"] = list(docker_args)
        captured["script"] = script
        captured["script_args"] = list(script_args)

    monkeypatch.setattr(docker_ops, "docker_run_tizen", fake_docker_run)

    docker_ops.execute_resign(cfg)

    resolved_pkg_dir = pkg_dir.resolve()
    resolved_profiles_dir = profiles_dir.resolve()
    resigned_dir = resolved_pkg_dir / "resigned"
    assert (resigned_dir / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert captured == {
        "image_tag": "tizen-studio:10.0",
        "docker_args": [
            "-v",
            f"{resolved_profiles_dir}:/profiles:ro",
            "-v",
            f"{resolved_pkg_dir}:{resolved_pkg_dir}",
            "-w",
            str(resolved_pkg_dir),
        ],
        "script": "resign.sh",
        "script_args": ["release", str(pkg_file.resolve()), str(resigned_dir)],
    }


def test_execute_resign_fails_before_docker_when_profile_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pkg_file = tmp_path / "MyApp.wgt"
    pkg_file.write_bytes(b"wgt")
    profiles_dir = tmp_path / "profiles"
    write_profiles_xml(profiles_dir, "other")

    cfg = ResignSettings(
        tizen_version="10.0",
        required_packages=["TV-Samsung_Public_6.0"],
        cache_dir=tmp_path / "cache",
        profiles_dir=profiles_dir,
        profile="missing",
        package_file=pkg_file,
    )

    def fail_ensure(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("ensure_image should not run when profile validation fails")

    monkeypatch.setattr(docker_ops, "ensure_image", fail_ensure)

    with pytest.raises(ToolError, match="Profile 'missing' is not present"):
        docker_ops.execute_resign(cfg)

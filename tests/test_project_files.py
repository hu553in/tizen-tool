from pathlib import Path

import pytest

from tizen_tool.errors import ToolError
from tizen_tool.paths import installer_cache_root, temp_root
from tizen_tool.project_files import copy_project_tree, load_ignore_spec, validate_profiles


def test_validate_profiles_accepts_matching_profile(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "profiles.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<profiles active="release" version="3.1">\n'
        '  <profile name="release">\n'
        '    <profileitem ca="" distributor="0" key="author.p12"/>\n'
        "  </profile>\n"
        "</profiles>\n",
        encoding="utf-8",
    )

    validate_profiles(profiles_dir, "release")


def test_validate_profiles_rejects_missing_file(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    with pytest.raises(ToolError, match=r"profiles\.xml is not found"):
        validate_profiles(profiles_dir, "release")


def test_validate_profiles_rejects_malformed_xml(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "profiles.xml").write_text("<profiles><unclosed>", encoding="utf-8")

    with pytest.raises(ToolError, match=r"Failed to parse profiles\.xml"):
        validate_profiles(profiles_dir, "release")


def test_validate_profiles_rejects_forbidden_dtd(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "profiles.xml").write_text(
        '<!DOCTYPE profiles [<!ENTITY xxe "secret">]><profiles><profile name="dev"/></profiles>',
        encoding="utf-8",
    )

    with pytest.raises(ToolError, match=r"Failed to parse profiles\.xml"):
        validate_profiles(profiles_dir, "dev")


def test_validate_profiles_rejects_unknown_profile_name(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "profiles.xml").write_text(
        '<profiles><profile name="other"/></profiles>', encoding="utf-8"
    )

    with pytest.raises(ToolError, match=r"Profile 'missing' is not present"):
        validate_profiles(profiles_dir, "missing")


def test_load_ignore_spec_none_and_patterns(tmp_path: Path) -> None:
    assert load_ignore_spec(None) is None

    ignore_file = tmp_path / ".buildignore"
    ignore_file.write_text("# comment\n/\n*.log\n!important.log\nbuild/\n", encoding="utf-8")
    spec = load_ignore_spec(ignore_file)

    assert spec is not None
    assert not spec.match_file("index.html")
    assert not spec.match_file("assets/logo.png")
    assert spec.match_file("debug.log")
    assert not spec.match_file("important.log")
    assert spec.match_file("build/")


def test_copy_project_tree_respects_ignore_cache_dirs_and_symlinks(tmp_path: Path) -> None:
    src_dir = tmp_path / "app"
    src_dir.mkdir()
    (src_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    (src_dir / "debug.log").write_text("skip", encoding="utf-8")
    (src_dir / "important.log").write_text("keep", encoding="utf-8")

    node_modules = src_dir / "node_modules"
    node_modules.mkdir()
    (node_modules / "pkg.js").write_text("ignored dir", encoding="utf-8")

    nested_assets = src_dir / "assets"
    nested_assets.mkdir()
    (nested_assets / "logo.png").write_bytes(b"png")

    (src_dir / "link-index.html").symlink_to("index.html")
    (src_dir / "dangling-link").symlink_to("does-not-exist")

    buildignore_file = src_dir / ".buildignore"
    buildignore_file.write_text("*.log\n!important.log\nnode_modules/\n", encoding="utf-8")

    cache_dir = src_dir / ".tizen-cache"
    temp_dir = temp_root(cache_dir)
    installers_dir = installer_cache_root(cache_dir)
    temp_dir.mkdir(parents=True)
    installers_dir.mkdir(parents=True)
    (temp_dir / "scratch.txt").write_text("skip temp", encoding="utf-8")
    (installers_dir / "installer.bin").write_bytes(b"skip installer")
    (cache_dir / "keep.txt").write_text("not in tmp or installers", encoding="utf-8")

    dst_parent = src_dir / "in-tree-build-root"
    dst_parent.mkdir()
    dst_dir = dst_parent / "package"

    copy_project_tree(src_dir, dst_dir, buildignore_file, cache_dir)

    assert (dst_dir / "index.html").read_text(encoding="utf-8") == "<html></html>"
    assert (dst_dir / "important.log").read_text(encoding="utf-8") == "keep"
    assert (dst_dir / "assets" / "logo.png").read_bytes() == b"png"
    assert (dst_dir / ".tizen-cache" / "keep.txt").read_text(encoding="utf-8") == (
        "not in tmp or installers"
    )

    assert (dst_dir / "link-index.html").is_symlink()
    assert (dst_dir / "link-index.html").readlink() == Path("index.html")
    assert (dst_dir / "dangling-link").is_symlink()
    assert (dst_dir / "dangling-link").readlink() == Path("does-not-exist")

    assert not (dst_dir / "debug.log").exists()
    assert not (dst_dir / "node_modules").exists()
    assert not (dst_dir / ".buildignore").exists()
    assert not (dst_dir / ".tizen-cache" / "tmp").exists()
    assert not (dst_dir / ".tizen-cache" / "installers").exists()
    assert not (dst_dir / "in-tree-build-root").exists()


def test_copy_project_tree_without_buildignore(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "out" / "package"
    src_dir.mkdir()
    (src_dir / "config.xml").write_text("<widget/>", encoding="utf-8")

    copy_project_tree(src_dir, dst_dir, None, tmp_path / "cache")

    assert (dst_dir / "config.xml").read_text(encoding="utf-8") == "<widget/>"

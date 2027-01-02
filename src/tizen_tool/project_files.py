from __future__ import annotations

import os
import shutil
from pathlib import Path

from defusedxml import DefusedXmlException, ElementTree
from pathspec import GitIgnoreSpec

from .errors import ToolError
from .paths import installer_cache_root, temp_root


def validate_profiles(profiles_dir: Path, profile: str) -> None:
    profiles_xml = profiles_dir / "profiles.xml"
    if not profiles_xml.is_file():
        raise ToolError(f"profiles.xml is not found: {profiles_xml}")
    try:
        root = ElementTree.parse(profiles_xml).getroot()
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise ToolError(f"Failed to parse profiles.xml: {exc}") from exc

    for element in root.iter():
        if element.attrib.get("name") == profile:
            return

    raise ToolError(f"Profile {profile!r} is not present in {profiles_xml}")


def load_ignore_spec(ignore_file: Path | None) -> GitIgnoreSpec | None:
    if ignore_file is None:
        return None
    lines = ignore_file.read_text(encoding="utf-8").splitlines()
    return GitIgnoreSpec.from_lines(lines)


def copy_project_tree(
    src_dir: Path, dst_dir: Path, buildignore_file: Path | None, cache_dir: Path
) -> None:
    spec = load_ignore_spec(buildignore_file)
    excluded = [
        path.stat()
        for path in (dst_dir.parent, temp_root(cache_dir), installer_cache_root(cache_dir))
        if path.is_dir()
    ]
    if buildignore_file is not None:
        excluded.append(buildignore_file.stat())

    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        for name in names:
            path = Path(directory) / name
            entry = path.lstat()
            if any(os.path.samestat(entry, item) for item in excluded):
                ignored.add(name)
            elif spec is not None:
                relative = path.relative_to(src_dir).as_posix()
                if spec.match_file(f"{relative}/" if path.is_dir() else relative):
                    ignored.add(name)
        return ignored

    shutil.copytree(src_dir, dst_dir, symlinks=True, dirs_exist_ok=True, ignore=ignore)

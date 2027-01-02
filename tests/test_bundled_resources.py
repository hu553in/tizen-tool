import string
from pathlib import Path

import pytest

from tizen_tool import bundled_resources

SHA256_HEX_LENGTH = 64


def test_resource_bytes_missing_file_raises() -> None:
    with pytest.raises(FileNotFoundError):
        bundled_resources.resource_bytes("does-not-exist.txt")


def test_build_context_fingerprint_is_deterministic_and_content_sensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = bundled_resources.build_context_fingerprint()
    second = bundled_resources.build_context_fingerprint()

    assert first == second
    assert len(first) == SHA256_HEX_LENGTH
    assert all(ch in string.hexdigits.lower() for ch in first)

    original_resource_bytes = bundled_resources.resource_bytes

    def altered_resource_bytes(relative_path: str) -> bytes:
        data = original_resource_bytes(relative_path)
        if relative_path == "Dockerfile":
            return data + b"\n# mutated\n"
        return data

    monkeypatch.setattr(bundled_resources, "resource_bytes", altered_resource_bytes)

    assert bundled_resources.build_context_fingerprint() != first


def test_materialize_build_context_writes_expected_files(tmp_path: Path) -> None:
    target_dir = tmp_path / "nested" / "context"

    bundled_resources.materialize_build_context(target_dir)

    for relative_path in bundled_resources.BUILD_CONTEXT_FILES:
        written = target_dir / relative_path
        assert written.is_file()
        assert written.read_bytes() == bundled_resources.resource_bytes(relative_path)

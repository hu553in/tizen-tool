import hashlib
import io
import json
from http.client import HTTPMessage
from pathlib import Path
from typing import Self
from urllib.error import HTTPError, URLError

import pytest

from tizen_tool import installer_cache
from tizen_tool.errors import ToolError


class FakeHTTPResponse:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = iter(chunks)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, _size: int = -1) -> bytes:
        return next(self._chunks, b"")


def test_sha256_file_hashes_contents(tmp_path: Path) -> None:
    payload = b"tizen-installer-payload" * 100
    target = tmp_path / "installer.bin"
    target.write_bytes(payload)

    assert installer_cache.sha256_file(target) == hashlib.sha256(payload).hexdigest()


def test_installer_candidates_returns_sdk_then_studio() -> None:
    candidates = installer_cache.installer_candidates("10.0")

    assert len(candidates) == 2
    assert candidates[0].name == "web-cli_Tizen_SDK_10.0_ubuntu-64.bin"
    assert candidates[0].url == (
        "https://download.tizen.org/sdk/Installer/tizen-sdk_10.0/"
        "web-cli_Tizen_SDK_10.0_ubuntu-64.bin"
    )
    assert candidates[1].name == "web-cli_Tizen_Studio_10.0_ubuntu-64.bin"
    assert candidates[1].url == (
        "https://download.tizen.org/sdk/Installer/tizen-studio_10.0/"
        "web-cli_Tizen_Studio_10.0_ubuntu-64.bin"
    )


def test_load_cached_installer_returns_valid_entry(tmp_path: Path) -> None:
    payload = b"cached-binary"
    installer_path = tmp_path / "installer.bin"
    installer_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    (tmp_path / installer_cache.INSTALLER_METADATA_FILE).write_text(
        json.dumps({"name": "installer.bin", "sha256": digest}), encoding="utf-8"
    )

    loaded = installer_cache.load_cached_installer(tmp_path)

    assert loaded == installer_cache.CachedInstaller(installer_path=installer_path, sha256=digest)


@pytest.mark.parametrize(
    "metadata_text",
    [
        "{not-json",
        "[]",
        json.dumps({"name": 123, "sha256": "abc"}),
        json.dumps({"name": "missing.bin", "sha256": "abc"}),
        json.dumps({"name": "present.bin", "sha256": "0" * 64}),
    ],
)
def test_load_cached_installer_rejects_invalid_or_corrupt_cache(
    tmp_path: Path, metadata_text: str
) -> None:
    (tmp_path / "present.bin").write_bytes(b"actual-data")
    (tmp_path / installer_cache.INSTALLER_METADATA_FILE).write_text(metadata_text, encoding="utf-8")

    assert installer_cache.load_cached_installer(tmp_path) is None


def test_load_cached_installer_missing_metadata_and_read_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert installer_cache.load_cached_installer(tmp_path) is None

    installer_path = tmp_path / "installer.bin"
    installer_path.write_bytes(b"data")
    (tmp_path / installer_cache.INSTALLER_METADATA_FILE).write_text(
        json.dumps({"name": "installer.bin", "sha256": "a" * 64}), encoding="utf-8"
    )

    def fail_hash(_path: Path) -> str:
        raise OSError("disk read failed")

    monkeypatch.setattr(installer_cache, "sha256_file", fail_hash)
    assert installer_cache.load_cached_installer(tmp_path) is None


@pytest.mark.parametrize(
    "bad_url", ["http://download.tizen.org/installer.bin", "file:///etc/passwd", "ftp://host/file"]
)
def test_download_file_rejects_non_https_urls(tmp_path: Path, bad_url: str) -> None:
    with pytest.raises(ToolError, match="must use https"):
        installer_cache.download_file(bad_url, tmp_path / "out.bin")


def test_download_file_streams_chunks_and_logs_progress(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(installer_cache, "DOWNLOAD_PROGRESS_CHUNK_BYTES", 4)
    monkeypatch.setattr(
        installer_cache.urllib.request,
        "urlopen",
        lambda _url, **_kwargs: FakeHTTPResponse([b"1234", b"5678", b"90"]),
    )

    destination = tmp_path / "installer.bin"
    installer_cache.download_file("https://download.tizen.org/installer.bin", destination)

    assert destination.read_bytes() == b"1234567890"
    output = capsys.readouterr().out
    assert "Downloaded installer payload:" in output
    assert "Finished downloading installer payload:" in output


def test_download_file_retries_transient_errors_then_succeeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    attempts = 0
    sleeps: list[float] = []

    def flaky_urlopen(url: str, *, timeout: int) -> FakeHTTPResponse:
        nonlocal attempts
        assert timeout == installer_cache.DOWNLOAD_SOCKET_TIMEOUT_SECONDS
        attempts += 1
        if attempts == 1:
            raise HTTPError(url, 503, "Service Unavailable", HTTPMessage(), io.BytesIO(b""))
        return FakeHTTPResponse([b"recovered"])

    monkeypatch.setattr(installer_cache.urllib.request, "urlopen", flaky_urlopen)
    monkeypatch.setattr(installer_cache.time, "sleep", sleeps.append)

    destination = tmp_path / "installer.bin"
    installer_cache.download_file("https://download.tizen.org/installer.bin", destination)

    assert attempts == 2
    assert sleeps == [installer_cache.DOWNLOAD_RETRY_DELAY_SECONDS]
    assert destination.read_bytes() == b"recovered"


def test_download_file_fails_after_exhausting_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sleeps: list[float] = []

    def failing_urlopen(_url: str, *, timeout: int) -> FakeHTTPResponse:
        assert timeout == installer_cache.DOWNLOAD_SOCKET_TIMEOUT_SECONDS
        raise URLError("connection reset")

    monkeypatch.setattr(installer_cache.urllib.request, "urlopen", failing_urlopen)
    monkeypatch.setattr(installer_cache.time, "sleep", sleeps.append)

    with pytest.raises(ToolError, match="Failed to download installer"):
        installer_cache.download_file(
            "https://download.tizen.org/installer.bin", tmp_path / "installer.bin"
        )

    assert len(sleeps) == 2


def test_write_metadata_and_oserror_wrapping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate = installer_cache.InstallerCandidate(
        name="installer.bin", url="https://download.tizen.org/installer.bin"
    )
    installer_cache.write_metadata(tmp_path, candidate=candidate, sha256="b" * 64)

    metadata_path = tmp_path / installer_cache.INSTALLER_METADATA_FILE
    assert json.loads(metadata_path.read_text(encoding="utf-8")) == {
        "name": "installer.bin",
        "url": "https://download.tizen.org/installer.bin",
        "sha256": "b" * 64,
    }
    assert not (tmp_path / f"{installer_cache.INSTALLER_METADATA_FILE}.tmp").exists()

    def fail_write_text(_self: Path, _data: str, **_kwargs: object) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", fail_write_text)
    with pytest.raises(ToolError, match="Failed to write installer cache metadata"):
        installer_cache.write_metadata(tmp_path, candidate=candidate, sha256="b" * 64)


def test_prune_cache_directory_removes_stale_files_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    keep_file = tmp_path / "keep.bin"
    stale_file = tmp_path / "stale.bin"
    subdir = tmp_path / "nested-dir"
    keep_file.write_bytes(b"keep")
    stale_file.write_bytes(b"stale")
    subdir.mkdir()

    installer_cache.prune_cache_directory(tmp_path, preserve={"keep.bin"})

    assert keep_file.is_file()
    assert not stale_file.exists()
    assert subdir.is_dir()

    another_stale = tmp_path / "locked.bin"
    another_stale.write_bytes(b"locked")

    def fail_unlink(_self: Path) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with pytest.raises(ToolError, match="Failed to clean installer cache"):
        installer_cache.prune_cache_directory(tmp_path, preserve={"keep.bin"})


def test_download_installer_candidate_replaces_prunes_and_cleans_temp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate = installer_cache.InstallerCandidate(
        name="web-cli_Tizen_SDK_10.0_ubuntu-64.bin",
        url="https://download.tizen.org/sdk/installer.bin",
    )
    stale_temp = tmp_path / f"{candidate.name}.tmp"
    existing_target = tmp_path / candidate.name
    old_sibling = tmp_path / "old-installer.bin"
    stale_temp.write_bytes(b"stale-tmp")
    existing_target.write_bytes(b"old-payload")
    old_sibling.write_bytes(b"obsolete")

    def fake_download(_url: str, destination: Path) -> None:
        destination.write_bytes(b"fresh-payload")

    monkeypatch.setattr(installer_cache, "download_file", fake_download)

    cached = installer_cache.download_installer_candidate(candidate, tmp_path)

    expected_sha = hashlib.sha256(b"fresh-payload").hexdigest()
    assert cached == installer_cache.CachedInstaller(
        installer_path=existing_target, sha256=expected_sha
    )
    assert existing_target.read_bytes() == b"fresh-payload"
    assert not stale_temp.exists()
    assert not old_sibling.exists()
    assert (tmp_path / installer_cache.INSTALLER_METADATA_FILE).is_file()


def test_download_installer_candidate_cleans_temp_on_oserror(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate = installer_cache.InstallerCandidate(
        name="installer.bin", url="https://download.tizen.org/installer.bin"
    )
    temp_path = tmp_path / f"{candidate.name}.tmp"

    def fake_download(_url: str, destination: Path) -> None:
        destination.write_bytes(b"partial")

    def fail_sha(_path: Path) -> str:
        raise OSError("io error")

    monkeypatch.setattr(installer_cache, "download_file", fake_download)
    monkeypatch.setattr(installer_cache, "sha256_file", fail_sha)

    with pytest.raises(ToolError, match="Failed to update installer cache"):
        installer_cache.download_installer_candidate(candidate, tmp_path)

    assert not temp_path.exists()


def test_ensure_cached_installer_uses_existing_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache_root = tmp_path / "installers"
    version_dir = cache_root / "10.0"
    version_dir.mkdir(parents=True)
    payload = b"cached-tizen"
    installer_path = version_dir / "web-cli_Tizen_SDK_10.0_ubuntu-64.bin"
    installer_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    (version_dir / installer_cache.INSTALLER_METADATA_FILE).write_text(
        json.dumps({"name": installer_path.name, "sha256": digest}), encoding="utf-8"
    )

    def unexpected_download(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("download should not be called on cache hit")

    monkeypatch.setattr(installer_cache, "download_file", unexpected_download)

    cached = installer_cache.ensure_cached_installer("10.0", cache_root)

    assert cached == installer_cache.CachedInstaller(installer_path=installer_path, sha256=digest)
    assert (cache_root / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert (version_dir / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_ensure_cached_installer_falls_back_to_second_candidate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache_root = tmp_path / "installers"
    attempted_urls: list[str] = []

    def fake_download(url: str, destination: Path) -> None:
        attempted_urls.append(url)
        if "tizen-sdk_" in url:
            raise ToolError("404 Not Found")
        destination.write_bytes(b"studio-installer")

    monkeypatch.setattr(installer_cache, "download_file", fake_download)

    cached = installer_cache.ensure_cached_installer("10.0", cache_root)

    assert len(attempted_urls) == 2
    assert cached.installer_path.name == "web-cli_Tizen_Studio_10.0_ubuntu-64.bin"
    assert cached.sha256 == hashlib.sha256(b"studio-installer").hexdigest()


def test_ensure_cached_installer_reports_all_candidate_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def always_fail(url: str, _destination: Path) -> None:
        raise ToolError(f"failed {url}")

    monkeypatch.setattr(installer_cache, "download_file", always_fail)

    with pytest.raises(ToolError, match="all known installer variants") as exc_info:
        installer_cache.ensure_cached_installer("10.0", tmp_path / "installers")

    message = str(exc_info.value)
    assert "tizen-sdk_10.0" in message
    assert "tizen-studio_10.0" in message

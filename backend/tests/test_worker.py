import hashlib
from pathlib import Path

import httpx
import pytest

from backend.app import worker


class FakeResponse:
    def __init__(self, url, status_code=200, headers=None, chunks=()):
        self.url = httpx.URL(url)
        self.status_code = status_code
        self.headers = headers or {}
        self.chunks = chunks
        self.is_redirect = status_code in {301, 302, 303, 307, 308}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_bytes(self, _chunk_size):
        yield from self.chunks


class FakeClient:
    def __init__(self, responses):
        self.responses = responses

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def stream(self, *_args, **_kwargs):
        return self.responses.pop(0)


def test_safe_filename_removes_traversal_and_unsafe_characters():
    assert worker.safe_filename("../../private/hello world?.mp4") == "hello world_.mp4"
    assert worker.safe_filename("") == "download.bin"


def test_youtube_host_matching_is_exact():
    assert worker.is_youtube_url("https://www.youtube.com/watch?v=abc")
    assert worker.is_youtube_url("https://youtu.be/abc")
    assert not worker.is_youtube_url("https://youtube.com.attacker.example/watch?v=abc")


def test_direct_download_follows_and_revalidates_redirects(tmp_path, monkeypatch):
    responses = [
        FakeResponse(
            "https://origin.example/start",
            302,
            {"location": "https://cdn.example/video.mp4"},
        ),
        FakeResponse(
            "https://cdn.example/video.mp4",
            200,
            {"content-length": "7", "content-type": "video/mp4"},
            [b"frame", b"!"],
        ),
    ]
    validations = []
    monkeypatch.setattr(worker.httpx, "Client", lambda **_kwargs: FakeClient(responses))
    monkeypatch.setattr(worker, "validate_public_url", lambda url: validations.append(url) or url)
    monkeypatch.setattr(worker, "set_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "MAX_DOWNLOAD_BYTES", 1024)

    result = worker.download_direct(tmp_path, "https://origin.example/start")

    saved = Path(result["path"])
    assert saved.read_bytes() == b"frame!"
    assert result["bytes"] == 7
    assert result["sha256"] == hashlib.sha256(b"frame!").hexdigest()
    assert validations == ["https://origin.example/start", "https://cdn.example/video.mp4"]


def test_direct_download_enforces_limit_without_content_length(tmp_path, monkeypatch):
    responses = [
        FakeResponse(
            "https://media.example/video.mp4",
            200,
            {"content-type": "video/mp4"},
            [b"1234"],
        )
    ]
    monkeypatch.setattr(worker.httpx, "Client", lambda **_kwargs: FakeClient(responses))
    monkeypatch.setattr(worker, "validate_public_url", lambda url: url)
    monkeypatch.setattr(worker, "set_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "MAX_DOWNLOAD_BYTES", 3)

    with pytest.raises(ValueError, match="size limit"):
        worker.download_direct(tmp_path, "https://media.example/video.mp4")

    assert list(tmp_path.iterdir()) == []


def test_direct_download_rejects_html_responses(tmp_path, monkeypatch):
    responses = [
        FakeResponse(
            "https://media.example/watch",
            200,
            {"content-type": "text/html; charset=utf-8"},
            [b"<html>not media</html>"],
        )
    ]
    monkeypatch.setattr(worker.httpx, "Client", lambda **_kwargs: FakeClient(responses))
    monkeypatch.setattr(worker, "validate_public_url", lambda url: url)
    monkeypatch.setattr(worker, "set_progress", lambda *_args, **_kwargs: None)

    with pytest.raises(ValueError, match="not direct media"):
        worker.download_direct(tmp_path, "https://media.example/watch")

    assert list(tmp_path.iterdir()) == []


def test_file_result_rejects_oversized_completed_file(tmp_path, monkeypatch):
    media = tmp_path / "large.mp4"
    media.write_bytes(b"12345")
    monkeypatch.setattr(worker, "MAX_DOWNLOAD_BYTES", 4)

    with pytest.raises(ValueError, match="size limit"):
        worker.file_result(media)

    assert not media.exists()

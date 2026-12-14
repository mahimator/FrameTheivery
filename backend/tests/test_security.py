import socket

import pytest

from backend.app.security import UnsafeURL, validate_public_url


def _record(address: str):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sockaddr = (address, 443, 0, 0) if family == socket.AF_INET6 else (address, 443)
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/file.mp4",
        "http://localhost/video.mp4",
        "http://127.0.0.1/video.mp4",
        "http://10.0.0.8/video.mp4",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/video.mp4",
        "http://printer.local/video.mp4",
    ],
)
def test_rejects_non_public_destinations(url):
    with pytest.raises(UnsafeURL):
        validate_public_url(url)


def test_accepts_public_hostname_when_all_dns_answers_are_global(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [_record("93.184.216.34")])
    url = "https://media.example/video.mp4"
    assert validate_public_url(url) == url


def test_rejects_hostname_with_mixed_public_and_private_answers(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [_record("93.184.216.34"), _record("192.168.1.10")],
    )
    with pytest.raises(UnsafeURL, match="Private"):
        validate_public_url("https://media.example/video.mp4")


def test_rejects_hostname_without_dns_answers(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [])
    with pytest.raises(UnsafeURL, match="did not resolve"):
        validate_public_url("https://media.example/video.mp4")


def test_rejects_invalid_port():
    with pytest.raises(UnsafeURL, match="invalid port"):
        validate_public_url("https://media.example:99999/video.mp4")


def test_rejects_urls_with_embedded_credentials():
    with pytest.raises(UnsafeURL, match="credentials"):
        validate_public_url("https://user:secret@media.example/video.mp4")

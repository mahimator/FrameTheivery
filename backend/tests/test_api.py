from pathlib import Path
from zipfile import ZipFile
import uuid

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from backend.app import main


client = TestClient(main.app)


def auth_headers():
    return {"Authorization": "Bearer ci-test-token"}


def test_health_endpoint_is_public():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_api_config_requires_bearer_token():
    assert client.get("/api/v1/config").status_code == 401
    response = client.get("/api/v1/config", headers=auth_headers())
    assert response.status_code == 200
    assert response.json()["max_urls_per_batch"] >= 1
    assert response.json()["max_download_bytes"] > 0


def test_batch_size_limit_is_enforced_before_queue_access(monkeypatch):
    monkeypatch.setattr(main, "MAX_URLS_PER_BATCH", 1)
    response = client.post(
        "/api/v1/batches",
        headers=auth_headers(),
        json={"urls": ["https://one.example/a.mp4", "https://two.example/b.mp4"]},
    )
    assert response.status_code == 413


def test_batch_with_only_invalid_urls_returns_rejections(monkeypatch):
    def reject(_url):
        raise main.UnsafeURL("private destination")

    monkeypatch.setattr(main, "validate_public_url", reject)
    response = client.post(
        "/api/v1/batches",
        headers=auth_headers(),
        json={"urls": ["http://127.0.0.1/private.mp4"]},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["rejected"][0]["error"] == "private destination"


def test_retry_returns_422_for_a_url_that_is_no_longer_public(monkeypatch):
    class FailedJob:
        is_failed = True
        args = ("job", "http://127.0.0.1/private.mp4")
        meta = {}

    monkeypatch.setattr(main.Job, "fetch", lambda *_args, **_kwargs: FailedJob())

    def reject(_url):
        raise main.UnsafeURL("private destination")

    monkeypatch.setattr(main, "validate_public_url", reject)
    response = client.post("/api/v1/jobs/original-job/retry", headers=auth_headers())
    assert response.status_code == 422
    assert response.json()["detail"] == "private destination"


def test_safe_media_path_rejects_paths_outside_download_root(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"not in the download root")
    monkeypatch.setattr(main, "DOWNLOAD_DIR", root)

    with pytest.raises(HTTPException) as error:
        main.safe_media_path(str(outside))
    assert error.value.status_code == 404


def test_batch_archive_contains_successful_files_even_if_another_job_failed(tmp_path, monkeypatch):
    batch_id = str(uuid.uuid4())
    download_root = tmp_path / "downloads"
    download_root.mkdir()
    media = download_root / "clip.mp4"
    media.write_bytes(b"video-bytes")

    class FakeRedis:
        def smembers(self, _key):
            return {b"finished-job", b"failed-job"}

    class FakeJob:
        def __init__(self, job_id, status, result=None):
            self.id = job_id
            self.status = status
            self.result = result
            self.is_finished = status == "finished"

        def get_status(self, refresh=True):
            return self.status

    jobs = {
        "finished-job": FakeJob("finished-job", "finished", {"path": str(media), "filename": "clip.mp4"}),
        "failed-job": FakeJob("failed-job", "failed"),
    }

    monkeypatch.setattr(main, "DOWNLOAD_DIR", download_root)
    class FakeQueue:\n        connection = FakeRedis()\n\n    monkeypatch.setattr(main, "download_queue", FakeQueue())
    monkeypatch.setattr(main.Job, "fetch", lambda job_id, **_kwargs: jobs[job_id])

    response = main.download_batch_archive(batch_id)
    archive_path = Path(response.path)
    assert archive_path.is_file()
    with ZipFile(archive_path) as archive:
        assert archive.namelist() == ["finished-job/clip.mp4"]
        assert archive.read("finished-job/clip.mp4") == b"video-bytes"


def test_batch_archive_rejects_non_uuid_ids():
    with pytest.raises(HTTPException) as error:
        main.download_batch_archive("../../outside")
    assert error.value.status_code == 404

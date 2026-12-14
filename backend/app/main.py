import secrets
import uuid
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from rq.job import Job

from .config import API_TOKEN, CORS_ORIGINS, DOWNLOAD_DIR, MAX_DOWNLOAD_BYTES, MAX_URLS_PER_BATCH
from .queue import download_queue
from .security import UnsafeURL, validate_public_url
from .worker import is_youtube_url

app = FastAPI(title="FrameTheivery API", version="1.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


def require_auth(authorization: Annotated[str | None, Header()] = None):
    if not API_TOKEN:
        raise HTTPException(503, "API_TOKEN is not configured.")
    expected = f"Bearer {API_TOKEN}"
    if not authorization or not secrets.compare_digest(authorization, expected):
        raise HTTPException(401, "Authentication required.")


class URLBatch(BaseModel):
    urls: list[str] = Field(min_length=1)


def serialize_job(job: Job) -> dict:
    status = job.get_status(refresh=True)
    url = job.args[1] if len(job.args) > 1 else None
    created = getattr(job, "created_at", None)
    return {
        "id": job.id,
        "batch_id": job.meta.get("batch_id"),
        "url": url,
        "source": "youtube" if url and is_youtube_url(url) else "direct",
        "status": status,
        "progress": job.meta.get("progress"),
        "downloaded_bytes": job.meta.get("downloaded_bytes", 0),
        "total_bytes": job.meta.get("total_bytes"),
        "phase": job.meta.get("phase", status),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else None,
        "result": job.result if status == "finished" else None,
        "error": str(job.exc_info)[-1200:] if status == "failed" and job.exc_info else None,
    }


def safe_media_path(candidate: str | None) -> Path:
    if not candidate:
        raise HTTPException(404, "Saved media file is unavailable.")
    try:
        resolved = Path(candidate).resolve(strict=True)
        root = DOWNLOAD_DIR.resolve()
    except (OSError, RuntimeError):
        raise HTTPException(404, "Saved media file is unavailable.")
    if not resolved.is_relative_to(root) or resolved == root or not resolved.is_file():
        raise HTTPException(404, "Saved media file is unavailable.")
    return resolved


@app.get("/health")
def health():
    return {"status": "ok", "service": "frametheivery-api"}


@app.get("/ready")
def ready():
    try:
        download_queue.connection.ping()
    except Exception:
        raise HTTPException(503, "Queue storage is unavailable.")
    return {"status": "ready", "service": "frametheivery-api"}


@app.post("/api/v1/batches", dependencies=[Depends(require_auth)])
def create_batch(payload: URLBatch):
    if len(payload.urls) > MAX_URLS_PER_BATCH:
        raise HTTPException(413, f"Maximum {MAX_URLS_PER_BATCH} URLs per batch.")

    batch_id = str(uuid.uuid4())
    accepted, rejected = [], []
    seen: set[str] = set()
    for raw in payload.urls:
        url = raw.strip()
        if not url:
            continue
        if url in seen:
            rejected.append({"url": url, "error": "Duplicate URL in this batch."})
            continue
        seen.add(url)
        try:
            validate_public_url(url)
            accepted.append(url)
        except (UnsafeURL, ValueError) as exc:
            rejected.append({"url": url, "error": str(exc)})

    if not accepted:
        raise HTTPException(422, detail={"message": "No valid public URLs.", "rejected": rejected})

    redis = download_queue.connection
    jobs = []
    for url in accepted:
        job_id = str(uuid.uuid4())
        job = download_queue.enqueue(
            "app.worker.download_media",
            job_id,
            url,
            job_id=job_id,
            result_ttl=604800,
            failure_ttl=604800,
        )
        job.meta["batch_id"] = batch_id
        job.save_meta()
        redis.sadd("ft:all_jobs", job.id)
        redis.sadd(f"ft:batch:{batch_id}", job.id)
        jobs.append({
            "id": job.id,
            "batch_id": batch_id,
            "url": url,
            "source": "youtube" if is_youtube_url(url) else "direct",
            "status": "queued",
        })
    return {"batch_id": batch_id, "accepted": jobs, "rejected": rejected}


@app.get("/api/v1/jobs", dependencies=[Depends(require_auth)])
def list_jobs(
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    redis = download_queue.connection
    ids = sorted(
        [
            raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
            for raw_id in redis.smembers("ft:all_jobs")
        ],
        reverse=True,
    )
    total = len(ids)
    jobs = []
    for job_id in ids[offset:offset + limit]:
        try:
            jobs.append(serialize_job(Job.fetch(job_id, connection=redis)))
        except Exception:
            redis.srem("ft:all_jobs", job_id)
    return {"jobs": jobs, "total": total, "limit": limit, "offset": offset}


@app.get("/api/v1/jobs/{job_id}", dependencies=[Depends(require_auth)])
def get_job(job_id: str):
    try:
        return serialize_job(Job.fetch(job_id, connection=download_queue.connection))
    except Exception:
        raise HTTPException(404, "Job not found.")


@app.post("/api/v1/jobs/{job_id}/retry", dependencies=[Depends(require_auth)])
def retry_job(job_id: str):
    redis = download_queue.connection
    try:
        original = Job.fetch(job_id, connection=redis)
    except Exception:
        raise HTTPException(404, "Job not found.")
    if not original.is_failed:
        raise HTTPException(409, "Only failed jobs can be retried.")
    if len(original.args) < 2:
        raise HTTPException(409, "The original job does not contain a retryable URL.")

    original_url = original.args[1]
    try:
        validate_public_url(original_url)
    except (UnsafeURL, ValueError) as exc:
        raise HTTPException(422, str(exc))

    batch_id = original.meta.get("batch_id") or str(uuid.uuid4())
    new_id = str(uuid.uuid4())
    job = download_queue.enqueue(
        "app.worker.download_media",
        new_id,
        original_url,
        job_id=new_id,
        result_ttl=604800,
        failure_ttl=604800,
    )
    job.meta["batch_id"] = batch_id
    job.save_meta()
    redis.sadd("ft:all_jobs", new_id)
    redis.sadd(f"ft:batch:{batch_id}", new_id)
    return {"id": new_id, "batch_id": batch_id, "status": "queued"}


@app.get("/api/v1/jobs/{job_id}/file", dependencies=[Depends(require_auth)])
def download_job_file(job_id: str):
    try:
        job = Job.fetch(job_id, connection=download_queue.connection)
    except Exception:
        raise HTTPException(404, "Job not found.")
    if not job.is_finished or not job.result:
        raise HTTPException(409, "This transfer is not complete.")
    path = safe_media_path(job.result.get("path"))
    return FileResponse(path, filename=path.name, media_type=job.result.get("content_type") or "application/octet-stream")


@app.get("/api/v1/batches/{batch_id}/archive", dependencies=[Depends(require_auth)])
def download_batch_archive(batch_id: str):
    try:
        canonical_batch_id = str(uuid.UUID(batch_id))
    except (ValueError, AttributeError):
        raise HTTPException(404, "Batch not found.")

    redis = download_queue.connection
    ids = redis.smembers(f"ft:batch:{canonical_batch_id}")
    if not ids:
        raise HTTPException(404, "Batch not found.")

    jobs = []
    for raw_id in ids:
        job_id = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
        try:
            jobs.append(Job.fetch(job_id, connection=redis))
        except Exception:
            continue

    terminal_states = {"finished", "failed", "stopped", "canceled"}
    if not jobs or any(job.get_status(refresh=True) not in terminal_states for job in jobs):
        raise HTTPException(409, "Wait until every transfer in this batch has finished or failed.")

    successful = [job for job in jobs if job.is_finished and job.result]
    if not successful:
        raise HTTPException(409, "This batch has no completed files to export.")

    export_dir = DOWNLOAD_DIR / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    archive_path = export_dir / f"{canonical_batch_id}.zip"
    with ZipFile(archive_path, "w", ZIP_DEFLATED) as archive:
        for job in successful:
            media_path = safe_media_path((job.result or {}).get("path"))
            filename = Path((job.result or {}).get("filename") or media_path.name).name
            archive.write(media_path, arcname=f"{job.id}/{filename}")

    return FileResponse(
        archive_path,
        filename=f"frametheivery-{canonical_batch_id}.zip",
        media_type="application/zip",
    )


@app.get("/api/v1/config", dependencies=[Depends(require_auth)])
def config():
    return {
        "max_urls_per_batch": MAX_URLS_PER_BATCH,
        "max_download_bytes": MAX_DOWNLOAD_BYTES,
        "supported_sources": ["youtube-public-video", "direct-http-media"],
        "youtube": "Public YouTube watch-page URLs are processed with yt-dlp. Only submit videos you own or are authorised to download.",
    }

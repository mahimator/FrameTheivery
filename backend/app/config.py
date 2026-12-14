import os
from pathlib import Path

DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", "/data/downloads")).expanduser()
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
API_TOKEN = os.getenv("API_TOKEN", "")
MAX_URLS_PER_BATCH = int(os.getenv("MAX_URLS_PER_BATCH", "200"))
# Keep a finite default so an accidental URL cannot exhaust the persistent volume.
MAX_DOWNLOAD_BYTES = int(os.getenv("MAX_DOWNLOAD_BYTES", str(2 * 1024 * 1024 * 1024)))
if MAX_URLS_PER_BATCH < 1:
    raise ValueError("MAX_URLS_PER_BATCH must be at least 1.")
if MAX_DOWNLOAD_BYTES < 0:
    raise ValueError("MAX_DOWNLOAD_BYTES cannot be negative.")

CORS_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
    if origin.strip()
]

# FrameTheivery

Self-hosted bulk media downloader and archive manager.

## Current capabilities
- Paste up to 200 public YouTube watch-page URLs or direct HTTP(S) media URLs per batch.
- Extract public YouTube video streams with yt-dlp, including separate video/audio streams merged with FFmpeg.
- Persistent Redis/RQ job queue with parallel workers.
- Per-file transfer progress, status and error reporting.
- Retry failed transfers.
- SHA-256 checksums and file sizes.
- Individual file downloads and batch ZIP exports.
- URL validation for submitted URLs and every direct-download redirect, including rejection of private, loopback, link-local and reserved IP destinations.
- Direct-download requests ignore ambient proxy environment variables.
- A 2 GiB default per-file size limit, configurable through `MAX_DOWNLOAD_BYTES`.
- Readiness checks for Redis-backed queue availability.
- Batch ZIP exports include successful files after all jobs have reached a terminal state, even if some jobs failed.
- Docker Compose deployment and Netlify-compatible frontend.

## YouTube source support
YouTube watch-page URLs are handled by yt-dlp without signing into the old channel. The video must be publicly playable to the server. Private, deleted, members-only, age-restricted or otherwise restricted videos may fail. The downloaded file is the best stream YouTube makes available to the public extractor, not necessarily the original upload master.

Only use this feature for videos you own or have permission to download. Third-party downloading can conflict with YouTube's terms, so account recovery and official YouTube export tools remain the preferred recovery route when available. This project does not attempt to defeat DRM, paywalls, private-video restrictions or other access controls.

The Docker image installs FFmpeg, Deno and yt-dlp's default EJS components. Deno and EJS are important for current YouTube player challenge support. Keep yt-dlp updated as YouTube changes its player.

## Stack
- React + Vite frontend
- FastAPI API
- Redis + RQ persistent job queue
- Python workers using yt-dlp and HTTPX
- FFmpeg for merging separate audio/video streams
- Deno JavaScript runtime for yt-dlp's YouTube challenge support
- Docker Compose

## Local development
1. Copy `.env.example` to `.env`.
2. Replace `API_TOKEN` with a long random secret.
3. Set `CORS_ORIGINS` to the frontend origin.
4. Run `docker compose up --build`.
5. Open `http://localhost:5173`.

API liveness: `http://localhost:8000/health`  
API readiness: `http://localhost:8000/ready`  
API docs: `http://localhost:8000/docs`

## Automated checks

GitHub Actions builds the frontend, compiles the backend, and runs backend tests for URL validation, redirect handling, download limits, checksums, authentication, retry validation, and batch exports.

## Server deployment
Run the API, Redis and workers on a persistent VPS with Docker Compose. The compose worker service starts the number of processes configured by `MAX_CONCURRENT_DOWNLOADS` (default 3). Mount persistent storage for `/data`. Put the API behind HTTPS and configure a strong `API_TOKEN`.

Netlify hosts the frontend only. Connect this repository to a Netlify site with:
- Base directory: `frontend`
- Build command: `npm run build`
- Publish directory: `dist`
- Environment variable: `VITE_API_BASE_URL=https://YOUR-API-HOST`

Also set `CORS_ORIGINS` on the API server to the exact Netlify origin.

## Important operational notes
- `MAX_DOWNLOAD_BYTES` defaults to 2 GiB per file. Set it to `0` only if you deliberately want unlimited downloads.
- Configure storage quotas and monitor the persistent `/data` volume. Batch downloads can still consume substantial disk space.
- Do not expose Redis or the worker service publicly.
- URL validation is not a substitute for network isolation. If the API accepts URLs from untrusted users, enforce outbound network rules at the host or container layer as an additional SSRF boundary.
- Use HTTPS and keep the API token secret.

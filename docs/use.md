# LucidTrend — CLI & API Operations Guide

## 1. CLI Commands (`main.py` & `tools/cli.py`)

Run commands from inside `lucid-trend/` using `uv`:

```bash
# Run a single autonomous slot-based publish cycle
uv run python main.py --once

# Run a targeted category dispatch
uv run python main.py --once --category="Finance & Markets"

# Start the continuous scheduler + FastAPI management server
uv run python main.py

# Start the FastAPI management server only (default 0.0.0.0:8000)
uv run python main.py --server
```

Remote CLI management (`tools/cli.py`):

```bash
# Check system status & active Gemini key quota
uv run python tools/cli.py status

# Trigger a remote pipeline run
uv run python tools/cli.py pipeline --with db email image

# Send a test Firebase push notification
uv run python tools/cli.py push-test --title "Test Alert" --post-id "sample-slug"

# Generate an image via the server endpoint
uv run python tools/cli.py generate-image --title "Global Bond Market Selloff"

# Rotate API_SECRET_KEY (requires current X-API-Key + MASTER_PASSWORD)
uv run python tools/cli.py rotate-key --master-password "<MASTER_PASSWORD>"
```

---

## 2. Management API Endpoints (`api/server.py`)

All endpoints require `X-API-Key: <API_SECRET_KEY>` or `Authorization: Bearer <API_SECRET_KEY>`.

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/v1/status` | System health, active Gemini model/key, schedule state |
| `POST` | `/api/v1/pipeline/run` | Trigger research, DB write, email, and image tasks |
| `POST` | `/api/v1/image/generate` | Retrieve/generate a single image and return temp URL / base64 |
| `POST` | `/api/v1/push/test` | Send a test Firebase FCM push notification |
| `POST` | `/api/v1/schedule/reshuffle` | Reshuffle daily daemon schedule slots |
| `POST` | `/api/v1/cleanup/temp` | Purge temporary files |
| `POST` | `/api/v1/auth/rotate-key` | Rotate `API_SECRET_KEY` using `MASTER_PASSWORD` |

---

## 3. Required GitHub Actions Secrets (`AnamolZ/lucid-trend`)

| Secret / Variable | Type | Purpose |
| :--- | :--- | :--- |
| `GOOGLE_API_KEY` / `GOOGLE_API_KEYS` | Secret | Gemini AI synthesis, real-photo curation, and IG captions |
| `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` | Secret | Master libSQL database |
| `UNSPLASH_ACCESS_KEY` | Secret | Primary Unsplash real photography search |
| `CLOUDFLARE_ACCOUNTS` | Secret | Workers AI image generation backup (`account_id:token`) |
| `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | Secret | Cloudflare R2 media uploads & history persistence |
| `R2_BUCKET_NAME`, `R2_PUBLIC_URL`, `R2_ENABLED` | Variable | Optional overrides (`newsmacro-media`, `https://cdn.newsmacro.com`, `true`) |
| `PAT_TOKEN` | Secret | Push baked JSON into `AnamolZ/news-macro` |
| `GIT_COMMIT_NAME`, `GIT_COMMIT_EMAIL` | Secret | Vercel-linked Git author identity for private `news-macro` deploys |
| `FIREBASE_SERVICE_ACCOUNT` | Secret | Mobile FCM push notifications |
| `IG_USER_ID`, `PAGE_ACCESS_TOKEN` | Secret | Instagram Graph API publishing (`@thenewsmacro`) |
| `VERCEL_TOKEN`, `VERCEL_PROJECT_ID` | Secret | Old Vercel deployment pruning |

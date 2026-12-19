# LucidTrend — Autonomous News & Media Engine

**LucidTrend** is the autonomous AI newsroom backend powering **[News Macro](https://www.newsmacro.com)**, its Android app, and `@thenewsmacro` social channels. It scouts live developments, synthesizes structured articles via Gemini AI, prioritizes verified real photography (with Cloudflare Workers AI as backup), generates neural audio narration, uploads media to Cloudflare R2, bakes static edge JSON payloads, and delivers push alerts, newsletters, and Instagram cards.

---

## Architecture Overview

```mermaid
flowchart LR
    A["GitHub Actions / CLI (--once)"] --> B["LiveScout (24h RSS Feeds)"]
    B --> C["RootAgentEngine (Gemini Multi-Key Failover)"]
    C --> D["Semantic Dedup & Turso (libSQL)"]
    D --> E["RealPhotoFinder (Wiki / Unsplash / Openverse)"]
    E -->|No match| F["Cloudflare AI (FLUX.1 / SDXL Backup)"]
    E --> G["Edge TTS (.m4a) + R2 CDN (cdn.newsmacro.com)"]
    F --> G
    D --> H["Static Baker (feed.json, posts/*.json, search-index.json)"]
    H --> I["news-macro (Vercel Edge Web + API)"]
    D --> J["Firebase FCM Push (com.newspluk.app)"]
    G --> K["Instagram (@thenewsmacro Finance/Crypto)"]
```

---

## Key Capabilities

- **Multi-Key Gemini Failover:** Automatically blacklists dead keys (`401`/`403`) and cascades across model tiers (`gemini-3-flash-preview` -> `gemini-flash-lite-latest` -> `gemini-flash-latest`) in `config/model_pool.py`.
- **Real-Photography-First Image Pipeline:** Searches Wikipedia PageImages, Unsplash, and Openverse, verifies context + visual diversity with Gemini Vision (`meta/real_image_history.json` in R2), falls back to Cloudflare Workers AI only when no real photo passes, and keeps deterministic topic imagery as final safety net.
- **Turso (libSQL) Persistence & Cleanup:** Enforces strict SQL statement error checks, upserts articles, maintains `"Breaking News"` on the latest 8 posts (< 24h), and purges records older than `RETENTION_DAYS` (default `90`) alongside orphaned R2 objects.
- **Edge-Static JSON Baking:** Generates `feed.json` (latest 56 posts), `posts/<slug>.json`, and `search-index.json` into `news-macro/public/api/` with deterministic SEO keyword extraction (`enhance_feed_seo.py`).
- **Targeted Distribution:** Dispatches HTML newsletters via Brevo SMTP, rich FCM notifications to Android (`newsmacro://post/<id>`), and `1080x1350` branded cards to [@thenewsmacro](https://www.instagram.com/thenewsmacro/) (with 24h freshness and 3-layer R2 + live IG duplicate protection).

---

## Project Structure

```text
lucid-trend/
├── .github/workflows/
│   └── scheduled_publish.yml   # CI pipeline (scout -> bake -> deploy -> push -> IG)
├── api/
│   └── server.py               # FastAPI management server (port 8000)
├── config/
│   ├── config.py               # Monograph editorial instructions & JSON schema
│   ├── constants.py            # AI author personas, topic pools, anti-cliche filters
│   ├── logging_config.py       # Rotating console/file logger & transport noise filter
│   └── model_pool.py           # Shared google-genai multi-key & model tier coordinator
├── docs/
│   ├── mechanism.md            # Pipeline mechanics and stage breakdown
│   └── use.md                  # CLI, API endpoints, and GitHub Actions secrets guide
├── engine/
│   ├── agent_engine.py         # Async Google ADK runner with retry/backoff/failover
│   ├── live_scout.py           # Live RSS feed & Google News intelligence scout
│   ├── root_agent.py           # Two-stage discovery & synthesis coordinator
│   └── slot_coordinator.py     # Time-slot category rotation
├── scripts/
│   └── enhance_feed_seo.py     # Deterministic SEO metadata enrichment for feed JSON
├── service/
│   ├── audio/synthesizer.py    # Edge TTS .m4a narration synthesis + R2 upload
│   ├── cleanup/temp_cleaner.py # Shared TEMP_DIR management & expiry cleaner
│   ├── data_cleaning/gemini.py # Zero-token local extractor + semantic dedup
│   ├── emails/                 # Direct subscriber briefing & Brevo SMTP transport
│   ├── export/static_baker.py  # Turso -> static JSON baker & R2 image uploader
│   ├── image_helper/           # Real photo finder (tier 1) + Cloudflare AI (tier 2)
│   ├── instagram/publisher.py  # IG card renderer, Graph API publisher & CI helpers
│   ├── notifications/          # Firebase Admin FCM push notification dispatcher
│   ├── posts/insert_posts.py   # DB upsert + parallel visual/audio asset workers
│   ├── scheduler/              # Continuous daemon scheduler & slot reshuffling
│   ├── storage/r2_client.py    # Async aioboto3 Cloudflare R2 storage client
│   ├── telemetry/              # Multi-key RPM/daily quota tracker
│   └── tursodb/client.py       # Turso HTTP pipeline client & R2 orphan cleanup
├── template/
│   └── notify_subscriber.py    # Escaped HTML daily briefing email template
├── tools/
│   ├── cleanup_vercel.py       # Prunes old Vercel deployments (keeps live + rollback)
│   └── cli.py                  # Authenticated remote management CLI client
├── main.py                     # CLI (`--once`, `--now`, `--server`) & daemon entrypoint
└── pyproject.toml              # Python 3.11+ uv project configuration
```

---

## Local Development

1. **Install dependencies:**
   ```bash
   uv sync
   ```
2. **Configure environment variables:**
   Copy `.env.example` to `.env` and populate Gemini, Turso, Unsplash, Cloudflare Workers AI/R2, Brevo SMTP, Firebase, and Instagram credentials.
3. **Run a single autonomous publish cycle:**
   ```bash
   uv run python main.py --once
   ```
4. **Bake static JSON payloads manually:**
   ```bash
   uv run python -c "import asyncio; from service.export.static_baker import bake_static_payloads; print(asyncio.run(bake_static_payloads()))"
   ```
5. **Start the management API server:**
   ```bash
   uv run python main.py --server
   ```

---

## Documentation

- [System Mechanism & Pipeline Flow](docs/mechanism.md)
- [CLI & API Operations Guide](docs/use.md)
- [Full Cross-Repo Architecture](../ARCHITECTURE.md)

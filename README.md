# LucidTrend — Autonomous News & Media Engine

**LucidTrend** is the autonomous backend publishing pipeline powering **[News Macro](https://www.newsmacro.com)**. It scouts live global news, synthesizes publication-ready dispatches with Gemini AI, generates imagery and neural audio narration, stores media in Cloudflare R2, bakes edge-static JSON feeds, and dispatches mobile push notifications and Instagram updates.

---

## Architecture Overview

```mermaid
flowchart LR
    A["GitHub Actions / CLI"] --> B["LiveScout (RSS & Feeds)"]
    B --> C["Gemini AI (Multi-Key Pool)"]
    C --> D["Turso (libSQL Master DB)"]
    D --> E["Cloudflare AI + Edge TTS"]
    E --> F["Cloudflare R2 (cdn.newsmacro.com)"]
    D --> G["Static Baker (feed.json, posts/*.json)"]
    G --> H["news-macro (Vercel Edge Site)"]
    D --> I["Firebase FCM (Mobile Push)"]
    F --> J["Instagram (@newsmacro_ Finance/Crypto)"]
```

---

## Key Capabilities

- **Multi-Key Gemini Failover:** Automatically rotates across `GOOGLE_API_KEYS` and cascades model tiers on rate limits or timeouts.
- **Turso (libSQL) Persistence:** Stores full dispatches with a configurable retention window (`RETENTION_DAYS`, default `90`) and purges expired records alongside orphaned R2 assets.
- **Cloudflare R2 Media CDN:** Uploads desktop `.jpg`, mobile `.webp`, Shorts `_shorts.jpg`, Instagram `-ig.jpg`, and Edge TTS `.m4a` files to `cdn.newsmacro.com` with `immutable` 1-year cache headers.
- **Edge-Static JSON Baking:** Generates `feed.json` (latest 56 stories), `posts/<slug>.json`, `search-index.json`, and `shorts.json` into `news-macro/public/api/`.
- **Targeted Social & Mobile Delivery:** Sends rich FCM push notifications to Android users (`com.newspluk.app`) and publishes Finance, Economy, and Crypto dispatches as `1080×1350` branded news cards to `@newsmacro_`.

---

## Project Layout

```text
lucid-trend/
├── .github/workflows/
│   └── scheduled_publish.yml   # Autonomous CI pipeline (scout -> bake -> push -> notify -> IG)
├── api/
│   └── server.py               # FastAPI management server
├── config/
│   ├── config.py               # Agent instruction & runtime configs
│   ├── constants.py            # Editorial desks, AI authors, and canonical URLs
│   ├── logging_config.py       # Rotating console/file logger
│   ├── model_pool.py           # Multi-key & model tier failover coordinator
│   └── settings.py             # Schedule slots and environment settings
├── engine/
│   ├── agent_engine.py         # Async Gemini ADK runner with retry/failover
│   ├── live_scout.py           # Real-time RSS & news intelligence scout
│   └── root_agent.py           # Two-stage discovery + synthesis coordinator
├── scripts/
│   └── enhance_feed_seo.py     # Feed JSON SEO enrichment pass
├── service/
│   ├── audio/synthesizer.py    # Edge TTS narration + R2 upload
│   ├── data_cleaning/gemini.py # Extraction & duplicate detection
│   ├── emails/                 # Brevo SMTP newsletter dispatchers
│   ├── export/static_baker.py  # Static JSON baker + R2 image variant uploader
│   ├── image_helper/           # Cloudflare Workers AI FLUX.1 image generator
│   ├── instagram/publisher.py  # 1080x1350 IG card renderer + Graph API publisher
│   ├── notifications/          # Firebase Admin FCM push service
│   ├── posts/insert_posts.py   # DB upsert + background asset workers
│   ├── storage/r2_client.py    # Async aioboto3 Cloudflare R2 client
│   └── tursodb/client.py       # Turso HTTP pipeline client
├── main.py                     # CLI & scheduler entry point
└── pyproject.toml              # Python 3.11+ uv dependencies
```

---

## Local Development

1. **Install dependencies** using `uv`:
   ```bash
   uv sync
   ```
2. **Configure environment variables:**
   Copy `.env.example` to `.env` and populate your Gemini, Turso, Cloudflare R2, Brevo SMTP, and Firebase credentials.
3. **Run a single autonomous cycle:**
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

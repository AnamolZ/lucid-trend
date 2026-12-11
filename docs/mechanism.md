# LucidTrend — System Mechanism & Pipeline Architecture

This document describes how **LucidTrend** discovers news, generates media assets, persists content, and delivers dispatches to **News Macro** (`https://www.newsmacro.com`), the Android app, and Instagram.

---

## End-to-End Pipeline Flow

```mermaid
sequenceDiagram
    participant GHA as GitHub Actions
    participant Scout as LiveScout
    participant Gemini as Gemini AI Pool
    participant Turso as Turso (libSQL)
    participant R2 as Cloudflare R2
    participant Web as news-macro (Vercel)
    participant App as Android App & IG

    GHA->>Scout: 1. Fetch 24h RSS developments
    Scout->>Gemini: 2. Synthesize structured JSON article
    Gemini->>Turso: 3. Store article & purge >90d rows (+ R2 cleanup)
    Turso->>R2: 4. Upload FLUX.1 (.jpg/.webp/_shorts.jpg) & Edge TTS (.m4a)
    Turso->>Web: 5. Bake feed.json, posts/*.json, search-index.json
    Web-->>App: 6. Vercel deploys & updates sitemap.xml
    GHA->>App: 7. Send FCM push + post Finance/Crypto IG card
```

---

## Stage Breakdown

1. **Idempotency Guard (`scheduled_publish.yml`)**
   - Inspects `news-macro/public/api/feed.json`. On scheduled runs, if the latest article is under 2 hours old, execution is skipped cleanly to prevent duplicates.
2. **Scouting & Synthesis (`engine/live_scout.py`, `engine/root_agent.py`)**
   - Fetches live RSS stories for the active category slot and excludes the 15 most recent published titles.
   - `AgentEngine` synthesizes a full markdown article using `KeyModelCoordinator` for automatic API key and model rotation.
3. **Database Persistence & Retention (`service/tursodb/client.py`, `service/posts/insert_posts.py`)**
   - Upserts the article into Turso `posts`, enforces the latest 8 `"Breaking News"` tags, and deletes expired records older than `RETENTION_DAYS` (90 days) along with their R2 assets.
4. **Media Generation & Cloudflare R2 (`service/image_helper/`, `service/audio/synthesizer.py`, `service/storage/r2_client.py`)**
   - Generates editorial photography via Cloudflare Workers AI (`flux-1-schnell`) and audio narration via `edge-tts` (`en-US-AvaNeural`).
   - `R2Client` uploads variants to `newsmacro-media` (`https://cdn.newsmacro.com`) with `Cache-Control: public, max-age=31536000, immutable`.
5. **Static Edge Baking (`service/export/static_baker.py`)**
   - Produces lightweight JSON payloads (`feed.json`, `posts/<id>.json`, `search-index.json`, `shorts.json`) inside `news-macro/public/api/` and runs `enhance_feed_seo.py`.
6. **Downstream Distribution**
   - **Website:** Pushing `news-macro/public/api/` triggers Vercel deployment and sitemap generation.
   - **Mobile Push:** `service/notifications/push_service.py` broadcasts FCM notifications using `newsmacro://post/<id>` deep links.
   - **Instagram:** `service/instagram/publisher.py` filters for Finance, Economy, and Crypto stories, generates a `1080×1350` branded card (`-ig.jpg`), uploads it to R2, and publishes via the Instagram Graph API.

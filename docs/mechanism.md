# LucidTrend — System Mechanism & Pipeline Architecture

This document explains how **LucidTrend** discovers news, selects photography, synthesizes audio, persists data, and distributes updates across **[News Macro](https://www.newsmacro.com)**, the Android app, and Instagram (`@thenewsmacro`).

---

## End-to-End Pipeline Flow

```mermaid
sequenceDiagram
    participant GHA as GitHub Actions
    participant Scout as LiveScout
    participant Gemini as Gemini Pool (google-genai / ADK)
    participant Turso as Turso (libSQL)
    participant Media as RealPhotoFinder / CF AI / EdgeTTS
    participant R2 as Cloudflare R2
    participant Web as news-macro (Vercel)
    participant AppIG as Android Push & IG

    GHA->>Scout: 1. Fetch 24h RSS developments for slot
    Scout->>Gemini: 2. Synthesize structured monograph JSON
    Gemini->>Turso: 3. Pre-insert dedup + upsert post & purge >90d
    Turso->>Media: 4. Wiki/Unsplash/Openverse real photo (CF AI backup) + .m4a audio
    Media->>R2: 5. Upload desktop .jpg, mobile .webp, _shorts.jpg, .m4a
    Turso->>Web: 6. Bake feed.json, posts/*.json, search-index.json
    Web-->>AppIG: 7. Deploy to Vercel + trigger sitemap
    GHA->>AppIG: 8. Send FCM push + publish Finance/Crypto card to @thenewsmacro
```

---

## Stage Breakdown

1. **Idempotency & Execution Gating (`scheduled_publish.yml`, `main.py`)**
   - On cron runs, `check_idempotency` skips if the latest story in `news-macro/public/api/feed.json` is under 2 hours old.
   - `main.py --once` sets `published=true/false` in `GITHUB_OUTPUT`, writes `lucid_last_published_ids.json`, and exits non-zero if `run_daily_cycle()` returns `False`, guaranteeing downstream deploy/push/IG steps never publish stale stories.
2. **Scouting & Synthesis (`engine/live_scout.py`, `engine/root_agent.py`)**
   - Pulls live RSS stories for the active category slot while excluding recent titles.
   - `AgentEngine` executes Gemini ADK with automatic `401`/`403` key blacklisting, `404` model cascading (`gemini-3-flash-preview` -> `gemini-flash-lite-latest`), and bounded backoff.
3. **Database Persistence & Retention (`service/tursodb/client.py`, `service/posts/insert_posts.py`)**
   - Pre-insert semantic dedup filters duplicates before writing.
   - Upserts into Turso `posts`, enforces `"Breaking News"` on at most the latest 8 stories (< 24h), and purges records older than `RETENTION_DAYS` (90 days) **after** insert succeeds, cleaning matching R2 objects.
4. **Media Retrieval & Cloudflare R2 (`service/image_helper/`, `service/audio/synthesizer.py`, `service/storage/r2_client.py`)**
   - `fetch_or_generate_image` searches Wikipedia PageImages, Unsplash, and Openverse, screens candidates via Gemini Vision against `meta/real_image_history.json` in R2, and falls back to Cloudflare Workers AI FLUX.1/SDXL-Lightning only when no suitable real photo exists.
   - `synthesizer.py` generates `.m4a` narration with `edge-tts` (`en-US-AvaNeural`) and uploads all image/audio variants to R2 (`https://cdn.newsmacro.com`) with 1-year `immutable` cache headers.
5. **Static Edge Baking (`service/export/static_baker.py`, `scripts/enhance_feed_seo.py`)**
   - Writes `feed.json` (latest 56 articles), `posts/<slug>.json`, and `search-index.json` into `news-macro/public/api/` with deterministic JSON-LD and keyword metadata.
6. **Downstream Distribution**
   - **Website:** Pushing `news-macro/public/api/` deploys static payloads to Vercel CDN and triggers `sitemap.xml` regeneration.
   - **Newsletter & Mobile Push:** `service/emails/notify_subscriber.py` dispatches Brevo SMTP briefings directly, and `service/notifications/push_service.py` broadcasts FCM notifications using `newsmacro://post/<id>`.
   - **Instagram (`service/instagram/publisher.py`):** Filters for Finance, Economy, Markets, or Crypto posts published within 24 hours, verifies non-duplication against R2 (`meta/ig_published_history.json`) and live IG media, renders a `1080x1350` branded card (`-ig.jpg`), uploads to R2, and publishes to `@thenewsmacro`.

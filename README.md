# News Macro Engine (`lucid-trend`)

Autonomous newsroom intelligence pipeline that scouts live developments, synthesizes editorial monographs, sources verified photography, generates neural voice narration, and distributes dispatches across web, Android, email, and Instagram.

**Repository:** `AnamolZ/lucid-trend` · **Runtime:** Python 3.11+ (`uv`) · **Outputs:** [newsmacro.com](https://www.newsmacro.com) · Android · [@thenewsmacro](https://www.instagram.com/thenewsmacro/)

---

## Pipeline Architecture

```mermaid
flowchart LR
    Scout["LiveScout (24h RSS)"] --> ADK["Gemini ADK (Failover Pool)"]
    ADK --> Dedup["Semantic Dedup & Turso"]
    Dedup --> Media["Real Photo Finder / CF AI Backup + Edge TTS"]
    Media --> R2["Cloudflare R2 (cdn.newsmacro.com)"]
    Dedup --> Baker["Static Baker & SEO Enricher"]
    Baker --> Web["AnamolZ/news-macro (Vercel)"]
    Dedup --> Push["FCM Push & Brevo SMTP"]
    R2 --> IG["Instagram Publisher (@thenewsmacro)"]
```

---

## Structure

```text
├── .github/workflows/scheduled_publish.yml   # Autonomous CI orchestration
├── api/server.py                             # Authenticated FastAPI management server
├── config/                                   # Prompts, author personas, logging, Gemini failover pool
├── docs/                                     # mechanism.md, use.md
├── engine/                                   # LiveScout, ADK AgentEngine, RootAgent, SlotCoordinator
├── scripts/enhance_feed_seo.py               # Deterministic JSON-LD & keyword pass
├── service/                                  # Audio, dedup, SMTP email, baker, image, IG, FCM, R2, Turso
├── template/notify_subscriber.py             # Escaped HTML briefing template
├── tools/                                    # Remote CLI (cli.py) & Vercel retention pruner
├── main.py                                   # CLI (--once, --now, --server) & scheduler daemon
└── pyproject.toml                            # uv dependency manifest
```

---

## Operations

```bash
uv sync
uv run python main.py --once                         # Single slot-based dispatch
uv run python main.py --once --category="Finance"    # Targeted category dispatch
uv run python main.py --server                       # Management API server (:8000)
```

- **References:** [docs/mechanism.md](docs/mechanism.md) · [docs/use.md](docs/use.md) · [.env.example](.env.example)

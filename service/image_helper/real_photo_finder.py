"""Verified real-world photograph retrieval with multi-source search, Gemini Vision verification, and anti-repetition history."""

from __future__ import annotations

import asyncio
import concurrent.futures
import io
import json
import logging
import os
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image

from service.storage.r2_client import get_r2_client

load_dotenv()

logger = logging.getLogger(__name__)

_DEAD_KEYS: set[str] = set()
_WORKING_KEY: Optional[str] = None

HISTORY_R2_KEY = "meta/real_image_history.json"
HISTORY_LIMIT = 30
LOCAL_HISTORY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data",
    "real_image_history.json",
)
_UNSAFE_WIKI_TERMS = (
    "shooting", "massacre", "attack", "killing", "murder",
    "bombing", "memorial", "tragedy", "disaster", "crash", "riot",
)


def _run_coro(coro):
    """Run an async coroutine safely whether or not an event loop is already running."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result(timeout=20)
    return asyncio.run(coro)


def _load_history() -> List[Dict[str, str]]:
    """Load recent real-photo history from R2 (with local file fallback) to prevent repeat imagery."""
    try:
        r2 = get_r2_client()
        if r2 and r2.is_available:
            raw = _run_coro(r2.download_bytes(HISTORY_R2_KEY))
            if raw:
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, list):
                    return parsed[-HISTORY_LIMIT:]
    except Exception as exc:
        logger.debug("[RealPhoto] R2 history load skipped: %s", exc)

    if os.path.exists(LOCAL_HISTORY_PATH):
        try:
            with open(LOCAL_HISTORY_PATH, "r", encoding="utf-8") as f:
                parsed = json.load(f)
                if isinstance(parsed, list):
                    return parsed[-HISTORY_LIMIT:]
        except Exception:
            pass
    return []


def _save_history(entries: List[Dict[str, str]]) -> None:
    """Persist trimmed recent real-photo history to R2 (and local fallback)."""
    trimmed = entries[-HISTORY_LIMIT:]
    payload = json.dumps(trimmed, ensure_ascii=False, indent=2).encode("utf-8")

    try:
        r2 = get_r2_client()
        if r2 and r2.is_available:
            _run_coro(
                r2.upload_bytes(
                    payload,
                    HISTORY_R2_KEY,
                    content_type="application/json",
                    cache_control="no-cache",
                )
            )
            return
    except Exception as exc:
        logger.warning("[RealPhoto] Failed saving R2 history: %s", exc)

    try:
        os.makedirs(os.path.dirname(LOCAL_HISTORY_PATH), exist_ok=True)
        with open(LOCAL_HISTORY_PATH, "wb") as f:
            f.write(payload)
    except Exception:
        pass


def _get_gemini_keys() -> List[str]:
    raw = ",".join(
        filter(
            None,
            [
                os.getenv("GOOGLE_API_KEYS", ""),
                os.getenv("GEMINI_API_KEY_POOL", ""),
                os.getenv("GOOGLE_API_KEY", ""),
                os.getenv("GEMINI_API_KEY", ""),
            ],
        )
    )
    keys: List[str] = []
    for k in raw.split(","):
        k = k.strip()
        if k and k not in keys and k not in _DEAD_KEYS:
            keys.append(k)
    if _WORKING_KEY and _WORKING_KEY in keys:
        keys.remove(_WORKING_KEY)
        keys.insert(0, _WORKING_KEY)
    return keys


def _gemini_generate(
    contents: Any,
    models: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-2.5-flash-lite"),
) -> str:
    global _WORKING_KEY
    keys = _get_gemini_keys()
    if not keys:
        raise RuntimeError("No valid Gemini API keys configured.")

    last_err: Optional[Exception] = None
    for model in models:
        for key in list(keys):
            if key in _DEAD_KEYS:
                continue
            try:
                client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=20000))
                resp = client.models.generate_content(model=model, contents=contents)
                text = (resp.text or "").strip()
                if text:
                    _WORKING_KEY = key
                    return text
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if "API_KEY_INVALID" in msg or "403" in msg or "PERMISSION_DENIED" in msg:
                    _DEAD_KEYS.add(key)
                logger.warning("[RealPhoto] Gemini (%s) attempt failed: %s", model, msg[:140])
    raise RuntimeError(f"All Gemini attempts failed: {last_err}")


def extract_visual_queries(
    title: str,
    summary: str,
    category: str = "",
    recent_scenes: Optional[List[str]] = None,
) -> Dict[str, List[str]]:
    """Convert an article headline and summary into concrete, non-repetitive photo search queries."""
    avoid_block = ""
    if recent_scenes:
        joined = "; ".join(recent_scenes[-8:])
        avoid_block = (
            "\n3. ANTI-REPETITION RULE: Recently published posts already used these visual scenes:\n"
            f"   [{joined}]\n"
            "   Pick DIFFERENT visual angles, landmarks, and subjects so consecutive posts stay visually varied.\n"
        )

    prompt = (
        "You are a photo desk editor for a global financial, crypto, geopolitics, and tech news outlet.\n"
        "Convert this article into real-world photographic search queries.\n\n"
        "Rules:\n"
        "1. Return ONLY valid JSON with two keys:\n"
        '   - "unsplash_queries": 3 distinct, concrete (2-5 words) photographic scene phrases matching THIS story '
        '(e.g. "federal reserve washington", "cargo container port", "stock market monitor desk", '
        '"bitcoin hardware wallet", "semiconductor silicon cleanroom", "diplomatic summit flags"). '
        "Cover different visual angles.\n"
        '   - "wikipedia_entities": 0-2 exact real-world company, organization, place, or public figure names featured in the story '
        '(e.g. ["BlackRock"], ["Nvidia"], ["Federal Reserve"]). Empty list if none.\n'
        "2. Avoid terms that return cartoons, 3D renders, or illustrations."
        f"{avoid_block}\n"
        f"Category: {category}\n"
        f"Title: {title}\n"
        f"Summary: {summary[:500]}"
    )

    try:
        raw = _gemini_generate(prompt)
        match = re.search(r"\{[\s\S]*\}", raw)
        if match:
            parsed = json.loads(match.group(0))
            u_q = [str(q).strip() for q in parsed.get("unsplash_queries", []) if str(q).strip()][:3]
            w_q = [str(q).strip() for q in parsed.get("wikipedia_entities", []) if str(q).strip()][:2]
            if u_q:
                return {"unsplash_queries": u_q, "wikipedia_entities": w_q}
    except Exception as exc:
        logger.warning("[RealPhoto] Query extraction fallback: %s", exc)

    words = [w for w in re.findall(r"[A-Za-z0-9]+", title or "") if len(w) > 3][:4]
    return {"unsplash_queries": [" ".join(words) or "financial market news"], "wikipedia_entities": []}


def search_unsplash(query: str, per_page: int = 5) -> List[Dict[str, Any]]:
    """Search Unsplash for high-resolution editorial photography."""
    key = (os.getenv("UNSPLASH_ACCESS_KEY") or "").strip()
    if not key:
        return []

    encoded = urllib.parse.quote(query)
    url = (
        f"https://api.unsplash.com/search/photos"
        f"?query={encoded}&per_page={per_page}&content_filter=high&order_by=relevant"
    )
    results: List[Dict[str, Any]] = []
    try:
        resp = requests.get(
            url,
            headers={"Authorization": f"Client-ID {key}", "User-Agent": "NewsMacro/1.0"},
            timeout=12,
        )
        resp.raise_for_status()
        for item in resp.json().get("results", []):
            if item.get("asset_type") == "illustration":
                continue
            desc = f"{item.get('alt_description') or ''} {item.get('description') or ''}".lower()
            if any(bad in desc for bad in ("3d render", "illustration", "cartoon", "vector", "ai generated")):
                continue
            w = int(item.get("width") or 0)
            h = int(item.get("height") or 0)
            if w < 800 or h < 600:
                continue
            urls = item.get("urls") or {}
            user = item.get("user") or {}
            results.append(
                {
                    "photo_id": f"unsplash:{item.get('id')}",
                    "source": "Unsplash",
                    "query": query,
                    "title": item.get("alt_description") or item.get("description") or query,
                    "url": urls.get("regular") or urls.get("full"),
                    "thumb_url": urls.get("small") or urls.get("regular"),
                    "credit": user.get("name") or "Unsplash",
                }
            )
    except Exception as exc:
        logger.warning("[RealPhoto] Unsplash search failed for '%s': %s", query, exc)
    return results


def search_wikipedia_images(entity: str, limit: int = 2) -> List[Dict[str, Any]]:
    """Fetch real encyclopedic photographs for named entities via Wikipedia PageImages API."""
    if not entity:
        return []
    encoded = urllib.parse.quote(entity)
    url = (
        f"https://en.wikipedia.org/w/api.php?action=query&generator=search"
        f"&gsrsearch={encoded}&gsrlimit={limit}&prop=pageimages|info"
        f"&piprop=thumbnail&pithumbsize=1200&inprop=url&format=json"
    )
    results: List[Dict[str, Any]] = []
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "NewsMacro/1.0 (https://www.newsmacro.com)"},
            timeout=12,
        )
        resp.raise_for_status()
        pages = (resp.json().get("query") or {}).get("pages") or {}
        for page in pages.values():
            page_title = page.get("title") or entity
            if any(term in page_title.lower() for term in _UNSAFE_WIKI_TERMS):
                continue
            thumb = page.get("thumbnail") or {}
            img_url = thumb.get("source") or ""
            w = int(thumb.get("width") or 0)
            h = int(thumb.get("height") or 0)
            lower = img_url.lower()
            if not img_url or lower.endswith((".svg", ".gif")) or "logo" in lower:
                continue
            if w < 600 or h < 400:
                continue
            results.append(
                {
                    "photo_id": f"wiki:{page.get('pageid')}",
                    "source": "Wikipedia",
                    "query": entity,
                    "title": page_title,
                    "url": img_url,
                    "thumb_url": img_url,
                    "credit": f"Wikipedia ({page_title})",
                }
            )
    except Exception as exc:
        logger.warning("[RealPhoto] Wikipedia search failed for '%s': %s", entity, exc)
    return results


def search_openverse(query: str, limit: int = 4) -> List[Dict[str, Any]]:
    """Search Openverse zero-auth Creative Commons photo index."""
    if not query:
        return []
    encoded = urllib.parse.quote(query)
    url = f"https://api.openverse.org/v1/images/?q={encoded}&page_size={limit}&mature=false"
    results: List[Dict[str, Any]] = []
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "NewsMacro/1.0 (https://www.newsmacro.com)"},
            timeout=12,
        )
        resp.raise_for_status()
        for item in resp.json().get("results", []):
            img_url = item.get("url") or ""
            thumb_url = item.get("thumbnail") or img_url
            w = int(item.get("width") or 0)
            h = int(item.get("height") or 0)
            lower = img_url.lower()
            if not img_url or lower.endswith((".svg", ".gif")):
                continue
            if w and h and (w < 600 or h < 400):
                continue
            results.append(
                {
                    "photo_id": f"openverse:{item.get('id')}",
                    "source": "Openverse",
                    "query": query,
                    "title": item.get("title") or query,
                    "url": img_url,
                    "thumb_url": thumb_url,
                    "credit": item.get("creator") or item.get("source") or "Openverse",
                }
            )
    except Exception as exc:
        logger.warning("[RealPhoto] Openverse search failed for '%s': %s", query, exc)
    return results


def _download_image(url: str) -> Optional[Tuple[bytes, str]]:
    """Download image bytes and validate integrity via Pillow."""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "NewsMacro/1.0 (https://www.newsmacro.com)"},
            timeout=15,
        )
        resp.raise_for_status()
        ct = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip().lower()
        data = resp.content
        if len(data) <= 2000 or not ct.startswith("image/"):
            return None
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        return data, ct
    except Exception as exc:
        logger.warning("[RealPhoto] Image download/verify failed for %s: %s", url, exc)
        return None


def _shrink_for_vision(raw_bytes: bytes) -> bytes:
    """Resize candidate image to a compact JPEG for fast Gemini Vision inspection."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = im.convert("RGB")
        im.thumbnail((384, 384), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=75)
        return buf.getvalue()


def _interleave_candidates(buckets: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    max_len = max((len(b) for b in buckets), default=0)
    for idx in range(max_len):
        for bucket in buckets:
            if idx < len(bucket):
                out.append(bucket[idx])
    return out


def verify_and_pick_best(
    title: str,
    summary: str,
    candidates: List[Dict[str, Any]],
    recent_scenes: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Use Gemini Vision to select the best genuine photograph matching the news story."""
    downloaded: List[Tuple[Dict[str, Any], bytes]] = []
    for cand in candidates[:8]:
        res = _download_image(cand["thumb_url"])
        if res:
            raw_bytes, mime = res
            if mime in ("image/jpeg", "image/png", "image/webp"):
                downloaded.append((cand, raw_bytes))
        if len(downloaded) >= 5:
            break

    if not downloaded:
        return None

    recent_note = ""
    if recent_scenes:
        recent_note = (
            "- VISUAL VARIETY: Recently published posts already used these scenes: "
            f"[{'; '.join(recent_scenes[-6:])}]. Prefer a candidate with a DIFFERENT setting.\n"
        )

    parts: List[Any] = [
        (
            "You are a photo editor choosing a real-world photograph for a news article and social post.\n"
            f"Headline: {title}\n"
            f"Summary: {summary[:450]}\n\n"
            "Inspect candidates numbered 1..N in order.\n"
            "Criteria:\n"
            "- MUST be a genuine real-world photograph (reject AI art, cartoons, logos, charts, watermarks, or text graphics).\n"
            "- Must visually fit the topic or setting of the news story.\n"
            f"{recent_note}"
            "- Prefer sharp, well-lit, realistic photography.\n\n"
            "Respond ONLY with valid JSON:\n"
            '{"best_index": 1, "score": 8, "is_real_photo": true, "scene_tag": "3-5 word scene label", "reason": "Concise explanation."}\n'
            "If NO image is a good real-photo match, set score <= 4."
        )
    ]

    for idx, (cand, raw_bytes) in enumerate(downloaded, start=1):
        small_jpg = _shrink_for_vision(raw_bytes)
        parts.append(f"Candidate {idx} ({cand['source']} | query='{cand['query']}' | desc='{cand['title']}'):")
        parts.append(types.Part.from_bytes(data=small_jpg, mime_type="image/jpeg"))

    try:
        raw_reply = _gemini_generate(parts)
        match = re.search(r"\{[\s\S]*\}", raw_reply)
        if match:
            verdict = json.loads(match.group(0))
            best_idx = int(verdict.get("best_index", 1))
            score = int(verdict.get("score", 0))
            is_real = bool(verdict.get("is_real_photo", False))
            if not is_real or score < 6:
                logger.info("[RealPhoto] Rejected candidate batch (score=%s, is_real=%s): %s", score, is_real, verdict.get("reason"))
                return None
            if 1 <= best_idx <= len(downloaded):
                chosen = dict(downloaded[best_idx - 1][0])
                chosen["match_score"] = score
                chosen["scene_tag"] = str(verdict.get("scene_tag") or chosen.get("title") or "")
                chosen["match_reason"] = str(verdict.get("reason") or "")
                return chosen
    except Exception as exc:
        logger.warning("[RealPhoto] Gemini vision verification failed: %s", exc)

    return None


def fetch_real_photo(
    title: str,
    description: str = "",
    category: Any = None,
) -> Optional[Tuple[bytes, str]]:
    """Find, verify, download, and record a non-repetitive real photograph for an article.

    Returns (image_bytes, content_type) if a high-confidence real photo is found, else None.
    """
    if not title and not description:
        return None

    cat_str = ", ".join(category) if isinstance(category, list) else str(category or "")
    history = _load_history()
    seen_ids: Set[str] = {str(h.get("photo_id")) for h in history if h.get("photo_id")}
    seen_urls: Set[str] = {str(h.get("url")) for h in history if h.get("url")}
    recent_scenes: List[str] = [str(h.get("scene_tag")) for h in history if h.get("scene_tag")]

    queries = extract_visual_queries(
        title=title or description[:120],
        summary=description or title,
        category=cat_str,
        recent_scenes=recent_scenes,
    )

    buckets: List[List[Dict[str, Any]]] = []

    def _keep(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        kept = []
        for item in items:
            pid = item.get("photo_id") or item["url"]
            if item["url"] in seen_urls or pid in seen_ids:
                continue
            seen_urls.add(item["url"])
            seen_ids.add(pid)
            kept.append(item)
        return kept

    for ent in queries.get("wikipedia_entities", []):
        wiki_hits = _keep(search_wikipedia_images(ent, limit=2))
        if wiki_hits:
            buckets.append(wiki_hits)

    for uq in queries.get("unsplash_queries", [])[:2]:
        uns_hits = _keep(search_unsplash(uq, per_page=5))
        if uns_hits:
            buckets.append(uns_hits)

    for oq in queries.get("unsplash_queries", []):
        if len(buckets) >= 3 and sum(len(b) for b in buckets) >= 5:
            break
        ov_hits = _keep(search_openverse(oq, limit=4))
        if ov_hits:
            buckets.append(ov_hits)

    candidates = _interleave_candidates(buckets)
    if not candidates:
        logger.info("[RealPhoto] No fresh candidates found for '%s'; will use AI fallback.", title)
        return None

    chosen = verify_and_pick_best(title, description or title, candidates, recent_scenes=recent_scenes)
    if not chosen and len(candidates) > 5:
        chosen = verify_and_pick_best(title, description or title, candidates[5:], recent_scenes=recent_scenes)

    if not chosen:
        return None

    full_dl = _download_image(chosen["url"])
    if not full_dl:
        return None

    history.append(
        {
            "photo_id": chosen.get("photo_id") or chosen["url"],
            "url": chosen["url"],
            "scene_tag": chosen.get("scene_tag") or chosen.get("title") or "",
            "title": (title or "")[:120],
        }
    )
    _save_history(history)

    logging.info(
        "[RealPhoto] Selected [%s] photo (%s, score=%s/10, scene='%s') for '%s'.",
        chosen.get("source"),
        chosen.get("credit"),
        chosen.get("match_score"),
        chosen.get("scene_tag"),
        (title or "")[:60],
    )
    return full_dl

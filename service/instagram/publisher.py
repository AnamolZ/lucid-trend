"""Instagram auto-publishing service with lightweight Gemini caption generation."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import textwrap
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from service.data_cleaning.gemini import are_articles_semantic_duplicates
from service.storage.r2_client import get_r2_client

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
REQUEST_TIMEOUT_SECONDS = 30
CONTAINER_POLL_SECONDS = 2
CONTAINER_MAX_POLLS = 15
IG_HISTORY_R2_KEY = "meta/ig_published_history.json"
IG_HISTORY_LIMIT = 100
IG_LOCAL_HISTORY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data",
    "ig_published_history.json",
)
ALLOWED_IG_KEYWORDS = ("finance", "economy", "market", "crypto", "bitcoin", "business")


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """Load a clean sans-serif font across Linux (GitHub Actions) and Windows."""
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def create_ig_card(src_path: str, dst_path: str, title: str, summary: str, logo_path: Optional[str] = None) -> str:
    """Render a 1080x1350 branded Instagram news-card image with gradient, logo, headline, and 1-line subtitle."""
    W, H = 1080, 1350
    im = Image.open(src_path).convert("RGB")
    sw, sh = im.size
    target_ratio = W / H
    if sw / sh > target_ratio:
        nw = int(sh * target_ratio)
        left = (sw - nw) // 2
        im = im.crop((left, 0, left + nw, sh))
    else:
        nh = int(sw / target_ratio)
        top = (sh - nh) // 2
        im = im.crop((0, top, sw, top + nh))
    im = im.resize((W, H), Image.Resampling.LANCZOS)
    im = ImageEnhance.Brightness(im).enhance(1.08)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.2, percent=110, threshold=2)).convert("RGBA")

    font_bold = _load_font(64, bold=True)
    font_sub = _load_font(34, bold=False)

    h_lines = textwrap.wrap((title or "").strip().upper(), width=22)[:3]
    clean_sub = (summary or "").strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", clean_sub, maxsplit=1)
    if parts:
        clean_sub = parts[0].strip()
    s_lines = textwrap.wrap(clean_sub, width=46)
    if len(s_lines) > 4:
        s_lines = s_lines[:4]
        s_lines[-1] = s_lines[-1].rstrip(".,;:") + "..."

    text_top_y = H - 80 - len(s_lines) * 44 - len(h_lines) * 74 - 24
    start_y = max(0, text_top_y - 220)
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(start_y, H):
        t = (y - start_y) / (H - start_y)
        alpha = int(245 * (t ** 0.75))
        gd.line([(0, y), (W, y)], fill=(8, 12, 20, alpha))
    im = Image.alpha_composite(im, grad)

    box_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(box_layer)
    bd.rounded_rectangle([36, text_top_y - 46, W - 36, H - 46], radius=20, fill=(8, 12, 20, 135))
    im = Image.alpha_composite(im, box_layer)

    draw = ImageDraw.Draw(im)

    y = text_top_y
    draw.rectangle([60, y - 24, 160, y - 16], fill=(56, 189, 248, 255))
    for line in h_lines:
        draw.text((60, y), line, font=font_bold, fill=(255, 255, 255, 255))
        y += 74
    y += 14
    for line in s_lines:
        draw.text((60, y), line, font=font_sub, fill=(203, 213, 225, 255))
        y += 44

    im.convert("RGB").save(dst_path, quality=98, subsampling=0)
    return dst_path


def _generate_caption(article: Dict[str, Any]) -> str:
    """Generate a concise Instagram caption with hashtags using Gemini, with a static fallback."""
    title = (article.get("title") or "").strip()
    summary = (article.get("summary") or article.get("description") or article.get("excerpt") or article.get("content") or "").strip()
    raw_cat = article.get("category") or "News"
    if isinstance(raw_cat, list):
        raw_cat = raw_cat[0] if raw_cat else "News"
    category = str(raw_cat).strip() or "News"

    fallback = f"{title}\n\n{summary[:300]}\n\n#{category.replace(' ', '')} #News #Trending #Update"

    prompt = (
        "Write an engaging Instagram caption that summarizes the WHOLE context of this news article "
        "in 5 to 6 concise lines, with a blank line between each line for clean readability, "
        "ending the final line with a thought-provoking question for readers. "
        "Follow with a blank line and 3-5 focused, relevant hashtags that suit the passage. "
        "ANTI-CLICHÉ: Strictly forbid buzzwords ('game-changer', 'revolutionizing', 'must-watch', 'unleash', 'shatters'). "
        "Use plain, concrete language. Avoid all emojis. Plain text only, no markdown.\n\n"
        f"Category: {category}\n"
        f"Title: {title}\n"
        f"Summary: {summary[:800]}"
    )

    try:
        from config.model_pool import generate_text_with_failover

        text = generate_text_with_failover(
            prompt,
            models=("gemini-flash-lite-latest", "gemini-3-flash-preview"),
            config={"max_output_tokens": 350, "temperature": 0.7},
        )
        if text:
            return text[:2200]
    except Exception as exc:
        logging.warning("[InstagramPublish] Gemini caption generation failed: %s", exc)

    return fallback[:2200]


def _publish_single_post(
    ig_user_id: str,
    access_token: str,
    image_url: str,
    caption: str,
) -> Optional[str]:
    """Create, poll, and publish an Instagram media container."""
    create_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media",
        params={
            "image_url": image_url,
            "caption": caption,
            "access_token": access_token,
        },
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if create_resp.status_code >= 400:
        raise RuntimeError(f"Container creation failed ({create_resp.status_code}): {create_resp.text}")

    creation_id = create_resp.json().get("id")
    if not creation_id:
        raise RuntimeError(f"Missing creation_id in response: {create_resp.text}")

    # Optimized polling: Poll until terminal state (FINISHED, ERROR, EXPIRED)
    # Status codes: FINISHED, IN_PROGRESS, ERROR, EXPIRED
    for i in range(1, CONTAINER_MAX_POLLS + 1):
        status_resp = requests.get(
            f"{GRAPH_API_BASE}/{creation_id}",
            params={"fields": "status_code", "access_token": access_token},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if status_resp.status_code >= 400:
            logging.warning(f"[InstagramPublish] Polling status failed ({status_resp.status_code}): {status_resp.text}")
        else:
            status_code = status_resp.json().get("status_code")
            logging.info(f"[InstagramPublish] Media container status [{i}/{CONTAINER_MAX_POLLS}]: {status_code}")

            if status_code == "FINISHED":
                break
            if status_code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Media container reached terminal failure state '{status_code}': {status_resp.text}")

        if i == CONTAINER_MAX_POLLS:
            raise RuntimeError(f"Media container polling timed out after {CONTAINER_MAX_POLLS} attempts.")

        time.sleep(CONTAINER_POLL_SECONDS)

    publish_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
        params={"creation_id": creation_id, "access_token": access_token},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if publish_resp.status_code >= 400:
        raise RuntimeError(f"Media publish failed ({publish_resp.status_code}): {publish_resp.text}")

    return publish_resp.json().get("id")


def _wait_for_image_ready(image_url: str, max_wait_seconds: Optional[int] = None, poll_interval: int = 5) -> bool:
    """Poll image URL reachability until it's available or timeout expires.

    Uses HEAD requests with short timeout. Returns True as soon as the URL
    responds with HTTP 200 and a valid image Content-Type.
    """
    if max_wait_seconds is None:
        max_wait_seconds = int(os.getenv("INSTAGRAM_IMAGE_WAIT_SECONDS", "30"))

    elapsed = 0
    while elapsed < max_wait_seconds:
        try:
            head_resp = requests.head(image_url, timeout=10, allow_redirects=True)
            content_type = (head_resp.headers.get("Content-Type") or "").lower()
            if head_resp.status_code == 200 and content_type.startswith("image/"):
                logging.info(
                    "[InstagramPublish] Image URL is ready: %s (status=%s, content_type=%s)",
                    image_url,
                    head_resp.status_code,
                    content_type,
                )
                return True
            if head_resp.status_code in (403, 405):
                with requests.get(image_url, timeout=10, stream=True, allow_redirects=True) as get_resp:
                    get_ct = (get_resp.headers.get("Content-Type") or "").lower()
                    if get_resp.status_code == 200 and get_ct.startswith("image/"):
                        return True
        except Exception:
            pass

        elapsed += poll_interval
        if elapsed < max_wait_seconds:
            time.sleep(poll_interval)

    logging.warning(
        "[InstagramPublish] Image URL not ready within %ds: %s (polled every %ss)",
        max_wait_seconds,
        image_url,
        poll_interval,
    )
    return False


def is_instagram_eligible(article: Dict[str, Any]) -> bool:
    """Return True if the article belongs to Finance, Economy, Markets, or Crypto."""
    raw_cat = article.get("category") or ""
    cat_text = " ".join(raw_cat).lower() if isinstance(raw_cat, list) else str(raw_cat).lower()
    return any(kw in cat_text for kw in ALLOWED_IG_KEYWORDS)


def is_instagram_fresh(article: Dict[str, Any], max_age_hours: Optional[float] = None) -> Tuple[bool, str]:
    """Return (True, '') if the article is fresh enough to auto-publish to Instagram."""
    if max_age_hours is None:
        try:
            max_age_hours = float(os.getenv("MAX_IG_ARTICLE_AGE_HOURS", "24"))
        except Exception:
            max_age_hours = 24.0
    pub_raw = str(article.get("published_at") or article.get("created_at") or "").strip()
    if not pub_raw:
        return True, ""
    try:
        pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        age_hours = (datetime.now(timezone.utc) - pub_dt).total_seconds() / 3600.0
        if age_hours > max_age_hours:
            return False, f"stale article ({age_hours:.1f}h old > {max_age_hours:.0f}h limit)"
    except Exception:
        pass
    return True, ""


def _norm_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _load_ig_history() -> List[Dict[str, str]]:
    """Load recently published Instagram post records from R2 (with local fallback)."""
    try:
        r2 = get_r2_client()
        if r2 and r2.is_available:
            raw = r2.download_bytes_sync(IG_HISTORY_R2_KEY)
            if raw:
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, list):
                    return parsed[-IG_HISTORY_LIMIT:]
    except Exception as exc:
        logging.debug("[InstagramPublish] R2 IG history load skipped: %s", exc)

    if os.path.exists(IG_LOCAL_HISTORY_PATH):
        try:
            with open(IG_LOCAL_HISTORY_PATH, "r", encoding="utf-8") as f:
                parsed = json.load(f)
                if isinstance(parsed, list):
                    return parsed[-IG_HISTORY_LIMIT:]
        except Exception:
            pass
    return []


def _save_ig_history(entries: List[Dict[str, str]]) -> bool:
    """Persist trimmed Instagram publish history to R2 (and local fallback)."""
    trimmed = entries[-IG_HISTORY_LIMIT:]
    payload = json.dumps(trimmed, ensure_ascii=False, indent=2).encode("utf-8")
    r2_saved = False
    try:
        r2 = get_r2_client()
        if r2 and r2.is_available:
            r2.upload_bytes_sync(
                payload,
                IG_HISTORY_R2_KEY,
                content_type="application/json",
                cache_control="no-cache",
            )
            r2_saved = True
            logging.info("[InstagramPublish] Saved %d record(s) to R2 key %s", len(trimmed), IG_HISTORY_R2_KEY)
    except Exception as exc:
        logging.error("[InstagramPublish] Failed saving R2 IG history: %s", exc)

    try:
        os.makedirs(os.path.dirname(IG_LOCAL_HISTORY_PATH), exist_ok=True)
        with open(IG_LOCAL_HISTORY_PATH, "wb") as f:
            f.write(payload)
    except Exception as exc:
        logging.debug("[InstagramPublish] Failed saving local IG history: %s", exc)
    return r2_saved


def _fetch_recent_ig_media(ig_user_id: str, access_token: str, limit: int = 30) -> List[Dict[str, str]]:
    """Query recent captions on the live Instagram account as an upstream safety net."""
    if not ig_user_id or not access_token:
        return []
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}/media",
            params={"fields": "id,caption,timestamp", "limit": limit, "access_token": access_token},
            timeout=15,
        )
        if resp.status_code >= 400:
            logging.debug("[InstagramPublish] Recent media lookup returned %s", resp.status_code)
            return []
        return resp.json().get("data", []) or []
    except Exception as exc:
        logging.debug("[InstagramPublish] Recent media lookup skipped: %s", exc)
        return []


def is_duplicate_instagram_post(
    article: Dict[str, Any],
    ig_user_id: Optional[str] = None,
    access_token: Optional[str] = None,
    history: Optional[List[Dict[str, str]]] = None,
    live_media: Optional[List[Dict[str, str]]] = None,
) -> Tuple[bool, str]:
    """Check R2 history and live Instagram feed for exact ID, title, or semantic duplicates."""
    post_id = str(article.get("id") or article.get("slug") or "").strip()
    title = (article.get("title") or "").strip()
    desc = (article.get("description") or article.get("excerpt") or "").strip()
    norm_title = _norm_text(title)
    probe_doc = {"title": title, "description": desc}

    records = history if history is not None else _load_ig_history()
    for rec in records:
        rec_id = str(rec.get("id") or "").strip()
        if post_id and rec_id and post_id == rec_id:
            return True, f"already published (id={post_id})"
        rec_title = str(rec.get("title") or "").strip()
        if norm_title and rec_title and norm_title == _norm_text(rec_title):
            return True, f"exact headline match ('{rec_title}')"
        if are_articles_semantic_duplicates(probe_doc, {"title": rec_title, "description": rec.get("description", "")}):
            return True, f"semantic duplicate of recent IG post ('{rec_title}')"
        rec_cap = str(rec.get("caption_first_line") or "").strip()
        if rec_cap and (are_articles_semantic_duplicates(probe_doc, {"title": rec_cap, "description": rec.get("description", "")}) or (desc and _norm_text(rec_cap) in _norm_text(desc))):
            return True, f"caption match with recent IG post ('{rec_title}')"

    uid = ig_user_id or os.getenv("IG_USER_ID") or os.getenv("INSTAGRAM_ACCOUNT_ID")
    tok = access_token or os.getenv("PAGE_ACCESS_TOKEN") or os.getenv("INSTAGRAM_ACCESS_TOKEN")
    recent_live = live_media if live_media is not None else _fetch_recent_ig_media(uid, tok, limit=30)
    for item in recent_live:
        caption = (item.get("caption") or "").strip()
        if not caption:
            continue
        cap_lines = [line.strip() for line in caption.splitlines() if line.strip() and not line.strip().startswith("#")]
        first_line = cap_lines[0] if cap_lines else ""
        cap_norm = _norm_text(caption)
        if norm_title and len(norm_title) >= 12 and norm_title in cap_norm:
            return True, f"already live on Instagram (media_id={item.get('id')})"
        if first_line and are_articles_semantic_duplicates(probe_doc, {"title": first_line, "description": caption[:400]}):
            return True, f"semantic match with live Instagram post (media_id={item.get('id')})"

    return False, ""


def publish_articles_to_instagram(articles: List[Dict[str, Any]]) -> int:
    """Publish unique, category-eligible articles to Instagram. Returns count of published posts."""
    ig_user_id = os.getenv("IG_USER_ID") or os.getenv("INSTAGRAM_ACCOUNT_ID")
    access_token = os.getenv("PAGE_ACCESS_TOKEN") or os.getenv("INSTAGRAM_ACCESS_TOKEN")

    if not ig_user_id or not access_token:
        logging.info("[InstagramPublish] Skipped: IG_USER_ID or PAGE_ACCESS_TOKEN not configured.")
        return 0

    if not articles:
        return 0

    filtered_articles = []
    for article in articles:
        if is_instagram_eligible(article):
            filtered_articles.append(article)
        else:
            logging.info("[InstagramPublish] Skipping non-finance/crypto article: %s", article.get("title"))

    if not filtered_articles:
        logging.info("[InstagramPublish] No finance/economy/crypto articles to publish.")
        return 0

    history = _load_ig_history()
    live_media = _fetch_recent_ig_media(ig_user_id, access_token, limit=30)

    logging.info("[InstagramPublish] Waiting for CDN deployment to serve new images...")

    published_count = 0
    for article in filtered_articles:
        fresh, fresh_reason = is_instagram_fresh(article)
        if not fresh:
            logging.info("[InstagramPublish] Skipping stale Instagram post '%s': %s", article.get("title"), fresh_reason)
            continue

        is_dup, reason = is_duplicate_instagram_post(
            article,
            ig_user_id=ig_user_id,
            access_token=access_token,
            history=history,
            live_media=live_media,
        )
        if is_dup:
            logging.info("[InstagramPublish] Skipping duplicate Instagram post '%s': %s", article.get("title"), reason)
            continue

        image_url = (article.get("image_url") or article.get("image") or "").strip()
        if not image_url or not image_url.startswith(("http://", "https://")):
            logging.warning("[InstagramPublish] Skipping article without public image_url: %s", article.get("title"))
            continue

        if image_url.lower().endswith(".svg"):
            logging.warning("[InstagramPublish] Skipping unsupported SVG image_url: %s", image_url)
            continue

        if not _wait_for_image_ready(image_url):
            logging.warning(
                "[InstagramPublish] Skipping article due to unavailable image_url: %s", article.get("title")
            )
            continue

        caption = (article.get("ig_caption") or "").strip() or _generate_caption(article)
        try:
            ig_media_id = _publish_single_post(ig_user_id, access_token, image_url, caption)
            logging.info("[InstagramPublish] Published to Instagram (media_id=%s): %s", ig_media_id, article.get("title"))
            published_count += 1
            cap_lines = [l.strip() for l in caption.splitlines() if l.strip() and not l.strip().startswith("#")]
            entry = {
                "id": str(article.get("id") or article.get("slug") or ""),
                "title": (article.get("title") or "")[:200],
                "description": (article.get("description") or article.get("excerpt") or "")[:400],
                "caption_first_line": (cap_lines[0] if cap_lines else "")[:300],
                "ig_media_id": str(ig_media_id or ""),
                "published_at": datetime.now(timezone.utc).isoformat(),
            }
            history.append(entry)
            live_media.append({"id": str(ig_media_id or ""), "caption": caption})
            _save_ig_history(history)
        except Exception as pub_err:
            logging.error("[InstagramPublish] Failed to publish '%s' (%s): %s", article.get("title"), image_url, pub_err)

    return published_count


def _select_target_post(feed_file: str = "../news-macro/public/api/feed.json") -> Optional[Dict[str, Any]]:
    """Return the freshly published feed entry for this CI run, if available."""
    if not os.path.exists(feed_file):
        return None
    with open(feed_file, "r", encoding="utf-8") as f:
        posts = json.load(f).get("posts", [])
    if not posts:
        return None

    marker = os.path.join(tempfile.gettempdir(), "lucid_last_published_ids.json")
    published_ids: List[str] = []
    if os.path.exists(marker):
        with open(marker, "r", encoding="utf-8") as mf:
            published_ids = json.load(mf)

    if published_ids:
        return next((item for item in posts if item.get("id") in published_ids), None)
    return posts[0]


def prepare_ci_instagram_card(feed_file: str = "../news-macro/public/api/feed.json") -> Optional[str]:
    """Generate and upload the Instagram news-card image + caption into temp artifacts for deployment."""
    p = _select_target_post(feed_file)
    if not p:
        print("[InstagramPrep] No freshly published post found in feed.json matching this run.")
        return None

    pid = p.get("id")
    if not pid:
        return None

    fresh, fresh_reason = is_instagram_fresh(p)
    if not fresh:
        print(f"[InstagramPrep] Skipping stale article {pid}: {fresh_reason}")
        return None
    if not is_instagram_eligible(p):
        print(f"[InstagramPrep] Skipping non-finance/crypto article: {pid}")
        return None
    is_dup, reason = is_duplicate_instagram_post(p)
    if is_dup:
        print(f"[InstagramPrep] Skipping duplicate article {pid}: {reason}")
        return None

    tmp_dir = tempfile.gettempdir()
    local_src = f"../news-macro/public/images/{pid}.jpg"
    src_url = (p.get("image") or p.get("image_url") or "").strip()
    tmp_src = os.path.join(tmp_dir, f"{pid}.jpg")

    if os.path.exists(local_src):
        src = local_src
    elif src_url.startswith(("http://", "https://")):
        resp = requests.get(src_url, timeout=20)
        resp.raise_for_status()
        with open(tmp_src, "wb") as imgf:
            imgf.write(resp.content)
        src = tmp_src
    else:
        return None

    caption = _generate_caption(p)
    caption_path = os.path.join(tmp_dir, "ig_caption.txt")
    with open(caption_path, "w", encoding="utf-8") as cf:
        cf.write(caption)

    first_line = next((l.strip() for l in caption.splitlines() if l.strip()), "")
    tmp_dst = os.path.join(tmp_dir, f"{pid}-ig.jpg")
    create_ig_card(src, tmp_dst, p.get("title", ""), first_line or p.get("description") or p.get("summary") or "")

    r2 = get_r2_client()
    url_file = os.path.join(tmp_dir, "ig_image_url.txt")
    if r2 and r2.is_available:
        with open(tmp_dst, "rb") as df:
            ig_url = r2.upload_bytes_sync(df.read(), f"images/{pid}-ig.jpg", content_type="image/jpeg")
        with open(url_file, "w", encoding="utf-8") as uf:
            uf.write(ig_url)
        print("Uploaded IG card to R2:", ig_url)
        return ig_url

    os.makedirs("../news-macro/public/images", exist_ok=True)
    dst = f"../news-macro/public/images/{pid}-ig.jpg"
    with open(tmp_dst, "rb") as sf, open(dst, "wb") as df:
        df.write(sf.read())
    print("Created local IG card:", dst)
    return dst


def publish_ci_instagram_card(feed_file: str = "../news-macro/public/api/feed.json") -> int:
    """Publish the prepared Instagram dispatch card using staged temp artifacts."""
    target = _select_target_post(feed_file)
    if not target:
        print("[InstagramPublish] Skipped: no freshly published post matching this run.")
        return 0

    tmp_dir = tempfile.gettempdir()
    latest = dict(target)
    caption_path = os.path.join(tmp_dir, "ig_caption.txt")
    if os.path.exists(caption_path):
        with open(caption_path, "r", encoding="utf-8") as cf:
            latest["ig_caption"] = cf.read().strip()

    pid = latest.get("id")
    url_file = os.path.join(tmp_dir, "ig_image_url.txt")
    if os.path.exists(url_file):
        with open(url_file, "r", encoding="utf-8") as uf:
            latest["image_url"] = uf.read().strip()
    elif pid and os.path.exists(f"../news-macro/public/images/{pid}-ig.jpg"):
        latest["image_url"] = f"https://www.newsmacro.com/images/{pid}-ig.jpg"
    else:
        img = (latest.get("image") or latest.get("image_url") or "").strip()
        if img.startswith(("http://", "https://")):
            latest["image_url"] = img
        elif pid:
            latest["image_url"] = f"https://cdn.newsmacro.com/images/{pid}.jpg"

    count = publish_articles_to_instagram([latest])
    print(f"[InstagramPublish] Published {count} post(s) to Instagram.")
    return count


if __name__ == "__main__":
    import sys

    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "prep":
        prepare_ci_instagram_card()
    elif action == "publish":
        publish_ci_instagram_card()

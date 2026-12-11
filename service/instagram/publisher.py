"""Instagram auto-publishing service with lightweight Gemini caption generation."""

from __future__ import annotations

import logging
import os
import re
import textwrap
import time
from typing import Any, Dict, List, Optional

import requests
from google import genai
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from config.model_pool import get_active_key, get_active_model

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
REQUEST_TIMEOUT_SECONDS = 30
CONTAINER_POLL_SECONDS = 2
CONTAINER_MAX_POLLS = 15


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

    raw_pool = ",".join(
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
    keys = []
    for k in raw_pool.split(","):
        k = k.strip()
        if k and k not in keys:
            keys.append(k)
    if not keys:
        active = get_active_key()
        if active:
            keys.append(active)
    if not keys:
        return fallback[:2200]

    prompt = (
        "Write an engaging Instagram caption that summarizes the WHOLE context of this news article "
        "in 5 to 6 concise lines, with a blank line between each line for clean readability, "
        "ending the final line with a thought-provoking question for readers. "
        "Follow with a blank line and 8-12 popular, relevant hashtags that suit the passage. "
        "ANTI-CLICHÉ: Strictly forbid buzzwords ('game-changer', 'revolutionizing', 'must-watch', 'unleash', 'shatters'). "
        "Use plain, concrete language. Avoid all emojis. Plain text only, no markdown.\n\n"
        f"Category: {category}\n"
        f"Title: {title}\n"
        f"Summary: {summary[:800]}"
    )

    for idx, api_key in enumerate(keys, start=1):
        try:
            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config={"max_output_tokens": 350, "temperature": 0.7},
            )
            text = (response.text or "").strip()
            if text:
                return text[:2200]
        except Exception as exc:
            logging.warning("[InstagramPublish] Gemini key %d/%d failed: %s", idx, len(keys), exc)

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


def publish_articles_to_instagram(articles: List[Dict[str, Any]]) -> int:
    """Publish generated articles with images to Instagram. Returns count of published posts."""
    ig_user_id = os.getenv("IG_USER_ID") or os.getenv("INSTAGRAM_ACCOUNT_ID")
    access_token = os.getenv("PAGE_ACCESS_TOKEN") or os.getenv("INSTAGRAM_ACCESS_TOKEN")

    if not ig_user_id or not access_token:
        logging.info("[InstagramPublish] Skipped: IG_USER_ID or PAGE_ACCESS_TOKEN not configured.")
        return 0

    if not articles:
        return 0

    allowed_keywords = ("finance", "economy", "market", "crypto", "bitcoin", "business")
    filtered_articles = []
    for article in articles:
        raw_cat = article.get("category") or ""
        cat_text = " ".join(raw_cat).lower() if isinstance(raw_cat, list) else str(raw_cat).lower()
        if any(kw in cat_text for kw in allowed_keywords):
            filtered_articles.append(article)
        else:
            logging.info("[InstagramPublish] Skipping non-finance/crypto article (%s): %s", cat_text, article.get("title"))

    if not filtered_articles:
        logging.info("[InstagramPublish] No finance/economy/crypto articles to publish.")
        return 0

    articles = filtered_articles

    logging.info("[InstagramPublish] Waiting for Vercel deployment to serve new images...")

    published_count = 0
    for article in articles:
        image_url = (article.get("image_url") or article.get("image") or "").strip()
        if not image_url or not image_url.startswith(("http://", "https://")):
            logging.warning("[InstagramPublish] Skipping article without public image_url: %s", article.get("title"))
            continue

        if image_url.lower().endswith(".svg"):
            logging.warning("[InstagramPublish] Skipping unsupported SVG image_url: %s", image_url)
            continue

        # Wait for the image URL to become reachable (short bounded poll, not blind 300s sleep)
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
        except Exception as pub_err:
            logging.error("[InstagramPublish] Failed to publish '%s' (%s): %s", article.get("title"), image_url, pub_err)

    return published_count

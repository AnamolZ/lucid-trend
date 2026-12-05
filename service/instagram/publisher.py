"""Instagram auto-publishing service with lightweight Gemini caption generation."""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

import requests
from google import genai

from config.model_pool import get_active_key, get_active_model

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
REQUEST_TIMEOUT_SECONDS = 30
CONTAINER_POLL_SECONDS = 2
CONTAINER_MAX_POLLS = 15


def _generate_caption(article: Dict[str, Any]) -> str:
    """Generate a concise Instagram caption with hashtags using Gemini, with a static fallback."""
    title = (article.get("title") or "").strip()
    summary = (article.get("summary") or article.get("content") or "").strip()
    raw_cat = article.get("category") or "News"
    if isinstance(raw_cat, list):
        raw_cat = raw_cat[0] if raw_cat else "News"
    category = str(raw_cat).strip() or "News"

    fallback = f"{title}\n\n{summary[:300]}\n\n#{category.replace(' ', '')} #News #Trending #Update"
    api_key = os.getenv("GOOGLE_API_KEY") or get_active_key()
    if not api_key:
        return fallback[:2200]

    prompt = (
        "Write a concise, engaging Instagram caption (2-3 short sentences) for this news article, "
        "followed by 5-8 relevant hashtags for reach. Plain text only, no markdown.\n\n"
        f"Category: {category}\n"
        f"Title: {title}\n"
        f"Summary: {summary[:400]}"
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=get_active_model() or "gemini-2.5-flash",
            contents=prompt,
            config={"max_output_tokens": 220, "temperature": 0.7},
        )
        text = (response.text or "").strip()
        return text[:2200] if text else fallback[:2200]
    except Exception as exc:
        logging.warning("[InstagramPublish] Gemini caption fallback used: %s", exc)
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

    for _ in range(CONTAINER_MAX_POLLS):
        status_resp = requests.get(
            f"{GRAPH_API_BASE}/{creation_id}",
            params={"fields": "status_code", "access_token": access_token},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        status_code = status_resp.json().get("status_code")
        if status_code == "FINISHED":
            break
        if status_code == "ERROR":
            raise RuntimeError(f"Media container processing failed: {status_resp.text}")
        time.sleep(CONTAINER_POLL_SECONDS)

    publish_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
        params={"creation_id": creation_id, "access_token": access_token},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if publish_resp.status_code >= 400:
        raise RuntimeError(f"Media publish failed ({publish_resp.status_code}): {publish_resp.text}")

    return publish_resp.json().get("id")


def publish_articles_to_instagram(articles: List[Dict[str, Any]]) -> int:
    """Publish generated articles with images to Instagram. Returns count of published posts."""
    ig_user_id = os.getenv("IG_USER_ID") or os.getenv("INSTAGRAM_ACCOUNT_ID")
    access_token = os.getenv("PAGE_ACCESS_TOKEN") or os.getenv("INSTAGRAM_ACCESS_TOKEN")

    if not ig_user_id or not access_token:
        logging.info("[InstagramPublish] Skipped: IG_USER_ID or PAGE_ACCESS_TOKEN not configured.")
        return 0

    published_count = 0
    for article in articles:
        image_url = (article.get("image_url") or "").strip()
        if not image_url or not image_url.startswith(("http://", "https://")):
            logging.warning("[InstagramPublish] Skipping article without public image_url: %s", article.get("title"))
            continue

        caption = _generate_caption(article)
        ig_media_id = _publish_single_post(ig_user_id, access_token, image_url, caption)
        logging.info("[InstagramPublish] Published to Instagram (media_id=%s): %s", ig_media_id, article.get("title"))
        published_count += 1

    return published_count

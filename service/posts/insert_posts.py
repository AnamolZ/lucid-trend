"""Pure Turso article persistence pipeline with server-side audio and static edge payload generation."""

import asyncio
import json
import os
import sys
import hashlib
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from service.tursodb.client import TursoDBService
from service.audio.synthesizer import synthesize_audio
from service.export.static_baker import bake_static_payloads, extract_and_upload_image
from config.constants import (
    DEVELOPER_AUTHOR,
    TOPIC_FALLBACK_POOLS,
    get_author_for_category,
    match_article_topic,
)

_fallback_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="AsyncWorker")
_image_synthesis_lock = threading.Lock()


def get_topic_fallback_image(title: str = "", description: str = "", category: list = None, post_id: str = "") -> str:
    """Deterministically returns a unique, topic-relevant high-resolution image for every article."""
    corpus = f"{title or ''} {description or ''} {' '.join(category) if isinstance(category, list) else ''}"
    topic = match_article_topic(corpus)
    pool = TOPIC_FALLBACK_POOLS.get(topic, TOPIC_FALLBACK_POOLS["general"])

    key = post_id or title or "newsmacro-default"
    idx = int(hashlib.md5(key.encode("utf-8")).hexdigest(), 16) % len(pool)
    return pool[idx]


def _dispatch_visual_and_audio_task(post_id: str, prompt: str, title: str, description: str = None, category: list = None, content: str = None):
    """Executes image synthesis and neural audio generation concurrently with serialized rate-limit pacing."""
    from service.image_helper.get_image import huggingface_image
    from service.storage.r2_client import get_r2_client
    import base64
    logging.info(f"[Worker] Background image & audio generation started for '{post_id}'...")

    def _run_visual():
        try:
            with _image_synthesis_lock:
                image_result = huggingface_image(
                    prompt=prompt,
                    title=title,
                    description=description,
                    category=category,
                    max_rounds=1,
                    wait_seconds=0
                )
            if image_result:
                img_bytes, content_type = image_result
                r2_client = get_r2_client()
                if r2_client and r2_client.is_available:
                    async def upload_image():
                        b64_data = base64.b64encode(img_bytes).decode('utf-8')
                        data_uri = f"data:{content_type};base64,{b64_data}"
                        return await extract_and_upload_image(post_id, data_uri, r2_client, is_thumbnail=False)

                    static_image_url = asyncio.run(upload_image())

                    if static_image_url:
                        turso = TursoDBService()
                        turso.update_post_image(post_id, static_image_url)
                        logging.info(f"[Worker] Updated image for '{post_id}' in Turso DB: {static_image_url}")
                else:
                    b64_data = base64.b64encode(img_bytes).decode('utf-8')
                    data_uri = f"data:{content_type};base64,{b64_data}"
                    turso = TursoDBService()
                    turso.update_post_image(post_id, data_uri)
                    logging.info(f"[Worker] Updated image for '{post_id}' in Turso DB (base64 fallback).")
        except Exception as img_err:
            logging.warning(f"[Worker] Background visual generation error for '{post_id}': {img_err}")

    def _run_audio():
        try:
            if content:
                audio_url = synthesize_audio(post_id, title, content)
                if audio_url:
                    logging.info(f"[Worker] Synthesized audio for '{post_id}': {audio_url}")
        except Exception as audio_err:
            logging.warning(f"[Worker] Background audio synthesis error for '{post_id}': {audio_err}")

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="AssetWorker") as pool:
        vis_fut = pool.submit(_run_visual)
        aud_fut = pool.submit(_run_audio)
        vis_fut.result()
        aud_fut.result()

    # Re-bake static JSON payloads for standalone/daemon runs (CI runs dedicated bake step right after)
    if not os.getenv("GITHUB_ACTIONS"):
        try:
            asyncio.run(bake_static_payloads())
        except Exception as bake_err:
            logging.warning(f"[Worker] Post-generation static bake error: {bake_err}")


def insert_posts(data_or_path, model=None, with_image: bool = True) -> list:
    """Inserts articles into Turso libSQL and triggers server-side audio & static edge baking.

    NOTE: Semantic duplicate filtering is now performed BEFORE calling this function (in main.py).
    This function focuses on document preparation, Turso insertion, asset generation, and static baking.
    """
    if isinstance(data_or_path, list):
        data = data_or_path
    elif isinstance(data_or_path, str) and os.path.exists(data_or_path):
        with open(data_or_path, "r", encoding="utf-8") as file:
            data = json.load(file)
    else:
        logging.warning("[InsertPosts] No valid data or file path provided.")
        return []

    if not data:
        logging.info("[InsertPosts] No articles to process.")
        return []

    turso_service = TursoDBService()
    prepared_documents = []
    for idx, item in enumerate(data):
        now_iso = datetime.now(timezone.utc).isoformat()
        post_id = item.get("id")
        fallback_img = get_topic_fallback_image(
            title=item.get("title", ""),
            description=item.get("description", ""),
            category=item.get("category"),
            post_id=post_id or ""
        )
        assigned_author = item.get("author") or get_author_for_category(item.get("category"))
        doc = {
            **item,
            "image": item.get("image") or fallback_img,
            "thumbnail": item.get("thumbnail") or fallback_img,
            "audio_url": item.get("audio_url") or "",
            "author": assigned_author,
            "source": item.get("source") or DEVELOPER_AUTHOR["name"],
            "published_at": item.get("published_at") or item.get("date") or now_iso,
        }
        prepared_documents.append(doc)

    if not prepared_documents:
        logging.info("[InsertPosts] No articles to process after preparation.")
        return []

    # Write to Turso libSQL (Single Source of Truth)
    try:
        retention = int(os.getenv("RETENTION_DAYS", "90"))
        inserted_ids = turso_service.insert_documents(prepared_documents, purge_older_than_days=retention)
        logging.info(f"[InsertPosts] Published {len(inserted_ids)} articles to Turso Master DB (retention={retention}d).")
        # Ensure ONLY the very latest 8 posts retain the 'Breaking News' tag
        turso_service.sync_breaking_news_tag(keep_count=8)
    except Exception as turso_err:
        logging.error(f"[InsertPosts] Turso insertion failed: {turso_err}")
        return []

    # Dispatch generation (Visuals + Audio Narration)
    futures = []
    for item in prepared_documents:
        post_id = item.get("id")
        if not post_id:
            continue

        futures.append(_fallback_executor.submit(
            _dispatch_visual_and_audio_task,
            post_id,
            item.get("image_prompt") if with_image else None,
            item.get("title"),
            item.get("description"),
            item.get("category"),
            item.get("content"),
        ))

    # In GitHub Actions or single-run CLI mode, wait for asset tasks to finish before continuing
    if futures and (os.getenv("GITHUB_ACTIONS") or "--once" in sys.argv):
        logging.info(f"[InsertPosts] Awaiting completion of {len(futures)} asset generation tasks...")
        for f in futures:
            try:
                f.result(timeout=180)
            except Exception as e:
                logging.warning(f"[InsertPosts] Asset generation error: {e}")

    # Initial Static Payload Bake (only if not already baked by awaited worker tasks)
    if not (futures and (os.getenv("GITHUB_ACTIONS") or "--once" in sys.argv)):
        try:
            asyncio.run(bake_static_payloads())
        except Exception as bake_err:
            logging.warning(f"[InsertPosts] Initial static bake warning: {bake_err}")

    return prepared_documents

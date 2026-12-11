"""Static Edge Payload Baker for pre-rendering immutable CDN JSON dispatches and flat assets."""

import os
import sys
import json
import base64
import logging

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from service.tursodb.client import TursoDBService
from config.constants import AUTHORS_BY_CATEGORY, get_author_for_category, DEVELOPER_AUTHOR
from service.storage.r2_client import get_r2_client, image_key, thumbnail_key, audio_key, shorts_image_key

def calculate_reading_time(content: str) -> str:
    """Estimate reading time in minutes from word count."""
    words = len((content or "").split())
    minutes = max(1, (words + 199) // 200)
    return f"{minutes} min read"


async def extract_and_upload_image(
    post_id: str,
    image_data: str,
    r2_client,
    is_thumbnail: bool = False,
) -> str:
    """Extracts heavy base64 data URIs, processes variants, and uploads to R2.

    Returns R2 public CDN URL.
    """
    if not image_data:
        return ""
    if not str(image_data).startswith("data:image/"):
        return image_data

    try:
        header, encoded = image_data.split(",", 1)
        ext = "jpg"
        if "png" in header:
            ext = "png"
        elif "webp" in header:
            ext = "webp"

        # Check R2 availability and existence before processing (verify all variants)
        if r2_client and r2_client.is_available:
            key = shorts_image_key(post_id, "jpg") if is_thumbnail else image_key(post_id, "jpg")
            webp_key = key.rsplit(".", 1)[0] + ".webp"
            shorts_key = key.rsplit(".", 1)[0] + "_shorts.jpg"
            if (
                await r2_client.object_exists(key)
                and await r2_client.object_exists(webp_key)
                and (is_thumbnail or await r2_client.object_exists(shorts_key))
            ):
                public_url = r2_client.config.public_url + "/" + key
                logging.info(f"[StaticBaker] Image variants already exist in R2 for {post_id}: {public_url}")
                return public_url

        img_bytes = base64.b64decode(encoded)

        from PIL import Image
        import io

        with Image.open(io.BytesIO(img_bytes)) as im:
            if im.mode in ('RGBA', 'P'):
                im = im.convert('RGB')

            # 1. Generate Mobile Feed WebP stream (max-width 720, quality 78, method 6)
            im_mobile = im
            if im.width > 720:
                m_height = int(im.height * (720 / im.width))
                im_mobile = im.resize((720, m_height), Image.Resampling.LANCZOS)

            mobile_buffer = io.BytesIO()
            im_mobile.save(mobile_buffer, 'WEBP', quality=78, method=6)
            mobile_bytes = mobile_buffer.getvalue()

            # 2. Generate High-Quality Master JPEG for Desktop & Articles (max-width 1200, quality 88, optimize=True)
            im_desktop = im
            if im.width > 1200:
                d_height = int(im.height * (1200 / im.width))
                im_desktop = im.resize((1200, d_height), Image.Resampling.LANCZOS)

            desktop_buffer = io.BytesIO()
            im_desktop.save(desktop_buffer, 'JPEG', quality=88, optimize=True)
            desktop_bytes = desktop_buffer.getvalue()

            # 3. Generate High-Definition Crisp Master for Shorts (_shorts.jpg, quality 92)
            shorts_buffer = io.BytesIO()
            im_desktop.save(shorts_buffer, 'JPEG', quality=92, optimize=True)
            shorts_bytes = shorts_buffer.getvalue()

        # Upload to R2 if available
        if r2_client and r2_client.is_available:
            key = shorts_image_key(post_id, "jpg") if is_thumbnail else image_key(post_id, "jpg")

            # Upload desktop version as primary JPEG
            public_url = await r2_client.upload_bytes(
                desktop_bytes,
                key,
                content_type="image/jpeg",
            )

            # Also upload mobile WebP variant
            webp_key = key.rsplit(".", 1)[0] + ".webp"
            await r2_client.upload_bytes(
                mobile_bytes,
                webp_key,
                content_type="image/webp",
            )

            # Upload shorts variant for standard articles
            if not is_thumbnail:
                shorts_key = key.rsplit(".", 1)[0] + "_shorts.jpg"
                await r2_client.upload_bytes(
                    shorts_bytes,
                    shorts_key,
                    content_type="image/jpeg",
                )

            logging.info(f"[StaticBaker] Uploaded image variants to R2 for {post_id}: {public_url}")
            return public_url
        else:
            # Fallback to local file storage
            logging.warning(f"[StaticBaker] R2 not available, falling back to local storage for {post_id}")
            base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            fallback_dirs = [
                os.path.join(base_dir, "public", "images"),
                os.path.join(os.path.dirname(base_dir), "news-macro", "public", "images"),
            ]
            return await _save_image_locally(post_id, desktop_bytes, mobile_bytes, shorts_bytes, "jpg", target_dirs=fallback_dirs)

    except Exception as e:
        logging.warning(f"[StaticBaker] Error extracting base64 image for {post_id}: {e}")
        return image_data


async def _save_image_locally(
    post_id: str,
    desktop_bytes: bytes,
    mobile_bytes: bytes,
    shorts_bytes: bytes,
    ext: str,
    target_dirs: list,
) -> str:
    """Fallback: Save image variants to local filesystem."""
    from PIL import Image
    import io

    filename = f"{post_id}.{ext}"
    webp_filename = f"{post_id}.webp"
    shorts_filename = f"{post_id}_shorts.jpg"

    for dest in target_dirs:
        if dest.endswith("api") or dest.endswith("api" + os.sep):
            img_dir = os.path.abspath(os.path.join(dest, "..", "images"))
        else:
            img_dir = os.path.abspath(os.path.join(dest, "images"))

        os.makedirs(img_dir, exist_ok=True)

        img_path = os.path.join(img_dir, filename)
        webp_path = os.path.join(img_dir, webp_filename)
        shorts_path = os.path.join(img_dir, shorts_filename)

        try:
            with open(img_path, "wb") as f:
                f.write(desktop_bytes)
            with open(webp_path, "wb") as f:
                f.write(mobile_bytes)
            with open(shorts_path, "wb") as f:
                f.write(shorts_bytes)
        except Exception as enc_err:
            logging.warning(f"[StaticBaker] Local save error for {post_id}: {enc_err}")

    return f"/images/{filename}"


def prune_orphaned_assets(active_ids: set, target_dirs: list) -> int:
    """Removes deleted posts' orphaned JSON, image, and audio files from static target directories."""
    if not active_ids:
        return 0

    removed_total = 0
    for dest in target_dirs:
        # 1. Prune orphaned posts/{id}.json
        posts_dir = os.path.join(dest, "posts")
        if os.path.exists(posts_dir):
            for fname in os.listdir(posts_dir):
                if fname.endswith(".json"):
                    post_id = fname[:-5]
                    if post_id not in active_ids:
                        try:
                            os.remove(os.path.join(posts_dir, fname))
                            removed_total += 1
                        except Exception:
                            pass

        # 2. Prune orphaned images/{id}.* and audio/{id}.m4a
        if dest.endswith("api") or dest.endswith("api" + os.sep):
            img_dir = os.path.abspath(os.path.join(dest, "..", "images"))
            audio_dir = os.path.abspath(os.path.join(dest, "..", "audio"))
        else:
            img_dir = os.path.abspath(os.path.join(dest, "images"))
            audio_dir = os.path.abspath(os.path.join(dest, "audio"))

        if os.path.exists(img_dir):
            for fname in os.listdir(img_dir):
                post_id = os.path.splitext(fname)[0]
                if post_id not in active_ids and not fname.startswith("avatar") and not fname.startswith("logo") and not fname.startswith("favicon"):
                    try:
                        os.remove(os.path.join(img_dir, fname))
                        removed_total += 1
                    except Exception:
                        pass

        if os.path.exists(audio_dir):
            for fname in os.listdir(audio_dir):
                if fname.endswith(".m4a"):
                    post_id = fname[:-4]
                    if post_id not in active_ids:
                        try:
                            os.remove(os.path.join(audio_dir, fname))
                            removed_total += 1
                        except Exception:
                            pass

    if removed_total > 0:
        logging.info(f"[StaticBaker] Pruned {removed_total} orphaned assets from disk.")
    return removed_total


def _extract_slug_from_r2_key(key: str) -> str:
    """Extracts the post or short ID from an R2 asset key."""
    fname = key.rsplit("/", 1)[-1]
    base = os.path.splitext(fname)[0]
    if base.endswith("_shorts"):
        return base[:-7]
    if base.endswith("-ig"):
        return base[:-3]
    return base


async def prune_r2_orphans(turso: TursoDBService, r2_client) -> int:
    """Deletes orphaned image and audio objects from R2 whose posts/shorts no longer exist in TursoDB."""
    if not (r2_client and r2_client.is_available):
        return 0

    active_post_ids = turso.fetch_all_ids("posts")
    active_short_ids = turso.fetch_all_ids("shorts")
    if not active_post_ids:
        # Guard against empty DB query / transient failure wiping live CDN assets
        return 0

    protected_prefixes = ("avatar-", "logo", "favicon", "newsmacro-logo")
    orphan_keys = []

    for prefix in ("images/", "audio/"):
        for key in await r2_client.list_objects(prefix=prefix):
            fname = key.rsplit("/", 1)[-1]
            if fname.startswith(protected_prefixes):
                continue
            if _extract_slug_from_r2_key(key) not in active_post_ids:
                orphan_keys.append(key)

    if active_short_ids:
        for key in await r2_client.list_objects(prefix="shorts/images/"):
            fname = key.rsplit("/", 1)[-1]
            if fname.startswith(protected_prefixes):
                continue
            if _extract_slug_from_r2_key(key) not in active_short_ids:
                orphan_keys.append(key)

    if not orphan_keys:
        return 0

    result = await r2_client.delete_objects(orphan_keys)
    deleted = result.get("deleted", 0)
    if deleted:
        logging.info(f"[StaticBaker] Pruned {deleted} orphaned media assets from R2.")
    return deleted


async def bake_static_payloads(target_dirs: list = None, limit: int = 750, feed_limit: int = 56) -> dict:
    """Bakes Turso database dispatches into edge-static JSON payloads (56-item feed.json, posts/<id>.json up to 90d, search-index.json)."""
    turso = TursoDBService()
    raw_posts = turso.fetch_recent_posts_for_export(limit=limit)

    if not raw_posts:
        logging.warning("[StaticBaker] No posts returned from Turso to bake.")
        return {"total": 0, "written": 0}

    # Initialize R2 client
    r2_client = get_r2_client()

    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if target_dirs is None:
        target_dirs = [
            os.path.join(base_dir, "public", "api"),
            os.path.join(os.path.dirname(base_dir), "news-macro", "public", "api"),
        ]
        mobile_app_api = os.path.join(os.path.dirname(base_dir), "news-macro-application", "apps", "mobile", "public", "api")
        if os.path.exists(mobile_app_api):
            target_dirs.append(mobile_app_api)

    for d in target_dirs:
        os.makedirs(d, exist_ok=True)
        os.makedirs(os.path.join(d, "posts"), exist_ok=True)

    formatted_feed_posts = []
    search_index = []
    updates_needed = []

    for idx, item in enumerate(raw_posts):
        post_id = str(item.get("id"))
        title = item.get("title", "")
        desc = item.get("description", "")
        content = item.get("content", "")
        # Strict rule: ONLY latest 8 posts within the past 24h carry "Breaking News"
        is_breaking = TursoDBService.is_breaking_news_candidate(
            idx, item.get("published_at") or item.get("created_at"), keep_count=8, max_age_hours=24
        )
        category = TursoDBService.normalize_breaking_news_categories(item.get("category", ["General"]), is_breaking=is_breaking)
        raw_author = item.get("author")
        cat_author = get_author_for_category(category)
        if isinstance(raw_author, dict) and raw_author.get("name") and raw_author.get("name") not in ["News Macro Editorial", "Bina Pokhrel", "Anamol Dhakal"]:
            author = dict(raw_author)
            auth_name = author.get("name", "")
            if auth_name in ["Lucid", "Aether", "Echo", "Nexus"]:
                matched = next((a for a in AUTHORS_BY_CATEGORY.values() if a["name"] == auth_name), cat_author)
                author["role"] = matched["role"]
                author["avatar"] = matched["avatar"]
            else:
                author = cat_author
        else:
            author = cat_author
        audio_url = item.get("audio_url") or ""
        if r2_client and r2_client.is_available and audio_url and audio_url.startswith("/audio/"):
            audio_url = f"{r2_client.config.public_url}{audio_url}"

        # Transform heavy base64 images into flat edge assets (upload to R2)
        raw_image = item.get("image", "")
        raw_thumbnail = item.get("thumbnail") or raw_image
        static_image = await extract_and_upload_image(post_id, raw_image, r2_client, is_thumbnail=False)
        static_thumb = static_image if (raw_thumbnail == raw_image or not item.get("thumbnail")) else await extract_and_upload_image(post_id, raw_thumbnail, r2_client, is_thumbnail=True)

        # If we successfully migrated from base64 to R2, track for DB update
        if r2_client and r2_client.is_available:
            if (raw_image and raw_image.startswith("data:image/")) or (item.get("thumbnail") and item.get("thumbnail").startswith("data:image/")):
                updates_needed.append((post_id, static_image, static_thumb))

        read_time = calculate_reading_time(content)

        # Clean description so it never ends with mid-sentence ellipsis
        clean_desc = desc or ""
        if clean_desc.endswith("..."):
            clean_desc = clean_desc[:-3].rsplit(" ", 1)[0].rstrip(" ,;:-") + "."

        # Extract 2 crisp sentences for mobile Shorts takeaways
        import re
        desc_sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_desc) if len(s.strip()) > 15]
        s2 = desc_sentences[1] if len(desc_sentences) > 1 else ""
        if not s2 and content:
            paras = [p.strip() for p in content.split("\n\n") if p.strip() and not p.startswith("#")]
            if len(paras) > 1:
                s2 = paras[1].split(".")[0].strip()
                if s2 and not s2.endswith("."):
                    s2 += "."
        shorts_content = f"## Impact\n{s2}\n\n" if s2 else ""

        # Full individual post document
        full_doc = {
            "id": post_id,
            "title": title,
            "slug": item.get("slug") or post_id,
            "description": clean_desc,
            "excerpt": clean_desc,
            "content": content,
            "image": static_image,
            "thumbnail": static_thumb,
            "audioUrl": audio_url,
            "category": category,
            "author": author,
            "source": item.get("source", DEVELOPER_AUTHOR["name"]),
            "readingTime": read_time,
            "published_at": item.get("published_at", ""),
            "created_at": item.get("created_at", ""),
        }

        # Lightweight feed card document
        feed_doc = {
            "id": post_id,
            "title": title,
            "slug": item.get("slug") or post_id,
            "description": clean_desc,
            "excerpt": clean_desc,
            "content": shorts_content,
            "image": static_image,
            "thumbnail": static_thumb,
            "audioUrl": audio_url,
            "category": category,
            "author": author,
            "source": item.get("source", DEVELOPER_AUTHOR["name"]),
            "readingTime": read_time,
            "published_at": item.get("published_at", ""),
        }
        formatted_feed_posts.append(feed_doc)

        cat_str = category if isinstance(category, str) else " ".join(category)
        search_index.append({
            "id": post_id,
            "title": title,
            "description": desc,
            "category": cat_str,
        })

        # Save individual post JSON
        post_json_str = json.dumps(full_doc, indent=2, ensure_ascii=False)
        for dest in target_dirs:
            try:
                single_path = os.path.join(dest, "posts", f"{post_id}.json")
                with open(single_path, "w", encoding="utf-8") as f:
                    f.write(post_json_str)
            except Exception as e:
                logging.warning(f"[StaticBaker] Error writing single post JSON to {dest}: {e}")

    # Apply post image updates to DB if needed
    if updates_needed:
        logging.info(f"[StaticBaker] Finalizing migration for {len(updates_needed)} posts with R2 URLs...")
        for pid, img, thumb in updates_needed:
            turso.update_post_image(pid, img)

    app_feed_posts = formatted_feed_posts[:feed_limit]
    feed_payload = {
        "status": "success",
        "totalPosts": len(app_feed_posts),
        "posts": app_feed_posts,
    }
    feed_json_str = json.dumps(feed_payload, indent=2, ensure_ascii=False)
    search_json_str = json.dumps(search_index, indent=2, ensure_ascii=False)

    # Fetch dedicated shorts from 'shorts' table, with graceful fallback to posts facts
    db_shorts = turso.fetch_recent_shorts_for_export(limit=50)
    shorts_cards = []
    if db_shorts:
        for s in db_shorts:
            short_id = s["id"]
            raw_short_image = s.get("image", "")
            final_short_image = raw_short_image

            # Process shorts images if base64 (store in shorts/images/{short_id}.jpg)
            if str(raw_short_image).startswith("data:image/"):
                final_short_image = await extract_and_upload_image(short_id, raw_short_image, r2_client, is_thumbnail=True)
                if r2_client and r2_client.is_available:
                    turso.update_short_image(short_id, final_short_image)

            shorts_cards.append({
                "id": short_id,
                "title": s["title"],
                "category": s.get("category", ["Shorts"]),
                "image": final_short_image,
                "facts": s.get("facts", []),
                "news_items": s.get("news_items", []),
                "published_at": s.get("published_at", ""),
            })
    else:
        for p in formatted_feed_posts:
            if p.get("facts"):
                shorts_cards.append({
                    "id": p["id"],
                    "title": p["title"],
                    "category": p["category"],
                    "image": p["thumbnail"],
                    "facts": p["facts"],
                    "published_at": p["published_at"],
                })

    shorts_payload = {
        "status": "success",
        "totalShorts": len(shorts_cards),
        "shorts": shorts_cards,
    }
    shorts_json_str = json.dumps(shorts_payload, indent=2, ensure_ascii=False)

    for dest in target_dirs:
        try:
            feed_path = os.path.join(dest, "feed.json")
            with open(feed_path, "w", encoding="utf-8") as f:
                f.write(feed_json_str)

            shorts_path = os.path.join(dest, "shorts.json")
            with open(shorts_path, "w", encoding="utf-8") as f:
                f.write(shorts_json_str)

            search_path = os.path.join(dest, "search-index.json")
            with open(search_path, "w", encoding="utf-8") as f:
                f.write(search_json_str)

            logging.info(f"[StaticBaker] Successfully baked {len(formatted_feed_posts)} articles to {dest}")
        except Exception as e:
            logging.error(f"[StaticBaker] Error writing feed.json/shorts.json to {dest}: {e}")

    active_ids = {str(item.get("id")) for item in raw_posts if item.get("id")}
    pruned_count = prune_orphaned_assets(active_ids, target_dirs)
    r2_pruned_count = 0
    if r2_client and r2_client.is_available:
        try:
            r2_pruned_count = await prune_r2_orphans(turso, r2_client)
        except Exception as r2_prune_err:
            logging.warning(f"[StaticBaker] R2 orphan sweep warning: {r2_prune_err}")

    # 4. Enhance SEO metadata for the newly baked payloads
    try:
        from scripts.enhance_feed_seo import enhance_feed_file
        for dest in target_dirs:
            feed_path = os.path.join(dest, "feed.json")
            if os.path.exists(feed_path):
                enhance_feed_file(feed_path)
    except Exception as seo_err:
        logging.warning(f"[StaticBaker] SEO enhancement post-processing failed: {seo_err}")

    return {
        "total": len(raw_posts),
        "destinations": len(target_dirs),
        "pruned": pruned_count,
        "r2_pruned": r2_pruned_count,
    }

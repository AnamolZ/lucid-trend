"""Static Edge Payload Baker for pre-rendering immutable CDN JSON dispatches and flat assets."""

import os
import json
import base64
import logging
from service.tursodb.client import TursoDBService

def calculate_reading_time(content: str) -> str:
    """Calculates human-readable estimated reading time based on 200 wpm standard."""
    if not content:
        return "3 min"
    words = len(content.split())
    minutes = max(1, round(words / 200))
    return f"{minutes} min"


AUTHORS_BY_CATEGORY = {
    "AI & ML": {
        "name": "Nexus",
        "role": "News Macro AI & Machine Intelligence Editor",
        "avatar": "https://newsmacro.com/avatar-nexus.webp"
    },
    "Advancement": {
        "name": "Aether",
        "role": "News Macro AI Advancement & Technology Editor",
        "avatar": "https://newsmacro.com/avatar-aether.webp"
    },
    "Geopolitics & Defense": {
        "name": "Echo",
        "role": "News Macro AI Geopolitics & Defense Editor",
        "avatar": "https://newsmacro.com/avatar-echo.webp"
    },
    "Finance & Markets": {
        "name": "Lucid",
        "role": "News Macro AI Finance & Markets Editor",
        "avatar": "https://newsmacro.com/avatar-lucid.webp"
    }
}
DEFAULT_AUTHOR = AUTHORS_BY_CATEGORY["Finance & Markets"]

def get_author_for_category(categories):
    cats = categories if isinstance(categories, list) else [str(categories)]
    cat_str = " ".join(cats).lower()
    if "ai & ml" in cat_str or "artificial intelligence" in cat_str:
        return AUTHORS_BY_CATEGORY["AI & ML"]
    if "advancement" in cat_str or "tech" in cat_str:
        return AUTHORS_BY_CATEGORY["Advancement"]
    if "geopolitics" in cat_str or "defense" in cat_str:
        return AUTHORS_BY_CATEGORY["Geopolitics & Defense"]
    return AUTHORS_BY_CATEGORY["Finance & Markets"]

AUTHORS_ROTATION = list(AUTHORS_BY_CATEGORY.values())


def extract_and_save_image(post_id: str, image_data: str, target_dirs: list) -> str:
    """Extracts heavy base64 data URIs into static /images/{post_id}.jpg and .webp CDN files to keep payloads ultra-light."""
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

        filename = f"{post_id}.{ext}"
        webp_filename = f"{post_id}.webp"
        img_bytes = base64.b64decode(encoded)

        from PIL import Image
        import io

        for dest in target_dirs:
            # Resolve public/images directory alongside public/api
            if dest.endswith("api") or dest.endswith("api" + os.sep):
                img_dir = os.path.abspath(os.path.join(dest, "..", "images"))
            else:
                img_dir = os.path.abspath(os.path.join(dest, "images"))

            os.makedirs(img_dir, exist_ok=True)
            img_path = os.path.join(img_dir, filename)
            webp_path = os.path.join(img_dir, webp_filename)

            try:
                with Image.open(io.BytesIO(img_bytes)) as im:
                    if im.mode in ('RGBA', 'P'):
                        im = im.convert('RGB')

                    # 1. Generate Mobile Feed WebP stream (max-width 720, quality 78, method 6)
                    im_mobile = im
                    if im.width > 720:
                        m_height = int(im.height * (720 / im.width))
                        im_mobile = im.resize((720, m_height), Image.Resampling.LANCZOS)
                    im_mobile.save(webp_path, 'WEBP', quality=78, method=6)

                    # 2. Generate High-Quality Master JPEG for Desktop & Articles (max-width 1200, quality 88, optimize=True)
                    im_desktop = im
                    if im.width > 1200:
                        d_height = int(im.height * (1200 / im.width))
                        im_desktop = im.resize((1200, d_height), Image.Resampling.LANCZOS)
                    im_desktop.save(img_path, 'JPEG', quality=88, optimize=True)

                    # 3. Generate High-Definition Crisp Master for Shorts (_shorts.jpg, quality 92)
                    shorts_filename = f"{post_id}_shorts.jpg"
                    shorts_path = os.path.join(img_dir, shorts_filename)
                    im_desktop.save(shorts_path, 'JPEG', quality=92, optimize=True)
            except Exception as enc_err:
                logging.warning(f"[StaticBaker] PIL encoding error for {post_id}: {enc_err}, writing raw bytes.")
                with open(img_path, "wb") as f:
                    f.write(img_bytes)

        return f"/images/{filename}"
    except Exception as e:
        logging.warning(f"[StaticBaker] Error extracting base64 image for {post_id}: {e}")
        return image_data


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


def bake_static_payloads(target_dirs: list = None, limit: int = 750, feed_limit: int = 56) -> dict:
    """Bakes Turso database dispatches into edge-static JSON payloads (56-item feed.json, posts/<id>.json up to 90d, search-index.json)."""
    turso = TursoDBService()
    raw_posts = turso.fetch_recent_posts_for_export(limit=limit)

    if not raw_posts:
        logging.warning("[StaticBaker] No posts returned from Turso to bake.")
        return {"total": 0, "written": 0}

    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if target_dirs is None:
        target_dirs = [
            os.path.join(base_dir, "public", "api"),
            os.path.join(os.path.dirname(base_dir), "news-pluk", "public", "api"),
        ]
        mobile_app_api = os.path.join(os.path.dirname(base_dir), "news-pluk-application", "apps", "mobile", "public", "api")
        if os.path.exists(mobile_app_api):
            target_dirs.append(mobile_app_api)

    for d in target_dirs:
        os.makedirs(d, exist_ok=True)
        os.makedirs(os.path.join(d, "posts"), exist_ok=True)

    formatted_feed_posts = []
    search_index = []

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
                matched = next((a for a in AUTHORS_ROTATION if a["name"] == auth_name), cat_author)
                author["role"] = matched["role"]
                author["avatar"] = matched["avatar"]
            else:
                author = cat_author
        else:
            author = cat_author
        audio_url = item.get("audio_url") or f"/audio/{post_id}.m4a"

        # Transform heavy base64 images into flat edge assets
        raw_image = item.get("image", "")
        static_image = extract_and_save_image(post_id, raw_image, target_dirs)
        static_thumb = extract_and_save_image(post_id, item.get("thumbnail") or raw_image, target_dirs)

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
            "source": item.get("source", "News Macro Editorial"),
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
            "source": item.get("source", "News Macro Editorial"),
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
            shorts_cards.append({
                "id": s["id"],
                "title": s["title"],
                "category": s.get("category", ["Shorts"]),
                "image": s.get("image", ""),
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
    }

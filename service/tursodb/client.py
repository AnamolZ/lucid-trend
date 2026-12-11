"""Turso libSQL persistence service for managing articles and subscribers."""

import os
import json
import logging
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from config.constants import DEVELOPER_AUTHOR

load_dotenv()

class TursoDBService:
    """Provides structured data access and persistence operations on Turso via HTTP Pipeline API."""

    def __init__(self, db_url: str = None, auth_token: str = None):
        raw_url = db_url or os.getenv("TURSO_DATABASE_URL")
        if raw_url:
            self.http_url = raw_url.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        else:
            self.http_url = None
        self.auth_token = auth_token or os.getenv("TURSO_AUTH_TOKEN")

    def execute_batch(self, statements: list) -> dict:
        """Executes a list of SQL statement dicts [{sql: '...', args: [...]}] against Turso pipeline."""
        if not self.http_url or not self.auth_token:
            logging.warning("[TursoDB] TURSO_DATABASE_URL or TURSO_AUTH_TOKEN not configured.")
            return {}

        requests_payload = []
        for stmt in statements:
            args_payload = []
            for arg in stmt.get("args", []):
                if arg is None:
                    args_payload.append({"type": "null"})
                elif isinstance(arg, int) and not isinstance(arg, bool):
                    args_payload.append({"type": "integer", "value": str(arg)})
                else:
                    args_payload.append({"type": "text", "value": str(arg)})

            requests_payload.append({
                "type": "execute",
                "stmt": {
                    "sql": stmt["sql"],
                    "args": args_payload
                }
            })

        req = urllib.request.Request(
            self.http_url,
            data=json.dumps({"requests": requests_payload}).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.auth_token}",
                "Content-Type": "application/json"
            },
            method="POST"
        )

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for idx, r in enumerate(data.get("results", [])):
                    if r.get("type") == "error":
                        err_msg = r.get("error", {}).get("message", "Unknown Turso SQL error")
                        logging.error(f"[TursoDB] Statement #{idx} error: {err_msg}")
                return data
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            logging.error(f"[TursoDB] Pipeline HTTP Error {e.code}: {err_body}")
            raise
        except Exception as e:
            logging.error(f"[TursoDB] Pipeline Execution Error: {e}")
            raise

    def execute(self, sql: str, args: list = None) -> dict:
        return self.execute_batch([{"sql": sql, "args": args or []}])

    def _delete_r2_assets_sync(self, post_ids: list = None, short_ids: list = None):
        """Delete R2 objects for removed posts/shorts cleanly from sync code."""
        if not post_ids and not short_ids:
            return
        try:
            import asyncio
            import concurrent.futures
            from service.storage.r2_client import get_r2_client, post_asset_keys, short_asset_keys

            r2 = get_r2_client()
            if not (r2 and r2.is_available):
                return

            keys_to_delete = []
            for pid in (post_ids or []):
                keys_to_delete.extend(post_asset_keys(str(pid)))
            for sid in (short_ids or []):
                keys_to_delete.extend(short_asset_keys(str(sid)))

            if not keys_to_delete:
                return

            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    ex.submit(asyncio.run, r2.delete_objects(keys_to_delete)).result()
            else:
                asyncio.run(r2.delete_objects(keys_to_delete))
        except Exception as r2_err:
            logging.warning(f"[TursoDB] Non-fatal R2 cleanup warning: {r2_err}")

    def fetch_all_ids(self, table: str = "posts") -> set:
        """Returns the full set of active IDs in `posts` or `shorts`."""
        if not self.http_url or table not in ("posts", "shorts"):
            return set()
        res = self.execute(f"SELECT id FROM {table};")
        rows = res.get("results", [{}])[0].get("response", {}).get("result", {}).get("rows", [])
        return {
            str(r[0].get("value") if isinstance(r[0], dict) else r[0])
            for r in rows
            if r and r[0]
        }

    def delete_older_than_days(self, days: int = 90) -> int:
        """Purges articles and shorts older than `days` and deletes their R2 assets."""
        if not self.http_url:
            return 0
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        cutoff_space = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        logging.info(f"[TursoDB] Purging posts & shorts older than {days} days (cutoff: {cutoff_iso})...")
        try:
            # 1. Purge expired posts
            id_res = self.execute(
                "SELECT id FROM posts WHERE published_at < ? OR (published_at IS NULL AND created_at < ?);",
                [cutoff_iso, cutoff_space],
            )
            expired_rows = id_res.get("results", [{}])[0].get("response", {}).get("result", {}).get("rows", [])
            expired_post_ids = [
                (r[0].get("value") if isinstance(r[0], dict) else r[0])
                for r in expired_rows
                if r and r[0]
            ]

            sql = "DELETE FROM posts WHERE published_at < ? OR (published_at IS NULL AND created_at < ?);"
            res = self.execute(sql, [cutoff_iso, cutoff_space])
            affected = res.get("results", [{}])[0].get("response", {}).get("result", {}).get("affected_row_count", 0)
            logging.info(f"[TursoDB] Purge executed: {affected} expired articles removed.")

            # 2. Purge expired shorts
            expired_short_ids = []
            try:
                s_id_res = self.execute("SELECT id FROM shorts WHERE published_at < ?;", [cutoff_iso])
                s_rows = s_id_res.get("results", [{}])[0].get("response", {}).get("result", {}).get("rows", [])
                expired_short_ids = [
                    (r[0].get("value") if isinstance(r[0], dict) else r[0])
                    for r in s_rows
                    if r and r[0]
                ]
                if expired_short_ids:
                    self.execute("DELETE FROM shorts WHERE published_at < ?;", [cutoff_iso])
                    logging.info(f"[TursoDB] Purge executed: {len(expired_short_ids)} expired shorts removed.")
            except Exception as short_err:
                logging.warning(f"[TursoDB] Shorts purge warning: {short_err}")

            self._delete_r2_assets_sync(post_ids=expired_post_ids, short_ids=expired_short_ids)
            return affected
        except Exception as e:
            logging.error(f"[TursoDB] Error purging old posts: {e}")
            return 0

    def insert_documents(self, documents: list, purge_older_than_days: int = None) -> list:
        """Persists article documents into Turso 'posts' table."""
        if not self.http_url:
            return []

        if purge_older_than_days is None:
            try:
                purge_older_than_days = int(os.getenv("RETENTION_DAYS", "90"))
            except Exception:
                purge_older_than_days = 90

        if purge_older_than_days and purge_older_than_days > 0:
            try:
                self.delete_older_than_days(days=purge_older_than_days)
            except Exception as e:
                logging.warning(f"[TursoDB] Purge warning: {e}")

        if not documents:
            return []

        statements = []
        inserted_ids = []

        upsert_query = """
            INSERT INTO posts (
                id, title, slug, description, content,
                image, thumbnail, image_prompt, audio_url, category, author, source, published_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                slug = excluded.slug,
                description = excluded.description,
                content = excluded.content,
                image = excluded.image,
                thumbnail = excluded.thumbnail,
                image_prompt = excluded.image_prompt,
                audio_url = CASE WHEN excluded.audio_url != '' THEN excluded.audio_url ELSE posts.audio_url END,
                category = excluded.category,
                author = excluded.author,
                source = excluded.source,
                published_at = excluded.published_at;
        """

        for doc in documents:
            post_id = doc.get("id") or str(doc.get("_id"))
            slug = doc.get("slug") or post_id
            title = doc.get("title", "")
            description = doc.get("description", "")
            content = doc.get("content", "")
            image = doc.get("image", "")
            thumbnail = doc.get("thumbnail", "")
            image_prompt = doc.get("image_prompt") or ""
            audio_url = doc.get("audio_url") or ""
            category = json.dumps(doc.get("category", ["General"])) if isinstance(doc.get("category"), list) else str(doc.get("category") or "General")
            author = json.dumps(doc.get("author")) if isinstance(doc.get("author"), dict) else str(doc.get("author") or "")
            source = doc.get("source", DEVELOPER_AUTHOR["name"])
            now_iso = datetime.now(timezone.utc).isoformat()
            published_at = doc.get("published_at") or doc.get("date") or now_iso

            statements.append({
                "sql": upsert_query,
                "args": [
                    post_id, title, slug, description, content,
                    image, thumbnail, image_prompt, audio_url, category, author, source, published_at
                ]
            })
            inserted_ids.append(post_id)

        try:
            self.execute_batch(statements)
            logging.info(f"[TursoDB] Successfully upserted {len(inserted_ids)} articles.")
            return inserted_ids
        except Exception as e:
            logging.error(f"[TursoDB] Batch insert error: {e}")
            return []

    def update_post_image(self, post_id: str, image_url: str):
        """Updates the image and thumbnail for a post."""
        if not self.http_url:
            return
        sql = "UPDATE posts SET image = ?, thumbnail = ? WHERE id = ?;"
        self.execute(sql, [image_url, image_url, post_id])
        logging.info(f"[TursoDB] Updated image for post '{post_id}'.")

    def update_post_audio(self, post_id: str, audio_url: str):
        """Updates the audio stream URL for a post."""
        if not self.http_url:
            return
        sql = "UPDATE posts SET audio_url = ? WHERE id = ?;"
        self.execute(sql, [audio_url, post_id])
        logging.info(f"[TursoDB] Updated audio_url for post '{post_id}'.")

    def update_short_image(self, short_id: str, image_url: str):
        """Updates the image for a short."""
        if not self.http_url:
            return
        sql = "UPDATE shorts SET image = ? WHERE id = ?;"
        self.execute(sql, [image_url, short_id])
        logging.info(f"[TursoDB] Updated image for short '{short_id}'.")

    def fetch_all_posts(self) -> list:
        """Retrieves lightweight article metadata (id, title, description) for duplicate detection."""
        if not self.http_url:
            return []
        sql = "SELECT id, title, description FROM posts ORDER BY published_at DESC LIMIT 100;"
        res = self.execute(sql)
        posts = []
        try:
            results = res.get("results", [])
            if results:
                rows = results[0].get("response", {}).get("result", {}).get("rows", [])
                cols = [c["name"] for c in results[0].get("response", {}).get("result", {}).get("cols", [])]
                for row in rows:
                    post_dict = {}
                    for col_idx, col_name in enumerate(cols):
                        val_obj = row[col_idx]
                        post_dict[col_name] = val_obj.get("value") if isinstance(val_obj, dict) else val_obj
                    posts.append(post_dict)
        except Exception as e:
            logging.error(f"[TursoDB] Error fetching posts: {e}")
        logging.info(f"[TursoDB] Fetched {len(posts)} existing posts.")
        return posts

    def fetch_recent_posts_for_export(self, limit: int = 56) -> list:
        """Retrieves full article objects sorted by published_at DESC for static JSON baking (paginated in chunks to avoid Hrana response limits)."""
        if not self.http_url:
            return []
        sql = """
            SELECT id, title, slug, description, content, image, thumbnail,
                   image_prompt, audio_url, category, author, source, published_at, created_at
            FROM posts
            ORDER BY published_at DESC, id DESC
            LIMIT ? OFFSET ?;
        """
        posts = []
        chunk_size = 30
        offset = 0
        target_limit = limit if limit else 56

        while len(posts) < target_limit:
            current_fetch = min(chunk_size, target_limit - len(posts))
            res = self.execute(sql, [current_fetch, offset])
            try:
                results = res.get("results", [])
                if not results or results[0].get("type") == "error":
                    break
                rows = results[0].get("response", {}).get("result", {}).get("rows", [])
                cols = [c["name"] for c in results[0].get("response", {}).get("result", {}).get("cols", [])]
                if not rows:
                    break
                for row in rows:
                    post_dict = {}
                    for col_idx, col_name in enumerate(cols):
                        val_obj = row[col_idx]
                        val = val_obj.get("value") if isinstance(val_obj, dict) else val_obj
                        if col_name in ("category", "author") and isinstance(val, str) and (val.startswith("[") or val.startswith("{")):
                            try:
                                post_dict[col_name] = json.loads(val)
                            except Exception:
                                post_dict[col_name] = val
                        else:
                            post_dict[col_name] = val
                    posts.append(post_dict)
                offset += len(rows)
                if len(rows) < current_fetch:
                    break
            except Exception as e:
                logging.error(f"[TursoDB] Error fetching posts for export: {e}")
                break

        return posts

    def get_verified_subscribers(self) -> list:
        """Queries and returns list of verified subscriber email addresses from Turso."""
        if not self.http_url:
            return []
        sql = "SELECT email FROM notification_addresses WHERE is_verified = 1;"
        try:
            res = self.execute(sql)
            results = res.get("results", [])
            emails = []
            if results:
                rows = results[0].get("response", {}).get("result", {}).get("rows", [])
                for r in rows:
                    if r and len(r) > 0:
                        val = r[0].get("value") if isinstance(r[0], dict) else r[0]
                        if val:
                            emails.append(str(val))
            logging.info(f"[TursoDB] Found {len(emails)} verified subscribers.")
            return emails
        except Exception as e:
            logging.error(f"[TursoDB] Error fetching verified subscribers: {e}")
            return []

    def remove_duplicate_posts(self, duplicate_ids: list) -> int:
        """Purges duplicate records from Turso database while preserving original records."""
        if not duplicate_ids:
            return 0

        statements = []
        for post_id in duplicate_ids:
            if not post_id:
                continue
            statements.append({
                "sql": "DELETE FROM posts WHERE id = ?",
                "args": [str(post_id)]
            })

        if not statements:
            return 0

        res = self.execute_batch(statements)
        self._delete_r2_assets_sync(post_ids=[str(pid) for pid in duplicate_ids if pid])
        logging.info(f"[TursoDB] Purged {len(statements)} duplicate posts from Turso and R2.")
        return len(statements)

    @staticmethod
    def normalize_breaking_news_categories(raw_cat, is_breaking: bool) -> list:
        """Ensures 'Breaking News' tag exists only when is_breaking=True, while preserving domain tags."""
        if isinstance(raw_cat, str):
            try:
                parsed = json.loads(raw_cat)
                cats = parsed if isinstance(parsed, list) else [raw_cat]
            except Exception:
                cats = [c.strip() for c in raw_cat.split(",") if c.strip()]
        elif isinstance(raw_cat, list):
            cats = [str(c).strip() for c in raw_cat if c and str(c).strip()]
        else:
            cats = []

        domains = [c for c in cats if c.lower() != "breaking news"]
        if is_breaking:
            return ["Breaking News"] + domains
        return domains if domains else ["Tech Strategy"]

    @staticmethod
    def is_breaking_news_candidate(
        idx: int,
        raw_pub,
        keep_count: int = 8,
        max_age_hours: int = 24,
        now_utc=None,
    ) -> bool:
        """Returns True only when a post is within the latest `keep_count` and published within `max_age_hours`."""
        if idx >= keep_count:
            return False
        if not max_age_hours or not raw_pub:
            return True
        from datetime import datetime, timezone, timedelta
        ref_now = now_utc or datetime.now(timezone.utc)
        cutoff = ref_now - timedelta(hours=max_age_hours)
        try:
            pub_dt = datetime.fromisoformat(str(raw_pub).replace("Z", "+00:00"))
            if pub_dt.tzinfo is None:
                pub_dt = pub_dt.replace(tzinfo=timezone.utc)
            return pub_dt >= cutoff
        except Exception:
            return True

    def sync_breaking_news_tag(self, keep_count: int = 8, max_age_hours: int = 24) -> dict:
        """Keeps 'Breaking News' strictly on the latest `keep_count` posts published within `max_age_hours`."""
        if not self.http_url:
            return {"updated": 0, "added": 0, "removed": 0}

        sql = "SELECT id, category, published_at FROM posts ORDER BY published_at DESC, id DESC LIMIT 750;"
        res = self.execute(sql)
        rows = res.get("results", [{}])[0].get("response", {}).get("result", {}).get("rows", [])

        from datetime import datetime, timezone
        now_utc = datetime.now(timezone.utc)

        statements = []
        added = 0
        removed = 0

        for idx, row in enumerate(rows):
            post_id_obj = row[0] if len(row) > 0 else None
            cat_obj = row[1] if len(row) > 1 else None
            pub_obj = row[2] if len(row) > 2 else None
            post_id = post_id_obj.get("value") if isinstance(post_id_obj, dict) else post_id_obj
            raw_cat = cat_obj.get("value") if isinstance(cat_obj, dict) else cat_obj
            raw_pub = pub_obj.get("value") if isinstance(pub_obj, dict) else pub_obj
            if not post_id:
                continue

            should_break = self.is_breaking_news_candidate(
                idx, raw_pub, keep_count=keep_count, max_age_hours=max_age_hours, now_utc=now_utc
            )
            current_cats = self.normalize_breaking_news_categories(raw_cat, False)
            had_breaking = False
            if raw_cat and "breaking news" in str(raw_cat).lower():
                had_breaking = True

            target_cats = self.normalize_breaking_news_categories(raw_cat, should_break)
            target_json = json.dumps(target_cats)

            # Parse original raw JSON cleanly to avoid needless writes
            try:
                orig_parsed = json.loads(raw_cat) if isinstance(raw_cat, str) and raw_cat.startswith("[") else current_cats
            except Exception:
                orig_parsed = current_cats

            if orig_parsed != target_cats or (should_break != had_breaking):
                statements.append({
                    "sql": "UPDATE posts SET category = ? WHERE id = ?;",
                    "args": [target_json, str(post_id)],
                })
                if should_break and not had_breaking:
                    added += 1
                elif not should_break and had_breaking:
                    removed += 1

        if statements:
            self.execute_batch(statements)
            logging.info(f"[TursoDB] Synced Breaking News tags (latest {keep_count}): +{added} added, -{removed} removed across {len(statements)} row(s).")

        return {"updated": len(statements), "added": added, "removed": removed}

    def fetch_unnotified_post(self) -> dict:
        """Retrieves the latest published article that has not yet had a push notification broadcasted."""
        if not self.http_url:
            return None
        sql = """
            SELECT id, title, slug, description, content, image, thumbnail,
                   category, author, source, published_at, created_at, audio_url
            FROM posts
            WHERE notified_at IS NULL
            ORDER BY published_at DESC, id DESC
            LIMIT 1;
        """
        try:
            res = self.execute(sql)
            results = res.get("results", [])
            if results:
                rows = results[0].get("response", {}).get("result", {}).get("rows", [])
                cols = [c["name"] for c in results[0].get("response", {}).get("result", {}).get("cols", [])]
                if rows:
                    row = rows[0]
                    post_dict = {}
                    for col_idx, col_name in enumerate(cols):
                        val_obj = row[col_idx]
                        val = val_obj.get("value") if isinstance(val_obj, dict) else val_obj
                        if col_name in ("category", "author") and isinstance(val, str) and (val.startswith("[") or val.startswith("{")):
                            try:
                                post_dict[col_name] = json.loads(val)
                            except Exception:
                                post_dict[col_name] = val
                        else:
                            post_dict[col_name] = val
                    return post_dict
        except Exception as e:
            logging.error(f"[TursoDB] Error fetching unnotified post: {e}")
        return None

    def mark_post_notified(self, post_id: str) -> bool:
        """Records notified_at timestamp for a post so it is never notified again."""
        if not self.http_url or not post_id:
            return False
        sql = "UPDATE posts SET notified_at = CURRENT_TIMESTAMP WHERE id = ?;"
        try:
            self.execute(sql, [str(post_id)])
            logging.info(f"[TursoDB] Marked post '{post_id}' as notified_at.")
            return True
        except Exception as e:
            logging.error(f"[TursoDB] Error marking post '{post_id}' as notified: {e}")
            return False

    def insert_shorts(self, shorts_documents: list) -> list:
        """Persists short-form card documents into Turso 'shorts' table."""
        if not self.http_url or not shorts_documents:
            return []

        statements = []
        inserted_ids = []

        upsert_query = """
            INSERT INTO shorts (id, title, facts, news_items, image, category, published_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                facts = excluded.facts,
                news_items = excluded.news_items,
                image = excluded.image,
                category = excluded.category,
                published_at = excluded.published_at;
        """

        for doc in shorts_documents:
            short_id = doc.get("id")
            title = doc.get("title", "")
            raw_facts = doc.get("facts", [])
            facts = json.dumps(raw_facts) if isinstance(raw_facts, list) else str(raw_facts)
            raw_items = doc.get("news_items", [])
            news_items = json.dumps(raw_items) if isinstance(raw_items, list) else str(raw_items)
            image = doc.get("image", "")
            raw_cat = doc.get("category", ["Shorts"])
            category = json.dumps(raw_cat) if isinstance(raw_cat, list) else str(raw_cat)
            published_at = doc.get("published_at") or datetime.now(timezone.utc).isoformat()

            statements.append({
                "sql": upsert_query,
                "args": [short_id, title, facts, news_items, image, category, published_at]
            })
            inserted_ids.append(short_id)

        try:
            self.execute_batch(statements)
            logging.info(f"[TursoDB] Upserted {len(inserted_ids)} records to dedicated 'shorts' table.")
            return inserted_ids
        except Exception as e:
            logging.error(f"[TursoDB] Shorts insert error: {e}")
            return []

    def fetch_recent_shorts_for_export(self, limit: int = 50) -> list:
        """Retrieves recent shorts from the dedicated 'shorts' table."""
        if not self.http_url:
            return []
        sql = "SELECT id, title, facts, news_items, image, category, published_at FROM shorts ORDER BY published_at DESC LIMIT ?;"
        res = self.execute(sql, [limit])
        shorts = []
        try:
            results = res.get("results", [])
            if results:
                rows = results[0].get("response", {}).get("result", {}).get("rows", [])
                cols = [c["name"] for c in results[0].get("response", {}).get("result", {}).get("cols", [])]
                for row in rows:
                    item_dict = {}
                    for col_idx, col_name in enumerate(cols):
                        val_obj = row[col_idx]
                        val = val_obj.get("value") if isinstance(val_obj, dict) else val_obj
                        if col_name in ("facts", "news_items", "category") and isinstance(val, str) and (val.startswith("[") or val.startswith("{")):
                            try:
                                item_dict[col_name] = json.loads(val)
                            except Exception:
                                item_dict[col_name] = val
                        else:
                            item_dict[col_name] = val
                    shorts.append(item_dict)
        except Exception as e:
            logging.error(f"[TursoDB] Error fetching shorts: {e}")
        return shorts




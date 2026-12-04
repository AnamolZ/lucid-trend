import io
import logging
import random
from pathlib import Path
from typing import List, Dict, Optional
import requests
from PIL import Image
import instaloader

from config.settings import HTTP_HEADERS
from service.intel_extractor.db import is_post_seen

logger = logging.getLogger("IntelScraper")
PROXY_LIST_PATH = Path(__file__).resolve().parents[2] / "proxy-list.txt"
MAX_PROXY_ATTEMPTS = 10


def load_proxies() -> List[str]:
    """Load non-empty, non-comment proxy URLs from proxy-list.txt."""
    if not PROXY_LIST_PATH.exists():
        return []
    proxies = []
    for line in PROXY_LIST_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            proxies.append(line)
    return proxies


def _set_loader_proxy(loader: instaloader.Instaloader, proxy: Optional[str]) -> None:
    """Configure or clear proxy on the Instaloader session."""
    if proxy:
        loader.context._session.proxies = {"http": proxy, "https": proxy}
    else:
        loader.context._session.proxies = {}


def build_instaloader() -> instaloader.Instaloader:
    """
    Builds a clean, anonymous Instaloader client for public post & carousel extraction.
    Requires zero credentials, zero session files, and does not trigger checkpoints.
    """
    return instaloader.Instaloader(
        download_pictures=False,
        download_videos=False,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        compress_json=False,
        max_connection_attempts=3,
        request_timeout=15.0,
    )


def fetch_post_images(post, max_slides: int = 3) -> List[Image.Image]:
    """Fetches high-resolution images from a public single-image or carousel (sidecar) post."""
    urls = []
    if post.typename == "GraphSidecar":
        for node in post.get_sidecar_nodes():
            if not node.is_video and node.display_url:
                urls.append(node.display_url)
    elif not post.is_video and post.url:
        urls.append(post.url)

    images = []
    for url in urls[:max_slides]:
        try:
            resp = requests.get(url, headers=HTTP_HEADERS, timeout=15)
            resp.raise_for_status()
            img = Image.open(io.BytesIO(resp.content))
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            images.append(img)
        except Exception as e:
            logger.warning(f"  [!] Image fetch failed for {url[:45]}...: {e}")
    return images


def scrape_profile(loader: instaloader.Instaloader, username: str, max_recent: int = 5) -> List[Dict]:
    """
    Anonymously extracts recent public posts/infographics from the given public profile.
    Strictly filters for posts published on the CURRENT UTC date (never past dates).
    Completely zero login required. Never accesses restricted story endpoints.
    """
    items = []
    proxies = load_proxies()
    candidates: List[Optional[str]] = []
    if proxies:
        sampled = random.sample(proxies, min(len(proxies), MAX_PROXY_ATTEMPTS))
        candidates.extend(sampled)
    candidates.append(None)

    profile = None
    last_err = None
    for proxy in candidates:
        _set_loader_proxy(loader, proxy)
        try:
            profile = instaloader.Profile.from_username(loader.context, username)
            break
        except Exception as e:
            last_err = e
            if proxy:
                logger.debug("  [!] Proxy %s failed for @%s: %s", proxy, username, e)

    if profile is None:
        print(f"  [-] Profile @{username} unavailable: {last_err}")
        return []

    try:
        from datetime import datetime, timezone
        today_utc = datetime.now(timezone.utc).date()

        post_iter = profile.get_posts()
        checked = 0
        for post in post_iter:
            if checked >= max_recent:
                break
            checked += 1

            # Strict Current-Date Gate: If post date is older than today, stop inspecting this feed
            post_dt = getattr(post, "date_utc", None)
            if post_dt:
                post_date = post_dt.date() if hasattr(post_dt, "date") else None
                if post_date and post_date < today_utc:
                    # Instagram posts are chronologically descending; once we hit an older date, stop
                    print(f"  [-] Reached previous date ({post_date} < {today_utc}) for @{username}. Stopping feed scan.")
                    break
                elif post_date and post_date > today_utc:
                    continue

            if is_post_seen(post.shortcode):
                continue

            images = fetch_post_images(post)
            if not images and not post.caption:
                continue

            items.append({
                "post_id": post.shortcode,
                "profile": username,
                "type": "post",
                "caption": post.caption or "",
                "images": images,
                "date_utc": post.date_utc.isoformat() if hasattr(post, "date_utc") else "",
            })
            print(f"  [+] Discovered new public intel: @{username} [{post.shortcode}] ({len(images)} slide(s))")

    except Exception as e:
        print(f"  [!] Feed inspection error for @{username}: {e}")

    return items

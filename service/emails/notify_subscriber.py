"""Direct newsletter subscriber and mobile push notification dispatcher."""

import json
import os
import logging

from service.tursodb.client import TursoDBService
from service.emails.sender import send_bulk_emails
from template.notify_subscriber import notify_subscriber_template


def _dispatch_newsletter_emails(news_data: list) -> int:
    """Build and send the HTML briefing email directly to verified subscribers."""
    turso = TursoDBService()
    subscribers = turso.fetch_verified_subscribers()
    if not subscribers:
        logging.info("[EmailWorker] No verified subscribers found.")
        return 0

    first_title = news_data[0].get("title", "Daily Briefing") if news_data else "Daily Briefing"
    subject = f"Your Daily Brief - News Macro: {first_title[:45]}"
    html_body = notify_subscriber_template(news_data)
    entries = [(email, subject, html_body) for email in subscribers]
    sent_count = send_bulk_emails(entries)
    logging.info(f"[EmailWorker] Dispatched newsletter to {sent_count}/{len(subscribers)} subscriber(s).")
    return sent_count


def notify_subscribers(data_or_path, model=None, mongo_uri: str = None, smtp_server: str = None, smtp_user: str = None, smtp_password: str = None) -> bool:
    """Dispatch newsletter emails and optional mobile push alerts for published articles."""
    if isinstance(data_or_path, list):
        news_data = data_or_path
    elif isinstance(data_or_path, str) and os.path.exists(data_or_path):
        with open(data_or_path, "r", encoding="utf-8") as f:
            news_data = json.load(f)
    else:
        logging.warning("[NotifySubscribers] No valid news data provided for notification.")
        return False

    if not news_data:
        logging.info("[NotifySubscribers] No news articles to dispatch.")
        return True

    skip_push = os.getenv("SKIP_PUSH_NOTIFICATIONS") == "1"
    logging.info(f"[NotifySubscribers] Dispatching newsletter for {len(news_data)} article(s)...")

    try:
        _dispatch_newsletter_emails(news_data)
    except Exception as exc:
        logging.warning(f"[NotifySubscribers] Email dispatch warning: {exc}")

    if not skip_push:
        try:
            from service.notifications.push_service import send_article_push
            for art in news_data:
                send_article_push(art)
        except Exception as push_err:
            logging.warning(f"[NotifySubscribers] Direct push notification warning: {push_err}")
    else:
        logging.info("[NotifySubscribers] Push notification deferred until static CDN deployment finishes.")

    return True
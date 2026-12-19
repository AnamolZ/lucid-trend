"""
enhance_feed_seo.py - Adds comprehensive SEO fields to feed.json

This script enhances feed.json with additional SEO fields that improve
search engine visibility, social sharing, and structured data for rich snippets.

Run after new content is added to feed.json, or as part of the build pipeline.

Usage: python scripts/enhance-feed-seo.py [feed_path]
"""

import json
import os
import sys
import logging
from pathlib import Path

# Setup simple logging if not already configured
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(levelname)-7s | %(message)s')

BASE_URL = 'https://newsmacro.com'

def truncate(text, max_length):
    """Truncate text to specified length."""
    if not text:
        return ''
    text = str(text).strip()
    if len(text) <= max_length:
        return text
    return text[:max_length].rstrip() + '...'

def generate_slug(title):
    """Generate a slug from a title."""
    if not title:
        return ''
    return title.lower().replace(' ', '-').replace('--', '-').strip('-')

def extract_keywords(title, description, tags, category, max_keywords=10):
    """Extract keywords from content in deterministic order."""
    keywords = []
    seen = set()

    def _add_kw(val):
        val = val.strip()
        if val and val not in seen:
            seen.add(val)
            keywords.append(val)

    # Add tags
    if tags and isinstance(tags, list):
        for tag in tags:
            _add_kw(str(tag).replace('-', ' '))

    # Add category terms
    if category:
        cats = category if isinstance(category, list) else [category]
        for c in cats:
            _add_kw(str(c).replace('&', 'and'))

    # Extract meaningful words from title
    stopwords = {'the', 'and', 'for', 'with', 'from', 'this', 'that', 'will',
                 'has', 'have', 'been', 'were', 'when', 'what', 'where', 'which',
                 'their', 'there', 'these', 'those', 'about', 'after', 'before',
                 'during', 'while', 'since', 'until', 'under', 'over', 'above',
                 'below', 'between', 'among', 'through', 'across', 'within', 'without'}

    if title:
        title_words = title.lower().split()
        for w in title_words:
            if len(w) > 3 and w not in stopwords:
                # Remove punctuation
                clean_w = ''.join(e for e in w if e.isalnum())
                if clean_w:
                    _add_kw(clean_w)

    return keywords[:max_keywords]

def generate_article_jsonld(post):
    """Generate JSON-LD structured data for Article."""
    image_url = post.get('image')
    if image_url and image_url.startswith('/'):
        image_url = BASE_URL + image_url
    elif not image_url:
        image_url = BASE_URL + '/newsmacro-logo.png'

    author_data = post.get('author', {})
    author_name = 'News Macro'
    author_url = BASE_URL

    if isinstance(author_data, dict):
        author_name = author_data.get('name', 'News Macro')
        author_url = author_data.get('avatar', BASE_URL)
    elif isinstance(author_data, str):
        author_name = author_data

    jsonld = {
        '@context': 'https://schema.org',
        '@type': 'NewsArticle',
        'headline': post.get('title', ''),
        'description': post.get('description') or post.get('excerpt') or '',
        'image': image_url,
        'datePublished': post.get('published_at', ''),
        'dateModified': post.get('updated_at') or post.get('published_at', ''),
        'author': {
            '@type': 'Person',
            'name': author_name,
            'url': author_url
        },
        'publisher': {
            '@type': 'Organization',
            'name': 'News Macro',
            'logo': {
                '@type': 'ImageObject',
                'url': BASE_URL + '/newsmacro-logo.png'
            }
        },
        'mainEntityOfPage': {
            '@type': 'WebPage',
            '@id': BASE_URL + '/' + post.get('slug', '')
        }
    }

    # Add category if present
    if post.get('category'):
        cats = post['category'] if isinstance(post['category'], list) else [post['category']]
        jsonld['articleSection'] = ', '.join(cats)

    # Add keywords if present
    if post.get('tags') and len(post['tags']) > 0:
        jsonld['keywords'] = ', '.join(post['tags'])

    # Add word count if present
    if post.get('wordCount'):
        jsonld['wordCount'] = post['wordCount']

    return jsonld

def generate_breadcrumb_jsonld(post):
    """Generate JSON-LD for BreadcrumbList."""
    category_name = 'News'
    if post.get('category'):
        cats = post['category'] if isinstance(post['category'], list) else [post['category']]
        category_name = cats[0] if cats else 'News'

    return {
        '@context': 'https://schema.org',
        '@type': 'BreadcrumbList',
        'itemListElement': [
            {
                '@type': 'ListItem',
                'position': 1,
                'name': 'Home',
                'item': BASE_URL + '/'
            },
            {
                '@type': 'ListItem',
                'position': 2,
                'name': 'News',
                'item': BASE_URL + '/'
            },
            {
                '@type': 'ListItem',
                'position': 3,
                'name': category_name,
                'item': BASE_URL + '/'
            },
            {
                '@type': 'ListItem',
                'position': 4,
                'name': post.get('title', ''),
                'item': BASE_URL + '/' + post.get('slug', '')
            }
        ]
    }

def calculate_reading_time(text):
    """Calculate reading time in minutes."""
    if not text:
        return '3 min'
    words = len(str(text).split())
    minutes = max(1, (words + 199) // 200)  # ceiling division
    return f'{minutes} min'

def count_words(text):
    """Count words in text."""
    if not text:
        return 0
    return len(str(text).split())

def enhance_post_seo(post):
    """Enhance a single post with SEO fields."""
    slug = post.get('slug') or generate_slug(post.get('title', ''))
    canonical_url = BASE_URL + '/' + slug

    image_url = post.get('image')
    if image_url and image_url.startswith('/'):
        og_image = BASE_URL + image_url
    elif not image_url:
        og_image = BASE_URL + '/newsmacro-logo.png'
    else:
        og_image = image_url

    meta_title = truncate(post.get('title', ''), 60)
    meta_description = truncate(post.get('description') or post.get('excerpt') or post.get('content') or '', 160)
    og_title = truncate(post.get('title', ''), 60)
    og_description = truncate(post.get('description') or post.get('excerpt') or post.get('content') or '', 200)

    keywords = extract_keywords(
        post.get('title', ''),
        post.get('description') or post.get('excerpt') or '',
        post.get('tags', []),
        post.get('category')
    )

    jsonld = {
        'article': generate_article_jsonld(post),
        'breadcrumb': generate_breadcrumb_jsonld(post)
    }

    # Prepare enhanced post
    enhanced = {**post}
    enhanced['slug'] = slug
    enhanced['seo'] = {
        'metaTitle': meta_title,
        'metaDescription': meta_description,
        'metaKeywords': keywords,
        'canonicalUrl': canonical_url,
        'ogTitle': og_title,
        'ogDescription': og_description,
        'ogImage': og_image,
        'ogUrl': canonical_url,
        'ogType': 'article',
        'ogSiteName': 'News Macro',
        'twitterCard': 'summary_large_image',
        'twitterTitle': meta_title,
        'twitterDescription': meta_description,
        'twitterImage': og_image,
        'jsonLd': jsonld
    }

    # Additional useful fields
    if not enhanced.get('readingTime'):
        enhanced['readingTime'] = calculate_reading_time(post.get('content') or post.get('description') or '')
    if not enhanced.get('wordCount'):
        enhanced['wordCount'] = count_words(post.get('content') or post.get('description') or '')

    enhanced['publishedAt'] = post.get('published_at')
    enhanced['updatedAt'] = post.get('updated_at') or post.get('published_at')

    return enhanced

def enhance_feed_file(feed_path):
    """Main function to enhance a specific feed.json file and its associated posts."""
    feed_path = Path(feed_path)
    if not feed_path.exists():
        logging.error(f"Feed file not found: {feed_path}")
        return False

    posts_dir = feed_path.parent / 'posts'

    try:
        with open(feed_path, 'r', encoding='utf-8') as f:
            feed = json.load(f)
    except Exception as e:
        logging.error(f"Failed to read feed file: {e}")
        return False

    if not feed.get('posts') or not isinstance(feed['posts'], list):
        logging.warning(f"No posts found in feed: {feed_path}")
        return False

    logging.info(f"Enhancing {len(feed['posts'])} posts in {feed_path}...")

    enhanced_posts = []
    for post in feed['posts']:
        enhanced = enhance_post_seo(post)
        enhanced_posts.append(enhanced)

        # Also update individual post JSON files if they exist
        post_id = post.get('id')
        if post_id:
            post_file_path = posts_dir / f"{post_id}.json"
            if post_file_path.exists():
                try:
                    with open(post_file_path, 'r', encoding='utf-8') as f:
                        post_data = json.load(f)
                    # Merge SEO fields without overwriting the full article content in posts/<id>.json
                    merged_post = {
                        **post_data,
                        **{k: v for k, v in post.items() if k != "content" or not post_data.get("content")},
                    }
                    enhanced_post_data = enhance_post_seo(merged_post)
                    with open(post_file_path, 'w', encoding='utf-8') as f:
                        json.dump(enhanced_post_data, f, indent=2, ensure_ascii=False)
                except Exception as e:
                    logging.warning(f"Could not update individual post {post_id}: {e}")

    # Update feed with enhanced posts
    feed['posts'] = enhanced_posts
    feed['seo'] = {
        'siteName': 'News Macro',
        'siteUrl': BASE_URL,
        'defaultImage': BASE_URL + '/newsmacro-logo.png',
        'twitterHandle': '@newsmacro',
        'lastUpdated': __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
    }

    try:
        with open(feed_path, 'w', encoding='utf-8') as f:
            json.dump(feed, f, indent=2, ensure_ascii=False)
        logging.info(f"Successfully enhanced SEO for {feed_path}")
        return True
    except Exception as e:
        logging.error(f"Failed to write enhanced feed: {e}")
        return False

if __name__ == '__main__':
    # Default behavior: look for standard locations if no arg provided
    if len(sys.argv) > 1:
        enhance_feed_file(sys.argv[1])
    else:
        # Resolve project structure
        base_dir = Path(__file__).parent.parent.parent
        parent_dir = base_dir.parent
        target_dirs = [
            parent_dir / "news-macro" / "public" / "api",
        ]

        mobile_app_api = parent_dir / "news-macro-application" / "apps" / "mobile" / "public" / "api"
        if mobile_app_api.exists():
            target_dirs.append(mobile_app_api)

        for api_dir in target_dirs:
            feed_file = api_dir / "feed.json"
            if feed_file.exists():
                enhance_feed_file(feed_file)
            else:
                logging.debug(f"Skipping non-existent directory: {api_dir}")

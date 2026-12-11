"""Shared constants and centralized configuration for the Lucid Trend system."""

import os

# ------------------------------------------------------------------------------
# Author & Editorial Constants
# ------------------------------------------------------------------------------

DEVELOPER_AUTHOR = {
    "name": "Anamol Dhakal",
    "role": "Backend System Developer",
    "avatar": "https://www.anamoldhakal.com.np/images/about-2.jpg"
}

AUTHORS_BY_CATEGORY = {
    "AI & ML": {
        "name": "Nexus",
        "role": "News Macro AI & Machine Intelligence Editor",
        "avatar": "https://cdn.newsmacro.com/images/avatar-nexus.webp",
    },
    "Advancement": {
        "name": "Aether",
        "role": "News Macro AI Advancement & Technology Editor",
        "avatar": "https://cdn.newsmacro.com/images/avatar-aether.webp",
    },
    "Geopolitics & Defense": {
        "name": "Echo",
        "role": "News Macro AI Geopolitics & Defense Editor",
        "avatar": "https://cdn.newsmacro.com/images/avatar-echo.webp",
    },
    "Finance & Markets": {
        "name": "Lucid",
        "role": "News Macro AI Finance & Markets Editor",
        "avatar": "https://cdn.newsmacro.com/images/avatar-lucid.webp",
    },
}

def get_author_for_category(categories):
    """Returns the appropriate AI author persona based on article categories."""
    cats = categories if isinstance(categories, list) else [str(categories)]
    cat_str = " ".join(cats).lower()
    if "ai & ml" in cat_str or "artificial intelligence" in cat_str:
        return AUTHORS_BY_CATEGORY["AI & ML"]
    if "advancement" in cat_str or "tech" in cat_str:
        return AUTHORS_BY_CATEGORY["Advancement"]
    if "geopolitics" in cat_str or "defense" in cat_str:
        return AUTHORS_BY_CATEGORY["Geopolitics & Defense"]
    return AUTHORS_BY_CATEGORY["Finance & Markets"]

# ------------------------------------------------------------------------------
# Anti-Cliché & Content Filtering
# ------------------------------------------------------------------------------

ANTI_CLICHE_WORDS = [
    "landscape", "shatters", "paradigm shift", "transformative", "unlocking potential",
    "game-changer", "revolutionizing", "must-watch", "unleash", "tapestry",
    "paving the way", "delve", "dive deep", "at the forefront", "cutting-edge",
    "breaks", "rattles", "shakes", "inside", "massive", "major", "first", "ahead",
    "leaps", "near", "nears", "threatens", "disrupts", "pushes", "marks"
]

# ------------------------------------------------------------------------------
# Intelligence Scouting Defaults
# ------------------------------------------------------------------------------

# Default number of scouted items to feature in the grounded prompt
DEFAULT_DOSSIER_TOP_K = 3

# ------------------------------------------------------------------------------
# JSON Output Schema (Centralized for Agent Engines)
# ------------------------------------------------------------------------------

AGENT_OUTPUT_SCHEMA = """
REQUIRED JSON OUTPUT SCHEMA:
Return ONLY a raw JSON array matching this exact schema:
[
  {
    "id": "kebab-case-seo-slug-max-6-words",
    "category": ["Breaking News", "<DOMAIN>"],
    "title": "Short, Thesis-Driven Headline (5-8 Words Max)",
    "description": "A sharp, two-sentence editorial summary framing the shift and strategic stake.",
    "content": "Full markdown-formatted monograph (450-600 words) with bespoke story-specific ## chapter subheadings.",
    "source": "Primary originating news outlet or organization (e.g. TechCrunch, Reuters, Bloomberg, Financial Times, Defense News, OpenAI, Microsoft)",
    "image_prompt": "A grounded documentary photojournalism prompt (Reuters / Financial Times / AP press photo style) depicting a real-world physical scene from this specific story. Describe real people, real buildings, ordinary hardware, industrial facilities, financial districts, or physical environments in natural daylight or realistic utilitarian indoor lighting. NEVER ask for illustrations, 3D renders, holograms, neon glow, futuristic aesthetics, floating symbols, or abstract nodes. Mention camera distance, natural lighting, authentic unretouched texture, and clean 16:9 horizontal framing."
  }
]
"""

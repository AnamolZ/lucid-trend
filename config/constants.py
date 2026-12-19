"""Shared constants, topic classifiers, and author personas for LucidTrend."""

import re

# ------------------------------------------------------------------------------
# Author & Editorial Constants
# ------------------------------------------------------------------------------

DEVELOPER_AUTHOR = {
    "name": "Anamol Dhakal",
    "role": "Backend System Developer",
    "avatar": "https://www.anamoldhakal.com.np/images/about-2.jpg",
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
# Topic Classification & Fallback Imagery
# ------------------------------------------------------------------------------

TOPIC_FALLBACK_POOLS = {
    "crypto": [
        "https://images.unsplash.com/photo-1621416894569-0f39ed31d247?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1639762681485-074b7f938ba0?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1621504450181-5d356f61d307?auto=format&fit=crop&w=1200&q=80",
    ],
    "finance": [
        "https://images.unsplash.com/photo-1590283603385-17ffb3a7f29f?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1611974789855-9c2a0a7236a3?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?auto=format&fit=crop&w=1200&q=80",
    ],
    "geopolitics": [
        "https://images.unsplash.com/photo-1541872703-74c5e44368f9?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1526778548025-fa2f459cd5c1?auto=format&fit=crop&w=1200&q=80",
    ],
    "quantum": [
        "https://images.unsplash.com/photo-1635070041078-e363dbe005cb?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1507668077129-56e32842fceb?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1532094349884-543bc11b234d?auto=format&fit=crop&w=1200&q=80",
    ],
    "math": [
        "https://images.unsplash.com/photo-1635070041078-e363dbe005cb?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1509228468518-180dd4864904?auto=format&fit=crop&w=1200&q=80",
    ],
    "robotics": [
        "https://images.unsplash.com/photo-1485827404703-89b55fcc595e?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1561557944-6e7860d1a7eb?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1531746790731-6c087fecd65a?auto=format&fit=crop&w=1200&q=80",
    ],
    "chips": [
        "https://images.unsplash.com/photo-1550751827-4bd374c3f58b?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1518770660439-4636190af475?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1581092160607-ee22621dd758?auto=format&fit=crop&w=1200&q=80",
    ],
    "cloud": [
        "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1544197150-b99a580bb7a8?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?auto=format&fit=crop&w=1200&q=80",
    ],
    "software": [
        "https://images.unsplash.com/photo-1555066931-4365d14bab8c?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1517694712202-14dd9538aa97?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1461749280684-dccba630e2f6?auto=format&fit=crop&w=1200&q=80",
    ],
    "security": [
        "https://images.unsplash.com/photo-1563986768609-322da13575f3?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1510511459019-5dda7724fd87?auto=format&fit=crop&w=1200&q=80",
    ],
    "general": [
        "https://images.unsplash.com/photo-1451187580459-43490279c0fa?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1519389950473-47ba0277781c?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1525547719571-a2d4ac8945e2?auto=format&fit=crop&w=1200&q=80",
    ],
}

_TOPIC_KEYWORD_RULES = (
    ("crypto", ("bitcoin", "crypto", "ethereum", "blockchain", "solana", "stablecoin", "usdc", "usdt", "defi", "web3")),
    ("finance", ("swift", "banking", "treasury", "settlement", "liquidity", "forex", "etf", "capital", "inflation", "bond", "yield", "fed", "macroeconomic", "tariff", "central bank")),
    ("geopolitics", ("geopolitics", "diplomacy", "treaty", "sanctions", "sovereignty", "nato", "summit", "defense", "maritime", "military", "border")),
    ("quantum", ("quantum", "qubit", "cryostat", "superconductor")),
    ("math", ("math", "formal proof", "theorem", "reasoning", "symbolic", "verification")),
    ("chips", ("chip", "semiconductor", "gpu", "tpu", "hardware", "nvidia", "silicon", "transistor", "dram", "wafer", "tsmc", "asml")),
    ("security", ("security", "vulnerability", "hack", "cyber", "malware", "firewall", "encryption", "zero-day")),
    ("robotics", ("robot", "humanoid", "autonomous", "drone", "actuator", "satellite", "aerospace", "rocket")),
    ("cloud", ("datacenter", "cloud", "server", "cluster", "kubernetes", "infra", "ai model", "llm", "inference")),
)


def match_article_topic(text_corpus: str) -> str:
    """Classify lowercase article text into one canonical topic bucket."""
    text = (text_corpus or "").lower()
    for topic, keywords in _TOPIC_KEYWORD_RULES:
        if any(k in text for k in keywords):
            return topic
    if re.search(r"\b(code|developer|ide|compiler|rust|python|software|api|framework|library|linux|kernel)\b", text):
        return "software"
    return "general"


# ------------------------------------------------------------------------------
# Anti-Cliché & Content Filtering
# ------------------------------------------------------------------------------

ANTI_CLICHE_WORDS = [
    "landscape", "shatters", "paradigm shift", "transformative", "unlocking potential",
    "game-changer", "revolutionizing", "must-watch", "unleash", "tapestry",
    "paving the way", "delve", "dive deep", "at the forefront", "cutting-edge",
    "breaks", "rattles", "shakes", "inside", "massive", "major", "first", "ahead",
    "leaps", "near", "nears", "threatens", "disrupts", "pushes", "marks",
]

# Default number of scouted items to feature in the grounded prompt
DEFAULT_DOSSIER_TOP_K = 3

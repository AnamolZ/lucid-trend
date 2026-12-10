"""Root agent coordinator orchestrating real-time discovery and editorial synthesis into a unified pipeline."""

import os
import logging
import asyncio
from config.config import RootAgentConfig
from engine.agent_engine import AgentEngine
from engine.web_scout import fetch_recent_tech_intel, format_intel_dossier
from config.model_pool import get_active_model, get_active_key
from config.constants import DEFAULT_DOSSIER_TOP_K, ANTI_CLICHE_WORDS

logger = logging.getLogger(__name__)

# Prompt token bloat control: limit how many scouted items appear in the grounded prompt
DOSSIER_TOP_K = int(os.getenv("DOSSIER_TOP_K", str(DEFAULT_DOSSIER_TOP_K)))

class RootAgentPipeline:
    """Orchestrates 2-Stage Grounded Discovery and Editorial Synthesis with zero rate-limit waste."""

    def __init__(self, root_engine: AgentEngine):
        self.root_engine = root_engine

    def __getattr__(self, name):
        """Proxies any standard AgentEngine properties to the underlying engine."""
        return getattr(self.root_engine, name)

    async def agent_response(self, ask: str, category_key: str = "Advancement", exclusions: list = None) -> str:
        """Executes the Category-Targeted 2-Stage Intelligence & Synthesis Pipeline.

        The grounded prompt is structured with a static cacheable prefix (PILLAR, formatted dossier
        with top-K condensation, EDITORIAL DIRECTIVE structure) at the front, with the `ask`
        parameter appended after. This enables Gemini SDK prompt caching: the static prefix
        remains stable across runs while only the `ask` content varies per execution.

        The dossier is already top-K compressed via DOSSIER_TOP_K, and _condense_article()
        further reduces each item's token footprint.
        """
        from engine.slot_coordinator import CATEGORY_PILLARS
        from engine.live_scout import scout_category_intel, format_category_dossier
        from service.telemetry.quota_tracker import telemetry_tracker

        pillar_info = CATEGORY_PILLARS.get(category_key, CATEGORY_PILLARS["Advancement"])
        pillar_title = pillar_info["pillar"]
        queries = pillar_info["search_queries"]

        logger.info(f"[RootPipeline] Step 1/2: Scouting verified 24h developments for '{pillar_title}'...")
        raw_intel = await asyncio.to_thread(scout_category_intel, category_key, queries, max_items=18)
        # Compress dossier to top-K most-significant items only before building grounded prompt
        # to reduce input token bloat — only one story selected per slot anyway
        dossier = format_category_dossier(raw_intel, exclusions or [])
        logger.info(f"[RootPipeline] Step 1/2 Complete: {len(raw_intel)} verified developments scouted, "
                    f"top {min(len(raw_intel), DOSSIER_TOP_K)} featured in prompt.")

        logger.info(f"[RootPipeline] Step 2/2: Synthesizing publication-ready article for '{category_key}' via Editor-in-Chief...")
        # Build grounded prompt with static prefix first (for prompt caching), then dynamic ask
        # Static prefix: PILLAR + top-K condensed dossier + EDITORIAL DIRECTIVE structure
        # Dynamic content: the `ask` parameter varies per run
        static_prefix = self._build_static_prompt_prefix(pillar_title, dossier, exclusions or [])
        grounded_prompt = f"{static_prefix}\n\n{ask}"

        reply = await self.root_engine.agent_response(grounded_prompt)

        # Record API call in telemetry tracker
        telemetry_tracker.record_call(get_active_key(), get_active_model())
        return reply

    def _build_static_prompt_prefix(self, pillar_title: str, dossier: str, exclusions: list) -> str:
        """Build the static cacheable prefix of the grounded prompt.

        This prefix contains PILLAR title, the top-K condensed dossier, and the EDITORIAL DIRECTIVE
        structure — all of which remain stable across runs when the same category and exclusions apply.
        Only the `ask` parameter varies per execution, so this prefix can be cached by Gemini SDK.

        Args:
            pillar_title: The category pillar title (e.g., "Advancement")
            dossier: The top-K condensed dossier text from format_category_dossier()
            exclusions: List of exclusion topics already covered

        Returns:
            str: The static prompt prefix suitable for Gemini prompt caching.
        """
        parts = []

        # PILLAR — static category pillar, same across runs for same category
        parts.append(f"PILLAR: {pillar_title}")

        # Top-K condensed dossier — already compressed via DOSSIER_TOP_K and _condense_article()
        # Only the top-significant items appear, each condensed to essential fields
        if dossier:
            parts.append(dossier)

        # EDITORIAL DIRECTIVE structure — fixed formatting requirements
        cliche_list = ", ".join([f"'{w}'" for w in ANTI_CLICHE_WORDS[:8]])
        parts.append(
            "EDITORIAL DIRECTIVE: Select the SINGLE MOST SIGNIFICANT, verified breaking development in '" + pillar_title + "' from the past 24 hours. "
            "STRICT SOURCE GROUNDING: Every claim, statistic, and financial development must be supported by the provided dossier. If the dossier provides insufficient detail for a high-integrity analysis, prioritize a different, better-grounded topic from the list. "
            f"ANTI-CLICHÉ: Strictly forbid generic fillers ({cliche_list}). Use concrete, plain-spoken technical terminology. "
            "Synthesize exactly ONE publication-ready technical dispatch strictly matching the required JSON schema."
        )

        return "\n\n".join(parts)


class RootAgentEngine:
    """Coordinates real-time 24h discovery and editorial synthesis under an Editor-in-Chief persona."""

    def __init__(self):
        self.config = RootAgentConfig()
        self.agent_name = self.config.agent_name
        self.description = self.config.description
        self.instruction = self.config.instruction
        self.output_key = self.config.output_key
        self.root_engine = None

    def root_agent(self) -> RootAgentPipeline:
        """Assembles and initializes the complete 2-stage intelligence pipeline."""
        active_model = get_active_model()
        self.root_engine = AgentEngine(
            self.agent_name,
            self.description,
            self.instruction,
            [],
            self.output_key
        )
        self.root_engine.agent_creation(model_name=active_model)
        self.root_engine.agent_runner()
        return RootAgentPipeline(self.root_engine)
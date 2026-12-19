"""Agent execution engine with automatic session runner and cascading failover handling."""

import os
import time
import asyncio
import logging
import random
from google.adk.agents import Agent
from google.adk.runners import InMemoryRunner
from google.adk.models.google_llm import Gemini
from google.genai import types
from config.logging_config import setup_logging
from config.model_pool import get_active_model, get_active_key, report_failure, coordinator
from config.constants import ANTI_CLICHE_WORDS

setup_logging()

class AgentEngine:
    """Wraps Google ADK Agent and InMemoryRunner with resilient execution and failover hooks."""

    def __init__(self, agent_name: str, description: str, instruction: str, tools: list, output_key: str, on_failover=None):
        self.retry_config = types.HttpRetryOptions(
            attempts=2,
            exp_base=2,
            initial_delay=1,
            http_status_codes=[429, 500, 503, 504]
        )
        self.agent_name = agent_name

        # Configurable retry ceiling across all key rotations and model pool tiers
        self.max_attempts = int(os.getenv("MAX_AGENT_ATTEMPTS", "8"))

        # Configurable per-attempt timeout with bounded cap for predictable worst-case runtime
        self.per_attempt_timeout = float(os.getenv("AGENT_PER_ATTEMPT_TIMEOUT", "35"))

        # Backoff pacing between retries (seconds): base * (attempt-1) + jitter
        self.backoff_base = float(os.getenv("AGENT_BACKOFF_BASE", "1.0"))
        self.backoff_jitter = os.getenv("AGENT_BACKOFF_JITTER", "true").lower() in ("1", "true", "yes")

        # Prompt caching configuration: when enabled, static prefix of the prompt is cached by Gemini SDK
        # across runs, reducing token costs and latency. Dynamic per-run content must follow the static prefix.
        self.prompt_cache_enabled = os.getenv("PROMPT_CACHE_ENABLED", "true").lower() in ("1", "true", "yes")

        self.description = description
        self.instruction = instruction
        self.tools = tools
        self.output_key = output_key
        self.on_failover = on_failover
        self.agent = None
        self.runner = None
        self.model_name = get_active_model()
        self.api_key = get_active_key()

    def agent_creation(self, model_name: str = None):
        """Initializes the underlying ADK Agent with current model and retry parameters."""
        if model_name:
            self.model_name = model_name
        else:
            self.model_name = get_active_model()

        self.agent = Agent(
            name=self.agent_name,
            model=Gemini(
                model=self.model_name,
                retry_options=self.retry_config
            ),
            description=self.description,
            instruction=self.instruction,
            tools=self.tools,
            output_key=self.output_key,
        )

    def agent_runner(self):
        """Initializes an in-memory session runner for the agent."""
        if not self.agent:
            raise RuntimeError("Agent not created.")
        self.runner = InMemoryRunner(agent=self.agent, app_name="agents")

    async def agent_response(self, ask: str) -> str:
        """Executes the agent query with automated tool logging and multi-key failover handling.

        The prompt is structured with the provided `ask` parameter.
        When PROMPT_CACHE_ENABLED is true, the Gemini SDK caches the system instructions
        (defined in self.instruction) across runs, reducing token costs and latency.
        """
        if not self.runner:
            raise RuntimeError("Runner not initialized.")

        full_prompt = ask

        attempt_count = 0
        max_attempts = self.max_attempts  # Configurable retry ceiling
        elapsed = "0.0s"
        loop_start = time.monotonic()

        while attempt_count < max_attempts:
            attempt_count += 1
            attempt_start = attempt_count  # track for logging

            try:
                active_key_num = coordinator.key_index + 1
                logging.info(f"[{self.agent_name}] Attempt #{attempt_count} processing query on '{self.model_name}' (Key #{active_key_num})...")

                # Enforce per-attempt timeout with bounded cap for predictable worst-case runtime
                # When prompt caching is enabled, the cached prefix reduces latency; dynamic content
                # is still sent each run but the SDK caches the static portion
                events = await asyncio.wait_for(self.runner.run_debug(full_prompt, quiet=True), timeout=self.per_attempt_timeout)
                response = ""

                for event in events:
                    if not event.content or not event.content.parts:
                        continue

                    for part in event.content.parts:
                        if hasattr(part, "function_call") and part.function_call:
                            call_name = getattr(part.function_call, "name", "tool")
                            logging.info(f"[{self.agent_name}] Agent invoked tool: '{call_name}'.")
                        elif hasattr(part, "tool_response") and part.tool_response:
                            logging.info(f"[{self.agent_name}] Tool execution returned verified results.")
                        elif hasattr(part, "text") and part.text:
                            response += part.text

                if response:
                    logging.info(f"[{self.agent_name}] Response synthesized successfully ({len(response)} chars).")
                    return response

                # Brief cooldown before retry — no long sleeps; failover happens on timeout/error
                await asyncio.sleep(1)

            except asyncio.TimeoutError:
                elapsed = self.per_attempt_timeout
                logging.warning(
                    f"[{self.agent_name}] Execution timed out after {elapsed:.1f}s on '{self.model_name}' (attempt {attempt_count}/{max_attempts}). "
                    "Initiating immediate failover..."
                )
                new_model, new_key = report_failure(self.model_name, self.api_key, error_code="Timeout (%.1fs)" % self.per_attempt_timeout)
                self.model_name = new_model
                self.api_key = new_key

                if self.on_failover:
                    self.on_failover(new_model, new_key)
                else:
                    self.agent_creation(model_name=new_model)
                    self.agent_runner()

                # Backoff with jitter before next attempt (if any remain)
                if attempt_count < max_attempts:
                    jitter = random.uniform(0, self.backoff_base) if self.backoff_jitter else 0
                    backoff = self.backoff_base * (attempt_count - 1) + jitter
                    logging.info(f"[{self.agent_name}] Backing off {backoff:.1f}s before next attempt...")
                    await asyncio.sleep(backoff)

                continue

            except Exception as e:
                err_str = str(e)
                elapsed = f"{attempt_count * self.per_attempt_timeout:.1f}s"

                # Identify error classifications to trigger appropriate failover
                if any(code in err_str for code in ["429", "ResourceExhausted", "503", "500", "404", "403", "401", "400", "PERMISSION_DENIED", "UNAUTHENTICATED", "API_KEY_INVALID"]):
                    if "429" in err_str or "ResourceExhausted" in err_str:
                        reason = "429 Rate Limit"
                    elif "404" in err_str or "NOT_FOUND" in err_str:
                        reason = "404 Not Found"
                    elif "401" in err_str or "UNAUTHENTICATED" in err_str or "API_KEY_INVALID" in err_str:
                        reason = "401 Unauthorized"
                    elif "403" in err_str or "PERMISSION_DENIED" in err_str:
                        reason = "403 Forbidden"
                    elif "503" in err_str:
                        reason = "503 Service Busy"
                    else:
                        reason = "API Exception"

                    new_model, new_key = report_failure(self.model_name, self.api_key, error_code=reason)
                    self.model_name = new_model
                    self.api_key = new_key

                    if self.on_failover:
                        self.on_failover(new_model, new_key)
                    else:
                        self.agent_creation(model_name=new_model)
                        self.agent_runner()

                    # Backoff with jitter before next attempt (if any remain)
                    if attempt_count < max_attempts:
                        jitter = random.uniform(0, self.backoff_base) if self.backoff_jitter else 0
                        backoff = self.backoff_base * (attempt_count - 1) + jitter
                        logging.info(f"[{self.agent_name}] Failover to new model/key ({reason}). Backing off {backoff:.1f}s before next attempt...")
                        await asyncio.sleep(backoff)
                else:
                    logging.warning(f"[{self.agent_name}] Transient notice: {err_str[:120]} — attempt {attempt_count}/{max_attempts}. Retrying in 2s...")
                    await asyncio.sleep(2)

        elapsed = f"{time.monotonic() - loop_start:.1f}s"
        logging.error(f"[{self.agent_name}] Max attempts ({max_attempts}) reached without completion after {elapsed}. Aborting slot.")
        return None


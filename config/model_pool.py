"""Manages Gemini model tier cascading and API key rotation for free-tier resilience."""

import os
import logging
from dotenv import load_dotenv

load_dotenv()

MODEL_POOL = [
    "gemini-3-flash-preview",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]

class KeyModelCoordinator:
    """Coordinates API key rotation and model tier cascading upon quota exhaustion."""

    def __init__(self):
        """Initialize the key pool, model index, and environment key variables."""
        self.raw_keys = self._load_keys()
        self.bad_keys = set()
        self.model_index = 0
        self.key_index = 0
        self.models = MODEL_POOL

        env_model = os.getenv("GEMINI_MODEL")
        if env_model and env_model in self.models:
            self.model_index = self.models.index(env_model)

        self._sync_environment()

    def _load_keys(self) -> list:
        """Load comma-separated Gemini API keys from `.env` and process env vars."""
        from dotenv import dotenv_values
        vals = dotenv_values()
        raw = vals.get("GOOGLE_API_KEYS") or vals.get("GOOGLE_API_KEY") or os.getenv("GOOGLE_API_KEYS") or os.getenv("GOOGLE_API_KEY") or ""
        parsed = [k.strip() for k in raw.split(",") if k.strip()]
        if not parsed:
            logging.warning("[Coordinator] No GOOGLE_API_KEY or GOOGLE_API_KEYS found in environment.")
            return [""]
        return parsed

    @property
    def valid_keys(self) -> list:
        """Return keys not permanently blacklisted during this session."""
        active = [k for k in self.raw_keys if k not in self.bad_keys]
        return active if active else self.raw_keys

    def _sync_environment(self):
        """Expose the active Gemini API key in both `GOOGLE_API_KEY` and `GEMINI_API_KEY`."""
        active_key = self.get_active_key()
        if active_key:
            os.environ["GOOGLE_API_KEY"] = active_key
            os.environ["GEMINI_API_KEY"] = active_key

    def get_active_model(self) -> str:
        """Returns the currently active Gemini model name."""
        return self.models[self.model_index % len(self.models)]

    def get_active_key(self) -> str:
        """Returns the currently active API key."""
        keys = self.valid_keys
        if not keys:
            return ""
        return keys[self.key_index % len(keys)]

    def get_active_pair(self) -> tuple:
        """Returns the current active model name and API key pair."""
        self._sync_environment()
        return self.get_active_model(), self.get_active_key()

    def report_failure(self, failed_model: str = None, failed_key: str = None, error_code: str = "") -> tuple:
        """Rotates active key or cascades to the next model tier upon failure."""
        current_key = failed_key or self.get_active_key()
        current_model = failed_model or self.get_active_model()
        err_text = str(error_code).upper()

        # Blacklist key permanently for this session only on true authentication or permission rejections
        if any(term in err_text for term in ["401", "403", "PERMISSION_DENIED", "API_KEY_INVALID"]):
            if current_key:
                masked = current_key[:6] + "..." + current_key[-4:] if len(current_key) > 10 else "***"
                logging.warning(
                    f"[Security/Key Alert] Key ({masked}) received permanent auth error ({error_code}). Blacklisting for this session."
                )
                self.bad_keys.add(current_key)

        # Handle 404 model not found by immediately cascading model tier without blacklisting key
        if "404" in err_text:
            prev_model = self.get_active_model()
            self.model_index = (self.model_index + 1) % len(self.models)
            new_model = self.get_active_model()
            logging.info(f"[Model Cascading] Model '{prev_model}' unavailable (404). Cascaded to tier '{new_model}'.")
            self._sync_environment()
            return self.get_active_model(), self.get_active_key()

        keys = self.valid_keys
        total_keys = len(keys)

        # Rotate to the next available API key within the current model tier
        if total_keys > 1 and (self.key_index + 1) < total_keys:
            prev_idx = self.key_index + 1
            self.key_index += 1
            new_model = self.get_active_model()
            new_key = self.get_active_key()
            masked = new_key[:6] + "..." + new_key[-4:] if len(new_key) > 10 else "***"
            logging.info(
                f"[Key Rotation] Key #{prev_idx} reached quota ({error_code or 'limit'}). Switched to API Key #{self.key_index + 1} ({masked}) on model '{new_model}'."
            )
        else:
            # Cascade down to the next model tier when all keys for the current model are exhausted
            prev_model = self.get_active_model()
            self.key_index = 0
            self.model_index = (self.model_index + 1) % len(self.models)
            new_model = self.get_active_model()
            new_key = self.get_active_key()
            masked = new_key[:6] + "..." + new_key[-4:] if len(new_key) > 10 else "***"
            logging.info(
                f"[Model Cascading] All keys exhausted for '{prev_model}'. Cascaded to tier '{new_model}' using Key #{self.key_index + 1} ({masked})."
            )

        self._sync_environment()
        return self.get_active_model(), self.get_active_key()

coordinator = KeyModelCoordinator()

def get_active_model() -> str:
    """Retrieves the active model identifier."""
    return coordinator.get_active_model()

def get_active_key() -> str:
    """Retrieves the active API key."""
    return coordinator.get_active_key()

def get_active_pair() -> tuple:
    """Retrieves the active model and API key pair."""
    return coordinator.get_active_pair()

def report_failure(failed_model: str = None, failed_key: str = None, error_code: str = "") -> tuple:
    """Reports a failure to the coordinator to trigger failover."""
    return coordinator.report_failure(failed_model, failed_key, error_code)


def generate_text_with_failover(
    contents,
    models: tuple[str, ...] = ("gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-flash-latest"),
    config: dict | None = None,
    timeout_ms: int = 20000,
) -> str:
    """Call Google GenAI `generate_content` with key blacklisting and model failover."""
    from google import genai
    from google.genai import types

    last_err: Exception | None = None
    keys = list(coordinator.valid_keys)
    for model_name in models:
        for api_key in keys:
            if not api_key or api_key in coordinator.bad_keys:
                continue
            try:
                client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_ms))
                resp = client.models.generate_content(model=model_name, contents=contents, config=config)
                text = (resp.text or "").strip()
                if text:
                    return text
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if any(term in msg for term in ("API_KEY_INVALID", "API key not valid", "401", "403", "PERMISSION_DENIED")):
                    coordinator.bad_keys.add(api_key)
                logging.debug("[GeminiFailover] %s failed: %s", model_name, msg[:120])

    if last_err:
        raise last_err
    raise RuntimeError("No valid Gemini API keys configured.")


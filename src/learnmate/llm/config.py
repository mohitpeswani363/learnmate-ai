"""LLM configuration from environment variables (loaded from .env via python-dotenv).

Nothing is hardcoded: no model name, no API key, no endpoint.

    LLM_API_KEY               required to enable the LLM
    LLM_MODEL                 required, LiteLLM OpenRouter form: "openrouter/<provider>/<model>"
    OPENROUTER_API_BASE       optional custom endpoint
    LEARNMATE_LLM_TIMEOUT     seconds per request (default 30)
    LEARNMATE_LLM_MAX_RETRIES retries for timeouts / rate limits / outages (default 2)
    LEARNMATE_LLM_TEMPERATURE default 0.3
    LEARNMATE_LLM_MAX_TOKENS  default 900
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_env() -> None:
    """Load the project's .env file if python-dotenv is installed. Never overrides real env vars."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dependency listed in requirements
        return
    load_dotenv(_PROJECT_ROOT / ".env", override=False)


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name) or default)
    except ValueError:
        return default


def _first(*names: str) -> str | None:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return None


@dataclass(frozen=True)
class LLMSettings:
    model: str | None
    api_key: str | None = field(default=None, repr=False)  # never shown in repr/logs
    api_base: str | None = None
    timeout: float = 30.0
    max_retries: int = 2
    temperature: float = 0.3
    max_tokens: int = 4000

    @classmethod
    def from_env(cls, load_dotenv_file: bool = True) -> LLMSettings:
        if load_dotenv_file:
            load_env()
        return cls(
            # Names required by the Adobe PS (Section 5); older LearnMate names still work as fallbacks.
            model=_first("LLM_MODEL", "LEARNMATE_LLM_MODEL"),
            api_key=_first("LLM_API_KEY", "OPENROUTER_API_KEY"),
            api_base=_first("LLM_API_BASE", "OPENROUTER_API_BASE"),
            timeout=_float("LEARNMATE_LLM_TIMEOUT", 30.0),
            max_retries=max(0, _int("LEARNMATE_LLM_MAX_RETRIES", 2)),
            temperature=_float("LEARNMATE_LLM_TEMPERATURE", 0.3),
            max_tokens=_int("LEARNMATE_LLM_MAX_TOKENS", 4000),
        )

    def problems(self) -> list[str]:
        """Why the LLM cannot be used (empty list = ready)."""
        out = []
        if not self.api_key:
            out.append("LLM_API_KEY is not set.")
        if not self.model:
            out.append("LLM_MODEL is not set.")
        elif not self.model.startswith("openrouter/"):
            out.append("LLM_MODEL must use the OpenRouter provider form 'openrouter/<provider>/<model>'.")
        if self.timeout <= 0:
            out.append("LEARNMATE_LLM_TIMEOUT must be positive.")
        return out

    @property
    def enabled(self) -> bool:
        return not self.problems()

    def masked_key(self) -> str:
        if not self.api_key:
            return "(not set)"
        return f"{self.api_key[:4]}…{self.api_key[-2:]}" if len(self.api_key) > 8 else "****"

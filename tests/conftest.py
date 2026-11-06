"""Shared test setup: tests never use the real model, even when a developer's .env has a key."""

import pytest


@pytest.fixture(autouse=True)
def _no_real_llm(monkeypatch):
    for var in ("LLM_API_KEY", "LLM_MODEL", "LLM_API_BASE", "OPENROUTER_API_KEY", "LEARNMATE_LLM_MODEL",
                "OPENROUTER_API_BASE"):
        monkeypatch.setenv(var, "")

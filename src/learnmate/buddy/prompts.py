"""Configurable system prompt and message assembly for the buddy."""

from __future__ import annotations

import os
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PROMPT_PATH = _PROJECT_ROOT / "config" / "buddy_system_prompt.md"
HISTORY_TURNS = 6


def load_system_prompt() -> str:
    """Load the system prompt template (override with LEARNMATE_BUDDY_PROMPT_PATH)."""
    path = Path(os.getenv("LEARNMATE_BUDDY_PROMPT_PATH") or DEFAULT_PROMPT_PATH)
    return path.read_text(encoding="utf-8")


def build_messages(template: str, student: dict, today: str, context_json: str, history: list[dict],
                   user_text: str, recommendations_json: str, intents: list[str]) -> list[dict]:
    system = template.format(
        student_name=student.get("name", "the student"), programme=student.get("programme", "B.Tech"),
        year=student.get("year", "?"), semester=student.get("semester", "?"), today=today,
    )
    context = (f"CONTEXT (saved data relevant to this question; detected topics: {', '.join(intents)}):\n"
               f"{context_json}\n\nLEARNMATE RECOMMENDATIONS (computed, shown to the student as cards):\n"
               f"{recommendations_json}")
    msgs = [{"role": "system", "content": system}, {"role": "system", "content": context}]
    for m in history[-HISTORY_TURNS:]:
        msgs.append({"role": m["role"], "content": m["content"][:1500]})
    msgs.append({"role": "user", "content": user_text[:4000]})
    return msgs

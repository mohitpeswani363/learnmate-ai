"""Fact-check for LLM replies: academic numbers and courses must come from the saved context.

If a reply mentions a course code not in the catalogue, a percentage, marks
("18/30") or a credit value that does not appear in the context, or claims to
remember something when there is no saved history, the reply is withheld and
the deterministic answer is shown instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from learnmate.knowledge_base import KnowledgeBase

_CODE_RE = re.compile(r"\b([A-Z]{2}\d{4})\b")
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s?%")
_MARKS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s?/\s?(\d+(?:\.\d+)?)\b")
_CREDITS_RE = re.compile(r"(\d+(?:\.\d+)?)\s?(?:-\s?)?credits?\b", re.IGNORECASE)
_GRADE_RE = re.compile(r"\bgrade\s+(AA|AB|BB|BC|CC|CD|DD|F)\b")
_MEMORY_RE = re.compile(r"\b(i remember|you told me|last time we|as you mentioned before|you said earlier|"
                        r"from our previous)\b", re.IGNORECASE)


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    problems: tuple[str, ...]


def _numbers_in(text: str) -> set[float]:
    out: set[float] = set()
    for n in re.findall(r"\d+(?:\.\d+)?", text):
        try:
            out.add(round(float(n), 2))
        except ValueError:
            pass
    return out


def check_reply(reply: str, context_json: str, history_text: str, kb: KnowledgeBase,
                user_text: str = "") -> GuardResult:
    problems: list[str] = []
    allowed_text = context_json + " " + history_text + " " + user_text
    allowed_numbers = _numbers_in(allowed_text)
    for code in sorted(set(_CODE_RE.findall(reply))):
        if kb.get_course_by_code(code) is None:
            problems.append(f"mentions {code}, which is not in the verified catalogue")
    for pct in _PCT_RE.findall(reply):
        value = round(float(pct), 2)
        if value not in allowed_numbers and round(value) not in allowed_numbers \
                and not any(abs(value - n) < 0.6 for n in allowed_numbers):
            problems.append(f"states {pct}% which is not in your saved records")
    for a, b in _MARKS_RE.findall(reply):
        if round(float(a), 2) not in allowed_numbers or round(float(b), 2) not in allowed_numbers:
            problems.append(f"states marks {a}/{b} which are not in your saved records")
    for credits in _CREDITS_RE.findall(reply):
        if round(float(credits), 2) not in allowed_numbers:
            problems.append(f"states {credits} credits, which is not in the catalogue data provided")
    for grade in _GRADE_RE.findall(reply):
        if grade not in allowed_text:
            problems.append(f"mentions grade {grade}, which is not saved")
    if _MEMORY_RE.search(reply) and not history_text.strip():
        problems.append("claims to remember a conversation that is not saved")
    return GuardResult(not problems, tuple(problems))

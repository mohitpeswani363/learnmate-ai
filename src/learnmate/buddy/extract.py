"""Deterministic extraction of update proposals from what the student says.

These only PROPOSE changes; nothing is saved until the student confirms.
"""

from __future__ import annotations

import re

from learnmate.knowledge_base import KnowledgeBase

from .intents import mentioned_courses
from .models import Intent, ProposedAction

_HOURS_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:hours|hrs|hr|h)\b\s*(?:a|per|each|every|/)?\s*(?:week|wk)\b", re.IGNORECASE)
_HOURS_PER_DAY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:hours|hrs|hr|h)\b\s*(?:a|per|each|every|/)\s*day\b", re.IGNORECASE)
_MARKS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:/|out of)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
_CREDITS_RE = re.compile(r"\b([A-Za-z]{2}\d{4})\b[^.\n]*?\b(\d+(?:\.\d+)?)\s*credits?\b", re.IGNORECASE)
ASSESSMENT_WORDS = (("mid_semester", ("mid-sem", "midsem", "mid sem", "mid-semester", "mid semester", "midterm")),
                    ("end_semester", ("end-sem", "endsem", "end sem", "end-semester", "end semester", "final exam")),
                    ("quiz", ("quiz",)), ("assignment", ("assignment",)), ("practical", ("practical", "lab exam")))
CAREER_WORDS = {
    "software_engineering": ("software engineer", "sde", "software development", "developer", "swe"),
    "ai_ml": ("machine learning", "ai/ml", " ai ", " ai,", " ml ", " ml,", " ml.", "artificial intelligence",
              "ml engineer", "deep learning"),
    "data_science": ("data scien", "data analyst", "analytics"),
    "cybersecurity": ("cyber", "security"),
    "core_engineering": ("core engineering", "core job", "hardware", "vlsi", "embedded"),
    "product_management": ("product manager", "product management", " pm "),
    "consulting": ("consult",),
    "finance": ("finance", "quant", "investment bank", "trading"),
    "business_entrepreneurship": ("startup", "entrepreneur", "own business", "business"),
    "research_higher_studies": ("research", "higher studies", "phd", "masters", "ms abroad", "m.tech", "mtech"),
    "government_examinations": ("upsc", "civil services", "government exam", "gate", "psu", "ssc", "ies"),
}
CHALLENGE_WORDS = {
    "time_management": ("no time", "time management", "manage my time", "overwhelmed", "too much work", "deadlines"),
    "academics_placement_balance": ("placement", "internship prep", "balance", "balancing", "both academics"),
    "consistency": ("consistent", "consistency", "procrastinat", "lazy", "distracted", "can't focus", "cant focus"),
    "career_direction": ("don't know what", "dont know what", "confused about career", "no direction", "unsure about career"),
    "practical_experience": ("no projects", "no experience", "practical experience", "never built"),
    "exam_performance": ("bad marks", "low marks", "failed", "poor marks", "scored less", "exam anxiety"),
    "concept_understanding": ("don't understand", "dont understand", "can't understand", "cannot understand", "confused"),
    "subject_weakness": ("weak in", "struggling with", "difficult", "hard for me", "bad at"),
}


def _assessment_type(text: str) -> str | None:
    lower = text.lower()
    for a_type, words in ASSESSMENT_WORDS:
        if any(w in lower for w in words):
            return a_type
    return None


def career_interests_in(text: str) -> list[str]:
    lower = f" {text.lower()} "
    return [goal for goal, words in CAREER_WORDS.items() if any(w in lower for w in words)]


def challenge_categories_in(text: str) -> list[str]:
    lower = text.lower()
    return [cat for cat, words in CHALLENGE_WORDS.items() if any(w in lower for w in words)]


def extract_proposals(text: str, intents: tuple[Intent, ...], kb: KnowledgeBase, *,
                      registered: dict[str, int], existing_interests: list[str],
                      active_challenge_categories: set[str], weekly_hours: float | None,
                      today: str) -> list[ProposedAction]:
    """Turn a message into proposed (unconfirmed) profile updates."""
    proposals: list[ProposedAction] = []
    lower = text.lower()

    m = _HOURS_RE.search(text)
    per_day = _HOURS_PER_DAY_RE.search(text) if not m else None
    hours = float(m.group(1)) if m else (round(float(per_day.group(1)) * 7, 1) if per_day else None)
    if hours is not None and 0 < hours <= 112 and hours != weekly_hours:
        how = "" if m else f" ({per_day.group(1)} h/day x 7)"
        proposals.append(ProposedAction("set_weekly_hours", {"hours": hours},
                                        f"Set your available study time to {hours:g} hours per week{how}."))

    marks = _MARKS_RE.search(text)
    courses = mentioned_courses(text, kb)
    a_type = _assessment_type(text)
    if marks and courses and a_type:
        code = courses[0]
        obtained, maximum = float(marks.group(1)), float(marks.group(2))
        date_m = _DATE_RE.search(text)
        if code in registered and 0 <= obtained <= maximum and maximum > 0:
            proposals.append(ProposedAction(
                "add_result", {"subject_id": registered[code], "course_code": code, "assessment_type": a_type,
                               "obtained": obtained, "maximum": maximum,
                               "date": date_m.group(1) if date_m else None},
                f"Save {code} {a_type.replace('_', '-')} result: {obtained:g}/{maximum:g}"
                + (f" on {date_m.group(1)}" if date_m else " (no date given)") + " as self-declared."))
        elif code not in registered:
            proposals.append(ProposedAction(
                "add_subject", {"course_code": code},
                f"{code} is not in your subjects yet. Add it as a current subject (credits from the official catalogue)?"))

    for code, credits in _CREDITS_RE.findall(text):
        code = code.upper()
        course = kb.get_course_by_code(code)
        if course and course.credits is not None and float(credits) != course.credits and code in registered:
            proposals.append(ProposedAction(
                "report_credits", {"subject_id": registered[code], "course_code": code, "credits": float(credits)},
                f"Record that you believe {code} carries {float(credits):g} credits. The official catalogue says "
                f"{course.credits:g}, so this will be flagged for verification (official credits stay unchanged)."))

    if Intent.CAREER_EXPLORATION in intents and any(p in lower for p in ("want to", "interested in", "thinking of",
                                                                          "planning to", "also", "switch", "maybe")):
        new = [g for g in career_interests_in(text) if g not in existing_interests]
        if new:
            combined = existing_interests + new
            proposals.append(ProposedAction(
                "set_career_interests", {"interests": combined},
                "Update your career interests to: " + ", ".join(g.replace("_", " ") for g in combined)
                + " (in this priority order)."))

    goal_m = re.search(r"\bmy goal is (?:to )?(.{5,140}?)(?:[.!?]|$)", text, re.IGNORECASE)
    if goal_m:
        proposals.append(ProposedAction("add_goal", {"title": goal_m.group(1).strip().capitalize()},
                                        f"Save a new goal: “{goal_m.group(1).strip()}”."))

    problem_intents = {Intent.SUBJECT_DIFFICULTY, Intent.MOTIVATION, Intent.TIME_MANAGEMENT, Intent.EXAM_PERFORMANCE,
                       Intent.CAREER_EXPLORATION}
    if problem_intents & set(intents) and any(w in lower for w in ("i ", "i'm", "im ", "my ")):
        for cat in challenge_categories_in(text)[:1]:
            if cat in active_challenge_categories:
                continue
            related = courses[0] if courses and cat in ("subject_weakness", "concept_understanding",
                                                        "exam_performance") else None
            proposals.append(ProposedAction(
                "add_challenge", {"category": cat, "description": text.strip()[:300], "related_course_code": related},
                f"Save this as a challenge ({cat.replace('_', ' ')}"
                + (f", {related}" if related else "") + ") so future plans take it into account."))

    if any(p in lower for p in ("revise my roadmap", "new roadmap", "update my plan", "new plan", "replan",
                                "regenerate", "revise my plan", "make a new plan")):
        proposals.append(ProposedAction("regenerate_roadmap", {},
                                        "Build a new roadmap version from your latest data (your current one is kept)."))
    return proposals

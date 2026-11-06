"""Deterministic, explainable intent detection (keyword scoring). No LLM involved."""

from __future__ import annotations

import re

from learnmate.knowledge_base import KnowledgeBase

from .models import Intent, IntentResult

KEYWORDS: dict[Intent, tuple[str, ...]] = {
    Intent.WELLBEING: ("kill myself", "suicide", "suicidal", "end my life", "self harm", "self-harm", "hurt myself",
                       "no reason to live", "want to die", "hopeless", "can't go on", "cant go on", "panic attack",
                       "depressed", "depression", "breakdown", "anxiety attack"),
    Intent.ACADEMIC_DOUBT: ("explain", "what is", "what are", "how does", "how do", "doubt", "difference between",
                            "why does", "meaning of", "example of", "how to solve", "confused about", "teach me",
                            "understand how", "intuition", "derive", "proof of"),
    Intent.SUBJECT_DIFFICULTY: ("difficult", "hard for me", "struggling", "struggle", "weak in", "can't understand",
                                "cannot understand", "don't understand", "tough", "stuck", "failing", "lost in",
                                "not getting", "bad at"),
    Intent.EXAM_PERFORMANCE: ("marks", "score", "scored", "exam", "mid-sem", "midsem", "mid sem", "end-sem", "endsem",
                              "end sem", "quiz", "grade", "result", "performance", "percentage", "cpi", "spi",
                              "out of", "/30", "/20", "/10", "/50", "/100", "got"),
    Intent.TIME_MANAGEMENT: ("time", "hours", "busy", "no time", "manage", "balance", "balancing", "deadline",
                             "overwhelmed", "too much", "workload", "schedule"),
    Intent.STUDY_PLANNING: ("plan", "roadmap", "what should i study", "study plan", "this week", "timetable",
                            "prioriti", "where do i start", "what to study", "next step", "revise my"),
    Intent.CAREER_EXPLORATION: ("career", "job", "placement", "internship", "future", "become a", "product manager",
                                "data scientist", "research", "higher studies", "mba", "startup", "gate", "upsc",
                                "consulting", "finance", "core engineering", "management", "entrepreneur",
                                "competitive exam", "masters", "phd", "which field", "exploring"),
    Intent.SKILL_DEVELOPMENT: ("skill", "learn", "improve", "gap", "get better", "dsa", "dbms", "operating system",
                               "networks", "machine learning", "practice", "strengthen"),
    Intent.RESUME_PROJECTS: ("resume", "cv", "project", "portfolio", "github", "linkedin"),
    Intent.COMPETITIVE_PROGRAMMING: ("codeforces", "codechef", "atcoder", "leetcode", "contest", "competitive programming",
                                     "rating", "icpc", "cp "),
    Intent.PROGRESS_REVIEW: ("progress", "how am i doing", "improved", "review my", "track", "am i on track",
                             "how far", "doing better", "summary of"),
    Intent.MOTIVATION: ("motivat", "consistent", "consistency", "procrastinat", "lazy", "give up", "demotivated",
                        "burnout", "burnt out", "distracted", "focus", "can't concentrate", "cant concentrate", "tired"),
}
GREETINGS = ("hi", "hello", "hey", "good morning", "good evening", "namaste", "hii", "yo")
PRIORITY = [Intent.WELLBEING, Intent.SUBJECT_DIFFICULTY, Intent.EXAM_PERFORMANCE, Intent.ACADEMIC_DOUBT,
            Intent.STUDY_PLANNING, Intent.TIME_MANAGEMENT, Intent.COMPETITIVE_PROGRAMMING, Intent.RESUME_PROJECTS,
            Intent.CAREER_EXPLORATION, Intent.SKILL_DEVELOPMENT, Intent.PROGRESS_REVIEW, Intent.MOTIVATION]
_CODE_RE = re.compile(r"\b([A-Za-z]{2})\s?(\d{4})\b")
ALIASES = {"dsa": ("CS1201", "CS2101"), "data structure": ("CS1201",), "data structures": ("CS1201",),
           "algorithm": ("CS2101",), "algorithms": ("CS2101",), "daa": ("CS2101",), "discrete": ("CS2104",),
           "dbms": ("CS2202",), "database": ("CS2202",), "os": ("CS3101",), "operating system": ("CS3101",),
           "networks": ("CS3102",), "computer networks": ("CS3102",), "cn": ("CS3102",),
           "coa": ("CS2102",), "digital logic": ("CS2102",), "toc": ("CS2201",), "automata": ("CS2201",),
           "probability": ("MA1201",), "linear algebra": ("MA1101",), "calculus": ("MA1101",),
           "architecture": ("CS2206",), "it workshop": ("CS2204",)}


def mentioned_courses(text: str, kb: KnowledgeBase) -> tuple[str, ...]:
    """Course codes mentioned by code, exact title or common nickname - only courses that exist."""
    lower = f" {text.lower()} "
    found: list[str] = []
    for a, b in _CODE_RE.findall(text):
        code = f"{a.upper()}{b}"
        if kb.get_course_by_code(code) and code not in found:
            found.append(code)
    for course in kb.get_all_courses():
        if course.title.lower() in lower and course.code not in found:
            found.append(course.code)
    for alias, codes in ALIASES.items():
        if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", lower):
            for code in codes:
                if kb.get_course_by_code(code) and code not in found:
                    found.append(code)
    return tuple(found)


#: Generic question openers count less than topic words ("how do I update my resume" is about resumes).
GENERIC_CUES = {"what is", "what are", "how does", "how do"}


def detect_intents(text: str, kb: KnowledgeBase) -> IntentResult:
    lower = " " + re.sub(r"\s+", " ", text.lower()).strip() + " "
    matched: dict[str, tuple[str, ...]] = {}
    scores: dict[Intent, float] = {}
    for intent, words in KEYWORDS.items():
        hits = tuple(w for w in words if w in lower)
        if hits:
            matched[intent.value] = hits
            scores[intent] = sum(0.5 if w in GENERIC_CUES else 1.0 for w in hits)
    courses = mentioned_courses(text, kb)
    if courses and not scores:
        scores[Intent.SUBJECT_DIFFICULTY if "?" not in text else Intent.ACADEMIC_DOUBT] = 1
    stripped = lower.strip(" !.?,")
    if not scores and (stripped in GREETINGS or any(stripped.startswith(g + " ") for g in GREETINGS)) \
            and len(stripped.split()) <= 4:
        return IntentResult(Intent.GREETING, (Intent.GREETING,), {}, courses)
    if not scores:
        return IntentResult(Intent.GENERAL, (Intent.GENERAL,), {}, courses)
    if Intent.WELLBEING in scores:
        return IntentResult(Intent.WELLBEING, (Intent.WELLBEING,), matched, courses)
    ordered = sorted(scores, key=lambda i: (-scores[i], PRIORITY.index(i)))
    return IntentResult(ordered[0], tuple(ordered), matched, courses)

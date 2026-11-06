"""Models for the Personal AI Buddy (Module 7)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Intent(str, Enum):
    ACADEMIC_DOUBT = "academic_doubt"
    SUBJECT_DIFFICULTY = "subject_difficulty"
    EXAM_PERFORMANCE = "exam_performance"
    TIME_MANAGEMENT = "time_management"
    STUDY_PLANNING = "study_planning"
    CAREER_EXPLORATION = "career_exploration"
    SKILL_DEVELOPMENT = "skill_development"
    RESUME_PROJECTS = "resume_projects"
    COMPETITIVE_PROGRAMMING = "competitive_programming"
    PROGRESS_REVIEW = "progress_review"
    MOTIVATION = "motivation"
    GREETING = "greeting"
    WELLBEING = "wellbeing"         # signs of distress: respond with care, never just "study more"
    GENERAL = "general"             # unrelated or unclear

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()


@dataclass(frozen=True)
class IntentResult:
    primary: Intent
    all: tuple[Intent, ...]
    matched_terms: dict[str, tuple[str, ...]]
    mentioned_courses: tuple[str, ...]


@dataclass(frozen=True)
class Card:
    """Academic context card shown next to the chat."""

    kind: str          # subject / skill / roadmap / profile / challenge / note
    title: str
    lines: tuple[str, ...]
    source: str        # verified_official / self_declared / simulated / diagnostic / derived / missing


@dataclass(frozen=True)
class Recommendation:
    problem: str
    evidence: tuple[str, ...]
    subject_or_skill: str
    priority: str
    action: str
    resource: str
    resource_url: str | None
    minutes: int
    expected_outcome: str
    progress_measure: str
    origin: str        # "active_roadmap" / "roadmap_preview" / "skill_gap"


@dataclass(frozen=True)
class ProposedAction:
    action_type: str   # add_result / set_weekly_hours / add_challenge / add_goal / set_career_interests / regenerate_roadmap / publish_roadmap / add_subject
    params: dict
    summary: str
    origin: str = "rules"
    id: int | None = None
    status: str = "pending"


@dataclass(frozen=True)
class BuddyReply:
    text: str
    intents: tuple[Intent, ...]
    mode: str                     # "llm", "offline", "onboarding", "action"
    cards: tuple[Card, ...] = ()
    recommendations: tuple[Recommendation, ...] = ()
    proposed_actions: tuple[ProposedAction, ...] = ()
    uncertain: tuple[str, ...] = ()
    follow_up: str | None = None
    notices: tuple[str, ...] = ()   # e.g. "AI unavailable: rate limit", "AI reply withheld by fact check"
    sources: tuple[str, ...] = field(default=())

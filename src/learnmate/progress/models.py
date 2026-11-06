"""Models for the Progress, Mastery and Adaptation Engine (Module 9).

Scope note: LearnMate's Adobe mini-PS specialisation is Personalisation. This
module is a supporting extension that keeps plans current as evidence arrives;
it is not a claim that the full Adaptation track is implemented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class MasteryStatus(str, Enum):
    NOT_ASSESSED = "not_assessed"
    BEGINNER = "beginner"
    DEVELOPING = "developing"
    PROFICIENT = "proficient"
    DEMONSTRATED_MASTERY = "demonstrated_mastery"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()

    @property
    def rank(self) -> int:
        return list(MasteryStatus).index(self)


class EventType(str, Enum):
    WEAK_EXAM_RESULT = "weak_exam_result"
    IMPROVED_SCORE = "improved_score"
    REPEATEDLY_INCORRECT = "repeatedly_incorrect"
    MISSED_TASKS = "missed_tasks"
    CAREER_GOAL_CHANGED = "career_goal_changed"
    RECOMMENDATION_REJECTED = "recommendation_rejected"
    PROJECT_COMPLETED = "project_completed"
    AVAILABILITY_CHANGED = "availability_changed"
    NEW_DIAGNOSTIC = "new_diagnostic"
    TASK_COMPLETED = "task_completed"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()


#: Events that may make the active roadmap out of date.
ADAPTIVE_EVENTS = {EventType.WEAK_EXAM_RESULT, EventType.IMPROVED_SCORE, EventType.REPEATEDLY_INCORRECT,
                   EventType.MISSED_TASKS, EventType.CAREER_GOAL_CHANGED, EventType.RECOMMENDATION_REJECTED,
                   EventType.PROJECT_COMPLETED, EventType.AVAILABILITY_CHANGED, EventType.NEW_DIAGNOSTIC}


@dataclass(frozen=True)
class MasteryInput:
    """Objective evidence for one skill (from the Assessment Engine) plus course completion facts."""

    skill_id: str
    skill_name: str
    score: float | None
    reliability: str
    graded_count: int
    diagnostic_count: int
    diagnostic_level_passed: int        # 0-3 from the latest diagnostic
    high_graded_results: int            # graded results >= 85% for this skill
    completed_courses: tuple[str, ...]  # completion is recorded, never counted as mastery
    simulated: bool = False


@dataclass(frozen=True)
class MasteryDecision:
    skill_id: str
    skill_name: str
    status: MasteryStatus
    score: float | None
    reliability: str
    reason: str
    completed_courses: tuple[str, ...]
    evidence: dict = field(default_factory=dict)
    basis: str = ""   # the evidence-based part of the reason, without the completion / simulated notes


@dataclass(frozen=True)
class MasteryRecord:
    id: int
    skill_id: str
    status: MasteryStatus
    score: float | None
    reliability: str
    reason: str
    trigger: str
    recorded_at: str
    evidence: dict


@dataclass(frozen=True)
class EvidenceEntry:
    """One historical piece of objective evidence for a skill, compared with the previous one of its kind."""

    skill_id: str
    date: str
    assessment_type: str      # e.g. "exam:mid_semester", "diagnostic"
    family: str               # what attempts are compared within, e.g. "CS2101 quiz"
    score: float
    previous_score: float | None
    attempt: int
    change: str               # first / improved / declined / stable
    source: str               # data source label
    ref: str                  # source record, e.g. academic_results:12
    status: str = "active"    # active / superseded / withdrawn (kept, never overwritten)


@dataclass(frozen=True)
class AdaptationEvent:
    id: int
    event_type: EventType
    source_ref: str
    details: dict
    status: str
    detected_at: str
    proposal_id: int | None


@dataclass(frozen=True)
class OutdatedItem:
    task_id: str | None
    topic: str | None
    reason: str
    kind: str   # mastered / skill_now_strong / course_completed / missed / goal_changed / hours_changed / priority_changed / invalid


@dataclass(frozen=True)
class AdaptationProposal:
    id: int
    status: str
    based_on_roadmap_id: int | None
    events: tuple[dict, ...]
    outdated: tuple[dict, ...]
    diff: dict
    recalculation: dict
    explanation: str
    resulting_roadmap_id: int | None
    created_at: str
    resolved_at: str | None

"""Domain models for the Personalised Roadmap Generator (Module 5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TaskKind(str, Enum):
    ACADEMIC = "academic"        # current semester coursework
    PLACEMENT = "placement"      # career-goal skill building
    REVISION = "revision"        # spaced review and mistake notebook
    ASSESSMENT = "assessment"    # diagnostics / timed tests to measure progress


class Priority(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RoadmapStatus(str, Enum):
    VALIDATED = "validated"      # passed validation, not yet published
    REJECTED = "rejected"        # failed validation; kept for history, cannot be published
    PUBLISHED = "published"      # the student's active roadmap
    SUPERSEDED = "superseded"    # a newer roadmap was published
    ARCHIVED = "archived"


@dataclass(frozen=True)
class Resource:
    id: str
    title: str
    provider: str
    url: str | None
    kind: str            # institute / open / book / learnmate
    verification: str
    formats: tuple[str, ...]
    skills: tuple[str, ...]
    cost: str


@dataclass(frozen=True)
class StudyTopic:
    id: str
    skill_id: str
    level: int
    title: str
    study: str
    practice: str
    minutes: int
    completion: str
    resources: tuple[str, ...]


@dataclass(frozen=True)
class ResourcePick:
    resource_id: str
    title: str
    url: str | None
    verification: str
    why: str


@dataclass(frozen=True)
class Explanation:
    why_important: str
    why_now: str
    marks_influence: str
    activity_rationale: str
    expected_improvement: str


@dataclass(frozen=True)
class StudyTask:
    id: str
    kind: TaskKind
    subject_or_skill: str        # display name
    skill_id: str | None
    course_code: str | None
    topic_id: str | None
    topic: str
    what_to_study: str
    resource: ResourcePick
    alternative_resources: tuple[ResourcePick, ...]
    practice_activity: str
    estimated_minutes: int
    completion_criteria: str
    priority: Priority
    explanation: Explanation


@dataclass(frozen=True)
class FocusComponent:
    name: str
    value: float
    weight: float
    contribution: float
    explanation: str


@dataclass(frozen=True)
class SubjectFocus:
    """One current subject in the prioritised academic focus list."""

    course_code: str
    subject_name: str
    credits: float | None
    completion_status: str
    recent_percentage: float | None
    average_percentage: float | None
    trend: str
    weightage_note: str
    weak_topics: tuple[str, ...]
    next_exam: str | None        # "end_semester on 2026-11-20 (14 days)"
    focus_score: float
    components: tuple[FocusComponent, ...]
    priority: Priority
    rank: int
    explanation: str


@dataclass(frozen=True)
class CourseRecommendation:
    course_code: str
    title: str
    semester: int | None
    credits: float | None
    kind: str                    # "focus_now" or "prepare_for"
    reason: str
    rule_notes: tuple[str, ...]
    source_url: str | None


@dataclass(frozen=True)
class ScheduledSession:
    task_id: str
    kind: TaskKind
    title: str
    minutes: int
    time_of_day: str | None


@dataclass(frozen=True)
class DayPlan:
    date: str
    weekday: str
    available: bool
    sessions: tuple[ScheduledSession, ...]
    exams: tuple[str, ...]

    @property
    def minutes(self) -> int:
        return sum(s.minutes for s in self.sessions)


@dataclass(frozen=True)
class TimeBudget:
    available_minutes: int
    buffer_minutes: int
    academic_minutes: int
    placement_minutes: int
    revision_minutes: int
    reason: str

    @property
    def schedulable_minutes(self) -> int:
        return self.academic_minutes + self.placement_minutes + self.revision_minutes


@dataclass(frozen=True)
class WeeklySchedule:
    week_start: str
    days: tuple[DayPlan, ...]
    budget: TimeBudget
    allocation_by_subject: dict[str, int]   # display name -> minutes
    allocation_by_kind: dict[str, int]
    session_length: int

    @property
    def total_minutes(self) -> int:
        return sum(d.minutes for d in self.days)


@dataclass(frozen=True)
class ValidationIssue:
    severity: str        # "error" blocks publishing; "warning" is shown
    code: str
    message: str


@dataclass(frozen=True)
class ValidationResult:
    passed: bool
    validator: str
    issues: tuple[ValidationIssue, ...]
    #: Module 6 verdict: "VALID", "INVALID" or "NEEDS_VERIFICATION" (None for validators without one).
    verdict: str | None = None
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RoadmapDraft:
    """A generated roadmap before it is saved. Pure output of the planner."""

    student_id: str
    week_start: str
    focus: tuple[SubjectFocus, ...]
    course_recommendations: tuple[CourseRecommendation, ...]
    tasks: tuple[StudyTask, ...]
    schedule: WeeklySchedule
    notes: tuple[str, ...]
    evidence_summary: dict = field(default_factory=dict)
    data_is_simulated: bool = False


@dataclass(frozen=True)
class Roadmap:
    """A saved, immutable roadmap version. ``content`` and ``validation`` are the stored JSON."""

    id: int
    roadmap_code: str
    student_id: str
    version: int
    week_start: str
    status: RoadmapStatus
    profile_version: str
    input_fingerprint: str
    weekly_minutes_available: int
    weekly_minutes_scheduled: int
    created_at: str
    status_changed_at: str
    data_is_simulated: bool
    content: dict          # evidence, focus, course recommendations, tasks, schedule, notes
    validation: dict

    @property
    def passed_validation(self) -> bool:
        return bool(self.validation.get("passed"))

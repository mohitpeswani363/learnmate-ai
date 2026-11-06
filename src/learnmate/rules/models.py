"""Models for the Academic Rule Validation Engine (Module 6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Verdict(str, Enum):
    VALID = "VALID"
    INVALID = "INVALID"
    NEEDS_VERIFICATION = "NEEDS_VERIFICATION"


_SEVERITY = {Verdict.VALID: 0, Verdict.NEEDS_VERIFICATION: 1, Verdict.INVALID: 2}


def worst(verdicts) -> Verdict:
    """INVALID beats NEEDS_VERIFICATION beats VALID. An empty set is VALID."""
    return max(verdicts, key=lambda v: _SEVERITY[v], default=Verdict.VALID)


class Category(str, Enum):
    CREDITS = "credits"
    PREREQUISITES = "prerequisites"
    ELIGIBILITY = "eligibility"
    COURSE = "course"
    SCHEDULE = "schedule"


class CourseAction(str, Enum):
    REGISTER = "register"        # register for the course in target semester
    REPEAT = "repeat"            # re-register after failing
    STUDY = "study"              # focus study time on a course already being taken
    PREPARE_FOR = "prepare_for"  # study ahead for a future course; no registration


# --------------------------------------------------------------------------- plan input
@dataclass(frozen=True)
class PlannedCourse:
    code: str
    action: CourseAction
    semester: int | None = None   # semester the plan places the course in
    credits: float | None = None  # credits the plan states (checked against the catalogue)
    title: str | None = None


@dataclass(frozen=True)
class PlannedTask:
    id: str
    minutes: int
    topic_id: str | None = None
    skill_id: str | None = None
    course_code: str | None = None
    label: str = ""


@dataclass(frozen=True)
class PlannedSession:
    task_id: str
    date: str                     # YYYY-MM-DD
    minutes: int
    time_of_day: str | None = None
    start: str | None = None      # optional "HH:MM" for clash detection
    end: str | None = None
    label: str = ""


@dataclass(frozen=True)
class AcademicPlan:
    """Anything LearnMate recommends: course registrations, study plans or both."""

    student_id: str
    plan_type: str                          # "registration", "study_plan" or "semester_plan"
    target_semester: int | None = None
    courses: tuple[PlannedCourse, ...] = ()
    tasks: tuple[PlannedTask, ...] = ()
    sessions: tuple[PlannedSession, ...] = ()
    week_start: str | None = None


# --------------------------------------------------------------------------- student facts
@dataclass(frozen=True)
class StudentFacts:
    """Facts the engine needs about the student. Missing facts are None, never guessed."""

    student_id: str
    current_semester: int
    weekly_study_hours: float | None
    course_status: dict[str, str]          # course_code -> latest completion status
    course_semester: dict[str, int | None]  # course_code -> semester the student took it
    first_year_failed: tuple[str, ...]     # first-year courses with a failed/backlog status
    first_year_completion_verified: bool   # True only if confirmed against official records
    mastered_topics: frozenset[str]
    unavailable_days: tuple[str, ...]
    preferred_session_minutes: int | None
    preferred_study_times: tuple[str, ...]
    exam_dates: dict[str, str] = field(default_factory=dict)  # course_code -> next exam date
    cpi: float | None = None
    data_is_simulated: bool = False


# --------------------------------------------------------------------------- output
@dataclass(frozen=True)
class CheckResult:
    check_id: str
    category: Category
    target: str              # course code, task id, date or rule id the check is about
    verdict: Verdict
    reason: str              # exact reason (required for INVALID / NEEDS_VERIFICATION)
    alternative: str | None = None
    rule_ref: str | None = None
    source: str | None = None


@dataclass(frozen=True)
class ValidationReport:
    """Result of validating one plan. The verdict is derived only from the checks."""

    engine_version: str
    student_id: str
    plan_type: str
    checks: tuple[CheckResult, ...]
    credit_summary: dict
    schedule_summary: dict
    evaluated_rules: tuple[str, ...]

    @property
    def verdict(self) -> Verdict:
        return worst(c.verdict for c in self.checks)

    @property
    def is_valid(self) -> bool:
        """True only when every relevant deterministic check passed."""
        return self.verdict is Verdict.VALID

    @property
    def problems(self) -> tuple[CheckResult, ...]:
        return tuple(c for c in self.checks if c.verdict is not Verdict.VALID)

    def by_category(self, category: Category) -> tuple[CheckResult, ...]:
        return tuple(c for c in self.checks if c.category is category)

    def by_check(self, check_id: str) -> tuple[CheckResult, ...]:
        return tuple(c for c in self.checks if c.check_id == check_id)

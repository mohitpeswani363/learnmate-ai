"""Domain models for the Skill Gap Analyzer (Module 4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class GapStatus(str, Enum):
    STRONG = "strong"                              # meets the target with medium/high reliability
    ON_TRACK_UNCONFIRMED = "on_track_unconfirmed"  # estimate meets the target but evidence is thin
    WEAK = "weak"                                  # estimate below the target
    MISSING = "missing"                            # no objective evidence at all


class PriorityTier(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LATER = "later"
    NOT_NEEDED = "not_needed"  # already strong


@dataclass(frozen=True)
class RequirementSource:
    """Why a skill is required: a career goal (guidance) or the current semester."""

    kind: str               # "career_goal" or "academic"
    source_id: str          # goal id or course code
    label: str
    level: str              # foundation / intermediate / advanced
    target_score: float
    relevance: str          # core / important / useful / academic
    relevance_weight: float
    interest_priority: int | None
    why: str


@dataclass(frozen=True)
class SkillRequirement:
    skill_id: str
    skill_name: str
    target_score: float     # highest target across sources
    level: str
    sources: tuple[RequirementSource, ...]


@dataclass(frozen=True)
class CurrentSkill:
    """Assessment-engine view of one skill (objective evidence only)."""

    skill_id: str
    score: float | None
    reliability: str        # high / medium / low / none
    self_declared_rating: int | None = None


@dataclass(frozen=True)
class CourseLink:
    course_code: str
    status: str             # completion status
    primary: bool           # skill is the course's first-listed (primary) skill
    semester: int | None


@dataclass(frozen=True)
class UpcomingExam:
    course_code: str
    assessment_type: str
    date: str


@dataclass(frozen=True)
class GapInputs:
    """Everything the pure gap/priority functions need. Same inputs -> same outputs."""

    today: str
    current_semester: int
    weekly_study_hours: float | None
    requirements: tuple[SkillRequirement, ...]
    current: dict[str, CurrentSkill]
    skill_names: dict[str, str]
    skill_parents: dict[str, str | None]
    skill_prerequisites: dict[str, tuple[str, ...]]
    course_links: dict[str, tuple[CourseLink, ...]]       # skill_id -> courses covering it
    upcoming_exams: dict[str, tuple[UpcomingExam, ...]]    # course_code -> exams
    projects: dict[str, tuple[str, ...]]                   # skill_id -> project titles


@dataclass(frozen=True)
class PrerequisiteInfo:
    skill_id: str
    skill_name: str
    status: str             # gap status of the prerequisite, or "not_required"
    score: float | None


@dataclass(frozen=True)
class PriorityComponent:
    name: str
    value: float            # 0..1
    weight: float
    contribution: float     # value x weight
    explanation: str


@dataclass(frozen=True)
class SkillGap:
    skill_id: str
    skill_name: str
    required_score: float
    required_level: str
    requirement_sources: tuple[RequirementSource, ...]
    current_score: float | None
    current_range: tuple[float, float] | None
    estimate_basis: str     # "direct", "parent:<skill>", "none"
    reliability: str
    gap: float | None       # required - current (None when unknown)
    gap_range: tuple[float, float] | None
    status: GapStatus
    self_declared_rating: int | None
    projects: tuple[str, ...]
    course_exposure: tuple[str, ...]
    prerequisites: tuple[PrerequisiteInfo, ...]
    priority_score: float = 0.0
    components: tuple[PriorityComponent, ...] = ()
    tier: PriorityTier = PriorityTier.NOT_NEEDED
    rank: int | None = None
    reasons: tuple[str, ...] = ()

    @property
    def current_display(self) -> str:
        if self.current_score is None:
            return "unknown (no objective evidence)"
        lo, hi = self.current_range  # type: ignore[misc]
        return f"about {lo:.0f}-{hi:.0f}"


@dataclass(frozen=True)
class SkillGapReport:
    schema_version: int
    student_id: str
    generated_at: str
    input_fingerprint: str
    goals: tuple[dict, ...]
    disclaimer: str
    weekly_study_hours: float | None
    high_priority_capacity: int
    gaps: tuple[SkillGap, ...]          # priority order (high -> later), then strong
    strong_skills: tuple[str, ...]
    weak_skills: tuple[str, ...]
    missing_skills: tuple[str, ...]
    unconfirmed_skills: tuple[str, ...]
    high_priority: tuple[str, ...]
    medium_priority: tuple[str, ...]
    later: tuple[str, ...]
    notes: tuple[str, ...]
    method: dict = field(default_factory=dict)
    data_is_simulated: bool = False

    def gap(self, skill_id: str) -> SkillGap | None:
        return next((g for g in self.gaps if g.skill_id == skill_id), None)

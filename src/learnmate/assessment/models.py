"""Domain models for the Smart Assessment Engine (Module 3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class EvidenceType(str, Enum):
    GRADED = "graded"              # institute examinations / grades
    DIAGNOSTIC = "diagnostic"      # LearnMate auto-graded diagnostic tests
    SELF_DECLARED = "self_declared"  # the student's own claim; never proof of mastery


class EvidenceVerification(str, Enum):
    VERIFIED_OFFICIAL = "verified_official"  # graded data confirmed against an official record
    SYSTEM_GRADED = "system_graded"          # objective diagnostic graded by LearnMate's Python code
    STUDENT_REPORTED = "student_reported"    # marks entered by the student, unverified
    SELF_ASSESSED = "self_assessed"          # a self-declared skill rating
    SIMULATED = "simulated"                  # demo data


class Granularity(str, Enum):
    COURSE = "course"  # derived from a whole-course score; says nothing about topics
    TOPIC = "topic"    # derived from topic-level marks or topic-tagged questions
    SKILL = "skill"    # derived from a skill-level diagnostic or self-rating


class Proficiency(str, Enum):
    STRONG = "strong"
    DEVELOPING = "developing"
    WEAK = "weak"
    UNKNOWN = "unknown"  # no objective evidence


class Reliability(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class Trend(str, Enum):
    IMPROVING = "improving"
    STABLE = "stable"
    DECLINING = "declining"
    INSUFFICIENT_DATA = "insufficient_data"


DIFFICULTY_LABELS = {1: "foundation", 2: "intermediate", 3: "advanced"}


# --------------------------------------------------------------------------- question bank
@dataclass(frozen=True)
class Question:
    id: str
    skill_id: str
    topic: str
    difficulty: int
    stem: str
    options: tuple[str, ...]
    answer_index: int
    explanation: str

    def view(self) -> QuestionView:
        """What the student sees: no answer, no explanation."""
        return QuestionView(self.id, self.skill_id, self.topic, self.difficulty, self.stem, self.options)


@dataclass(frozen=True)
class QuestionView:
    id: str
    skill_id: str
    topic: str
    difficulty: int
    stem: str
    options: tuple[str, ...]

    @property
    def difficulty_label(self) -> str:
        return DIFFICULTY_LABELS[self.difficulty]


# --------------------------------------------------------------------------- diagnostics
@dataclass(frozen=True)
class Response:
    question_id: str
    skill_id: str
    topic: str
    difficulty: int
    stage_role: str  # "target" or "prerequisite"
    selected_option: int
    is_correct: bool


@dataclass(frozen=True)
class Stage:
    skill_id: str
    level: int
    role: str  # "target" or "prerequisite"


@dataclass(frozen=True)
class AdaptivePlan:
    """The adaptive engine's decision after replaying all responses."""

    finished: bool
    stage: Stage | None
    next_question: Question | None
    reason: str
    path: tuple[str, ...]  # human-readable log of stage transitions


@dataclass(frozen=True)
class SkillDiagnosticResult:
    skill_id: str
    answered: int
    correct: int
    score: float                 # difficulty-weighted percentage
    highest_level_passed: int    # 0 = none
    topics: dict[str, tuple[int, int]]  # topic -> (correct, attempted)

    @property
    def level_label(self) -> str:
        return DIFFICULTY_LABELS.get(self.highest_level_passed, "not demonstrated")


@dataclass(frozen=True)
class DiagnosticSession:
    id: int
    student_id: str
    target_skill_id: str
    status: str
    data_source: str
    question_bank_version: str
    finish_reason: str | None
    started_at: str
    completed_at: str | None


@dataclass(frozen=True)
class AnswerFeedback:
    question_id: str
    is_correct: bool
    correct_option: int
    explanation: str
    session_finished: bool
    next_question: QuestionView | None
    message: str


# --------------------------------------------------------------------------- evidence
@dataclass(frozen=True)
class SkillEvidence:
    id: int | None
    student_id: str
    skill_id: str
    skill_name: str
    score: float | None
    evidence_type: EvidenceType
    granularity: Granularity
    topic: str | None
    assessment_id: str
    evidence_date: str | None
    source: str
    confidence: float
    verification_status: EvidenceVerification
    details: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- exam analysis
@dataclass(frozen=True)
class AssessmentPoint:
    result_id: int
    assessment_type: str
    label: str | None
    date: str | None
    obtained: float | None
    maximum: float | None
    percentage: float | None
    valid: bool
    issue: str | None
    data_source: str


@dataclass(frozen=True)
class TopicPerformance:
    topic: str
    obtained: float
    maximum: float
    percentage: float
    assessments: int           # how many separate assessments include this topic
    weak_in_assessments: int   # in how many of those it scored below the weak threshold
    repeatedly_weak: bool
    source: str                # "exam_topic_breakdown" or "diagnostic"


@dataclass(frozen=True)
class SubjectPerformance:
    subject_id: int
    course_code: str
    subject_name: str
    semester: int | None
    completion_status: str
    official_credits: float | None
    history: tuple[AssessmentPoint, ...]
    valid_percentages: tuple[float, ...]
    average_by_type: dict[str, float]
    latest_percentage: float | None
    trend: Trend
    trend_delta: float | None
    trend_note: str
    topics: tuple[TopicPerformance, ...]
    repeatedly_weak_topics: tuple[str, ...]
    missing_data: tuple[str, ...]
    grade: str | None
    data_sources: tuple[str, ...]


# --------------------------------------------------------------------------- report
@dataclass(frozen=True)
class SkillProficiency:
    skill_id: str
    skill_name: str
    score: float | None           # confidence-weighted mean of objective evidence
    proficiency: Proficiency
    reliability: Reliability
    objective_evidence_count: int
    graded_count: int
    diagnostic_count: int
    total_confidence: float
    self_declared_rating: int | None   # 1-5, shown as a claim only
    diagnostic_level: str | None
    notes: tuple[str, ...]


@dataclass(frozen=True)
class AssessmentNeed:
    skill_id: str | None
    topic: str | None
    reason: str
    suggested_action: str


@dataclass(frozen=True)
class AssessmentReport:
    """Evidence-based report consumed by the Skill Gap Analyzer and Roadmap Generator.

    ``to_dict()`` is the stable contract for downstream modules.
    """

    schema_version: int
    student_id: str
    generated_at: str
    data_is_simulated: bool
    subjects: tuple[SubjectPerformance, ...]
    skills: tuple[SkillProficiency, ...]
    strong_areas: tuple[str, ...]
    weak_areas: tuple[str, ...]
    weak_topics: tuple[TopicPerformance, ...]
    reliability_summary: dict[str, int]
    needs_more_assessment: tuple[AssessmentNeed, ...]
    method_notes: tuple[str, ...]

    def skill(self, skill_id: str) -> SkillProficiency | None:
        return next((s for s in self.skills if s.skill_id == skill_id), None)

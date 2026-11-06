"""Domain models for the Student Profile and Academic Records module.

Every record carries a :class:`DataSource` so the rest of LearnMate can always
tell verified institute data apart from what the student declared, what was
simulated for demos, and (from Module 3) diagnostic evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class DataSource(str, Enum):
    """Where a piece of student data came from."""

    VERIFIED_OFFICIAL = "verified_official"  # confirmed against an official record
    SELF_DECLARED = "self_declared"          # entered by the student, not verified
    SIMULATED = "simulated"                  # demo / sample data, never real
    DIAGNOSTIC = "diagnostic"                # produced by LearnMate assessments (Module 3)

    @property
    def label(self) -> str:
        return {
            "verified_official": "Verified (official)",
            "self_declared": "Self-declared",
            "simulated": "Simulated sample",
            "diagnostic": "Diagnostic evidence",
        }[self.value]


class CompletionStatus(str, Enum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED_BACKLOG = "failed_backlog"
    DROPPED = "dropped"


class AssessmentType(str, Enum):
    QUIZ = "quiz"
    ASSIGNMENT = "assignment"
    MID_SEMESTER = "mid_semester"
    END_SEMESTER = "end_semester"
    PRACTICAL = "practical"
    OTHER = "other"


class WeightageStatus(str, Enum):
    """How trustworthy an assessment's weightage is.

    Only ``VERIFIED`` weightages are used to compute a weighted course score.
    """

    VERIFIED = "verified"    # confirmed against an official course document by a reviewer
    REPORTED = "reported"    # student says it comes from the instructor or course plan
    ESTIMATED = "estimated"  # student's guess


class CreditsFlag(str, Enum):
    OK = "ok"                                   # official credits from the knowledge base, no conflict
    NEEDS_VERIFICATION = "needs_verification"   # student-reported credits differ from official
    NO_OFFICIAL_CREDITS = "no_official_credits"  # course not in the knowledge base


class ResultStatus(str, Enum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"


class ChallengeCategory(str, Enum):
    SUBJECT_WEAKNESS = "subject_weakness"
    CONCEPT_UNDERSTANDING = "concept_understanding"
    EXAM_PERFORMANCE = "exam_performance"
    TIME_MANAGEMENT = "time_management"
    ACADEMICS_PLACEMENT_BALANCE = "academics_placement_balance"
    CAREER_DIRECTION = "career_direction"
    PRACTICAL_EXPERIENCE = "practical_experience"
    CONSISTENCY = "consistency"
    OTHER = "other"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ChallengeStatus(str, Enum):
    ACTIVE = "active"
    RESOLVED = "resolved"


class CareerInterest(str, Enum):
    SOFTWARE_ENGINEERING = "software_engineering"
    AI_ML = "ai_ml"
    DATA_SCIENCE = "data_science"
    CYBERSECURITY = "cybersecurity"
    CORE_ENGINEERING = "core_engineering"
    PRODUCT_MANAGEMENT = "product_management"
    CONSULTING = "consulting"
    FINANCE = "finance"
    BUSINESS_ENTREPRENEURSHIP = "business_entrepreneurship"
    RESEARCH_HIGHER_STUDIES = "research_higher_studies"
    GOVERNMENT_EXAMINATIONS = "government_examinations"
    # Module 10: career domain explorer
    CLOUD_COMPUTING = "cloud_computing"
    WEB_DEVELOPMENT = "web_development"
    APP_DEVELOPMENT = "app_development"
    EMBEDDED_SYSTEMS = "embedded_systems"
    BUSINESS_ANALYTICS = "business_analytics"
    MARKETING = "marketing"
    OPERATIONS = "operations"
    STRATEGY = "strategy"
    DESIGN = "design"
    PUBLIC_POLICY = "public_policy"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {
            "software_engineering": "Software Engineering",
            "ai_ml": "AI/ML",
            "data_science": "Data Science",
            "cybersecurity": "Cybersecurity",
            "core_engineering": "Core Engineering",
            "product_management": "Product Management",
            "consulting": "Consulting",
            "finance": "Finance",
            "business_entrepreneurship": "Business and Entrepreneurship",
            "research_higher_studies": "Research and Higher Studies",
            "government_examinations": "Government Examinations",
            "cloud_computing": "Cloud Computing",
            "web_development": "Web Development",
            "app_development": "App Development",
            "embedded_systems": "Embedded Systems",
            "business_analytics": "Business Analytics",
            "marketing": "Marketing",
            "operations": "Operations",
            "strategy": "Strategy",
            "design": "Design",
            "public_policy": "Public Policy",
            "other": "Other",
        }[self.value]


class GoalType(str, Enum):
    CAREER_INTEREST = "career_interest"
    GOAL = "goal"


class GoalStatus(str, Enum):
    ACTIVE = "active"
    ACHIEVED = "achieved"
    DROPPED = "dropped"


class LearningFormat(str, Enum):
    VIDEO_LECTURES = "video_lectures"
    TEXTBOOK_READING = "textbook_reading"
    PRACTICE_PROBLEMS = "practice_problems"
    HANDS_ON_PROJECTS = "hands_on_projects"
    GROUP_STUDY = "group_study"
    DOUBT_SESSIONS = "doubt_sessions"
    NOTES = "notes"                                        # added in Module 5
    QUIZZES = "quizzes"                                    # added in Module 5
    INTERACTIVE_EXPLANATIONS = "interactive_explanations"  # added in Module 5


class StudyTime(str, Enum):
    EARLY_MORNING = "early_morning"
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    LATE_NIGHT = "late_night"


class Pace(str, Enum):
    RELAXED = "relaxed"
    STEADY = "steady"
    INTENSIVE = "intensive"


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

#: Letter grades from the IIT Patna B.Tech Ordinance, clause 13.1 (credit grades,
#: transitional grades I/X) and 13.9-13.10 (PP/NP non-credit, AU/NU audit).
#: Source: https://academics.iitp.ac.in/images/regulation/B.Tech_Ordinance_2019_onwards.pdf
ORDINANCE_GRADES: dict[str, int | None] = {
    "AA": 10, "AB": 9, "BB": 8, "BC": 7, "CC": 6, "CD": 5, "DD": 4, "F": 0,
    "I": None, "X": None, "PP": None, "NP": None, "AU": None, "NU": None,
}
GRADE_SOURCE = "IIT Patna B.Tech Ordinance (2019 onwards), clauses 13.1, 13.9, 13.10"


# --------------------------------------------------------------------------- records
@dataclass(frozen=True)
class Student:
    student_id: str
    display_name: str
    institute: str
    department: str
    programme: str
    academic_year: int
    current_semester: int
    career_objective: str | None
    weekly_study_hours: float | None
    data_source: DataSource
    consent_at: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class EnrolledSubject:
    id: int
    student_id: str
    course_code: str
    subject_name: str
    semester: int | None
    attempt_number: int
    completion_status: CompletionStatus
    official_credits: float | None
    official_credits_verified: bool
    in_knowledge_base: bool
    student_reported_credits: float | None
    credits_flag: CreditsFlag
    previous_grade: str | None
    previous_grade_source: DataSource | None
    data_source: DataSource
    created_at: str
    updated_at: str

    @property
    def grade_points(self) -> int | None:
        return ORDINANCE_GRADES.get(self.previous_grade) if self.previous_grade else None


@dataclass(frozen=True)
class AssessmentResult:
    id: int
    enrolled_subject_id: int
    assessment_type: AssessmentType
    assessment_label: str | None
    obtained_marks: float
    max_marks: float
    assessment_date: str | None
    weightage_percent: float | None
    weightage_status: WeightageStatus | None
    weightage_reference: str | None
    data_source: DataSource
    source_note: str | None
    status: ResultStatus
    supersedes_id: int | None
    recorded_at: str

    @property
    def percentage(self) -> float:
        """Obtained marks divided by maximum marks, as a percentage (2 d.p.)."""
        return round(self.obtained_marks / self.max_marks * 100, 2)


@dataclass(frozen=True)
class StudentGoal:
    id: int
    student_id: str
    goal_type: GoalType
    career_interest: CareerInterest | None
    title: str
    description: str | None
    priority: int
    target_date: str | None
    status: GoalStatus
    data_source: DataSource
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class StudentChallenge:
    id: int
    student_id: str
    category: ChallengeCategory
    description: str
    severity: Severity
    related_course_code: str | None
    status: ChallengeStatus
    data_source: DataSource
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class LearningPreferences:
    student_id: str
    preferred_formats: tuple[LearningFormat, ...]
    preferred_study_times: tuple[StudyTime, ...]
    session_length_minutes: int | None
    pace: Pace | None
    unavailable_days: tuple[str, ...]
    constraints_note: str | None
    data_source: DataSource
    updated_at: str


@dataclass(frozen=True)
class StudentProject:
    """A project the student says they built. Unverified experience, not proof of mastery."""

    id: int
    student_id: str
    title: str
    description: str | None
    skills: tuple[str, ...]
    role: str | None
    url: str | None
    completed_on: str | None
    data_source: DataSource
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class UpcomingAssessment:
    id: int
    enrolled_subject_id: int
    course_code: str
    assessment_type: AssessmentType
    scheduled_date: str
    note: str | None
    data_source: DataSource


# --------------------------------------------------------------------------- derived views
@dataclass(frozen=True)
class WeightedScore:
    """A weighted course score, available only from verified weightages.

    This is deliberately NOT a grade: IIT Patna grade cut-offs are set per
    course and are not in the knowledge base.
    """

    available: bool
    reason: str
    weighted_points: float | None = None   # sum of percentage x weightage / 100
    weightage_covered: float | None = None  # total verified weightage assessed so far
    score_on_assessed_portion: float | None = None  # weighted_points scaled to the assessed portion


@dataclass(frozen=True)
class SubjectRecord:
    subject: EnrolledSubject
    results: tuple[AssessmentResult, ...]           # active results, oldest first
    history: tuple[AssessmentResult, ...]           # every result incl. superseded / withdrawn
    weighted_score: WeightedScore

    @property
    def unweighted_marks(self) -> tuple[float, float] | None:
        """(total obtained, total max) over active results. Not a grade."""
        if not self.results:
            return None
        return (sum(r.obtained_marks for r in self.results), sum(r.max_marks for r in self.results))

    @property
    def unweighted_percentage(self) -> float | None:
        totals = self.unweighted_marks
        return round(totals[0] / totals[1] * 100, 2) if totals else None

    @property
    def data_sources(self) -> tuple[DataSource, ...]:
        found = {self.subject.data_source, *(r.data_source for r in self.results)}
        return tuple(sorted(found, key=lambda s: s.value))


@dataclass(frozen=True)
class AcademicRecord:
    student: Student
    subjects: tuple[SubjectRecord, ...]

    @property
    def verified_official_credits_registered(self) -> float:
        """Official, KB-verified credits over subjects not dropped."""
        return sum(
            s.subject.official_credits or 0
            for s in self.subjects
            if s.subject.official_credits_verified and s.subject.completion_status is not CompletionStatus.DROPPED
        )

    @property
    def verified_official_credits_completed(self) -> float:
        return sum(
            s.subject.official_credits or 0
            for s in self.subjects
            if s.subject.official_credits_verified and s.subject.completion_status is CompletionStatus.COMPLETED
        )

    @property
    def subjects_needing_credit_verification(self) -> tuple[str, ...]:
        return tuple(
            s.subject.course_code for s in self.subjects if s.subject.credits_flag is not CreditsFlag.OK
        )


@dataclass(frozen=True)
class ProfileCompleteness:
    complete: bool
    missing: tuple[str, ...]
    simulated: bool


@dataclass
class ChangePreview:
    """What a confirmation-gated operation would change."""

    action: str
    entity: str
    entity_id: str
    before: dict | None
    after: dict | None
    changed_fields: list[str] = field(default_factory=list)

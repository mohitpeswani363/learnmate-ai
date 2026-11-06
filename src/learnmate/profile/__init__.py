"""Student Profile and Academic Records (Module 2).

Usage::

    from learnmate.db import connect
    from learnmate.profile import StudentProfileService

    service = StudentProfileService(connect())
    service.create_student("2501CS99", "Asha", academic_year=2, current_semester=3, consent=True)
"""

from .academics import compute_weighted_score, percentage
from .errors import (
    ConfirmationRequiredError,
    ConsentRequiredError,
    NotFoundError,
    ProfileError,
    ProfileValidationError,
)
from .models import (
    GRADE_SOURCE,
    ORDINANCE_GRADES,
    AcademicRecord,
    AssessmentResult,
    AssessmentType,
    CareerInterest,
    ChallengeCategory,
    ChallengeStatus,
    ChangePreview,
    CompletionStatus,
    CreditsFlag,
    DataSource,
    EnrolledSubject,
    GoalStatus,
    GoalType,
    LearningFormat,
    LearningPreferences,
    Pace,
    ProfileCompleteness,
    ResultStatus,
    Severity,
    Student,
    StudentChallenge,
    StudentGoal,
    StudentProject,
    StudyTime,
    SubjectRecord,
    UpcomingAssessment,
    WeightageStatus,
    WeightedScore,
)
from .service import StudentProfileService

__all__ = [name for name in dir() if not name.startswith("_")]

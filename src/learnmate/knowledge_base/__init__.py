"""Institute Knowledge Base for LearnMate AI (Module 1).

Public API::

    from learnmate.knowledge_base import (
        get_all_courses, get_course_by_code, get_courses_by_skill,
        get_prerequisites, get_academic_rules, validate_course_data,
    )
"""

from .models import (
    AcademicRule,
    Course,
    PrerequisiteInfo,
    PrerequisiteStatus,
    Provenance,
    RuleCondition,
    Skill,
    ValidationIssue,
    ValidationReport,
    VerificationStatus,
)
from .repository import (
    CourseNotFoundError,
    KnowledgeBase,
    KnowledgeBaseError,
    get_academic_rules,
    get_all_courses,
    get_course_by_code,
    get_courses_by_skill,
    get_default_knowledge_base,
    get_prerequisites,
    reload_default_knowledge_base,
    validate_course_data,
)

__all__ = [
    "AcademicRule",
    "Course",
    "CourseNotFoundError",
    "KnowledgeBase",
    "KnowledgeBaseError",
    "PrerequisiteInfo",
    "PrerequisiteStatus",
    "Provenance",
    "RuleCondition",
    "Skill",
    "ValidationIssue",
    "ValidationReport",
    "VerificationStatus",
    "get_academic_rules",
    "get_all_courses",
    "get_course_by_code",
    "get_courses_by_skill",
    "get_default_knowledge_base",
    "get_prerequisites",
    "reload_default_knowledge_base",
    "validate_course_data",
]

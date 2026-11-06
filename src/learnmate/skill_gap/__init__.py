"""Skill Gap Analyzer (Module 4).

Reusable pure functions: ``build_requirements``, ``calculate_skill_gap``,
``rank_priorities`` and ``analyse_gaps`` (see ``engine``). ``SkillGapService``
collects inputs from the Profile, Assessment Engine and Knowledge Base.
"""

from .career_map import CareerMapError, CareerSkillMap
from .engine import (
    WEIGHTS,
    analyse_gaps,
    build_requirements,
    calculate_skill_gap,
    classify,
    estimate_current,
    high_priority_capacity,
    rank_priorities,
)
from .models import (
    CourseLink,
    CurrentSkill,
    GapInputs,
    GapStatus,
    PriorityTier,
    RequirementSource,
    SkillGap,
    SkillGapReport,
    SkillRequirement,
    UpcomingExam,
)
from .service import SkillGapService, gap_report_to_dict

__all__ = [
    "WEIGHTS", "CareerMapError", "CareerSkillMap", "CourseLink", "CurrentSkill", "GapInputs", "GapStatus",
    "PriorityTier", "RequirementSource", "SkillGap", "SkillGapReport", "SkillGapService", "SkillRequirement",
    "UpcomingExam", "analyse_gaps", "build_requirements", "calculate_skill_gap", "classify",
    "estimate_current", "gap_report_to_dict", "high_priority_capacity", "rank_priorities",
]

"""Loading and querying the Institute Knowledge Base.

Two ways to use it:

* :class:`KnowledgeBase` — an explicit object, loaded from any data directory.
  Use this in tests and anywhere you need isolation.
* Module-level functions (``get_all_courses()`` etc.) — operate on a shared
  default knowledge base loaded from ``LEARNMATE_DATA_DIR`` or the project's
  ``data/`` folder. Call :func:`reload_default_knowledge_base` after editing
  the data files.

All query results are returned in a fixed order (semester, then course code)
so identical inputs always give identical outputs.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from .models import (
    AcademicRule,
    Course,
    PrerequisiteInfo,
    PrerequisiteStatus,
    Provenance,
    RuleCondition,
    Skill,
    ValidationReport,
    VerificationStatus,
)
from .validation import normalise_code, validate_course_records, validate_rule_records

COURSES_FILE = "courses.json"
RULES_FILE = "rules.json"
SKILLS_FILE = "skills.json"

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = _PROJECT_ROOT / "data"


class KnowledgeBaseError(Exception):
    """The knowledge-base data could not be loaded."""


class CourseNotFoundError(KeyError):
    """No accepted course has the requested code."""


def _read_json(path: Path, list_key: str) -> list[dict]:
    if not path.exists():
        raise KnowledgeBaseError(f"Knowledge-base file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KnowledgeBaseError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get(list_key), list):
        raise KnowledgeBaseError(f"{path.name} must be an object with a '{list_key}' list.")
    return payload[list_key]


def _sort_key(course: Course) -> tuple[int, str]:
    return (course.semester if course.semester is not None else 99, course.code)


def _build_course(raw: dict) -> Course:
    prov = raw.get("provenance") or {}
    status_raw = raw.get("prerequisites_status")
    try:
        prereq_status = PrerequisiteStatus(status_raw)
    except ValueError:
        prereq_status = PrerequisiteStatus.UNKNOWN
    credits = raw.get("credits")
    return Course(
        code=normalise_code(raw["code"]),
        title=str(raw["title"]).strip(),
        department=raw.get("department"),
        credits=float(credits) if credits is not None else None,
        ltp=raw.get("ltp"),
        semester=raw.get("semester"),
        category=raw.get("category"),
        prerequisites=tuple(normalise_code(p) for p in raw.get("prerequisites") or []),
        prerequisites_status=prereq_status,
        description=raw.get("description"),
        learning_objectives=tuple(raw.get("learning_objectives") or ()),
        skills_covered=tuple(raw.get("skills_covered") or ()),
        provenance=Provenance(
            source_id=prov.get("source_id"),
            source_url=prov.get("source_url"),
            last_verified=prov.get("last_verified"),
            verification_status=VerificationStatus(prov["verification_status"]),
            credits_verified=bool(prov.get("credits_verified")),
            notes=tuple(prov.get("notes") or ()),
        ),
    )


def _build_rule(raw: dict) -> AcademicRule:
    return AcademicRule(
        rule_id=str(raw["rule_id"]).strip(),
        title=raw.get("title") or raw["rule_id"],
        description=raw["description"],
        clause=raw.get("clause"),
        conditions=tuple(
            RuleCondition(
                metric=c.get("metric", ""),
                operator=c.get("operator", ""),
                value=c.get("value"),
                scope=c.get("scope"),
                applies_when=c.get("applies_when"),
                on_violation=c.get("on_violation"),
            )
            for c in raw.get("conditions") or []
        ),
        applicable_programme=raw.get("applicable_programme") or "",
        source_id=raw.get("source_id"),
        source_url=raw.get("source_url"),
        last_verified=raw.get("last_verified"),
        verification_status=VerificationStatus(raw["verification_status"]),
        notes=tuple(raw.get("notes") or ()),
    )


class KnowledgeBase:
    """In-memory, validated view of the institute knowledge base."""

    def __init__(
        self,
        courses: list[Course],
        rules: list[AcademicRule],
        skills: list[Skill],
        course_report: ValidationReport,
        rule_report: ValidationReport,
        data_dir: Path | None = None,
    ) -> None:
        self._courses = {c.code: c for c in sorted(courses, key=_sort_key)}
        self._rules = {r.rule_id: r for r in sorted(rules, key=lambda r: r.rule_id)}
        self._skills = {s.id: s for s in sorted(skills, key=lambda s: s.id)}
        self.course_report = course_report
        self.rule_report = rule_report
        self.data_dir = data_dir

    # ------------------------------------------------------------------ loading
    @classmethod
    def from_dir(cls, data_dir: str | Path | None = None, *, strict: bool = False) -> KnowledgeBase:
        """Load and validate the knowledge base from a directory.

        Args:
            data_dir: Folder holding courses.json, rules.json and skills.json.
            strict: If True, raise :class:`KnowledgeBaseError` when validation
                finds any error instead of loading the accepted subset.
        """
        directory = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        raw_skills = _read_json(directory / SKILLS_FILE, "skills")
        skills = [
            Skill(
                id=s["id"],
                name=s.get("name", s["id"]),
                category=s.get("category", ""),
                description=s.get("description", ""),
                placement_relevance=s.get("placement_relevance"),
                parent=s.get("parent"),
                prerequisites=tuple(s.get("prerequisites") or ()),
            )
            for s in raw_skills
            if isinstance(s, dict) and s.get("id")
        ]
        raw_courses = _read_json(directory / COURSES_FILE, "courses")
        raw_rules = _read_json(directory / RULES_FILE, "rules")

        course_report = validate_course_records(raw_courses, [s.id for s in skills])
        rule_report = validate_rule_records(raw_rules)

        if strict and not (course_report.is_valid and rule_report.is_valid):
            problems = [f"{i.record_id}: {i.code}" for i in course_report.errors + rule_report.errors]
            raise KnowledgeBaseError("Knowledge-base validation failed: " + "; ".join(problems))

        accepted_codes = set(course_report.accepted_ids)
        courses = [
            _build_course(r)
            for r in raw_courses
            if isinstance(r, dict) and normalise_code(r.get("code")) in accepted_codes
        ]
        accepted_rules = set(rule_report.accepted_ids)
        rules = [
            _build_rule(r)
            for r in raw_rules
            if isinstance(r, dict) and str(r.get("rule_id") or "").strip() in accepted_rules
        ]
        return cls(courses, rules, skills, course_report, rule_report, directory)

    # ------------------------------------------------------------------ courses
    def get_all_courses(self, *, verified_only: bool = False) -> list[Course]:
        courses = list(self._courses.values())
        if verified_only:
            courses = [c for c in courses if c.provenance.is_verified]
        return courses

    def get_course_by_code(self, code: str) -> Course | None:
        return self._courses.get(normalise_code(code))

    def require_course(self, code: str) -> Course:
        course = self.get_course_by_code(code)
        if course is None:
            raise CourseNotFoundError(f"No course with code {normalise_code(code)!r} in the knowledge base.")
        return course

    def get_courses_by_skill(self, skill: str) -> list[Course]:
        """Courses covering a skill, given its id ('data_structures') or name ('Data Structures')."""
        skill_id = self.resolve_skill_id(skill)
        if skill_id is None:
            return []
        return [c for c in self._courses.values() if skill_id in c.skills_covered]

    def get_prerequisites(self, code: str, *, recursive: bool = False) -> PrerequisiteInfo:
        """Prerequisite information for a course, including its source status.

        Raises:
            CourseNotFoundError: if the course is not in the knowledge base.
        """
        course = self.require_course(code)
        if recursive:
            ordered: list[str] = []
            stack = list(reversed(course.prerequisites))
            seen: set[str] = set()
            while stack:
                current = stack.pop()
                if current in seen or current == course.code:
                    continue
                seen.add(current)
                ordered.append(current)
                found = self._courses.get(current)
                if found:
                    stack.extend(reversed(found.prerequisites))
            codes = tuple(ordered)
        else:
            codes = course.prerequisites
        resolved = tuple(self._courses[c] for c in codes if c in self._courses)
        unresolved = tuple(c for c in codes if c not in self._courses)
        return PrerequisiteInfo(
            course_code=course.code,
            status=course.prerequisites_status,
            codes=codes,
            courses=resolved,
            unresolved_codes=unresolved,
            source_url=course.provenance.source_url,
        )

    def get_incomplete_courses(self) -> list[Course]:
        return [c for c in self._courses.values() if not c.is_complete]

    # ------------------------------------------------------------------ rules
    def get_academic_rules(self, programme: str | None = None, *, verified_only: bool = False) -> list[AcademicRule]:
        """Academic rules, optionally filtered by programme text (case-insensitive substring)."""
        rules = list(self._rules.values())
        if verified_only:
            rules = [r for r in rules if r.verification_status is VerificationStatus.VERIFIED]
        if programme:
            needle = programme.strip().lower()
            rules = [
                r
                for r in rules
                if needle in r.applicable_programme.lower() or "all programmes" in r.applicable_programme.lower()
            ]
        return rules

    def get_rule(self, rule_id: str) -> AcademicRule | None:
        return self._rules.get(rule_id.strip())

    # ------------------------------------------------------------------ skills
    def get_skills(self) -> list[Skill]:
        return list(self._skills.values())

    def get_skill(self, skill_id: str) -> Skill | None:
        return self._skills.get(skill_id)

    def resolve_skill_id(self, skill: str) -> str | None:
        needle = skill.strip().lower()
        if needle in self._skills:
            return needle
        for s in self._skills.values():
            if s.name.lower() == needle or s.id.replace("_", " ") == needle:
                return s.id
        return None

    # ------------------------------------------------------------------ validation
    def validate_course_data(self) -> ValidationReport:
        """Validation report produced when the courses were loaded."""
        return self.course_report


# ---------------------------------------------------------------------------
# Module-level API over a shared default knowledge base.
# ---------------------------------------------------------------------------

def _default_data_dir() -> Path:
    override = os.getenv("LEARNMATE_DATA_DIR")
    return Path(override) if override else DEFAULT_DATA_DIR


@lru_cache(maxsize=1)
def get_default_knowledge_base() -> KnowledgeBase:
    return KnowledgeBase.from_dir(_default_data_dir())


def reload_default_knowledge_base() -> KnowledgeBase:
    get_default_knowledge_base.cache_clear()
    return get_default_knowledge_base()


def get_all_courses(*, verified_only: bool = False) -> list[Course]:
    """All accepted courses, ordered by semester then code."""
    return get_default_knowledge_base().get_all_courses(verified_only=verified_only)


def get_course_by_code(code: str) -> Course | None:
    """The course with this code (case-insensitive), or None."""
    return get_default_knowledge_base().get_course_by_code(code)


def get_courses_by_skill(skill: str) -> list[Course]:
    """Courses mapped to a skill id or skill name."""
    return get_default_knowledge_base().get_courses_by_skill(skill)


def get_prerequisites(code: str, *, recursive: bool = False) -> PrerequisiteInfo:
    """Prerequisite information (with source status) for a course."""
    return get_default_knowledge_base().get_prerequisites(code, recursive=recursive)


def get_academic_rules(programme: str | None = None, *, verified_only: bool = False) -> list[AcademicRule]:
    """Verified institute academic rules, optionally filtered by programme."""
    return get_default_knowledge_base().get_academic_rules(programme, verified_only=verified_only)


def validate_course_data(raw_courses: list[dict] | None = None) -> ValidationReport:
    """Validate course data.

    With no argument, re-validates ``courses.json`` from disk. With a list of
    raw course dictionaries, validates those against the default skills
    taxonomy (useful before importing new records).
    """
    kb = get_default_knowledge_base()
    if raw_courses is None:
        raw_courses = _read_json(_default_data_dir() / COURSES_FILE, "courses")
    return validate_course_records(raw_courses, [s.id for s in kb.get_skills()])

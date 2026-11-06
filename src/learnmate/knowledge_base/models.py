"""Immutable domain models for the Institute Knowledge Base.

Every academic record keeps its provenance (source, verification date and
status) so downstream modules can tell verified institute facts apart from
LearnMate-derived information.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class VerificationStatus(str, Enum):
    """How far an academic record has been checked against an official source."""

    VERIFIED = "verified"
    PARTIALLY_VERIFIED = "partially_verified"
    UNVERIFIED = "unverified"


class PrerequisiteStatus(str, Enum):
    """Whether prerequisite information comes from the official source."""

    STATED_IN_SOURCE = "stated_in_source"
    NOT_STATED_IN_SOURCE = "not_stated_in_source"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Provenance:
    """Where an academic fact came from and how trustworthy it is."""

    source_id: str | None
    source_url: str | None
    last_verified: str | None
    verification_status: VerificationStatus
    credits_verified: bool = False
    notes: tuple[str, ...] = ()

    @property
    def is_verified(self) -> bool:
        return self.verification_status is VerificationStatus.VERIFIED


@dataclass(frozen=True)
class Course:
    """One institute course, with its provenance."""

    code: str
    title: str
    department: str | None
    credits: float | None
    ltp: str | None
    semester: int | None
    category: str | None
    prerequisites: tuple[str, ...]
    prerequisites_status: PrerequisiteStatus
    description: str | None
    learning_objectives: tuple[str, ...]
    skills_covered: tuple[str, ...]
    provenance: Provenance

    #: Fields whose absence makes a record "incomplete" (but still usable).
    COMPLETENESS_FIELDS = (
        "department",
        "credits",
        "semester",
        "description",
        "learning_objectives",
        "skills_covered",
    )

    @property
    def missing_fields(self) -> tuple[str, ...]:
        """Names of completeness fields that are empty, in a fixed order."""
        missing = [name for name in self.COMPLETENESS_FIELDS if not getattr(self, name)]
        if not self.provenance.source_url:
            missing.append("source_url")
        if not self.provenance.last_verified:
            missing.append("last_verified")
        return tuple(missing)

    @property
    def is_complete(self) -> bool:
        return not self.missing_fields


@dataclass(frozen=True)
class RuleCondition:
    """Machine-readable restatement of one condition in an academic rule."""

    metric: str
    operator: str
    value: object
    scope: str | None = None
    applies_when: str | None = None
    on_violation: str | None = None


@dataclass(frozen=True)
class AcademicRule:
    """A verified institute academic rule."""

    rule_id: str
    title: str
    description: str
    clause: str | None
    conditions: tuple[RuleCondition, ...]
    applicable_programme: str
    source_id: str | None
    source_url: str | None
    last_verified: str | None
    verification_status: VerificationStatus
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Skill:
    """An entry in LearnMate's (non-official) skills taxonomy."""

    id: str
    name: str
    category: str
    description: str = ""
    placement_relevance: str | None = None
    #: Broader skill this one belongs to (e.g. probability -> mathematics). LearnMate guidance.
    parent: str | None = None
    #: Skills to learn first. LearnMate pedagogical guidance, NOT institute course prerequisites.
    prerequisites: tuple[str, ...] = ()


@dataclass(frozen=True)
class PrerequisiteInfo:
    """Answer to "what are the prerequisites of course X?".

    ``status`` matters: ``NOT_STATED_IN_SOURCE`` with no codes means the
    official source is silent, which is not the same as "no prerequisites".
    """

    course_code: str
    status: PrerequisiteStatus
    codes: tuple[str, ...]
    courses: tuple[Course, ...]
    unresolved_codes: tuple[str, ...]
    source_url: str | None

    @property
    def summary(self) -> str:
        if self.status is PrerequisiteStatus.NOT_STATED_IN_SOURCE:
            return "Prerequisites not stated in the official source (unknown, not confirmed as none)."
        if self.status is PrerequisiteStatus.UNKNOWN:
            return "Prerequisite information is unavailable."
        if not self.codes:
            return "The official source states no prerequisites."
        return "Prerequisites: " + ", ".join(self.codes)


@dataclass(frozen=True)
class ValidationIssue:
    """One problem found while validating knowledge-base data."""

    severity: str  # "error" or "warning"
    code: str
    record_id: str
    message: str
    rejected: bool = False


@dataclass
class ValidationReport:
    """Result of validating course (or rule) data."""

    issues: list[ValidationIssue] = field(default_factory=list)
    accepted_ids: list[str] = field(default_factory=list)
    rejected_ids: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def is_valid(self) -> bool:
        return not self.errors

    def issues_for(self, record_id: str) -> list[ValidationIssue]:
        return [i for i in self.issues if i.record_id == record_id]

    def by_code(self, issue_code: str) -> list[ValidationIssue]:
        return [i for i in self.issues if i.code == issue_code]

"""Student Profile and Academic Records service.

All reads and writes of student data go through :class:`StudentProfileService`.
It enforces the product rules:

* A profile is only created with the student's explicit consent.
* Official course credits come from the Institute Knowledge Base. Students
  can report a different value, which is stored separately and flagged for
  verification; official values are never overwritten.
* Students cannot self-assert ``verified_official`` data or verified
  weightages; those come only from the reviewer methods.
* Important changes (profile edits, subject edits/removal, result corrections,
  replacing interests or preferences, deleting the profile) raise
  :class:`ConfirmationRequiredError` with a preview until called with
  ``confirmed=True``.
* Examination results are append-only: corrections supersede, withdrawals
  keep the data, and every change is written to ``change_log``.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, TypeVar

from learnmate.knowledge_base import KnowledgeBase, get_default_knowledge_base
from learnmate.knowledge_base.validation import normalise_code

from .academics import compute_weighted_score
from .errors import (
    ConfirmationRequiredError,
    ConsentRequiredError,
    NotFoundError,
    ProfileValidationError,
)
from .models import (
    ORDINANCE_GRADES,
    WEEKDAYS,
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
)

E = TypeVar("E", bound=Enum)

DEFAULT_INSTITUTE = "Indian Institute of Technology Patna"
DEFAULT_DEPARTMENT = "Computer Science and Engineering"
DEFAULT_PROGRAMME = "B.Tech Computer Science and Engineering"

MAX_WEEKLY_STUDY_HOURS = 112  # 16 h/day sanity bound; the real value must come from the student
_STUDENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_STUDENT_SOURCES = (DataSource.SELF_DECLARED, DataSource.SIMULATED)
_STUDENT_EDITABLE = (
    "display_name", "institute", "department", "programme",
    "academic_year", "current_semester", "career_objective", "weekly_study_hours",
)
_SUBJECT_EDITABLE = ("completion_status", "semester", "previous_grade", "student_reported_credits")
_RESULT_EDITABLE = (
    "assessment_type", "assessment_label", "obtained_marks", "max_marks", "assessment_date",
    "weightage_percent", "weightage_status", "weightage_reference", "source_note",
)
_CHALLENGE_EDITABLE = ("category", "description", "severity", "related_course_code", "status")
_GOAL_EDITABLE = ("title", "description", "priority", "target_date", "status")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------- serialisation
def _jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _dumps(value: Any) -> str | None:
    return None if value is None else json.dumps(_jsonable(value), sort_keys=True)


# --------------------------------------------------------------------------- row mappers
def _student(row: sqlite3.Row) -> Student:
    return Student(
        student_id=row["student_id"], display_name=row["display_name"], institute=row["institute"],
        department=row["department"], programme=row["programme"], academic_year=row["academic_year"],
        current_semester=row["current_semester"], career_objective=row["career_objective"],
        weekly_study_hours=row["weekly_study_hours"], data_source=DataSource(row["data_source"]),
        consent_at=row["consent_at"], created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _subject(row: sqlite3.Row) -> EnrolledSubject:
    return EnrolledSubject(
        id=row["id"], student_id=row["student_id"], course_code=row["course_code"],
        subject_name=row["subject_name"], semester=row["semester"], attempt_number=row["attempt_number"],
        completion_status=CompletionStatus(row["completion_status"]),
        official_credits=row["official_credits"],
        official_credits_verified=bool(row["official_credits_verified"]),
        in_knowledge_base=bool(row["in_knowledge_base"]),
        student_reported_credits=row["student_reported_credits"],
        credits_flag=CreditsFlag(row["credits_flag"]), previous_grade=row["previous_grade"],
        previous_grade_source=DataSource(row["previous_grade_source"]) if row["previous_grade_source"] else None,
        data_source=DataSource(row["data_source"]), created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _result(row: sqlite3.Row) -> AssessmentResult:
    return AssessmentResult(
        id=row["id"], enrolled_subject_id=row["enrolled_subject_id"],
        assessment_type=AssessmentType(row["assessment_type"]), assessment_label=row["assessment_label"],
        obtained_marks=row["obtained_marks"], max_marks=row["max_marks"],
        assessment_date=row["assessment_date"], weightage_percent=row["weightage_percent"],
        weightage_status=WeightageStatus(row["weightage_status"]) if row["weightage_status"] else None,
        weightage_reference=row["weightage_reference"], data_source=DataSource(row["data_source"]),
        source_note=row["source_note"], status=ResultStatus(row["status"]),
        supersedes_id=row["supersedes_id"], recorded_at=row["recorded_at"],
    )


def _goal(row: sqlite3.Row) -> StudentGoal:
    return StudentGoal(
        id=row["id"], student_id=row["student_id"], goal_type=GoalType(row["goal_type"]),
        career_interest=CareerInterest(row["career_interest"]) if row["career_interest"] else None,
        title=row["title"], description=row["description"], priority=row["priority"],
        target_date=row["target_date"], status=GoalStatus(row["status"]),
        data_source=DataSource(row["data_source"]), created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _challenge(row: sqlite3.Row) -> StudentChallenge:
    return StudentChallenge(
        id=row["id"], student_id=row["student_id"], category=ChallengeCategory(row["category"]),
        description=row["description"], severity=Severity(row["severity"]),
        related_course_code=row["related_course_code"], status=ChallengeStatus(row["status"]),
        data_source=DataSource(row["data_source"]), created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _preferences(row: sqlite3.Row) -> LearningPreferences:
    return LearningPreferences(
        student_id=row["student_id"],
        preferred_formats=tuple(LearningFormat(v) for v in json.loads(row["preferred_formats"])),
        preferred_study_times=tuple(StudyTime(v) for v in json.loads(row["preferred_study_times"])),
        session_length_minutes=row["session_length_minutes"],
        pace=Pace(row["pace"]) if row["pace"] else None,
        unavailable_days=tuple(json.loads(row["unavailable_days"])),
        constraints_note=row["constraints_note"], data_source=DataSource(row["data_source"]),
        updated_at=row["updated_at"],
    )


# --------------------------------------------------------------------------- validators
def _enum(cls: type[E], value: Any, field: str) -> E:
    try:
        return value if isinstance(value, cls) else cls(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(m.value for m in cls)
        raise ProfileValidationError(f"{field} must be one of: {allowed}. Got {value!r}.") from None


def _text(value: Any, field: str, *, required: bool = True, max_len: int = 500) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ProfileValidationError(f"{field} is required.")
        return None
    if not isinstance(value, str):
        raise ProfileValidationError(f"{field} must be text.")
    value = value.strip()
    if len(value) > max_len:
        raise ProfileValidationError(f"{field} must be at most {max_len} characters.")
    return value


def _int_range(value: Any, field: str, low: int, high: int, *, required: bool = True) -> int | None:
    if value is None:
        if required:
            raise ProfileValidationError(f"{field} is required.")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProfileValidationError(f"{field} must be a whole number.")
    if not low <= value <= high:
        raise ProfileValidationError(f"{field} must be between {low} and {high}.")
    return value


def _number(value: Any, field: str, *, required: bool = True) -> float | None:
    if value is None:
        if required:
            raise ProfileValidationError(f"{field} is required.")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ProfileValidationError(f"{field} must be a number.")
    return float(value)


def _iso_date(value: Any, field: str, *, not_after: str | None = None) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        value = value.isoformat()
    try:
        parsed = date.fromisoformat(str(value))
    except ValueError:
        raise ProfileValidationError(f"{field} must be a date in YYYY-MM-DD format.") from None
    if not_after and parsed.isoformat() > not_after:
        raise ProfileValidationError(f"{field} cannot be in the future.")
    return parsed.isoformat()


def _student_source(value: Any) -> DataSource:
    source = _enum(DataSource, value, "data_source")
    if source not in _STUDENT_SOURCES:
        raise ProfileValidationError(
            f"Student-entered data can only be 'self_declared' or 'simulated'; '{source.value}' "
            "data comes from the verification workflow or diagnostic assessments."
        )
    return source


def _weekly_hours(value: Any) -> float | None:
    hours = _number(value, "weekly_study_hours", required=False)
    if hours is not None and not 0 < hours <= MAX_WEEKLY_STUDY_HOURS:
        raise ProfileValidationError(f"weekly_study_hours must be greater than 0 and at most {MAX_WEEKLY_STUDY_HOURS}.")
    return hours


def _check_year_semester(year: int, semester: int) -> None:
    if semester not in (2 * year - 1, 2 * year):
        raise ProfileValidationError(
            f"Semester {semester} does not belong to academic year {year} "
            f"(year {year} covers semesters {2 * year - 1} and {2 * year})."
        )


def _grade(value: Any) -> str | None:
    if value is None or value == "":
        return None
    grade = str(value).strip().upper()
    if grade not in ORDINANCE_GRADES:
        raise ProfileValidationError(
            f"Grade {value!r} is not an IIT Patna ordinance grade ({', '.join(ORDINANCE_GRADES)})."
        )
    return grade


def _validate_marks(obtained: Any, maximum: Any) -> tuple[float, float]:
    obtained_f = _number(obtained, "obtained_marks")
    max_f = _number(maximum, "max_marks")
    if max_f <= 0:  # type: ignore[operator]
        raise ProfileValidationError("max_marks must be greater than zero.")
    if obtained_f < 0:  # type: ignore[operator]
        raise ProfileValidationError("obtained_marks cannot be negative.")
    if obtained_f > max_f:  # type: ignore[operator]
        raise ProfileValidationError("obtained_marks cannot exceed max_marks.")
    return obtained_f, max_f  # type: ignore[return-value]


def _validate_weightage(percent: Any, status: Any, reference: Any) -> tuple[float | None, WeightageStatus | None, str | None]:
    pct = _number(percent, "weightage_percent", required=False)
    ref = _text(reference, "weightage_reference", required=False, max_len=300)
    if pct is None:
        if status is not None:
            raise ProfileValidationError("weightage_status needs a weightage_percent.")
        return None, None, ref
    if not 0 < pct <= 100:
        raise ProfileValidationError("weightage_percent must be greater than 0 and at most 100.")
    st = _enum(WeightageStatus, status, "weightage_status") if status is not None else (
        WeightageStatus.REPORTED if ref else WeightageStatus.ESTIMATED
    )
    if st is WeightageStatus.VERIFIED:
        raise ProfileValidationError(
            "Students cannot mark a weightage as verified. Enter it as 'reported' with its reference; "
            "a reviewer can verify it."
        )
    return pct, st, ref


# --------------------------------------------------------------------------- service
class StudentProfileService:
    """Create, update and query student profiles and academic records."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        knowledge_base: KnowledgeBase | None = None,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self.conn = conn
        self.kb = knowledge_base or get_default_knowledge_base()
        self._clock = clock or _utc_now

    # ------------------------------------------------------------------ helpers
    def _now(self) -> str:
        return self._clock()

    def _today(self) -> str:
        return self._now()[:10]

    def _log(self, student_id: str, entity: str, entity_id: Any, action: str, before: Any, after: Any) -> None:
        self.conn.execute(
            "INSERT INTO change_log (student_id, entity, entity_id, action, before_json, after_json, changed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (student_id, entity, str(entity_id), action, _dumps(before), _dumps(after), self._now()),
        )

    @staticmethod
    def _require_confirmation(
        confirmed: bool, action: str, entity: str, entity_id: Any, before: Any, after: Any
    ) -> None:
        if confirmed:
            return
        before_d = _jsonable(before) if before is not None else None
        after_d = _jsonable(after) if after is not None else None
        changed = (
            sorted(k for k in after_d if before_d.get(k) != after_d.get(k))
            if isinstance(before_d, dict) and isinstance(after_d, dict)
            else []
        )
        raise ConfirmationRequiredError(ChangePreview(action, entity, str(entity_id), before_d, after_d, changed))

    @staticmethod
    def _reject_unknown(changes: dict, allowed: Sequence[str], entity: str) -> None:
        unknown = sorted(set(changes) - set(allowed))
        if unknown:
            raise ProfileValidationError(
                f"Cannot change {', '.join(unknown)} on {entity}. Editable fields: {', '.join(allowed)}."
            )

    # ================================================================== student
    def create_student(
        self,
        student_id: str,
        display_name: str,
        academic_year: int,
        current_semester: int,
        *,
        consent: bool,
        institute: str = DEFAULT_INSTITUTE,
        department: str = DEFAULT_DEPARTMENT,
        programme: str = DEFAULT_PROGRAMME,
        career_objective: str | None = None,
        weekly_study_hours: float | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> Student:
        """Create a profile. ``consent=True`` is mandatory.

        ``weekly_study_hours`` must be the student's real figure; leave it as
        None until they provide it (the profile is then reported incomplete).
        """
        if consent is not True:
            raise ConsentRequiredError(
                "LearnMate stores your profile only with your consent. Pass consent=True after the student agrees."
            )
        sid = _text(student_id, "student_id", max_len=32)
        if not _STUDENT_ID_RE.match(sid):  # type: ignore[arg-type]
            raise ProfileValidationError("student_id may contain only letters, digits, '-' and '_' (max 32).")
        year = _int_range(academic_year, "academic_year", 1, 6)
        sem = _int_range(current_semester, "current_semester", 1, 12)
        _check_year_semester(year, sem)  # type: ignore[arg-type]
        values = {
            "student_id": sid,
            "display_name": _text(display_name, "display_name", max_len=80),
            "institute": _text(institute, "institute", max_len=120),
            "department": _text(department, "department", max_len=120),
            "programme": _text(programme, "programme", max_len=120),
            "academic_year": year,
            "current_semester": sem,
            "career_objective": _text(career_objective, "career_objective", required=False, max_len=500),
            "weekly_study_hours": _weekly_hours(weekly_study_hours),
            "data_source": _student_source(data_source).value,
        }
        if self.conn.execute("SELECT 1 FROM student WHERE student_id = ?", (sid,)).fetchone():
            raise ProfileValidationError(f"A profile with student_id {sid!r} already exists.")
        now = self._now()
        with self.conn:
            self.conn.execute(
                "INSERT INTO student (student_id, display_name, institute, department, programme, academic_year, "
                "current_semester, career_objective, weekly_study_hours, data_source, consent_given, consent_at, "
                "created_at, updated_at) VALUES (:student_id, :display_name, :institute, :department, :programme, "
                ":academic_year, :current_semester, :career_objective, :weekly_study_hours, :data_source, 1, "
                ":now, :now, :now)",
                {**values, "now": now},
            )
            student = self.get_student(sid)  # type: ignore[arg-type]
            self._log(sid, "student", sid, "create", None, student)  # type: ignore[arg-type]
        return student

    def get_student(self, student_id: str) -> Student:
        row = self.conn.execute("SELECT * FROM student WHERE student_id = ?", (student_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No student profile with id {student_id!r}.")
        return _student(row)

    def update_student(self, student_id: str, changes: dict, *, confirmed: bool = False) -> Student:
        """Edit profile fields. Requires confirmation; raises with a preview otherwise."""
        self._reject_unknown(changes, _STUDENT_EDITABLE, "student")
        current = self.get_student(student_id)
        merged = {name: getattr(current, name) for name in _STUDENT_EDITABLE}
        merged.update(changes)
        validated = {
            "display_name": _text(merged["display_name"], "display_name", max_len=80),
            "institute": _text(merged["institute"], "institute", max_len=120),
            "department": _text(merged["department"], "department", max_len=120),
            "programme": _text(merged["programme"], "programme", max_len=120),
            "academic_year": _int_range(merged["academic_year"], "academic_year", 1, 6),
            "current_semester": _int_range(merged["current_semester"], "current_semester", 1, 12),
            "career_objective": _text(merged["career_objective"], "career_objective", required=False),
            "weekly_study_hours": _weekly_hours(merged["weekly_study_hours"]),
        }
        _check_year_semester(validated["academic_year"], validated["current_semester"])  # type: ignore[arg-type]
        before = {name: getattr(current, name) for name in _STUDENT_EDITABLE}
        if validated == before:
            return current
        self._require_confirmation(confirmed, "update", "student", student_id, before, validated)
        with self.conn:
            assignments = ", ".join(f"{k} = :{k}" for k in validated)
            self.conn.execute(
                f"UPDATE student SET {assignments}, updated_at = :now WHERE student_id = :sid",
                {**validated, "now": self._now(), "sid": student_id},
            )
            self._log(student_id, "student", student_id, "update", before, validated)
        return self.get_student(student_id)

    def set_weekly_study_hours(self, student_id: str, hours: float | None, *, confirmed: bool = False) -> Student:
        """Record the student's actual available weekly study hours."""
        return self.update_student(student_id, {"weekly_study_hours": hours}, confirmed=confirmed)

    def delete_student(self, student_id: str, *, confirmed: bool = False) -> None:
        """Erase the profile and all related data, including its change log."""
        student = self.get_student(student_id)
        self._require_confirmation(confirmed, "delete", "student", student_id, student, None)
        with self.conn:
            self.conn.execute("DELETE FROM student WHERE student_id = ?", (student_id,))
            self.conn.execute("DELETE FROM change_log WHERE student_id = ?", (student_id,))

    # ================================================================== subjects
    def _credits_flag(self, official: float | None, verified: bool, reported: float | None) -> CreditsFlag:
        if official is None:
            return CreditsFlag.NO_OFFICIAL_CREDITS
        if not verified:
            return CreditsFlag.NEEDS_VERIFICATION
        if reported is not None and not math.isclose(reported, official):
            return CreditsFlag.NEEDS_VERIFICATION
        return CreditsFlag.OK

    def register_subject(
        self,
        student_id: str,
        course_code: str,
        *,
        completion_status: CompletionStatus | str = CompletionStatus.IN_PROGRESS,
        semester: int | None = None,
        subject_name: str | None = None,
        student_reported_credits: float | None = None,
        previous_grade: str | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> EnrolledSubject:
        """Register a subject. Name, semester and official credits come from the knowledge base.

        For a course not in the knowledge base, ``subject_name`` is required,
        official credits stay empty and the subject is flagged
        ``no_official_credits``.
        """
        self.get_student(student_id)
        code = normalise_code(_text(course_code, "course_code", max_len=16))
        if not re.match(r"^[A-Z0-9/]{2,16}$", code):
            raise ProfileValidationError(f"course_code {course_code!r} is not a valid course code.")
        status = _enum(CompletionStatus, completion_status, "completion_status")
        source = _student_source(data_source)
        reported = _number(student_reported_credits, "student_reported_credits", required=False)
        if reported is not None and reported < 0:
            raise ProfileValidationError("student_reported_credits cannot be negative.")
        grade = _grade(previous_grade)

        course = self.kb.get_course_by_code(code)
        if course is not None:
            name = course.title
            official = course.credits
            verified = bool(course.provenance.credits_verified and course.credits is not None)
            sem = _int_range(semester, "semester", 1, 12, required=False) or course.semester
        else:
            name = _text(subject_name, "subject_name (required for courses not in the knowledge base)", max_len=150)
            official, verified = None, False
            sem = _int_range(semester, "semester", 1, 12, required=False)

        existing = self.conn.execute(
            "SELECT id, attempt_number, completion_status FROM enrolled_subjects "
            "WHERE student_id = ? AND course_code = ? ORDER BY attempt_number",
            (student_id, code),
        ).fetchall()
        open_rows = [r for r in existing if r["completion_status"] not in ("failed_backlog", "dropped")]
        if open_rows:
            raise ProfileValidationError(
                f"{code} is already registered (subject id {open_rows[0]['id']}). "
                "Update that subject instead, or mark it failed_backlog/dropped before re-registering."
            )
        attempt = (existing[-1]["attempt_number"] + 1) if existing else 1
        flag = self._credits_flag(official, verified, reported)
        now = self._now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO enrolled_subjects (student_id, course_code, subject_name, semester, attempt_number, "
                "completion_status, official_credits, official_credits_verified, in_knowledge_base, "
                "student_reported_credits, credits_flag, previous_grade, previous_grade_source, data_source, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (student_id, code, name, sem, attempt, status.value, official, int(verified), int(course is not None),
                 reported, flag.value, grade, source.value if grade else None, source.value, now, now),
            )
            subject = self.get_subject(cur.lastrowid)  # type: ignore[arg-type]
            self._log(student_id, "enrolled_subject", subject.id, "create", None, subject)
        return subject

    def get_subject(self, subject_id: int) -> EnrolledSubject:
        row = self.conn.execute("SELECT * FROM enrolled_subjects WHERE id = ?", (subject_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No enrolled subject with id {subject_id}.")
        return _subject(row)

    def list_subjects(self, student_id: str) -> list[EnrolledSubject]:
        self.get_student(student_id)
        rows = self.conn.execute(
            "SELECT * FROM enrolled_subjects WHERE student_id = ? "
            "ORDER BY semester IS NULL, semester, course_code, attempt_number",
            (student_id,),
        ).fetchall()
        return [_subject(r) for r in rows]

    def update_subject(self, subject_id: int, changes: dict, *, confirmed: bool = False) -> EnrolledSubject:
        """Edit status, semester, previous grade or student-reported credits.

        Official credits cannot be edited. A reported credit value that differs
        from the official one is stored separately and flagged for verification.
        """
        if "official_credits" in changes:
            raise ProfileValidationError(
                "Official credits come from the Institute Knowledge Base and cannot be edited. "
                "Use student_reported_credits; a differing value is flagged for verification."
            )
        self._reject_unknown(changes, _SUBJECT_EDITABLE, "subject")
        current = self.get_subject(subject_id)
        before = {
            "completion_status": current.completion_status.value,
            "semester": current.semester,
            "previous_grade": current.previous_grade,
            "student_reported_credits": current.student_reported_credits,
        }
        merged = {**before, **changes}
        reported = _number(merged["student_reported_credits"], "student_reported_credits", required=False)
        if reported is not None and reported < 0:
            raise ProfileValidationError("student_reported_credits cannot be negative.")
        after = {
            "completion_status": _enum(CompletionStatus, merged["completion_status"], "completion_status").value,
            "semester": _int_range(merged["semester"], "semester", 1, 12, required=False),
            "previous_grade": _grade(merged["previous_grade"]),
            "student_reported_credits": reported,
        }
        if after == before:
            return current
        self._require_confirmation(confirmed, "update", "enrolled_subject", subject_id, before, after)
        flag = self._credits_flag(current.official_credits, current.official_credits_verified, reported)
        grade_source = current.previous_grade_source
        if after["previous_grade"] != before["previous_grade"]:
            grade_source = DataSource.SELF_DECLARED if after["previous_grade"] else None
        with self.conn:
            self.conn.execute(
                "UPDATE enrolled_subjects SET completion_status = ?, semester = ?, previous_grade = ?, "
                "student_reported_credits = ?, credits_flag = ?, previous_grade_source = ?, updated_at = ? "
                "WHERE id = ?",
                (after["completion_status"], after["semester"], after["previous_grade"], reported, flag.value,
                 grade_source.value if grade_source else None, self._now(), subject_id),
            )
            self._log(current.student_id, "enrolled_subject", subject_id, "update", before, after)
        return self.get_subject(subject_id)

    def remove_subject(self, subject_id: int, *, confirmed: bool = False) -> None:
        """Remove a subject and its results. A full snapshot is kept in the change log."""
        subject = self.get_subject(subject_id)
        history = self.get_assessment_history(subject_id)
        snapshot = {"subject": subject, "results": history}
        self._require_confirmation(confirmed, "remove", "enrolled_subject", subject_id, snapshot, None)
        with self.conn:
            self.conn.execute("DELETE FROM enrolled_subjects WHERE id = ?", (subject_id,))
            self._log(subject.student_id, "enrolled_subject", subject_id, "remove", snapshot, None)

    # ================================================================== results
    def add_assessment_result(
        self,
        subject_id: int,
        assessment_type: AssessmentType | str,
        obtained_marks: float,
        max_marks: float,
        *,
        assessment_date: str | date | None = None,
        assessment_label: str | None = None,
        weightage_percent: float | None = None,
        weightage_status: WeightageStatus | str | None = None,
        weightage_reference: str | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
        source_note: str | None = None,
    ) -> AssessmentResult:
        """Record one examination result. Percentage is derived, never stored."""
        subject = self.get_subject(subject_id)
        if subject.completion_status is CompletionStatus.PLANNED:
            raise ProfileValidationError(
                f"{subject.course_code} is only planned. Mark it in_progress before adding results."
            )
        a_type = _enum(AssessmentType, assessment_type, "assessment_type")
        obtained, maximum = _validate_marks(obtained_marks, max_marks)
        a_date = _iso_date(assessment_date, "assessment_date", not_after=self._today())
        pct, w_status, w_ref = _validate_weightage(weightage_percent, weightage_status, weightage_reference)
        source = _student_source(data_source)
        label = _text(assessment_label, "assessment_label", required=False, max_len=100)
        note = _text(source_note, "source_note", required=False, max_len=300)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO academic_results (enrolled_subject_id, assessment_type, assessment_label, "
                "obtained_marks, max_marks, assessment_date, weightage_percent, weightage_status, "
                "weightage_reference, data_source, source_note, status, recorded_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,'active',?)",
                (subject_id, a_type.value, label, obtained, maximum, a_date, pct,
                 w_status.value if w_status else None, w_ref, source.value, note, self._now()),
            )
            result = self.get_result(cur.lastrowid)  # type: ignore[arg-type]
            self._log(subject.student_id, "academic_result", result.id, "create", None, result)
        return result

    def get_result(self, result_id: int) -> AssessmentResult:
        row = self.conn.execute("SELECT * FROM academic_results WHERE id = ?", (result_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No assessment result with id {result_id}.")
        return _result(row)

    def get_assessment_history(self, subject_id: int, *, include_inactive: bool = True) -> list[AssessmentResult]:
        self.get_subject(subject_id)
        sql = "SELECT * FROM academic_results WHERE enrolled_subject_id = ?"
        if not include_inactive:
            sql += " AND status = 'active'"
        sql += " ORDER BY assessment_date IS NULL, assessment_date, id"
        return [_result(r) for r in self.conn.execute(sql, (subject_id,)).fetchall()]

    def correct_assessment_result(self, result_id: int, changes: dict, *, confirmed: bool = False) -> AssessmentResult:
        """Correct a result. The original is kept and marked superseded."""
        self._reject_unknown(changes, _RESULT_EDITABLE, "assessment result")
        old = self.get_result(result_id)
        if old.status is not ResultStatus.ACTIVE:
            raise ProfileValidationError(f"Result {result_id} is {old.status.value}; only active results can be corrected.")
        subject = self.get_subject(old.enrolled_subject_id)
        before = {name: getattr(old, name) for name in _RESULT_EDITABLE}
        before_cmp = _jsonable(before)
        merged = {**before_cmp, **_jsonable(changes)}

        a_type = _enum(AssessmentType, merged["assessment_type"], "assessment_type")
        obtained, maximum = _validate_marks(merged["obtained_marks"], merged["max_marks"])
        a_date = _iso_date(merged["assessment_date"], "assessment_date", not_after=self._today())
        weight_fields = ("weightage_percent", "weightage_status", "weightage_reference")
        if any(f in changes for f in weight_fields):
            # Editing any weightage field drops a previous 'verified' status: the status is
            # re-derived from the new values (or taken from the change), and students
            # can never set 'verified' themselves (_validate_weightage rejects it).
            pct, w_status, w_ref = _validate_weightage(
                merged["weightage_percent"], changes.get("weightage_status"), merged["weightage_reference"]
            )
        else:
            pct, w_status, w_ref = old.weightage_percent, old.weightage_status, old.weightage_reference
        after = {
            "assessment_type": a_type.value,
            "assessment_label": _text(merged["assessment_label"], "assessment_label", required=False, max_len=100),
            "obtained_marks": obtained,
            "max_marks": maximum,
            "assessment_date": a_date,
            "weightage_percent": pct,
            "weightage_status": w_status.value if w_status else None,
            "weightage_reference": w_ref,
            "source_note": _text(merged["source_note"], "source_note", required=False, max_len=300),
        }
        if after == before_cmp:
            return old
        self._require_confirmation(confirmed, "correct", "academic_result", result_id, before_cmp, after)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO academic_results (enrolled_subject_id, assessment_type, assessment_label, "
                "obtained_marks, max_marks, assessment_date, weightage_percent, weightage_status, "
                "weightage_reference, data_source, source_note, status, supersedes_id, recorded_at) "
                "VALUES (:sid, :assessment_type, :assessment_label, :obtained_marks, :max_marks, :assessment_date, "
                ":weightage_percent, :weightage_status, :weightage_reference, :data_source, :source_note, "
                "'active', :old_id, :now)",
                {**after, "sid": old.enrolled_subject_id, "data_source": old.data_source.value,
                 "old_id": result_id, "now": self._now()},
            )
            self.conn.execute("UPDATE academic_results SET status = 'superseded' WHERE id = ?", (result_id,))
            new = self.get_result(cur.lastrowid)  # type: ignore[arg-type]
            self._log(subject.student_id, "academic_result", result_id, "correct", before_cmp, new)
        return new

    def withdraw_assessment_result(self, result_id: int, *, confirmed: bool = False) -> AssessmentResult:
        """Exclude a result from the record without deleting it."""
        old = self.get_result(result_id)
        if old.status is not ResultStatus.ACTIVE:
            raise ProfileValidationError(f"Result {result_id} is already {old.status.value}.")
        subject = self.get_subject(old.enrolled_subject_id)
        self._require_confirmation(
            confirmed, "withdraw", "academic_result", result_id, {"status": "active"}, {"status": "withdrawn"}
        )
        with self.conn:
            self.conn.execute("UPDATE academic_results SET status = 'withdrawn' WHERE id = ?", (result_id,))
            self._log(subject.student_id, "academic_result", result_id, "withdraw", old, {"status": "withdrawn"})
        return self.get_result(result_id)

    def verify_assessment_weightage(self, result_id: int, reference: str, *, confirmed: bool = False) -> AssessmentResult:
        """REVIEWER ACTION: mark a result's weightage as verified against an official document.

        Not exposed to students in the UI. ``reference`` must identify the
        official document (course plan URL or circular number).
        """
        old = self.get_result(result_id)
        ref = _text(reference, "reference", max_len=300)
        if old.weightage_percent is None:
            raise ProfileValidationError("Result has no weightage to verify.")
        if old.status is not ResultStatus.ACTIVE:
            raise ProfileValidationError("Only active results can be verified.")
        subject = self.get_subject(old.enrolled_subject_id)
        before = {"weightage_status": old.weightage_status.value if old.weightage_status else None,
                  "weightage_reference": old.weightage_reference}
        after = {"weightage_status": WeightageStatus.VERIFIED.value, "weightage_reference": ref}
        self._require_confirmation(confirmed, "verify weightage", "academic_result", result_id, before, after)
        with self.conn:
            self.conn.execute(
                "UPDATE academic_results SET weightage_status = 'verified', weightage_reference = ? WHERE id = ?",
                (ref, result_id),
            )
            self._log(subject.student_id, "academic_result", result_id, "verify_weightage", before, after)
        return self.get_result(result_id)

    # ================================================================== challenges
    def add_challenge(
        self,
        student_id: str,
        category: ChallengeCategory | str,
        description: str,
        *,
        severity: Severity | str = Severity.MEDIUM,
        related_course_code: str | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> StudentChallenge:
        self.get_student(student_id)
        values = {
            "category": _enum(ChallengeCategory, category, "category").value,
            "description": _text(description, "description", max_len=1000),
            "severity": _enum(Severity, severity, "severity").value,
            "related_course_code": normalise_code(related_course_code) if related_course_code else None,
            "data_source": _student_source(data_source).value,
        }
        now = self._now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO student_challenges (student_id, category, description, severity, related_course_code, "
                "status, data_source, created_at, updated_at) VALUES (?,?,?,?,?,'active',?,?,?)",
                (student_id, values["category"], values["description"], values["severity"],
                 values["related_course_code"], values["data_source"], now, now),
            )
            challenge = self.get_challenge(cur.lastrowid)  # type: ignore[arg-type]
            self._log(student_id, "student_challenge", challenge.id, "create", None, challenge)
        return challenge

    def get_challenge(self, challenge_id: int) -> StudentChallenge:
        row = self.conn.execute("SELECT * FROM student_challenges WHERE id = ?", (challenge_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No challenge with id {challenge_id}.")
        return _challenge(row)

    def list_challenges(self, student_id: str, *, include_resolved: bool = True) -> list[StudentChallenge]:
        self.get_student(student_id)
        sql = "SELECT * FROM student_challenges WHERE student_id = ?"
        if not include_resolved:
            sql += " AND status = 'active'"
        sql += " ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id"
        return [_challenge(r) for r in self.conn.execute(sql, (student_id,)).fetchall()]

    def update_challenge(self, challenge_id: int, changes: dict) -> StudentChallenge:
        self._reject_unknown(changes, _CHALLENGE_EDITABLE, "challenge")
        current = self.get_challenge(challenge_id)
        before = {k: _jsonable(getattr(current, k)) for k in _CHALLENGE_EDITABLE}
        merged = {**before, **changes}
        after = {
            "category": _enum(ChallengeCategory, merged["category"], "category").value,
            "description": _text(merged["description"], "description", max_len=1000),
            "severity": _enum(Severity, merged["severity"], "severity").value,
            "related_course_code": normalise_code(merged["related_course_code"]) if merged["related_course_code"] else None,
            "status": _enum(ChallengeStatus, merged["status"], "status").value,
        }
        if after == before:
            return current
        with self.conn:
            self.conn.execute(
                "UPDATE student_challenges SET category = :category, description = :description, severity = :severity, "
                "related_course_code = :related_course_code, status = :status, updated_at = :now WHERE id = :id",
                {**after, "now": self._now(), "id": challenge_id},
            )
            self._log(current.student_id, "student_challenge", challenge_id, "update", before, after)
        return self.get_challenge(challenge_id)

    def remove_challenge(self, challenge_id: int) -> None:
        current = self.get_challenge(challenge_id)
        with self.conn:
            self.conn.execute("DELETE FROM student_challenges WHERE id = ?", (challenge_id,))
            self._log(current.student_id, "student_challenge", challenge_id, "remove", current, None)

    # ================================================================== goals & interests
    def set_career_interests(
        self,
        student_id: str,
        interests: Sequence[CareerInterest | str | tuple[CareerInterest | str, str]],
        *,
        confirmed: bool = False,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> list[StudentGoal]:
        """Set the student's career interests in priority order (first = highest).

        For ``other``, pass a tuple ``("other", "description")``. Replacing an
        existing set needs confirmation.
        """
        self.get_student(student_id)
        source = _student_source(data_source)
        parsed: list[tuple[CareerInterest, str]] = []
        for item in interests:
            raw, text = (item if isinstance(item, tuple) else (item, None))
            interest = _enum(CareerInterest, raw, "career_interest")
            if interest is CareerInterest.OTHER:
                title = _text(text, "description for 'other' career interest", max_len=120)
            else:
                title = interest.label
            parsed.append((interest, title))  # type: ignore[arg-type]
        keys = [(i, t.lower()) if i is CareerInterest.OTHER else (i, "") for i, t in parsed]
        if len(set(keys)) != len(keys):
            raise ProfileValidationError("Each career interest can be listed only once.")
        current = self.get_career_interests(student_id)
        before = [{"interest": g.career_interest.value, "title": g.title} for g in current]  # type: ignore[union-attr]
        after = [{"interest": i.value, "title": t} for i, t in parsed]
        if before == after:
            return current
        if current:
            self._require_confirmation(confirmed, "replace", "career_interests", student_id,
                                       {"interests": before}, {"interests": after})
        now = self._now()
        with self.conn:
            self.conn.execute(
                "DELETE FROM student_goals WHERE student_id = ? AND goal_type = 'career_interest'", (student_id,)
            )
            for priority, (interest, title) in enumerate(parsed, start=1):
                self.conn.execute(
                    "INSERT INTO student_goals (student_id, goal_type, career_interest, title, priority, status, "
                    "data_source, created_at, updated_at) VALUES (?, 'career_interest', ?, ?, ?, 'active', ?, ?, ?)",
                    (student_id, interest.value, title, priority, source.value, now, now),
                )
            self._log(student_id, "career_interests", student_id, "replace", before or None, after)
        return self.get_career_interests(student_id)

    def get_career_interests(self, student_id: str) -> list[StudentGoal]:
        rows = self.conn.execute(
            "SELECT * FROM student_goals WHERE student_id = ? AND goal_type = 'career_interest' ORDER BY priority, id",
            (student_id,),
        ).fetchall()
        return [_goal(r) for r in rows]

    def add_goal(
        self,
        student_id: str,
        title: str,
        *,
        description: str | None = None,
        target_date: str | date | None = None,
        priority: int = 1,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> StudentGoal:
        self.get_student(student_id)
        values = (
            student_id,
            _text(title, "title", max_len=150),
            _text(description, "description", required=False, max_len=1000),
            _int_range(priority, "priority", 1, 10),
            _iso_date(target_date, "target_date"),
            _student_source(data_source).value,
        )
        now = self._now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO student_goals (student_id, goal_type, title, description, priority, target_date, status, "
                "data_source, created_at, updated_at) VALUES (?, 'goal', ?, ?, ?, ?, 'active', ?, ?, ?)",
                (*values, now, now),
            )
            goal = self.get_goal(cur.lastrowid)  # type: ignore[arg-type]
            self._log(student_id, "student_goal", goal.id, "create", None, goal)
        return goal

    def get_goal(self, goal_id: int) -> StudentGoal:
        row = self.conn.execute("SELECT * FROM student_goals WHERE id = ?", (goal_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No goal with id {goal_id}.")
        return _goal(row)

    def list_goals(self, student_id: str, *, include_closed: bool = True) -> list[StudentGoal]:
        self.get_student(student_id)
        sql = "SELECT * FROM student_goals WHERE student_id = ? AND goal_type = 'goal'"
        if not include_closed:
            sql += " AND status = 'active'"
        sql += " ORDER BY priority, target_date IS NULL, target_date, id"
        return [_goal(r) for r in self.conn.execute(sql, (student_id,)).fetchall()]

    def update_goal(self, goal_id: int, changes: dict) -> StudentGoal:
        self._reject_unknown(changes, _GOAL_EDITABLE, "goal")
        current = self.get_goal(goal_id)
        if current.goal_type is not GoalType.GOAL:
            raise ProfileValidationError("Use set_career_interests to change career interests.")
        before = {k: _jsonable(getattr(current, k)) for k in _GOAL_EDITABLE}
        merged = {**before, **changes}
        after = {
            "title": _text(merged["title"], "title", max_len=150),
            "description": _text(merged["description"], "description", required=False, max_len=1000),
            "priority": _int_range(merged["priority"], "priority", 1, 10),
            "target_date": _iso_date(merged["target_date"], "target_date"),
            "status": _enum(GoalStatus, merged["status"], "status").value,
        }
        if after == before:
            return current
        with self.conn:
            self.conn.execute(
                "UPDATE student_goals SET title = :title, description = :description, priority = :priority, "
                "target_date = :target_date, status = :status, updated_at = :now WHERE id = :id",
                {**after, "now": self._now(), "id": goal_id},
            )
            self._log(current.student_id, "student_goal", goal_id, "update", before, after)
        return self.get_goal(goal_id)

    # ================================================================== learning preferences
    def set_learning_preferences(
        self,
        student_id: str,
        *,
        preferred_formats: Iterable[LearningFormat | str] = (),
        preferred_study_times: Iterable[StudyTime | str] = (),
        session_length_minutes: int | None = None,
        pace: Pace | str | None = None,
        unavailable_days: Iterable[str] = (),
        constraints_note: str | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
        confirmed: bool = False,
    ) -> LearningPreferences:
        """Create or replace learning preferences and constraints. Replacing needs confirmation."""
        self.get_student(student_id)
        formats = sorted({_enum(LearningFormat, f, "preferred_formats").value for f in preferred_formats})
        times = sorted({_enum(StudyTime, t, "preferred_study_times").value for t in preferred_study_times})
        days = {str(d).strip().lower() for d in unavailable_days}
        bad_days = sorted(d for d in days if d not in WEEKDAYS)
        if bad_days:
            raise ProfileValidationError(f"Unknown day(s): {', '.join(bad_days)}.")
        if len(days) == 7:
            raise ProfileValidationError("At least one day must be available for study.")
        days = [d for d in WEEKDAYS if d in days]
        after = {
            "preferred_formats": formats,
            "preferred_study_times": times,
            "session_length_minutes": _int_range(session_length_minutes, "session_length_minutes", 10, 300,
                                                 required=False),
            "pace": _enum(Pace, pace, "pace").value if pace is not None else None,
            "unavailable_days": days,
            "constraints_note": _text(constraints_note, "constraints_note", required=False, max_len=1000),
            "data_source": _student_source(data_source).value,
        }
        current = self.get_learning_preferences(student_id)
        before = None
        if current is not None:
            before = {k: _jsonable(getattr(current, k)) for k in after}
            if before == after:
                return current
            self._require_confirmation(confirmed, "replace", "learning_preferences", student_id, before, after)
        with self.conn:
            self.conn.execute(
                "INSERT INTO learning_preferences (student_id, preferred_formats, preferred_study_times, "
                "session_length_minutes, pace, unavailable_days, constraints_note, data_source, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(student_id) DO UPDATE SET "
                "preferred_formats = excluded.preferred_formats, preferred_study_times = excluded.preferred_study_times, "
                "session_length_minutes = excluded.session_length_minutes, pace = excluded.pace, "
                "unavailable_days = excluded.unavailable_days, constraints_note = excluded.constraints_note, "
                "data_source = excluded.data_source, updated_at = excluded.updated_at",
                (student_id, json.dumps(formats), json.dumps(times), after["session_length_minutes"], after["pace"],
                 json.dumps(days), after["constraints_note"], after["data_source"], self._now()),
            )
            self._log(student_id, "learning_preferences", student_id, "replace" if before else "create", before, after)
        return self.get_learning_preferences(student_id)  # type: ignore[return-value]

    def get_learning_preferences(self, student_id: str) -> LearningPreferences | None:
        row = self.conn.execute("SELECT * FROM learning_preferences WHERE student_id = ?", (student_id,)).fetchone()
        return _preferences(row) if row else None

    # ================================================================== projects (Module 4)
    def _project(self, row: sqlite3.Row) -> StudentProject:
        return StudentProject(
            id=row["id"], student_id=row["student_id"], title=row["title"], description=row["description"],
            skills=tuple(json.loads(row["skills_json"])), role=row["role"], url=row["url"],
            completed_on=row["completed_on"], data_source=DataSource(row["data_source"]),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    def add_project(
        self,
        student_id: str,
        title: str,
        skills: Iterable[str],
        *,
        description: str | None = None,
        role: str | None = None,
        url: str | None = None,
        completed_on: str | date | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> StudentProject:
        """Record a project. Skills must be taxonomy skills; the project is unverified experience."""
        self.get_student(student_id)
        skill_ids: list[str] = []
        for s in skills:
            sid = self.kb.resolve_skill_id(str(s))
            if sid is None:
                raise ProfileValidationError(f"Unknown skill '{s}'. Use skills from the LearnMate taxonomy.")
            if sid not in skill_ids:
                skill_ids.append(sid)
        if not skill_ids:
            raise ProfileValidationError("List at least one skill the project used.")
        link = _text(url, "url", required=False, max_len=300)
        if link and not re.match(r"^https?://", link):
            raise ProfileValidationError("url must start with http:// or https://.")
        values = (
            student_id, _text(title, "title", max_len=150),
            _text(description, "description", required=False, max_len=1000),
            json.dumps(sorted(skill_ids)), _text(role, "role", required=False, max_len=100), link,
            _iso_date(completed_on, "completed_on", not_after=self._today()),
            _student_source(data_source).value,
        )
        now = self._now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO student_projects (student_id, title, description, skills_json, role, url, completed_on, "
                "data_source, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)", (*values, now, now),
            )
            project = self._project(
                self.conn.execute("SELECT * FROM student_projects WHERE id = ?", (cur.lastrowid,)).fetchone())
            self._log(student_id, "student_project", project.id, "create", None, project)
        return project

    def list_projects(self, student_id: str) -> list[StudentProject]:
        self.get_student(student_id)
        rows = self.conn.execute(
            "SELECT * FROM student_projects WHERE student_id = ? ORDER BY id", (student_id,)).fetchall()
        return [self._project(r) for r in rows]

    def remove_project(self, project_id: int) -> None:
        row = self.conn.execute("SELECT * FROM student_projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No project with id {project_id}.")
        project = self._project(row)
        with self.conn:
            self.conn.execute("DELETE FROM student_projects WHERE id = ?", (project_id,))
            self._log(project.student_id, "student_project", project_id, "remove", project, None)

    # ================================================================== upcoming assessments (Module 4)
    def add_upcoming_assessment(
        self,
        subject_id: int,
        assessment_type: AssessmentType | str,
        scheduled_date: str | date,
        *,
        note: str | None = None,
        data_source: DataSource | str = DataSource.SELF_DECLARED,
    ) -> UpcomingAssessment:
        """Record a scheduled exam (e.g. from the academic calendar) so planning can account for it."""
        subject = self.get_subject(subject_id)
        if subject.completion_status in (CompletionStatus.COMPLETED, CompletionStatus.DROPPED):
            raise ProfileValidationError(f"{subject.course_code} is {subject.completion_status.value}.")
        when = _iso_date(scheduled_date, "scheduled_date")
        if when is None:
            raise ProfileValidationError("scheduled_date is required.")
        if when < self._today():
            raise ProfileValidationError("scheduled_date is in the past; record past exams as results instead.")
        a_type = _enum(AssessmentType, assessment_type, "assessment_type")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO upcoming_assessments (enrolled_subject_id, assessment_type, scheduled_date, note, "
                "data_source, created_at) VALUES (?,?,?,?,?,?)",
                (subject_id, a_type.value, when, _text(note, "note", required=False, max_len=200),
                 _student_source(data_source).value, self._now()),
            )
            self._log(subject.student_id, "upcoming_assessment", cur.lastrowid, "create", None,
                      {"course_code": subject.course_code, "type": a_type.value, "date": when})
        return next(u for u in self.list_upcoming_assessments(subject.student_id, include_past=True)
                    if u.id == cur.lastrowid)

    def list_upcoming_assessments(self, student_id: str, *, include_past: bool = False) -> list[UpcomingAssessment]:
        self.get_student(student_id)
        sql = ("SELECT u.*, s.course_code FROM upcoming_assessments u JOIN enrolled_subjects s "
               "ON s.id = u.enrolled_subject_id WHERE s.student_id = ?")
        params: list = [student_id]
        if not include_past:
            sql += " AND u.scheduled_date >= ?"
            params.append(self._today())
        sql += " ORDER BY u.scheduled_date, s.course_code, u.id"
        return [
            UpcomingAssessment(
                id=r["id"], enrolled_subject_id=r["enrolled_subject_id"], course_code=r["course_code"],
                assessment_type=AssessmentType(r["assessment_type"]), scheduled_date=r["scheduled_date"],
                note=r["note"], data_source=DataSource(r["data_source"]),
            )
            for r in self.conn.execute(sql, params).fetchall()
        ]

    def remove_upcoming_assessment(self, upcoming_id: int) -> None:
        row = self.conn.execute(
            "SELECT u.id, s.student_id FROM upcoming_assessments u JOIN enrolled_subjects s "
            "ON s.id = u.enrolled_subject_id WHERE u.id = ?", (upcoming_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No upcoming assessment with id {upcoming_id}.")
        with self.conn:
            self.conn.execute("DELETE FROM upcoming_assessments WHERE id = ?", (upcoming_id,))
            self._log(row["student_id"], "upcoming_assessment", upcoming_id, "remove", {"id": upcoming_id}, None)

    # ================================================================== records & review
    def get_subject_record(self, subject_id: int) -> SubjectRecord:
        subject = self.get_subject(subject_id)
        history = tuple(self.get_assessment_history(subject_id))
        active = tuple(r for r in history if r.status is ResultStatus.ACTIVE)
        return SubjectRecord(subject, active, history, compute_weighted_score(active))

    def get_academic_record(self, student_id: str) -> AcademicRecord:
        """Subject-wise academic record: every subject with its results and derived scores."""
        student = self.get_student(student_id)
        records = tuple(self.get_subject_record(s.id) for s in self.list_subjects(student_id))
        return AcademicRecord(student, records)

    def get_profile_completeness(self, student_id: str) -> ProfileCompleteness:
        student = self.get_student(student_id)
        missing: list[str] = []
        if student.weekly_study_hours is None:
            missing.append("weekly_study_hours")
        if not student.career_objective:
            missing.append("career_objective")
        if not self.get_career_interests(student_id):
            missing.append("career_interests")
        if self.get_learning_preferences(student_id) is None:
            missing.append("learning_preferences")
        if not self.list_subjects(student_id):
            missing.append("enrolled_subjects")
        return ProfileCompleteness(not missing, tuple(missing), student.data_source is DataSource.SIMULATED)

    def get_change_log(self, student_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM change_log WHERE student_id = ? ORDER BY id", (student_id,)
        ).fetchall()
        return [
            {
                "id": r["id"], "entity": r["entity"], "entity_id": r["entity_id"], "action": r["action"],
                "before": json.loads(r["before_json"]) if r["before_json"] else None,
                "after": json.loads(r["after_json"]) if r["after_json"] else None,
                "changed_at": r["changed_at"],
            }
            for r in rows
        ]

    def export_student_data(self, student_id: str) -> dict:
        """Everything stored about the student, for review and correction."""
        record = self.get_academic_record(student_id)
        return {
            "generated_at": self._now(),
            "data_source_legend": {s.value: s.label for s in DataSource},
            "student": _jsonable(record.student),
            "completeness": _jsonable(self.get_profile_completeness(student_id)),
            "subjects": [
                {
                    **_jsonable(sr.subject),
                    "results": [{**_jsonable(r), "percentage": r.percentage} for r in sr.history],
                    "unweighted_percentage": sr.unweighted_percentage,
                    "weighted_score": _jsonable(sr.weighted_score),
                }
                for sr in record.subjects
            ],
            "career_interests": _jsonable(self.get_career_interests(student_id)),
            "goals": _jsonable(self.list_goals(student_id)),
            "challenges": _jsonable(self.list_challenges(student_id)),
            "learning_preferences": _jsonable(self.get_learning_preferences(student_id)),
            "projects": _jsonable(self.list_projects(student_id)),
            "upcoming_assessments": _jsonable(self.list_upcoming_assessments(student_id, include_past=True)),
            "change_log": self.get_change_log(student_id),
        }

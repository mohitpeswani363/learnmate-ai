"""Smart Assessment Engine service (Module 3).

Responsibilities:
* Run adaptive diagnostic tests and grade them in Python.
* Analyse examination history from the Student Profile module.
* Store skill evidence (graded, diagnostic, self-declared) with source,
  confidence and verification status.
* Produce an :class:`AssessmentReport` for the Skill Gap Analyzer and
  Roadmap Generator.

No LLM is involved in any score, grade or evidence calculation.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timezone

from learnmate.knowledge_base import KnowledgeBase, get_default_knowledge_base
from learnmate.profile import (
    ChangePreview,
    ConfirmationRequiredError,
    DataSource,
    NotFoundError,
    ProfileValidationError,
    ResultStatus,
    StudentProfileService,
)

from .adaptive import plan_next, score_responses
from .evidence import (
    aggregate_skill,
    assessment_needs,
    diagnostic_confidence,
    graded_confidence,
    self_declared_confidence,
    verification_for_source,
)
from .exam_analysis import analyse_subject, topic_performance
from .models import (
    DIFFICULTY_LABELS,
    AnswerFeedback,
    AssessmentReport,
    DiagnosticSession,
    EvidenceType,
    EvidenceVerification,
    Granularity,
    Proficiency,
    QuestionView,
    Reliability,
    Response,
    SkillDiagnosticResult,
    SkillEvidence,
    SubjectPerformance,
    TopicPerformance,
)
from .question_bank import QuestionBank

REPORT_SCHEMA_VERSION = 1
_TOPIC_RE = re.compile(r"[^a-z0-9]+")


class AssessmentError(ValueError):
    """An assessment operation was not valid."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalise_topic(topic: str) -> str:
    cleaned = _TOPIC_RE.sub("_", str(topic).strip().lower()).strip("_")
    if not cleaned:
        raise ProfileValidationError("Topic name is required.")
    return cleaned


def _session(row: sqlite3.Row) -> DiagnosticSession:
    return DiagnosticSession(
        id=row["id"], student_id=row["student_id"], target_skill_id=row["target_skill_id"], status=row["status"],
        data_source=row["data_source"], question_bank_version=row["question_bank_version"],
        finish_reason=row["finish_reason"], started_at=row["started_at"], completed_at=row["completed_at"],
    )


def _evidence(row: sqlite3.Row) -> SkillEvidence:
    return SkillEvidence(
        id=row["id"], student_id=row["student_id"], skill_id=row["skill_id"], skill_name=row["skill_name"],
        score=row["score"], evidence_type=EvidenceType(row["evidence_type"]),
        granularity=Granularity(row["granularity"]), topic=row["topic"], assessment_id=row["assessment_id"],
        evidence_date=row["evidence_date"], source=row["source"], confidence=row["confidence"],
        verification_status=EvidenceVerification(row["verification_status"]),
        details=json.loads(row["details_json"]),
    )


class AssessmentService:
    """Diagnostics, exam analysis, evidence management and reports."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        profile: StudentProfileService | None = None,
        knowledge_base: KnowledgeBase | None = None,
        question_bank: QuestionBank | None = None,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self.conn = conn
        self.kb = knowledge_base or (profile.kb if profile else get_default_knowledge_base())
        self._clock = clock or (profile._clock if profile else _utc_now)  # noqa: SLF001
        self.profile = profile or StudentProfileService(conn, self.kb, self._clock)
        self.bank = question_bank or QuestionBank.from_file(known_skill_ids=[s.id for s in self.kb.get_skills()])

    # ------------------------------------------------------------------ helpers
    def _now(self) -> str:
        return self._clock()

    def _skill_name(self, skill_id: str) -> str:
        return next((s.name for s in self.kb.get_skills() if s.id == skill_id), skill_id)

    def _resolve_diagnosable_skill(self, skill: str) -> str:
        skill_id = self.kb.resolve_skill_id(skill) or skill.strip().lower()
        if skill_id not in self.bank.skill_prerequisites:
            available = ", ".join(self.bank.skills)
            raise AssessmentError(f"No diagnostic for '{skill}'. Available: {available}.")
        return skill_id

    def _insert_evidence(self, ev: SkillEvidence) -> None:
        self.conn.execute(
            "INSERT INTO skill_evidence (student_id, skill_id, skill_name, score, evidence_type, granularity, topic, "
            "assessment_id, evidence_date, source, confidence, verification_status, details_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev.student_id, ev.skill_id, ev.skill_name, ev.score, ev.evidence_type.value, ev.granularity.value,
             ev.topic, ev.assessment_id, ev.evidence_date, ev.source, ev.confidence, ev.verification_status.value,
             json.dumps(ev.details, sort_keys=True), self._now()),
        )

    # ================================================================== diagnostics
    def start_diagnostic(self, student_id: str, skill: str, *, simulated: bool = False) -> tuple[DiagnosticSession, QuestionView]:
        """Start (or resume) a diagnostic for one skill; returns the session and first open question."""
        student = self.profile.get_student(student_id)
        skill_id = self._resolve_diagnosable_skill(skill)
        row = self.conn.execute(
            "SELECT * FROM diagnostic_sessions WHERE student_id = ? AND target_skill_id = ? AND status = 'in_progress'",
            (student_id, skill_id),
        ).fetchone()
        if row is None:
            source = "simulated" if simulated or student.data_source is DataSource.SIMULATED else "diagnostic"
            with self.conn:
                cur = self.conn.execute(
                    "INSERT INTO diagnostic_sessions (student_id, target_skill_id, status, data_source, "
                    "question_bank_version, started_at) VALUES (?, ?, 'in_progress', ?, ?, ?)",
                    (student_id, skill_id, source, self.bank.version, self._now()),
                )
            session = self.get_session(cur.lastrowid)  # type: ignore[arg-type]
        else:
            session = _session(row)
        question = self.get_next_question(session.id)
        assert question is not None  # a fresh or in-progress session always has an open question
        return session, question

    def get_session(self, session_id: int) -> DiagnosticSession:
        row = self.conn.execute("SELECT * FROM diagnostic_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No diagnostic session with id {session_id}.")
        return _session(row)

    def list_sessions(self, student_id: str) -> list[DiagnosticSession]:
        rows = self.conn.execute(
            "SELECT * FROM diagnostic_sessions WHERE student_id = ? ORDER BY id", (student_id,)
        ).fetchall()
        return [_session(r) for r in rows]

    def _responses(self, session_id: int) -> list[Response]:
        rows = self.conn.execute(
            "SELECT * FROM diagnostic_responses WHERE session_id = ? ORDER BY sequence", (session_id,)
        ).fetchall()
        return [
            Response(r["question_id"], r["skill_id"], r["topic"], r["difficulty"], r["stage_role"],
                     r["selected_option"], bool(r["is_correct"]))
            for r in rows
        ]

    def get_next_question(self, session_id: int) -> QuestionView | None:
        """The current open question, or None if the session is no longer in progress."""
        session = self.get_session(session_id)
        if session.status != "in_progress":
            return None
        plan = plan_next(self.bank, session.target_skill_id, self._responses(session_id))
        if plan.finished:
            self._finalise(session, plan.reason)
            return None
        return plan.next_question.view()  # type: ignore[union-attr]

    def submit_answer(self, session_id: int, question_id: str, selected_option: int) -> AnswerFeedback:
        """Grade one answer in Python and advance the adaptive plan."""
        session = self.get_session(session_id)
        if session.status != "in_progress":
            raise AssessmentError(f"Session {session_id} is {session.status}.")
        responses = self._responses(session_id)
        plan = plan_next(self.bank, session.target_skill_id, responses)
        if plan.finished:
            self._finalise(session, plan.reason)
            raise AssessmentError("This diagnostic has already finished.")
        expected = plan.next_question
        assert expected is not None and plan.stage is not None
        if question_id != expected.id:
            raise AssessmentError(f"Answer the current question {expected.id} first.")
        if isinstance(selected_option, bool) or not isinstance(selected_option, int) \
                or not 0 <= selected_option < len(expected.options):
            raise AssessmentError(f"selected_option must be an integer from 0 to {len(expected.options) - 1}.")
        correct = selected_option == expected.answer_index
        with self.conn:
            self.conn.execute(
                "INSERT INTO diagnostic_responses (session_id, sequence, question_id, skill_id, topic, difficulty, "
                "stage_role, selected_option, is_correct, answered_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (session_id, len(responses) + 1, expected.id, expected.skill_id, expected.topic,
                 expected.difficulty, plan.stage.role, selected_option, int(correct), self._now()),
            )
        new_plan = plan_next(self.bank, session.target_skill_id, self._responses(session_id))
        if new_plan.finished:
            self._finalise(session, new_plan.reason)
            message = f"Diagnostic complete: {new_plan.reason}"
            next_view = None
        else:
            next_view = new_plan.next_question.view()  # type: ignore[union-attr]
            moved = new_plan.stage != plan.stage  # type: ignore[comparison-overlap]
            if not moved:
                message = "Next question."
            elif new_plan.stage.role == "prerequisite":  # type: ignore[union-attr]
                message = f"Let's check a foundation skill first: {self._skill_name(new_plan.stage.skill_id)}."  # type: ignore[union-attr]
            else:
                message = f"Well done — moving to {DIFFICULTY_LABELS[new_plan.stage.level]} questions."  # type: ignore[union-attr]
        return AnswerFeedback(expected.id, correct, expected.answer_index, expected.explanation,
                              next_view is None, next_view, message)

    def abandon_diagnostic(self, session_id: int) -> DiagnosticSession:
        """Stop a session without recording evidence."""
        session = self.get_session(session_id)
        if session.status != "in_progress":
            raise AssessmentError(f"Session {session_id} is already {session.status}.")
        with self.conn:
            self.conn.execute(
                "UPDATE diagnostic_sessions SET status = 'abandoned', completed_at = ?, "
                "finish_reason = 'Abandoned by student; no evidence recorded.' WHERE id = ?",
                (self._now(), session_id),
            )
        return self.get_session(session_id)

    def get_session_result(self, session_id: int) -> dict[str, SkillDiagnosticResult]:
        return score_responses(self._responses(session_id))

    def get_session_path(self, session_id: int) -> tuple[str, ...]:
        session = self.get_session(session_id)
        return plan_next(self.bank, session.target_skill_id, self._responses(session_id)).path

    def _finalise(self, session: DiagnosticSession, reason: str) -> None:
        if session.status != "in_progress":
            return
        now = self._now()
        verification = EvidenceVerification.SIMULATED if session.data_source == "simulated" \
            else EvidenceVerification.SYSTEM_GRADED
        results = self.get_session_result(session.id)
        with self.conn:
            self.conn.execute(
                "UPDATE diagnostic_sessions SET status = 'completed', completed_at = ?, finish_reason = ? WHERE id = ?",
                (now, reason, session.id),
            )
            for skill_id, res in results.items():
                self._insert_evidence(SkillEvidence(
                    id=None, student_id=session.student_id, skill_id=skill_id, skill_name=self._skill_name(skill_id),
                    score=res.score, evidence_type=EvidenceType.DIAGNOSTIC, granularity=Granularity.SKILL,
                    topic=None, assessment_id=f"diag:{session.id}", evidence_date=now[:10],
                    source=f"LearnMate diagnostic (question bank {session.question_bank_version})",
                    confidence=diagnostic_confidence(res.answered, verification, self.bank.review_status),
                    verification_status=verification,
                    details={
                        "answered": res.answered, "correct": res.correct,
                        "highest_level_passed": res.highest_level_passed, "level_label": res.level_label,
                        "role": "target" if skill_id == session.target_skill_id else "prerequisite",
                        "topics": {t: {"correct": c, "attempted": a} for t, (c, a) in res.topics.items()},
                    },
                ))

    # ================================================================== topic breakdown
    def record_topic_breakdown(
        self, result_id: int, items: Sequence[tuple[str, float, float]], *, confirmed: bool = False
    ) -> list[tuple[str, float, float]]:
        """Record topic-level marks for one exam result (e.g. per-question marks grouped by topic).

        Each item is (topic, obtained, maximum). Totals cannot exceed the
        result's own marks. Replacing an existing breakdown needs confirmation.
        """
        result = self.profile.get_result(result_id)
        if result.status is not ResultStatus.ACTIVE:
            raise ProfileValidationError("Topic marks can only be added to an active result.")
        if not items:
            raise ProfileValidationError("Provide at least one topic.")
        parsed: dict[str, tuple[float, float]] = {}
        for item in items:
            if not isinstance(item, (tuple, list)) or len(item) != 3:
                raise ProfileValidationError("Each topic item must be (topic, obtained, maximum).")
            topic, obtained, maximum = item
            name = normalise_topic(topic)
            for value, label in ((obtained, "obtained"), (maximum, "maximum")):
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ProfileValidationError(f"Topic '{name}': {label} marks must be a number.")
            if maximum <= 0 or obtained < 0 or obtained > maximum:
                raise ProfileValidationError(f"Topic '{name}': need 0 <= obtained <= maximum and maximum > 0.")
            if name in parsed:
                raise ProfileValidationError(f"Topic '{name}' is listed twice.")
            parsed[name] = (float(obtained), float(maximum))
        total_max = sum(m for _, m in parsed.values())
        total_obt = sum(o for o, _ in parsed.values())
        if total_max > result.max_marks + 1e-9:
            raise ProfileValidationError(
                f"Topic maximums add up to {total_max:g}, more than the result's maximum of {result.max_marks:g}."
            )
        if total_obt > result.obtained_marks + 1e-9:
            raise ProfileValidationError(
                f"Topic marks add up to {total_obt:g}, more than the result's {result.obtained_marks:g}."
            )
        existing = self.get_topic_breakdown(result_id)
        new = sorted((t, o, m) for t, (o, m) in parsed.items())
        if existing and existing != new and not confirmed:
            raise ConfirmationRequiredError(ChangePreview(
                "replace", "topic_breakdown", str(result_id),
                {"topics": [list(x) for x in existing]}, {"topics": [list(x) for x in new]}, ["topics"],
            ))
        with self.conn:
            self.conn.execute("DELETE FROM result_topic_scores WHERE result_id = ?", (result_id,))
            for topic, obtained, maximum in new:
                self.conn.execute(
                    "INSERT INTO result_topic_scores (result_id, topic, obtained_marks, max_marks, recorded_at) "
                    "VALUES (?,?,?,?,?)", (result_id, topic, obtained, maximum, self._now()),
                )
        return new

    def get_topic_breakdown(self, result_id: int) -> list[tuple[str, float, float]]:
        rows = self.conn.execute(
            "SELECT topic, obtained_marks, max_marks FROM result_topic_scores WHERE result_id = ? ORDER BY topic",
            (result_id,),
        ).fetchall()
        return [(r["topic"], r["obtained_marks"], r["max_marks"]) for r in rows]

    # ================================================================== self-declared skills
    def declare_skill(self, student_id: str, skill: str, self_rating: int, note: str | None = None) -> SkillEvidence:
        """Record a self-declared skill rating (1-5). Stored as a claim, never as proof."""
        student = self.profile.get_student(student_id)
        skill_id = self.kb.resolve_skill_id(skill)
        if skill_id is None:
            raise ProfileValidationError(f"Unknown skill '{skill}'.")
        if isinstance(self_rating, bool) or not isinstance(self_rating, int) or not 1 <= self_rating <= 5:
            raise ProfileValidationError("self_rating must be a whole number from 1 to 5.")
        verification = EvidenceVerification.SIMULATED if student.data_source is DataSource.SIMULATED \
            else EvidenceVerification.SELF_ASSESSED
        ev = SkillEvidence(
            id=None, student_id=student_id, skill_id=skill_id, skill_name=self._skill_name(skill_id),
            score=self_rating * 20.0, evidence_type=EvidenceType.SELF_DECLARED, granularity=Granularity.SKILL,
            topic=None, assessment_id=f"self:{skill_id}", evidence_date=self._now()[:10],
            source="Student self-assessment", confidence=self_declared_confidence(),
            verification_status=verification,
            details={"self_rating": self_rating, "note": (note or "").strip()[:300] or None},
        )
        with self.conn:
            self.conn.execute(
                "DELETE FROM skill_evidence WHERE student_id = ? AND evidence_type = 'self_declared' AND skill_id = ?",
                (student_id, skill_id),
            )
            self._insert_evidence(ev)
        return self.list_evidence(student_id, skill_id, EvidenceType.SELF_DECLARED)[0]

    # ================================================================== graded evidence
    def sync_graded_evidence(self, student_id: str) -> list[SkillEvidence]:
        """Rebuild graded evidence from the current academic record (active results and grades)."""
        record = self.profile.get_academic_record(student_id)
        evidence: list[SkillEvidence] = []
        for sr in record.subjects:
            subject = sr.subject
            course = self.kb.get_course_by_code(subject.course_code)
            skills = course.skills_covered if course else ()
            if not skills:
                continue
            for r in sr.results:
                if r.max_marks <= 0:
                    continue
                verification = verification_for_source(r.data_source.value)
                label = f" ({r.assessment_label})" if r.assessment_label else ""
                for idx, skill_id in enumerate(skills):
                    evidence.append(SkillEvidence(
                        id=None, student_id=student_id, skill_id=skill_id, skill_name=self._skill_name(skill_id),
                        score=r.percentage, evidence_type=EvidenceType.GRADED, granularity=Granularity.COURSE,
                        topic=None, assessment_id=f"result:{r.id}", evidence_date=r.assessment_date,
                        source=f"{subject.course_code} {r.assessment_type.value}{label}",
                        confidence=graded_confidence(verification, "course_primary" if idx == 0 else "course_secondary"),
                        verification_status=verification,
                        details={"course_code": subject.course_code, "assessment_type": r.assessment_type.value,
                                 "obtained": r.obtained_marks, "maximum": r.max_marks, "primary_skill": idx == 0},
                    ))
                for topic, obtained, maximum in self.get_topic_breakdown(r.id):
                    evidence.append(SkillEvidence(
                        id=None, student_id=student_id, skill_id=skills[0], skill_name=self._skill_name(skills[0]),
                        score=round(obtained / maximum * 100, 2), evidence_type=EvidenceType.GRADED,
                        granularity=Granularity.TOPIC, topic=topic, assessment_id=f"result:{r.id}",
                        evidence_date=r.assessment_date, source=f"{subject.course_code} {r.assessment_type.value} topic marks",
                        confidence=graded_confidence(verification, "topic"), verification_status=verification,
                        details={"course_code": subject.course_code, "obtained": obtained, "maximum": maximum},
                    ))
            if subject.grade_points is not None:
                verification = verification_for_source(
                    subject.previous_grade_source.value if subject.previous_grade_source else "self_declared")
                for idx, skill_id in enumerate(skills):
                    evidence.append(SkillEvidence(
                        id=None, student_id=student_id, skill_id=skill_id, skill_name=self._skill_name(skill_id),
                        score=float(subject.grade_points * 10), evidence_type=EvidenceType.GRADED,
                        granularity=Granularity.COURSE, topic=None, assessment_id=f"grade:{subject.id}",
                        evidence_date=None, source=f"{subject.course_code} final grade {subject.previous_grade}",
                        confidence=graded_confidence(verification, "course_primary" if idx == 0 else "course_secondary"),
                        verification_status=verification,
                        details={"course_code": subject.course_code, "grade": subject.previous_grade,
                                 "grade_points": subject.grade_points, "primary_skill": idx == 0,
                                 "score_meaning": "grade points x 10"},
                    ))
        with self.conn:
            self.conn.execute("DELETE FROM skill_evidence WHERE student_id = ? AND evidence_type = 'graded'",
                              (student_id,))
            for ev in evidence:
                self._insert_evidence(ev)
        return self.list_evidence(student_id, evidence_type=EvidenceType.GRADED)

    def list_evidence(
        self, student_id: str, skill: str | None = None, evidence_type: EvidenceType | str | None = None
    ) -> list[SkillEvidence]:
        sql = "SELECT * FROM skill_evidence WHERE student_id = ?"
        params: list = [student_id]
        if skill:
            sql += " AND skill_id = ?"
            params.append(self.kb.resolve_skill_id(skill) or skill)
        if evidence_type:
            sql += " AND evidence_type = ?"
            params.append(EvidenceType(evidence_type).value)
        sql += " ORDER BY skill_id, evidence_type, evidence_date IS NULL, evidence_date, assessment_id, topic"
        return [_evidence(r) for r in self.conn.execute(sql, params).fetchall()]

    # ================================================================== analysis & report
    def analyse_exam_performance(self, student_id: str) -> list[SubjectPerformance]:
        record = self.profile.get_academic_record(student_id)
        out = []
        for sr in record.subjects:
            rows = [(r.id, t, o, m) for r in sr.results for t, o, m in self.get_topic_breakdown(r.id)]
            out.append(analyse_subject(sr, rows))
        return out

    def _diagnostic_topics(self, student_id: str) -> list[TopicPerformance]:
        rows = self.conn.execute(
            "SELECT r.session_id, r.topic, r.is_correct FROM diagnostic_responses r "
            "JOIN diagnostic_sessions s ON s.id = r.session_id "
            "WHERE s.student_id = ? AND s.status = 'completed' ORDER BY r.session_id, r.sequence",
            (student_id,),
        ).fetchall()
        return topic_performance(((r["session_id"], r["topic"], float(r["is_correct"]), 1.0) for r in rows),
                                 source="diagnostic")

    def generate_report(self, student_id: str) -> AssessmentReport:
        """Evidence-based report for the Skill Gap Analyzer and Roadmap Generator."""
        student = self.profile.get_student(student_id)
        self.sync_graded_evidence(student_id)
        subjects = self.analyse_exam_performance(student_id)
        evidence = self.list_evidence(student_id)
        skills = tuple(aggregate_skill(s.id, s.name, evidence) for s in self.kb.get_skills())

        exam_topics = [t for sp in subjects for t in sp.topics if t.repeatedly_weak]
        diag_topics = [t for t in self._diagnostic_topics(student_id) if t.repeatedly_weak]
        weak_topics = tuple(sorted(exam_topics + diag_topics, key=lambda t: (t.percentage, t.topic)))

        confident = (Reliability.HIGH, Reliability.MEDIUM)
        strong = tuple(s.skill_id for s in skills if s.proficiency is Proficiency.STRONG and s.reliability in confident)
        weak = tuple(s.skill_id for s in skills
                     if s.proficiency is Proficiency.WEAK and s.reliability is not Reliability.NONE)
        summary = {r.value: sum(1 for s in skills if s.reliability is r) for r in Reliability}
        needs = tuple(assessment_needs(skills, self.bank.skills, [(t.topic, t.source) for t in weak_topics]))
        return AssessmentReport(
            schema_version=REPORT_SCHEMA_VERSION,
            student_id=student_id,
            generated_at=self._now(),
            data_is_simulated=student.data_source is DataSource.SIMULATED,
            subjects=tuple(subjects),
            skills=skills,
            strong_areas=strong,
            weak_areas=weak,
            weak_topics=weak_topics,
            reliability_summary=summary,
            needs_more_assessment=needs,
            method_notes=(
                "Scores are confidence-weighted means of graded and diagnostic evidence; self-declared ratings "
                "are shown as claims and excluded from scores.",
                "Strong >= 75%, developing >= 50%, weak < 50%. Strong areas need medium or high reliability.",
                "Topic weaknesses come only from topic-level exam marks or topic-tagged diagnostic questions, "
                "never from an overall exam score.",
                "No course grade is predicted; IIT Patna grade cut-offs are course-specific.",
                f"Diagnostic questions are LearnMate-authored (review status: {self.bank.review_status}), "
                "not IIT Patna examination questions.",
            ),
        )

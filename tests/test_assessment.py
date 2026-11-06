"""Tests for the Smart Assessment Engine (Module 3)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from learnmate.assessment import (
    BLOCK_SIZE,
    AssessmentError,
    AssessmentService,
    EvidenceType,
    EvidenceVerification,
    Granularity,
    Proficiency,
    QuestionBank,
    QuestionBankError,
    Reliability,
    Response,
    Trend,
    detect_trend,
    plan_next,
    report_to_dict,
    score_responses,
    summarise_report,
    topic_performance,
    validate_point,
)
from learnmate.assessment.exam_analysis import missing_data
from learnmate.db import SCHEMA, SCHEMA_VERSION, connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.profile import ConfirmationRequiredError, ProfileValidationError, StudentProfileService

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-11-06T10:00:00+00:00"
SID = "2501CS99"


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.from_dir(ROOT / "data")


@pytest.fixture(scope="module")
def bank(kb):
    return QuestionBank.from_file(ROOT / "data" / "question_bank.json", [s.id for s in kb.get_skills()])


@pytest.fixture
def svc(kb, bank):
    conn = connect(":memory:")
    profile = StudentProfileService(conn, kb, clock=lambda: NOW)
    profile.create_student(SID, "Test", academic_year=2, current_semester=3, consent=True)
    return AssessmentService(conn, profile, kb, bank)


def answer(svc, session_id, question, correct: bool):
    q = svc.bank.get(question.id)
    option = q.answer_index if correct else (q.answer_index + 1) % len(q.options)
    return svc.submit_answer(session_id, question.id, option)


def run(svc, skill, pattern):
    """Answer a diagnostic following a list of booleans; returns (session, feedbacks)."""
    session, q = svc.start_diagnostic(SID, skill)
    feedbacks = []
    for ok in pattern:
        assert q is not None, "test pattern longer than the session"
        fb = answer(svc, session.id, q, ok)
        feedbacks.append(fb)
        q = fb.next_question
    return svc.get_session(session.id), feedbacks


def point(rid, obtained, maximum, date=None, a_type="quiz"):
    return validate_point(SimpleNamespace(id=rid, obtained_marks=obtained, max_marks=maximum,
                                          assessment_date=date, assessment_type=a_type, data_source="self_declared"))


# =========================================================================== score calculation
class TestScoreCalculation:
    def test_percentage(self):
        assert point(1, 37, 60).percentage == 61.67
        assert point(2, 0, 10).percentage == 0.0
        assert point(3, 10, 10).percentage == 100.0

    def test_difficulty_weighted_diagnostic_score(self):
        rs = [Response("a", "x", "t1", 1, "target", 0, True), Response("b", "x", "t1", 1, "target", 0, True),
              Response("c", "x", "t2", 2, "target", 0, True), Response("d", "x", "t2", 2, "target", 0, False)]
        res = score_responses(rs)["x"]
        assert res.score == round(4 / 6 * 100, 2)  # weights 1+1+2 earned of 1+1+2+2
        assert res.highest_level_passed == 1
        assert res.topics == {"t1": (2, 2), "t2": (1, 2)}

    def test_topic_aggregation(self):
        rows = [(1, "graphs", 2, 10), (2, "graphs", 4, 10), (2, "sorting", 9, 10)]
        topics = {t.topic: t for t in topic_performance(rows)}
        assert topics["graphs"].percentage == 30.0 and topics["graphs"].repeatedly_weak
        assert topics["sorting"].weak_in_assessments == 0


# =========================================================================== missing / invalid marks
class TestMissingAndInvalidMarks:
    @pytest.mark.parametrize("obtained,maximum,issue", [
        (None, 10, "missing obtained marks"),
        (5, None, "missing maximum marks"),
        (5, 0, "invalid maximum marks"),
        (5, -10, "invalid maximum marks"),
        (11, 10, "exceed"),
        (-1, 10, "negative"),
        ("5", 10, "not valid numbers"),
        (float("nan"), 10, "not valid numbers"),
    ])
    def test_flagged_not_crashing(self, obtained, maximum, issue):
        p = point(1, obtained, maximum)
        assert not p.valid and p.percentage is None
        assert issue in p.issue

    def test_invalid_points_excluded_from_trend_and_reported(self):
        pts = [point(1, 5, 10, "2026-08-01"), point(2, 5, 0, "2026-09-01"), point(3, None, 10, "2026-10-01")]
        assert detect_trend(pts)[0] is Trend.INSUFFICIENT_DATA
        notes = missing_data("in_progress", pts, weightages_present=False, has_topic_breakdown=False, grade=None)
        assert any("2 result(s) excluded" in n for n in notes)

    def test_missing_exam_data_highlighted(self, svc):
        p = svc.profile
        empty = p.register_subject(SID, "CS2102")
        done = p.register_subject(SID, "CS1201", completion_status="completed")
        p.add_assessment_result(done.id, "mid_semester", 20, 30)  # undated, no end-sem, no grade
        perf = {s.course_code: s for s in svc.analyse_exam_performance(SID)}
        assert perf["CS2102"].missing_data == ("No examination results recorded.",)
        gaps = " ".join(perf["CS1201"].missing_data)
        for expected in ("no date", "No end-semester", "No final grade", "No assessment weightages", "topic-level"):
            assert expected in gaps
        assert empty.id  # registered without results

    def test_database_rejects_invalid_max_marks(self, svc):
        sub = svc.profile.register_subject(SID, "CS2101")
        with pytest.raises(sqlite3.IntegrityError):
            svc.conn.execute("INSERT INTO academic_results (enrolled_subject_id, assessment_type, obtained_marks, "
                             "max_marks, data_source, recorded_at) VALUES (?, 'quiz', 0, 0, 'self_declared', ?)",
                             (sub.id, NOW))


# =========================================================================== assessment history
class TestAssessmentHistory:
    def test_history_ordered_and_compared(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        p.add_assessment_result(sub.id, "mid_semester", 15, 30, assessment_date="2026-09-20")
        p.add_assessment_result(sub.id, "quiz", 4, 10, assessment_date="2026-08-10")
        p.add_assessment_result(sub.id, "assignment", 18, 20, assessment_date="2026-10-15")
        perf = svc.analyse_exam_performance(SID)[0]
        assert [h.assessment_type for h in perf.history] == ["quiz", "mid_semester", "assignment"]
        assert perf.valid_percentages == (40.0, 50.0, 90.0)
        assert perf.average_by_type == {"assignment": 90.0, "mid_semester": 50.0, "quiz": 40.0}
        assert perf.trend is Trend.IMPROVING and perf.trend_delta == 45.0
        assert perf.latest_percentage == 90.0

    def test_declining_and_stable(self):
        assert detect_trend([point(1, 9, 10, "2026-08-01"), point(2, 6, 10, "2026-09-01")])[0] is Trend.DECLINING
        assert detect_trend([point(1, 7, 10, "2026-08-01"), point(2, 7.5, 10, "2026-09-01")])[0] is Trend.STABLE

    def test_corrections_use_latest_values_only(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        r = p.add_assessment_result(sub.id, "quiz", 2, 10, assessment_date="2026-08-10")
        p.correct_assessment_result(r.id, {"obtained_marks": 8}, confirmed=True)
        perf = svc.analyse_exam_performance(SID)[0]
        assert perf.valid_percentages == (80.0,)


# =========================================================================== topic evidence rule
class TestTopicRule:
    def test_overall_score_never_creates_topic_weakness(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        for d in ("2026-08-10", "2026-09-20"):
            p.add_assessment_result(sub.id, "quiz", 1, 10, assessment_date=d)
        report = svc.generate_report(SID)
        assert report.weak_topics == ()
        assert report.subjects[0].topics == ()
        assert "algorithms" in report.weak_areas  # skill-level weakness is allowed

    def test_topic_breakdown_identifies_repeated_weakness(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        r1 = p.add_assessment_result(sub.id, "quiz", 6, 10, assessment_date="2026-08-10")
        r2 = p.add_assessment_result(sub.id, "mid_semester", 18, 30, assessment_date="2026-09-20")
        svc.record_topic_breakdown(r1.id, [("Graphs", 1, 5), ("sorting", 5, 5)])
        svc.record_topic_breakdown(r2.id, [("graphs", 3, 15), ("Dynamic Programming", 15, 15)])
        perf = svc.analyse_exam_performance(SID)[0]
        assert perf.repeatedly_weak_topics == ("graphs",)
        assert [t.topic for t in svc.generate_report(SID).weak_topics] == ["graphs"]

    def test_breakdown_validation(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        r = p.add_assessment_result(sub.id, "quiz", 6, 10)
        with pytest.raises(ProfileValidationError, match="more than the result's maximum"):
            svc.record_topic_breakdown(r.id, [("a", 3, 6), ("b", 3, 6)])
        with pytest.raises(ProfileValidationError, match="more than the result's 6"):
            svc.record_topic_breakdown(r.id, [("a", 5, 5), ("b", 4, 5)])
        with pytest.raises(ProfileValidationError, match="listed twice"):
            svc.record_topic_breakdown(r.id, [("Graphs", 1, 2), ("graphs", 1, 2)])
        svc.record_topic_breakdown(r.id, [("a", 3, 5)])
        with pytest.raises(ConfirmationRequiredError):
            svc.record_topic_breakdown(r.id, [("a", 2, 5)])


# =========================================================================== adaptive testing
class TestAdaptive:
    def test_strong_student_climbs_to_advanced(self, svc):
        session, fbs = run(svc, "algorithms", [True] * 6)
        assert session.status == "completed" and "advanced" in session.finish_reason
        assert [f.next_question.difficulty for f in fbs[1:5:2] if f.next_question] == [2, 3]
        assert "moving to intermediate" in fbs[1].message
        res = svc.get_session_result(session.id)["algorithms"]
        assert res.highest_level_passed == 3 and res.score == 100.0

    def test_struggling_student_gets_prerequisite_questions(self, svc):
        session, fbs = run(svc, "algorithms", [False, False, True, True])
        assert "foundation skill" in fbs[1].message
        assert fbs[1].next_question.skill_id == "data_structures"
        results = svc.get_session_result(session.id)
        assert results["algorithms"].highest_level_passed == 0
        assert results["data_structures"].highest_level_passed == 1
        kinds = {e.skill_id: e.details["role"] for e in svc.list_evidence(SID, evidence_type="diagnostic")}
        assert kinds == {"algorithms": "target", "data_structures": "prerequisite"}

    def test_partial_block_places_student(self, svc):
        session, _ = run(svc, "databases", [True, True, True, False])
        assert svc.get_session_result(session.id)["databases"].highest_level_passed == 1
        assert "Partially correct at level 2" in session.finish_reason

    def test_no_prerequisites_finishes(self, svc):
        session, _ = run(svc, "mathematics", [False, False])
        assert "no prerequisite" in session.finish_reason

    def test_plan_is_deterministic_and_rejects_out_of_order(self, bank):
        q1 = plan_next(bank, "programming", []).next_question
        assert q1.id == plan_next(bank, "programming", []).next_question.id
        bad = [Response("X", "programming", "t", 2, "target", 0, True)]
        with pytest.raises(ValueError, match="does not match"):
            plan_next(bank, "programming", bad)

    def test_wrong_question_or_option_rejected(self, svc):
        session, q = svc.start_diagnostic(SID, "programming")
        with pytest.raises(AssessmentError, match="current question"):
            svc.submit_answer(session.id, "PRG-302", 0)
        with pytest.raises(AssessmentError, match="selected_option"):
            svc.submit_answer(session.id, q.id, 9)

    def test_question_view_hides_answer(self, svc):
        _, q = svc.start_diagnostic(SID, "programming")
        assert not hasattr(q, "answer_index") and not hasattr(q, "explanation")

    def test_resume_and_abandon(self, svc):
        s1, q1 = svc.start_diagnostic(SID, "programming")
        s2, q2 = svc.start_diagnostic(SID, "data structures")  # name resolves to id
        s1b, q1b = svc.start_diagnostic(SID, "programming")
        assert s1b.id == s1.id and q1b.id == q1.id
        svc.abandon_diagnostic(s2.id)
        assert svc.list_evidence(SID, evidence_type="diagnostic") == []
        with pytest.raises(AssessmentError):
            svc.submit_answer(s2.id, q2.id, 0)

    def test_unknown_skill(self, svc):
        with pytest.raises(AssessmentError, match="No diagnostic"):
            svc.start_diagnostic(SID, "communication")


# =========================================================================== evidence
class TestEvidence:
    def test_every_evidence_has_required_fields(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2202")
        p.add_assessment_result(sub.id, "quiz", 7, 10, assessment_date="2026-08-10")
        run(svc, "databases", [True, False])
        svc.declare_skill(SID, "Databases", 4)
        svc.sync_graded_evidence(SID)
        evidence = svc.list_evidence(SID)
        assert {e.evidence_type for e in evidence} == set(EvidenceType)
        for e in evidence:
            assert e.skill_name and e.assessment_id and e.source
            assert 0 <= e.confidence <= 1
            assert isinstance(e.verification_status, EvidenceVerification)
            assert e.evidence_type is EvidenceType.SELF_DECLARED or e.evidence_date

    def test_verification_status_follows_data_source(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2202", data_source="simulated")
        p.add_assessment_result(sub.id, "quiz", 7, 10, data_source="simulated")
        p.add_assessment_result(sub.id, "quiz", 8, 10)
        statuses = {e.details["obtained"]: e.verification_status for e in svc.sync_graded_evidence(SID)
                    if e.skill_id == "databases"}
        assert statuses == {7: EvidenceVerification.SIMULATED, 8: EvidenceVerification.STUDENT_REPORTED}

    def test_self_declared_is_never_mastery(self, svc):
        svc.declare_skill(SID, "operating_systems", 5)
        report = svc.generate_report(SID)
        os_skill = report.skill("operating_systems")
        assert os_skill.score is None and os_skill.proficiency is Proficiency.UNKNOWN
        assert os_skill.reliability is Reliability.NONE
        assert os_skill.self_declared_rating == 5
        assert "operating_systems" not in report.strong_areas
        assert any(n.skill_id == "operating_systems" for n in report.needs_more_assessment)

    def test_self_declared_replaced_not_duplicated(self, svc):
        svc.declare_skill(SID, "programming", 2)
        svc.declare_skill(SID, "programming", 4)
        claims = svc.list_evidence(SID, "programming", "self_declared")
        assert len(claims) == 1 and claims[0].details["self_rating"] == 4

    def test_graded_evidence_resyncs_after_withdrawal(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2202")
        r = p.add_assessment_result(sub.id, "quiz", 7, 10)
        assert svc.sync_graded_evidence(SID)
        p.withdraw_assessment_result(r.id, confirmed=True)
        assert svc.sync_graded_evidence(SID) == []

    def test_topic_rows_do_not_double_count(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2202")
        r = p.add_assessment_result(sub.id, "quiz", 6, 10, assessment_date="2026-08-10")
        before = svc.generate_report(SID).skill("databases")
        svc.record_topic_breakdown(r.id, [("sql", 1, 5), ("joins", 5, 5)])
        after = svc.generate_report(SID).skill("databases")
        assert (after.score, after.total_confidence) == (before.score, before.total_confidence)
        topic_rows = [e for e in svc.list_evidence(SID, "databases") if e.granularity is Granularity.TOPIC]
        assert {e.topic for e in topic_rows} == {"joins", "sql"}

    def test_grade_becomes_graded_evidence(self, svc):
        svc.profile.register_subject(SID, "CS1201", completion_status="completed", previous_grade="BB")
        grade_ev = [e for e in svc.sync_graded_evidence(SID) if e.assessment_id.startswith("grade:")]
        assert {e.score for e in grade_ev} == {80.0}
        primary = [e for e in grade_ev if e.details["primary_skill"]]
        assert [e.skill_id for e in primary] == ["data_structures"]
        assert all(e.confidence < primary[0].confidence for e in grade_ev if not e.details["primary_skill"])


# =========================================================================== report
class TestReport:
    def test_report_contract_for_downstream_modules(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        p.add_assessment_result(sub.id, "quiz", 9, 10, assessment_date="2026-08-10")
        run(svc, "algorithms", [True] * 6)
        report = svc.generate_report(SID)
        data = json.loads(json.dumps(report_to_dict(report)))
        for key in ("schema_version", "student_id", "subjects", "skills", "strong_areas", "weak_areas",
                    "weak_topics", "reliability_summary", "needs_more_assessment", "method_notes"):
            assert key in data
        assert data["schema_version"] == 1
        assert "algorithms" in report.strong_areas
        assert sum(report.reliability_summary.values()) == len(report.skills)
        assert report.skill("algorithms").diagnostic_level == "advanced"
        assert "Strong areas: Algorithms" in summarise_report(report)

    def test_report_is_deterministic(self, svc):
        sub = svc.profile.register_subject(SID, "CS2101")
        svc.profile.add_assessment_result(sub.id, "quiz", 5, 10, assessment_date="2026-08-10")
        a = report_to_dict(svc.generate_report(SID))
        b = report_to_dict(svc.generate_report(SID))
        assert a == b

    def test_simulated_flag(self, kb, bank):
        conn = connect(":memory:")
        profile = StudentProfileService(conn, kb, clock=lambda: NOW)
        profile.create_student("DEMO", "D", academic_year=2, current_semester=3, consent=True, data_source="simulated")
        svc = AssessmentService(conn, profile, kb, bank)
        session, q = svc.start_diagnostic("DEMO", "programming")
        assert session.data_source == "simulated"
        report = svc.generate_report("DEMO")
        assert report.data_is_simulated and "SIMULATED" in summarise_report(report)


# =========================================================================== infrastructure
class TestInfrastructure:
    def test_question_bank_is_valid(self, bank):
        assert len(bank.all_questions()) == 42
        for skill in bank.skills:
            for level in (1, 2, 3):
                assert len(bank.questions_for(skill, level)) >= BLOCK_SIZE

    def test_bad_question_bank_rejected(self, tmp_path):
        data = json.loads((ROOT / "data" / "question_bank.json").read_text())
        data["questions"][0]["answer_index"] = 9
        data["questions"].append(dict(data["questions"][1]))
        path = tmp_path / "qb.json"
        path.write_text(json.dumps(data))
        with pytest.raises(QuestionBankError) as exc:
            QuestionBank.from_file(path)
        assert "answer_index" in str(exc.value) and "duplicate" in str(exc.value)

    def test_v1_database_migrates_without_data_loss(self, tmp_path):
        db = tmp_path / "old.sqlite3"
        old = sqlite3.connect(db)
        old.executescript(SCHEMA)
        old.execute("INSERT INTO schema_version VALUES (1)")
        old.execute("INSERT INTO student VALUES ('OLD','x','i','d','p',2,3,NULL,NULL,'self_declared',1,?,?,?)",
                    (NOW, NOW, NOW))
        old.commit()
        old.close()
        conn = connect(db)
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION >= 2
        assert conn.execute("SELECT display_name FROM student").fetchone()[0] == "x"
        assert conn.execute("SELECT COUNT(*) FROM skill_evidence").fetchone()[0] == 0

    def test_deleting_student_erases_assessment_data(self, svc):
        run(svc, "programming", [True, True])
        svc.profile.delete_student(SID, confirmed=True)
        for table in ("diagnostic_sessions", "diagnostic_responses", "skill_evidence"):
            assert svc.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0

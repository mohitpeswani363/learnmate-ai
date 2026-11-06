"""Tests for the Personalised Roadmap Generator (Module 5)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from learnmate.assessment import AssessmentService, QuestionBank
from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.profile import ConfirmationRequiredError, StudentProfileService
from learnmate.roadmap import (
    BasicRoadmapValidator,
    Catalogue,
    Priority,
    RoadmapBlockedError,
    RoadmapError,
    RoadmapService,
    RoadmapStatus,
    SubjectInput,
    TaskKind,
    ValidationIssue,
    ValidationResult,
    build_roadmap,
    choose_resources,
    next_monday,
    score_subjects,
)
from learnmate.skill_gap import CareerSkillMap, SkillGapService

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-11-06T10:00:00+00:00"
SID = "2501CS99"


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.from_dir(ROOT / "data")


@pytest.fixture(scope="module")
def catalogue(kb):
    return Catalogue.from_files(ROOT / "data", [s.id for s in kb.get_skills()])


def make_service(kb, catalogue, hours=14.0, validators=None):
    conn = connect(":memory:")
    profile = StudentProfileService(conn, kb, clock=lambda: NOW)
    profile.create_student(SID, "Test", academic_year=2, current_semester=3, consent=True, weekly_study_hours=hours)
    bank = QuestionBank.from_file(ROOT / "data" / "question_bank.json", [s.id for s in kb.get_skills()])
    cmap = CareerSkillMap.from_file(ROOT / "data" / "career_skill_map.json", [s.id for s in kb.get_skills()])
    gaps = SkillGapService(conn, AssessmentService(conn, profile, kb, bank), cmap, kb)
    return RoadmapService(conn, gaps, catalogue, validators)


def populate(svc, *, exam_date="2026-11-18", prefs=("practice_problems",), unavailable=()):
    p = svc.profile
    p.set_career_interests(SID, ["software_engineering"])
    p.set_learning_preferences(SID, preferred_formats=list(prefs), preferred_study_times=["evening"],
                               session_length_minutes=60, unavailable_days=list(unavailable))
    algo = p.register_subject(SID, "CS2101")
    q = p.add_assessment_result(algo.id, "quiz", 6, 10, assessment_date="2026-08-21")
    m = p.add_assessment_result(algo.id, "mid_semester", 15, 30, assessment_date="2026-09-24")
    svc.assessment.record_topic_breakdown(q.id, [("recurrences", 1, 4), ("sorting", 5, 6)])
    svc.assessment.record_topic_breakdown(m.id, [("recurrences", 3, 10), ("greedy", 6, 10)])
    disc = p.register_subject(SID, "CS2104")
    p.add_assessment_result(disc.id, "mid_semester", 12, 30, assessment_date="2026-09-25")
    p.register_subject(SID, "CS2102")
    if exam_date:
        p.add_upcoming_assessment(algo.id, "end_semester", exam_date)
    return algo


@pytest.fixture
def svc(kb, catalogue):
    s = make_service(kb, catalogue)
    populate(s)
    return s


def all_text(task) -> str:
    return " ".join([task.what_to_study, task.practice_activity, task.completion_criteria,
                     *vars(task.explanation).values()])


# =========================================================================== blocking & time budget
class TestTimeBudget:
    def test_blocked_without_real_hours(self, kb, catalogue):
        s = make_service(kb, catalogue, hours=None)
        with pytest.raises(RoadmapBlockedError, match="weekly study hours"):
            s.generate(SID)
        assert s.list_roadmaps(SID) == []

    @pytest.mark.parametrize("hours", [2, 5, 9.5, 14, 25, 40])
    def test_never_exceeds_available_time(self, kb, catalogue, hours):
        s = make_service(kb, catalogue, hours=hours)
        populate(s)
        draft, result = s.preview(SID)
        assert draft.schedule.total_minutes <= hours * 60
        assert result.passed, result.issues
        b = draft.schedule.budget
        assert b.academic_minutes + b.placement_minutes + b.revision_minutes + b.buffer_minutes == b.available_minutes
        assert b.buffer_minutes >= 0.1 * b.available_minutes - 15

    def test_exam_soon_shifts_time_to_academics(self, kb, catalogue):
        soon, later = make_service(kb, catalogue), make_service(kb, catalogue)
        populate(soon, exam_date="2026-11-12")
        populate(later, exam_date="2027-01-20")
        a, b = soon.preview(SID)[0].schedule.budget, later.preview(SID)[0].schedule.budget
        assert a.academic_minutes > b.academic_minutes and a.placement_minutes < b.placement_minutes

    def test_unavailable_days_and_daily_limits(self, kb, catalogue):
        s = make_service(kb, catalogue, hours=10)
        populate(s, unavailable=("saturday", "sunday", "wednesday"))
        draft, result = s.preview(SID)
        assert result.passed
        for d in draft.schedule.days:
            if d.weekday in ("saturday", "sunday", "wednesday"):
                assert d.sessions == ()
            assert d.minutes <= 360

    def test_every_task_fully_scheduled(self, svc):
        draft, _ = svc.preview(SID)
        scheduled = {}
        for d in draft.schedule.days:
            for sess in d.sessions:
                scheduled[sess.task_id] = scheduled.get(sess.task_id, 0) + sess.minutes
                assert sess.minutes <= max(60, 60 + 29)  # session length (+ a short remainder)
        assert scheduled == {t.id: t.estimated_minutes for t in draft.tasks}


# =========================================================================== task content
class TestTasks:
    def test_tasks_have_all_required_fields(self, svc):
        draft, _ = svc.preview(SID)
        assert draft.tasks
        for t in draft.tasks:
            assert t.subject_or_skill and t.topic and t.what_to_study and t.practice_activity
            assert t.resource.title and t.completion_criteria and t.estimated_minutes > 0
            assert isinstance(t.priority, Priority)
            e = t.explanation
            assert e.why_important and e.why_now and e.marks_influence and e.activity_rationale and e.expected_improvement

    def test_instructions_are_specific_not_vague(self, svc):
        draft, _ = svc.preview(SID)
        for t in draft.tasks:
            assert not t.what_to_study.lower().startswith("improve")
            assert len(t.practice_activity.split()) >= 5

    def test_weak_exam_topic_comes_first_with_marks_explained(self, svc):
        draft, _ = svc.preview(SID)
        first_algo = next(t for t in draft.tasks if t.course_code == "CS2101")
        assert first_algo.topic_id == "recurrences"
        assert "29%" in first_algo.explanation.marks_influence

    def test_focus_list_ranks_subjects(self, svc):
        draft, _ = svc.preview(SID)
        codes = [f.course_code for f in draft.focus]
        assert codes[0] == "CS2101" and set(codes) == {"CS2101", "CS2102", "CS2104"}
        top = draft.focus[0]
        assert "recurrences" in top.weak_topics and "end-semester" in top.next_exam
        assert "weightage" in top.weightage_note.lower()

    def test_demonstrated_mastery_is_skipped(self, svc):
        # Graph algorithms scored 80%+ in topic marks -> mastered; a perfect diagnostic topic is also mastered.
        p = svc.profile
        algo = next(s for s in p.list_subjects(SID) if s.course_code == "CS2101")
        r = p.add_assessment_result(algo.id, "assignment", 9, 10, assessment_date="2026-10-10")
        svc.assessment.record_topic_breakdown(r.id, [("graph_algorithms", 9, 10)])
        session, q = svc.assessment.start_diagnostic(SID, "databases")
        for _ in range(2):  # answer the two foundation questions correctly
            full = svc.assessment.bank.get(q.id)
            q = svc.assessment.submit_answer(session.id, q.id, full.answer_index).next_question
        draft, result = svc.preview(SID)
        topics = {t.topic_id for t in draft.tasks}
        assert "graph_algorithms" not in topics
        assert not {"sql_basics", "keys_and_constraints"} & topics
        assert any("already demonstrated" in n for n in draft.notes)
        assert result.passed

    def test_no_grade_predictions(self, svc):
        draft, _ = svc.preview(SID)
        for t in draft.tasks:
            text = all_text(t).lower()
            for phrase in ("you will get", "grade aa", "predicted grade", "guarantee"):
                assert phrase not in text

    def test_reviews_and_retakes_come_after_their_study(self, svc):
        draft, _ = svc.preview(SID)
        day_of: dict[str, int] = {}
        for i, d in enumerate(draft.schedule.days):
            for sess in d.sessions:
                day_of.setdefault(sess.task_id, i)
        by_id = {t.id: t for t in draft.tasks}
        for t in draft.tasks:
            if t.topic.startswith("Quick review"):
                study = [x for x in draft.tasks if x.topic_id == t.topic_id and x.kind is TaskKind.ACADEMIC]
                assert all(day_of[s.id] < day_of[t.id] for s in study)
            if t.topic.startswith("Retake"):
                study = [x for x in draft.tasks if x.skill_id == t.skill_id and x.kind is TaskKind.PLACEMENT]
                assert all(day_of[s.id] <= day_of[t.id] for s in study)
        assert by_id

    def test_exam_subject_studied_before_exam(self, kb, catalogue):
        s = make_service(kb, catalogue)
        populate(s, exam_date="2026-11-12")  # Thursday of the planned week
        draft, _ = s.preview(SID)
        for d in draft.schedule.days:
            if d.date >= "2026-11-12":
                assert not any(sess.task_id.startswith("A") and "CS2101" in sess.title for sess in d.sessions)
        assert any("CS2101 end-semester" in e for d in draft.schedule.days for e in d.exams)


# =========================================================================== personalisation
class TestPersonalisation:
    def test_preferences_change_resources(self, catalogue):
        topic = catalogue.topics["hashing"]
        practice, _ = choose_resources(catalogue, topic, ["practice_problems"])
        visual, _ = choose_resources(catalogue, topic, ["interactive_explanations"])
        assert practice.resource_id == "LEETCODE" and visual.resource_id == "VISUALGO"
        assert "practice problems" in practice.why

    def test_honest_when_no_preferred_format(self, catalogue):
        pick, _ = choose_resources(catalogue, catalogue.topics["recurrences"], ["hands_on_projects"])
        assert "None of the resources" in pick.why

    def test_course_tasks_include_institute_material(self, catalogue, kb):
        _, alts = choose_resources(catalogue, catalogue.topics["recurrences"], [], kb.get_course_by_code("CS2101"))
        ids = [a.resource_id for a in alts]
        assert "IITP-COURSE-NOTES" in ids and "IITP-SYLLABUS-CS2101" in ids
        syllabus = next(a for a in alts if a.resource_id == "IITP-SYLLABUS-CS2101")
        assert syllabus.url.startswith("https://academics.iitp.ac.in/") and syllabus.verification == "institute_verified"

    def test_catalogue_is_valid(self, catalogue, kb):
        assert catalogue.validate([s.id for s in kb.get_skills()]) == []
        bank = QuestionBank.from_file(ROOT / "data" / "question_bank.json")
        missing = {q.topic for q in bank.all_questions()} - set(catalogue.topics)
        assert missing == set()  # every diagnostic topic has study instructions


# =========================================================================== validation gate
class FailingValidator:
    name = "always-fails"

    def validate(self, draft, context):
        return ValidationResult(False, self.name, (ValidationIssue("error", "TEST", "forced failure"),))


class CountingValidator:
    name = "module6-stub"

    def __init__(self):
        self.calls = 0

    def validate(self, draft, context):
        self.calls += 1
        return ValidationResult(True, self.name, ())


class TestValidation:
    def test_rejected_plan_saved_but_cannot_publish(self, kb, catalogue):
        s = make_service(kb, catalogue, validators=[BasicRoadmapValidator(), FailingValidator()])
        populate(s)
        rm = s.generate(SID)
        assert rm.status is RoadmapStatus.REJECTED and not rm.passed_validation
        with pytest.raises(RoadmapError, match="Only validated"):
            s.publish(rm.id, confirmed=True)

    def test_no_validator_means_no_publishing(self, kb, catalogue):
        s = make_service(kb, catalogue, validators=[])
        populate(s)
        assert s.generate(SID).status is RoadmapStatus.REJECTED

    def test_extra_validator_plugs_in(self, svc):
        stub = CountingValidator()
        svc.add_validator(stub)
        rm = svc.generate(SID)
        assert stub.calls == 1 and "module6-stub" in rm.validation["validator"]

    def _ctx(self, svc):
        inputs = svc.build_inputs(SID)
        return build_roadmap(inputs, svc.catalogue), svc._context(inputs)

    def test_detects_time_overrun(self, svc):
        draft, ctx = self._ctx(svc)
        tight = replace(ctx, weekly_minutes_available=60)
        codes = {i.code for i in BasicRoadmapValidator().validate(draft, tight).issues}
        assert "TIME_BUDGET_EXCEEDED" in codes

    def test_detects_grade_prediction_and_unknown_course(self, svc):
        draft, ctx = self._ctx(svc)
        bad = replace(draft.tasks[0], course_code="CS9999",
                      explanation=replace(draft.tasks[0].explanation, expected_improvement="You will get grade AA."))
        draft = replace(draft, tasks=(bad, *draft.tasks[1:]))
        codes = {i.code for i in BasicRoadmapValidator().validate(draft, ctx).issues}
        assert {"GRADE_PREDICTION", "UNKNOWN_COURSE"} <= codes

    def test_detects_repeated_mastery_and_unavailable_day(self, svc):
        draft, ctx = self._ctx(svc)
        t = draft.tasks[0]
        ctx = replace(ctx, mastered_topics=frozenset({t.topic_id}))
        codes = {i.code for i in BasicRoadmapValidator().validate(draft, ctx).issues}
        assert "MASTERED_CONTENT_REPEATED" in codes
        busy = next(d for d in draft.schedule.days if d.sessions)
        days = tuple(replace(d, available=False) if d is busy else d for d in draft.schedule.days)
        draft = replace(draft, schedule=replace(draft.schedule, days=days))
        codes = {i.code for i in BasicRoadmapValidator().validate(draft, ctx).issues}
        assert "UNAVAILABLE_DAY_USED" in codes

    def test_rule_8_4a_note_for_third_year_course_with_first_year_backlog(self, kb, catalogue):
        s = make_service(kb, catalogue)
        populate(s)
        s.profile.register_subject(SID, "CS1201", completion_status="failed_backlog", previous_grade="F")
        draft, result = s.preview(SID)
        third_year = [r for r in draft.course_recommendations if r.kind == "prepare_for" and (r.semester or 0) >= 5]
        assert third_year, "expected a semester-5 recommendation"
        for r in third_year:
            assert any("8.4(a)" in n and "CS1201" in n for n in r.rule_notes)
        assert result.passed
        stripped = replace(draft, course_recommendations=tuple(
            replace(r, rule_notes=()) for r in draft.course_recommendations))
        inputs = s.build_inputs(SID)
        codes = {i.code for i in BasicRoadmapValidator().validate(stripped, s._context(inputs)).issues}
        assert "RULE_8_4A" in codes

    def test_only_existing_courses_recommended(self, svc, kb):
        draft, _ = svc.preview(SID)
        for r in draft.course_recommendations:
            assert kb.get_course_by_code(r.course_code) is not None
            assert r.source_url.startswith("https://academics.iitp.ac.in/")


# =========================================================================== versions
class TestVersions:
    def test_versions_never_overwritten(self, svc):
        a = svc.generate(SID)
        b = svc.generate(SID)
        assert (a.version, b.version) == (1, 2) and a.roadmap_code != b.roadmap_code
        assert svc.get(a.id).content == a.content  # first version unchanged
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            svc.conn.execute("UPDATE roadmaps SET tasks_json = '[]' WHERE id = ?", (a.id,))

    def test_saved_metadata(self, svc):
        rm = svc.generate(SID)
        assert rm.roadmap_code == f"RM-{SID}-v001"
        assert rm.profile_version.startswith("pv-") and rm.input_fingerprint
        assert rm.week_start == next_monday("2026-11-06") == "2026-11-09"
        for key in ("evidence_summary", "focus", "course_recommendations", "tasks", "schedule", "notes"):
            assert rm.content[key] is not None
        assert rm.content["evidence_summary"]["weekly_study_hours"] == 14.0

    def test_publish_replace_needs_confirmation(self, svc):
        a, b = svc.generate(SID), svc.generate(SID)
        svc.publish(a.id)
        with pytest.raises(ConfirmationRequiredError):
            svc.publish(b.id)
        assert svc.get_active(SID).id == a.id
        svc.publish(b.id, confirmed=True)
        assert svc.get(a.id).status is RoadmapStatus.SUPERSEDED
        assert svc.get_active(SID).id == b.id
        statuses = [e["action"] for e in svc.profile.get_change_log(SID) if e["entity"] == "roadmap"]
        assert "status:superseded" in statuses and "status:published" in statuses

    def test_profile_version_tracks_changes(self, svc):
        before = svc.profile_version(SID)
        svc.profile.add_challenge(SID, "consistency", "Skipping weekends")
        assert svc.profile_version(SID) != before

    def test_deterministic(self, svc):
        a, _ = svc.preview(SID)
        b, _ = svc.preview(SID)
        assert a == b
        assert svc.generate(SID).input_fingerprint == svc.generate(SID).input_fingerprint


# =========================================================================== pure focus scoring
def test_focus_scoring_prefers_low_marks_and_close_exams(svc):
    inputs = svc.build_inputs(SID)
    base = inputs.subjects[0]
    weak = replace(base, course_code="X1", valid_percentages=(35.0, 40.0), next_exam=("end_semester", "2026-11-12"),
                   repeatedly_weak_topics=(), topic_scores={})
    strong = replace(base, course_code="X2", valid_percentages=(90.0, 92.0), next_exam=None,
                     repeatedly_weak_topics=(), topic_scores={}, trend="improving", trend_delta=2.0,
                     primary_skill_status="strong")
    focus = score_subjects(replace(inputs, subjects=(strong, weak)))
    assert [f.course_code for f in focus] == ["X1", "X2"]
    assert focus[0].priority is Priority.HIGH and focus[1].priority is Priority.LOW
    assert isinstance(base, SubjectInput)

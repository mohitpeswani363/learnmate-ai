"""Tests for the Academic Rule Validation Engine (Module 6)."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.rules import (
    AcademicPlan,
    Category,
    CourseAction,
    PlannedCourse,
    PlannedSession,
    PlannedTask,
    PlanNotValidError,
    RuleEngine,
    StudentFacts,
    Verdict,
    build_student_facts,
    explain_report,
    require_valid,
    worst,
)

ROOT = Path(__file__).resolve().parents[1]
SID = "S1"


@pytest.fixture(scope="module")
def real_kb():
    return KnowledgeBase.from_dir(ROOT / "data")


@pytest.fixture(scope="module")
def engine(real_kb):
    return RuleEngine(real_kb)


def facts(**overrides) -> StudentFacts:
    base = dict(student_id=SID, current_semester=3, weekly_study_hours=10.0, course_status={}, course_semester={},
                first_year_failed=(), first_year_completion_verified=False, mastered_topics=frozenset(),
                unavailable_days=(), preferred_session_minutes=60, preferred_study_times=(), exam_dates={})
    base.update(overrides)
    return StudentFacts(**base)


def plan(*courses, plan_type="registration", target=None, tasks=(), sessions=(), week="2026-11-09"):
    return AcademicPlan(SID, plan_type, target, tuple(courses), tuple(tasks), tuple(sessions), week)


def reg(code, **kw):
    return PlannedCourse(code, CourseAction.REGISTER, **kw)


def course(code, title, semester, credits=4.0, prereqs=(), status="stated_in_source", credits_verified=True,
           verification="verified"):
    return {
        "code": code, "title": title, "department": "CSE", "credits": credits, "ltp": "3-0-0", "semester": semester,
        "category": "core", "prerequisites": list(prereqs), "prerequisites_status": status,
        "description": "x", "learning_objectives": ["x"], "skills_covered": ["programming"],
        "provenance": {"source_id": "SRC-TEST", "source_url": "https://example.test/c", "last_verified": "2026-11-06",
                       "verification_status": verification, "credits_verified": credits_verified, "notes": []},
    }


def rule(rule_id, metric, operator, value, status="verified", scope="registration", applies_when=None, clause="T.1"):
    return {"rule_id": rule_id, "title": rule_id, "description": f"Test rule {rule_id}", "clause": clause,
            "conditions": [{"metric": metric, "operator": operator, "value": value, "scope": scope,
                            "applies_when": applies_when, "on_violation": "violation"}],
            "applicable_programme": "B.Tech (all programmes)", "source_id": "SRC-TEST",
            "source_url": "https://example.test/r", "last_verified": "2026-11-06", "verification_status": status}


def fixture_kb(tmp_path, courses, rules) -> KnowledgeBase:
    shutil.copy(ROOT / "data" / "skills.json", tmp_path / "skills.json")
    (tmp_path / "courses.json").write_text(json.dumps({"courses": courses}))
    (tmp_path / "rules.json").write_text(json.dumps({"rules": rules}))
    return KnowledgeBase.from_dir(tmp_path)


TEST_COURSES = [
    course("CS9101", "Programming I", 1, 4.5, prereqs=()),
    course("CS9201", "Programming II", 2, 4.5, prereqs=("CS9101",)),
    course("CS9501", "Advanced Systems", 5, 4.0, prereqs=("CS9201",)),
    course("CS9601", "Loop A", 6, 3.0, prereqs=("CS9602",)),
    course("CS9602", "Loop B", 6, 3.0, prereqs=("CS9601",)),
    course("CS9301", "Unverified Credits", 3, 3.0, credits_verified=False, verification="partially_verified"),
]


# =========================================================================== credit limits
class TestCreditLimits:
    def test_exceeded_verified_limit_is_invalid(self, tmp_path):
        kb = fixture_kb(tmp_path, TEST_COURSES, [rule("LIMIT", "semester_registered_credits", "between", [3, 8])])
        r = RuleEngine(kb).validate(plan(reg("CS9101", semester=3), reg("CS9201", semester=3), target=3),
                                    facts(course_status={}))
        limit = r.by_check("SEMESTER_CREDIT_LIMIT")[0]
        assert limit.verdict is Verdict.INVALID and "9" in limit.reason and "between [3, 8]" in limit.reason
        assert limit.alternative == "Remove at least 1 credits from semester 3."
        assert r.credit_summary["proposed_credits"] == 9.0 and r.credit_summary["remaining_capacity"] == -1.0
        assert r.verdict is Verdict.INVALID

    def test_within_verified_limit_reports_remaining_capacity(self, tmp_path):
        kb = fixture_kb(tmp_path, TEST_COURSES, [rule("LIMIT", "semester_registered_credits", "between", [3, 8])])
        r = RuleEngine(kb).validate(plan(reg("CS9101", semester=3), target=3), facts())
        assert r.by_check("SEMESTER_CREDIT_LIMIT")[0].verdict is Verdict.VALID
        assert r.credit_summary["remaining_capacity"] == 3.5 and r.credit_summary["limit_verified"]

    def test_real_partially_verified_limit_only_needs_verification(self, engine):
        r = engine.validate(plan(reg("CS3101", semester=5), reg("CS3102", semester=5), target=5),
                            facts(current_semester=4))
        limit = r.by_check("SEMESTER_CREDIT_LIMIT")[0]
        assert limit.verdict is Verdict.NEEDS_VERIFICATION
        assert "would NOT be met" in limit.reason and "partially_verified" in limit.reason
        assert limit.rule_ref == "IITP-BTECH-SEM-CREDITS"
        assert r.credit_summary["proposed_credits"] == 9.0 and not r.credit_summary["limit_verified"]

    def test_no_limit_rule_means_needs_verification(self, tmp_path):
        kb = fixture_kb(tmp_path, TEST_COURSES, [rule("OTHER", "cpi", ">=", 5, scope="graduation")])
        r = RuleEngine(kb).validate(plan(reg("CS9101", semester=3), target=3), facts())
        assert r.by_check("SEMESTER_CREDIT_LIMIT")[0].verdict is Verdict.NEEDS_VERIFICATION

    def test_unverified_course_credits_block_total(self, tmp_path):
        kb = fixture_kb(tmp_path, TEST_COURSES, [rule("LIMIT", "semester_registered_credits", "between", [3, 8])])
        r = RuleEngine(kb).validate(plan(reg("CS9301", semester=3), target=3), facts())
        assert r.by_check("TOTAL_CREDITS")[0].verdict is Verdict.NEEDS_VERIFICATION
        assert r.by_check("SEMESTER_CREDIT_LIMIT")[0].verdict is Verdict.NEEDS_VERIFICATION


# =========================================================================== prerequisites
class TestPrerequisites:
    @pytest.fixture
    def kb(self, tmp_path):
        return fixture_kb(tmp_path, TEST_COURSES, [])

    def test_missing_prerequisite_is_invalid_with_alternative(self, kb):
        r = RuleEngine(kb).validate(plan(reg("CS9201", semester=3), target=3), facts())
        c = r.by_check("PREREQUISITES")[0]
        assert c.verdict is Verdict.INVALID and "CS9101" in c.reason and "has not been taken" in c.reason
        assert c.alternative.startswith("Complete CS9101")

    def test_backlog_prerequisite_is_missing(self, kb):
        r = RuleEngine(kb).validate(plan(reg("CS9201", semester=3), target=3),
                                    facts(course_status={"CS9101": "failed_backlog"}))
        assert "backlog" in r.by_check("PREREQUISITES")[0].reason

    def test_completed_prerequisite_passes(self, kb):
        r = RuleEngine(kb).validate(plan(reg("CS9201", semester=3), target=3),
                                    facts(course_status={"CS9101": "completed"}))
        assert r.by_check("PREREQUISITES")[0].verdict is Verdict.VALID

    def test_course_sequence(self, kb):
        ok = RuleEngine(kb).validate(plan(reg("CS9101", semester=3), reg("CS9201", semester=4)), facts())
        assert ok.by_check("COURSE_SEQUENCE")[0].verdict is Verdict.VALID
        bad = RuleEngine(kb).validate(plan(reg("CS9101", semester=4), reg("CS9201", semester=4)), facts())
        seq = bad.by_check("COURSE_SEQUENCE")[0]
        assert seq.verdict is Verdict.INVALID and "Invalid sequence" in seq.reason

    def test_circular_prerequisites(self, kb):
        r = RuleEngine(kb).validate(plan(reg("CS9601", semester=6)), facts(current_semester=5))
        cyc = r.by_check("PREREQUISITE_CYCLE")
        assert len(cyc) == 1 and cyc[0].verdict is Verdict.INVALID
        assert "CS9601 -> CS9602 -> CS9601" in cyc[0].reason

    def test_unpublished_prerequisites_need_verification(self, engine):
        r = engine.validate(plan(reg("CS2202", semester=4)), facts())
        c = r.by_check("PREREQUISITES")[0]
        assert c.verdict is Verdict.NEEDS_VERIFICATION and "does not publish prerequisites" in c.reason


# =========================================================================== course validation
class TestCourses:
    def test_nonexistent_course(self, engine):
        r = engine.validate(plan(reg("CS9999", semester=3)), facts())
        c = r.by_check("COURSE_EXISTS")[0]
        assert c.verdict is Verdict.INVALID and "not in LearnMate's verified" in c.reason
        assert r.verdict is Verdict.INVALID

    def test_mistyped_code_gets_suggestion(self, engine):
        r = engine.validate(plan(reg("CS21O1", semester=3)), facts())  # letter O instead of zero
        c = r.by_check("COURSE_CODE_FORMAT")[0]
        assert c.verdict is Verdict.INVALID and "CS2101" in c.alternative

    def test_close_code_suggestion(self, engine):
        r = engine.validate(plan(reg("CS2110", semester=3)), facts())
        assert "CS2101" in r.by_check("COURSE_EXISTS")[0].alternative

    def test_invalid_credits(self, engine):
        r = engine.validate(plan(reg("CS2202", semester=4, credits=3.0)), facts())
        c = r.by_check("COURSE_CREDITS")[0]
        assert c.verdict is Verdict.INVALID and "official catalogue lists 4" in c.reason
        assert c.alternative == "Use the official 4 credits."

    def test_correct_credits_and_source(self, engine):
        r = engine.validate(plan(reg("CS2202", semester=4, credits=4.0)), facts())
        assert r.by_check("COURSE_CREDITS")[0].verdict is Verdict.VALID
        src = r.by_check("COURSE_SOURCE")[0]
        assert src.verdict is Verdict.VALID and src.source.startswith("https://academics.iitp.ac.in/")

    def test_wrong_title(self, engine):
        r = engine.validate(plan(reg("CS2202", semester=4, title="Operating Systems")), facts())
        assert r.by_check("COURSE_TITLE")[0].verdict is Verdict.INVALID

    def test_semester_offering(self, engine):
        ok = engine.validate(plan(reg("CS2202", semester=4)), facts())
        assert ok.by_check("SEMESTER_OFFERING")[0].verdict is Verdict.VALID
        off = engine.validate(plan(reg("CS2202", semester=5)), facts())
        c = off.by_check("SEMESTER_OFFERING")[0]
        assert c.verdict is Verdict.NEEDS_VERIFICATION and c.alternative.startswith("Plan CS2202 for semester 4")
        past = engine.validate(plan(reg("CS2202", semester=2)), facts())
        assert past.by_check("SEMESTER_OFFERING")[0].verdict is Verdict.INVALID

    def test_completed_course_not_repeated(self, engine):
        r = engine.validate(plan(reg("CS1201", semester=3)), facts(course_status={"CS1201": "completed"}))
        c = r.by_check("ALREADY_COMPLETED")[0]
        assert c.verdict is Verdict.INVALID and "already completed" in c.reason
        assert "CS2101" in c.alternative  # next course for the same skill

    def test_completed_course_study_time_invalid(self, engine):
        p = plan(PlannedCourse("CS1201", CourseAction.STUDY), plan_type="study_plan")
        r = engine.validate(p, facts(course_status={"CS1201": "completed"}))
        assert r.by_check("ALREADY_COMPLETED")[0].verdict is Verdict.INVALID

    def test_in_progress_and_repeat_rules(self, engine):
        r = engine.validate(plan(reg("CS2101", semester=3)), facts(course_status={"CS2101": "in_progress"}))
        assert r.by_check("ALREADY_REGISTERED")[0].verdict is Verdict.INVALID
        bad = engine.validate(plan(PlannedCourse("CS2101", CourseAction.REPEAT, semester=3)),
                              facts(course_status={"CS2101": "completed"}))
        assert bad.by_check("REPEAT_NOT_ALLOWED")[0].verdict is Verdict.INVALID
        ok = engine.validate(plan(PlannedCourse("CS1201", CourseAction.REPEAT, semester=3)),
                             facts(course_status={"CS1201": "failed_backlog"}))
        assert not ok.by_check("REPEAT_NOT_ALLOWED") and not ok.by_check("ALREADY_COMPLETED")

    def test_mastered_topic_task_invalid(self, engine):
        p = plan(plan_type="study_plan", tasks=[PlannedTask("T1", 30, topic_id="sorting")])
        r = engine.validate(p, facts(mastered_topics=frozenset({"sorting"})))
        assert r.by_check("MASTERED_REPEATED")[0].verdict is Verdict.INVALID


# =========================================================================== eligibility & unverified rules
class TestEligibility:
    def test_first_year_backlog_blocks_third_year_registration(self, engine):
        r = engine.validate(plan(reg("CS3101", semester=5)), facts(current_semester=5, first_year_failed=("CS1201",)))
        c = next(c for c in r.by_category(Category.ELIGIBILITY) if c.rule_ref == "IITP-BTECH-Y1-BEFORE-Y3")
        assert c.verdict is Verdict.INVALID and "8.4(a)" in c.reason
        assert "Clear CS1201 first" in c.alternative and c.source.endswith("B.Tech_Ordinance_2019_onwards.pdf")

    def test_missing_eligibility_data_is_never_guessed(self, engine):
        r = engine.validate(plan(reg("CS3101", semester=5)), facts(current_semester=5))
        c = next(c for c in r.by_category(Category.ELIGIBILITY) if c.rule_ref == "IITP-BTECH-Y1-BEFORE-Y3")
        assert c.verdict is Verdict.NEEDS_VERIFICATION and "cannot be confirmed" in c.reason

    def test_verified_first_year_completion_passes(self, engine):
        r = engine.validate(plan(reg("CS3101", semester=5)),
                            facts(current_semester=5, first_year_completion_verified=True))
        c = next(c for c in r.by_category(Category.ELIGIBILITY) if c.rule_ref == "IITP-BTECH-Y1-BEFORE-Y3")
        assert c.verdict is Verdict.VALID

    def test_rule_not_applied_without_third_year_registration(self, engine):
        r = engine.validate(plan(reg("CS2202", semester=4)), facts(first_year_failed=("CS1201",)))
        assert not any(c.rule_ref == "IITP-BTECH-Y1-BEFORE-Y3" for c in r.checks)
        assert "IITP-BTECH-Y1-BEFORE-Y3:not_applicable:verified" in r.evaluated_rules

    def test_unverified_rule_cannot_invalidate(self, tmp_path):
        rules = [rule("Y1", "all_first_year_courses_passed", "==", True, status="unverified",
                      applies_when="registering_for_year_3_courses")]
        kb = fixture_kb(tmp_path, TEST_COURSES, rules)
        r = RuleEngine(kb).validate(plan(reg("CS9501", semester=5)), facts(current_semester=5,
                                                                             first_year_failed=("CS9101",)))
        c = next(c for c in r.by_category(Category.ELIGIBILITY) if c.rule_ref == "Y1")
        assert c.verdict is Verdict.NEEDS_VERIFICATION
        assert "would NOT be met" in c.reason and "'unverified'" in c.reason

    def test_unknown_registration_metric_needs_verification(self, tmp_path):
        kb = fixture_kb(tmp_path, TEST_COURSES, [rule("ODD", "lab_hours", "<=", 4)])
        r = RuleEngine(kb).validate(plan(reg("CS9101", semester=3)), facts())
        c = next(c for c in r.by_category(Category.ELIGIBILITY) if c.rule_ref == "ODD")
        assert c.verdict is Verdict.NEEDS_VERIFICATION and "cannot evaluate" in c.reason


# =========================================================================== schedule
def sess(task, d, minutes, **kw):
    return PlannedSession(task, d, minutes, **kw)


class TestSchedule:
    def test_excessive_study_hours(self, engine):
        tasks = [PlannedTask("T1", 300), PlannedTask("T2", 400)]
        sessions = [sess("T1", "2026-11-09", 300), sess("T2", "2026-11-10", 200), sess("T2", "2026-11-11", 200)]
        r = engine.validate(plan(plan_type="study_plan", tasks=tasks, sessions=sessions), facts(weekly_study_hours=10))
        c = r.by_check("WEEKLY_HOURS")[0]
        assert c.verdict is Verdict.INVALID and "100 min more than your available 600" in c.reason
        assert "drop T2" in c.alternative

    def test_daily_limit(self, engine):
        tasks = [PlannedTask("T1", 420)]
        r = engine.validate(plan(plan_type="study_plan", tasks=tasks, sessions=[sess("T1", "2026-11-09", 420)]),
                            facts(weekly_study_hours=20))
        c = r.by_check("DAILY_LIMIT")[0]
        assert c.verdict is Verdict.INVALID and "60 min" in c.alternative

    def test_unknown_hours_and_unusual_hours(self, engine):
        p = plan(plan_type="study_plan", tasks=[PlannedTask("T1", 60)], sessions=[sess("T1", "2026-11-09", 60)])
        assert engine.validate(p, facts(weekly_study_hours=None)).by_check("WEEKLY_HOURS")[0].verdict \
            is Verdict.NEEDS_VERIFICATION
        assert engine.validate(p, facts(weekly_study_hours=90)).by_check("EXCESSIVE_HOURS")[0].verdict \
            is Verdict.NEEDS_VERIFICATION

    def test_conflicting_entries(self, engine):
        tasks = [PlannedTask("T1", 60), PlannedTask("T2", 60)]
        sessions = [sess("T1", "2026-11-09", 60, start="18:00", end="19:00", label="DSA"),
                    sess("T2", "2026-11-09", 60, start="18:30", end="19:30", label="DBMS")]
        r = engine.validate(plan(plan_type="study_plan", tasks=tasks, sessions=sessions), facts())
        c = r.by_check("CONFLICT")[0]
        assert c.verdict is Verdict.INVALID and "overlaps" in c.reason and c.alternative == "Start 'DBMS' at 19:00."

    def test_unavailable_day_with_move_suggestion(self, engine):
        p = plan(plan_type="study_plan", tasks=[PlannedTask("T1", 60)], sessions=[sess("T1", "2026-11-15", 60)])
        r = engine.validate(p, facts(unavailable_days=("sunday",)))
        c = r.by_check("UNAVAILABLE_DAY")[0]
        assert c.verdict is Verdict.INVALID and c.alternative == "Move these sessions to 2026-11-09."

    def test_task_coverage_unknown_task_and_out_of_week(self, engine):
        p = plan(plan_type="study_plan", tasks=[PlannedTask("T1", 90)],
                 sessions=[sess("T1", "2026-11-09", 60), sess("X9", "2026-11-20", 30)])
        r = engine.validate(p, facts())
        codes = {c.check_id for c in r.problems}
        assert {"TASK_COVERAGE", "UNKNOWN_TASK", "SESSION_DATE"} <= codes

    def test_preferences_and_exam_timing(self, engine):
        tasks = [PlannedTask("T1", 150, course_code="CS2101")]
        p = plan(plan_type="study_plan", tasks=tasks, sessions=[sess("T1", "2026-11-12", 150)])
        r = engine.validate(p, facts(preferred_session_minutes=60, exam_dates={"CS2101": "2026-11-12"}))
        assert r.by_check("SESSION_PREFERENCE")[0].verdict is Verdict.NEEDS_VERIFICATION
        assert r.by_check("AFTER_EXAM")[0].verdict is Verdict.NEEDS_VERIFICATION

    def test_fitting_schedule_is_valid(self, engine):
        p = plan(plan_type="study_plan", tasks=[PlannedTask("T1", 60)], sessions=[sess("T1", "2026-11-09", 60)])
        r = engine.validate(p, facts())
        assert r.verdict is Verdict.VALID and r.schedule_summary["total_minutes"] == 60


# =========================================================================== output contract
class TestOutput:
    def test_verdict_is_worst_and_cannot_be_overridden(self, engine):
        r = engine.validate(plan(reg("CS9999", semester=3), reg("CS2202", semester=4)), facts())
        assert r.verdict is Verdict.INVALID
        with pytest.raises((AttributeError, dataclasses.FrozenInstanceError)):
            r.verdict = Verdict.VALID  # type: ignore[misc]
        with pytest.raises(dataclasses.FrozenInstanceError):
            r.checks = ()  # type: ignore[misc]
        assert worst([Verdict.VALID, Verdict.NEEDS_VERIFICATION]) is Verdict.NEEDS_VERIFICATION

    def test_every_problem_has_exact_reason(self, engine):
        r = engine.validate(plan(reg("CS9999"), reg("CS2202", semester=5, credits=1), reg("CS3101", semester=5)),
                            facts(first_year_failed=("CS1201",)))
        assert r.problems
        for c in r.problems:
            assert c.reason and len(c.reason) > 20

    def test_require_valid_gate(self, engine):
        bad = engine.validate(plan(reg("CS9999", semester=3)), facts())
        with pytest.raises(PlanNotValidError, match="INVALID"):
            require_valid(bad)
        unsure = engine.validate(plan(reg("CS2202", semester=4)), facts())
        assert unsure.verdict is Verdict.NEEDS_VERIFICATION  # prerequisites unpublished, credit limit unverified
        with pytest.raises(PlanNotValidError, match="NEEDS_VERIFICATION"):
            require_valid(unsure)
        good = engine.validate(plan(plan_type="study_plan", tasks=[PlannedTask("T1", 30)],
                                    sessions=[sess("T1", "2026-11-09", 30)]), facts())
        assert require_valid(good) is good

    def test_explanation_text_follows_verdict(self, engine):
        text = explain_report(engine.validate(plan(reg("CS9999", semester=3)), facts()))
        assert text.startswith("Validation result: INVALID") and "Suggested alternative" not in text.split("\n")[0]

    def test_deterministic(self, engine):
        p = plan(reg("CS9999"), reg("CS2202", semester=5, credits=1), reg("CS3101", semester=5))
        f = facts(first_year_failed=("CS1201",))
        assert engine.validate(p, f) == engine.validate(p, f)


# =========================================================================== integration with roadmaps
class TestRoadmapIntegration:
    @pytest.fixture
    def roadmap_svc(self, real_kb):
        from learnmate.profile import StudentProfileService
        from learnmate.roadmap import RoadmapService
        conn = connect(":memory:")
        profile = StudentProfileService(conn, real_kb, clock=lambda: "2026-11-06T10:00:00+00:00")
        profile.create_student(SID, "T", academic_year=2, current_semester=3, consent=True, weekly_study_hours=10)
        profile.set_career_interests(SID, ["software_engineering"])
        sub = profile.register_subject(SID, "CS2101")
        profile.add_assessment_result(sub.id, "quiz", 5, 10, assessment_date="2026-08-20")
        from learnmate.skill_gap import SkillGapService
        from learnmate.assessment import AssessmentService
        gaps = SkillGapService(conn, AssessmentService(conn, profile, real_kb))
        return RoadmapService(conn, gaps)

    def test_roadmaps_carry_rule_engine_verdict(self, roadmap_svc):
        rm = roadmap_svc.generate(SID)
        assert "academic-rule-engine" in rm.validation["validator"]
        assert rm.validation["verdict"] in ("VALID", "NEEDS_VERIFICATION")
        assert "academic-rule-engine" in rm.validation["details"]

    def test_publish_rechecks_against_current_data(self, roadmap_svc):
        from learnmate.roadmap import RoadmapError
        rm = roadmap_svc.generate(SID)
        roadmap_svc.profile.set_weekly_study_hours(SID, 2, confirmed=True)  # plan no longer fits
        with pytest.raises(RoadmapError, match="no longer passes academic validation"):
            roadmap_svc.publish(rm.id)
        assert roadmap_svc.get_active(SID) is None

    def test_facts_builder_never_guesses(self, roadmap_svc):
        f = build_student_facts(roadmap_svc.profile, SID, roadmap_svc.assessment)
        assert f.first_year_completion_verified is False and f.cpi is None
        assert f.course_status == {"CS2101": "in_progress"} and f.weekly_study_hours == 10

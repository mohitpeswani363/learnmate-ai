"""Tests for Student Profile and Academic Records (Module 2)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.profile import (
    AssessmentType,
    CareerInterest,
    ChallengeCategory,
    CompletionStatus,
    ConfirmationRequiredError,
    ConsentRequiredError,
    CreditsFlag,
    DataSource,
    NotFoundError,
    ProfileValidationError,
    ResultStatus,
    StudentProfileService,
    WeightageStatus,
    compute_weighted_score,
    percentage,
)

REAL_DATA = Path(__file__).resolve().parents[1] / "data"
NOW = "2026-11-06T10:00:00+00:00"
SID = "2501CS99"


@pytest.fixture
def svc() -> StudentProfileService:
    return StudentProfileService(connect(":memory:"), KnowledgeBase.from_dir(REAL_DATA), clock=lambda: NOW)


@pytest.fixture
def student(svc):
    return svc.create_student(SID, "Test Student", academic_year=2, current_semester=3, consent=True)


@pytest.fixture
def algo(svc, student):
    return svc.register_subject(SID, "CS2101")


# =========================================================================== acceptance
class TestAcceptance:
    def test_end_to_end_profile_subjects_marks_record(self, svc):
        svc.create_student(SID, "Asha", academic_year=2, current_semester=3, consent=True,
                           career_objective="Software engineering internship", weekly_study_hours=18)
        svc.set_career_interests(SID, ["software_engineering", "ai_ml"])
        svc.set_learning_preferences(SID, preferred_formats=["practice_problems"], pace="steady")
        ds = svc.register_subject(SID, "CS1201", completion_status="completed", previous_grade="BB")
        algo = svc.register_subject(SID, "cs2101")
        svc.add_assessment_result(algo.id, "quiz", 8, 10, assessment_date="2026-08-20")
        svc.add_assessment_result(algo.id, "mid_semester", 21, 30, assessment_date="2026-09-25")

        assert svc.get_profile_completeness(SID).complete
        record = svc.get_academic_record(SID)
        assert [s.subject.course_code for s in record.subjects] == ["CS1201", "CS2101"]
        algo_rec = record.subjects[1]
        assert algo_rec.subject.official_credits == 4.5
        assert [r.percentage for r in algo_rec.results] == [80.0, 70.0]
        assert algo_rec.unweighted_marks == (29.0, 40.0)
        assert algo_rec.weighted_score.available is False
        assert record.subjects[0].subject.grade_points == 8
        assert record.verified_official_credits_registered == 9.0
        assert record.verified_official_credits_completed == 4.5
        assert ds.subject_name == "Data Structure"

    def test_data_sources_are_distinguished(self, svc):
        svc.create_student(SID, "Demo", academic_year=2, current_semester=3, consent=True, data_source="simulated")
        sub = svc.register_subject(SID, "CS2101", data_source="simulated")
        res = svc.add_assessment_result(sub.id, "quiz", 5, 10, data_source="simulated")
        assert svc.get_student(SID).data_source is DataSource.SIMULATED
        assert res.data_source is DataSource.SIMULATED
        assert sub.official_credits_verified is True  # credits themselves come from the verified KB
        assert svc.get_profile_completeness(SID).simulated

    @pytest.mark.parametrize("source", ["verified_official", "diagnostic"])
    def test_students_cannot_self_assert_verified_or_diagnostic(self, svc, student, source):
        with pytest.raises(ProfileValidationError, match="self_declared"):
            svc.register_subject(SID, "CS2101", data_source=source)


# =========================================================================== student
class TestStudent:
    def test_consent_is_required(self, svc):
        with pytest.raises(ConsentRequiredError):
            svc.create_student(SID, "X", academic_year=2, current_semester=3, consent=False)
        with pytest.raises(NotFoundError):
            svc.get_student(SID)

    def test_defaults_and_consent_timestamp(self, student):
        assert student.institute == "Indian Institute of Technology Patna"
        assert student.programme == "B.Tech Computer Science and Engineering"
        assert student.consent_at == NOW
        assert student.data_source is DataSource.SELF_DECLARED

    def test_weekly_hours_never_defaulted(self, svc, student):
        assert student.weekly_study_hours is None
        assert "weekly_study_hours" in svc.get_profile_completeness(SID).missing

    @pytest.mark.parametrize("hours", [0, -3, 200, "ten", True])
    def test_invalid_weekly_hours_rejected(self, svc, hours):
        with pytest.raises(ProfileValidationError):
            svc.create_student(SID, "X", academic_year=2, current_semester=3, consent=True, weekly_study_hours=hours)

    def test_year_semester_mismatch_rejected(self, svc):
        with pytest.raises(ProfileValidationError, match="does not belong"):
            svc.create_student(SID, "X", academic_year=2, current_semester=5, consent=True)

    @pytest.mark.parametrize("sid", ["", "has space", "x" * 40, "semi;colon"])
    def test_invalid_student_id(self, svc, sid):
        with pytest.raises(ProfileValidationError):
            svc.create_student(sid, "X", academic_year=2, current_semester=3, consent=True)

    def test_duplicate_student_rejected(self, svc, student):
        with pytest.raises(ProfileValidationError, match="already exists"):
            svc.create_student(SID, "Y", academic_year=2, current_semester=3, consent=True)

    def test_update_requires_confirmation_with_preview(self, svc, student):
        with pytest.raises(ConfirmationRequiredError) as exc:
            svc.set_weekly_study_hours(SID, 15)
        assert exc.value.preview.changed_fields == ["weekly_study_hours"]
        assert svc.get_student(SID).weekly_study_hours is None  # nothing saved
        assert svc.set_weekly_study_hours(SID, 15, confirmed=True).weekly_study_hours == 15

    def test_noop_update_needs_no_confirmation(self, svc, student):
        assert svc.update_student(SID, {"display_name": "Test Student"}) == student

    def test_unknown_field_rejected(self, svc, student):
        with pytest.raises(ProfileValidationError, match="Cannot change"):
            svc.update_student(SID, {"consent_at": "x"}, confirmed=True)

    def test_delete_erases_everything(self, svc, algo):
        svc.add_assessment_result(algo.id, "quiz", 5, 10)
        svc.add_challenge(SID, "time_management", "Too many deadlines")
        with pytest.raises(ConfirmationRequiredError):
            svc.delete_student(SID)
        svc.delete_student(SID, confirmed=True)
        for table in ("student", "enrolled_subjects", "academic_results", "student_challenges", "change_log"):
            assert svc.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


# =========================================================================== subjects
class TestSubjects:
    def test_official_data_from_knowledge_base(self, algo):
        assert algo.subject_name == "Algorithm"
        assert algo.official_credits == 4.5
        assert algo.official_credits_verified and algo.in_knowledge_base
        assert algo.semester == 3
        assert algo.credits_flag is CreditsFlag.OK

    def test_student_name_does_not_override_official_title(self, svc, student):
        sub = svc.register_subject(SID, "CS2101", subject_name="DAA")
        assert sub.subject_name == "Algorithm"

    def test_differing_reported_credits_flagged(self, svc, student):
        sub = svc.register_subject(SID, "CS2101", student_reported_credits=4)
        assert sub.official_credits == 4.5 and sub.student_reported_credits == 4
        assert sub.credits_flag is CreditsFlag.NEEDS_VERIFICATION

    def test_matching_reported_credits_ok(self, svc, student):
        assert svc.register_subject(SID, "CS2101", student_reported_credits=4.5).credits_flag is CreditsFlag.OK

    def test_official_credits_cannot_be_edited(self, svc, algo):
        with pytest.raises(ProfileValidationError, match="cannot be edited"):
            svc.update_subject(algo.id, {"official_credits": 3}, confirmed=True)

    def test_reported_credit_change_flags_for_verification(self, svc, algo):
        sub = svc.update_subject(algo.id, {"student_reported_credits": 6}, confirmed=True)
        assert sub.official_credits == 4.5
        assert sub.credits_flag is CreditsFlag.NEEDS_VERIFICATION
        assert svc.get_academic_record(SID).subjects_needing_credit_verification == ("CS2101",)

    def test_course_not_in_kb(self, svc, student):
        with pytest.raises(ProfileValidationError, match="subject_name"):
            svc.register_subject(SID, "CS3999")
        sub = svc.register_subject(SID, "CS3999", subject_name="Some Elective", student_reported_credits=3)
        assert sub.official_credits is None and not sub.in_knowledge_base
        assert sub.credits_flag is CreditsFlag.NO_OFFICIAL_CREDITS

    def test_duplicate_registration_rejected_but_reattempt_allowed(self, svc, algo):
        with pytest.raises(ProfileValidationError, match="already registered"):
            svc.register_subject(SID, "CS2101")
        svc.update_subject(algo.id, {"completion_status": "failed_backlog", "previous_grade": "F"}, confirmed=True)
        retry = svc.register_subject(SID, "CS2101")
        assert retry.attempt_number == 2

    def test_invalid_grade_rejected(self, svc, student):
        with pytest.raises(ProfileValidationError, match="ordinance grade"):
            svc.register_subject(SID, "CS1201", completion_status="completed", previous_grade="A+")

    def test_grade_is_normalised_and_sourced(self, svc, student):
        sub = svc.register_subject(SID, "CS1201", completion_status="completed", previous_grade="ab")
        assert sub.previous_grade == "AB" and sub.grade_points == 9
        assert sub.previous_grade_source is DataSource.SELF_DECLARED

    def test_update_requires_confirmation(self, svc, algo):
        with pytest.raises(ConfirmationRequiredError):
            svc.update_subject(algo.id, {"completion_status": "completed"})
        assert svc.get_subject(algo.id).completion_status is CompletionStatus.IN_PROGRESS

    def test_remove_subject_keeps_snapshot_in_log(self, svc, algo):
        svc.add_assessment_result(algo.id, "quiz", 7, 10)
        svc.remove_subject(algo.id, confirmed=True)
        with pytest.raises(NotFoundError):
            svc.get_subject(algo.id)
        removal = [e for e in svc.get_change_log(SID) if e["action"] == "remove"][0]
        assert removal["before"]["results"][0]["obtained_marks"] == 7


# =========================================================================== results
class TestResults:
    def test_percentage_calculation(self, svc, algo):
        r = svc.add_assessment_result(algo.id, "end_semester", 37, 60)
        assert r.percentage == 61.67
        assert percentage(1, 3) == 33.33

    def test_all_assessment_types_supported(self, svc, algo):
        for t in AssessmentType:
            svc.add_assessment_result(algo.id, t, 1, 2)
        assert len(svc.get_assessment_history(algo.id)) == len(AssessmentType)

    @pytest.mark.parametrize("obtained,maximum", [(11, 10), (-1, 10), (5, 0), ("5", 10), (float("nan"), 10)])
    def test_invalid_marks_rejected(self, svc, algo, obtained, maximum):
        with pytest.raises(ProfileValidationError):
            svc.add_assessment_result(algo.id, "quiz", obtained, maximum)

    def test_future_date_rejected(self, svc, algo):
        with pytest.raises(ProfileValidationError, match="future"):
            svc.add_assessment_result(algo.id, "quiz", 5, 10, assessment_date="2027-01-01")

    def test_bad_date_rejected(self, svc, algo):
        with pytest.raises(ProfileValidationError, match="YYYY-MM-DD"):
            svc.add_assessment_result(algo.id, "quiz", 5, 10, assessment_date="20/08/2026")

    def test_planned_subject_cannot_take_results(self, svc, student):
        sub = svc.register_subject(SID, "CS3101", completion_status="planned")
        with pytest.raises(ProfileValidationError, match="planned"):
            svc.add_assessment_result(sub.id, "quiz", 5, 10)

    def test_weightage_status_derivation(self, svc, algo):
        reported = svc.add_assessment_result(algo.id, "quiz", 5, 10, weightage_percent=10,
                                             weightage_reference="Course plan, week 1")
        estimated = svc.add_assessment_result(algo.id, "quiz", 5, 10, weightage_percent=10)
        assert reported.weightage_status is WeightageStatus.REPORTED
        assert estimated.weightage_status is WeightageStatus.ESTIMATED

    def test_student_cannot_mark_weightage_verified(self, svc, algo):
        with pytest.raises(ProfileValidationError, match="cannot mark"):
            svc.add_assessment_result(algo.id, "quiz", 5, 10, weightage_percent=10, weightage_status="verified")

    def test_no_weighted_score_without_verified_weightages(self, svc, algo):
        svc.add_assessment_result(algo.id, "mid_semester", 20, 30, weightage_percent=30,
                                  weightage_reference="Instructor email")
        ws = svc.get_subject_record(algo.id).weighted_score
        assert ws.available is False and "verified" in ws.reason
        assert ws.weighted_points is None

    def test_weighted_score_with_verified_weightages(self, svc, algo):
        a = svc.add_assessment_result(algo.id, "mid_semester", 24, 30, weightage_percent=30, weightage_reference="r")
        b = svc.add_assessment_result(algo.id, "quiz", 5, 10, weightage_percent=10, weightage_reference="r")
        svc.verify_assessment_weightage(a.id, "Official course plan v1", confirmed=True)
        assert svc.get_subject_record(algo.id).weighted_score.available is False  # b not verified yet
        svc.verify_assessment_weightage(b.id, "Official course plan v1", confirmed=True)
        ws = svc.get_subject_record(algo.id).weighted_score
        assert ws.available
        assert ws.weighted_points == 29.0          # 80% of 30 + 50% of 10
        assert ws.weightage_covered == 40.0
        assert ws.score_on_assessed_portion == 72.5
        assert "not a grade" in ws.reason

    def test_weightages_over_100_not_scored(self, svc, algo):
        for _ in range(2):
            r = svc.add_assessment_result(algo.id, "end_semester", 30, 60, weightage_percent=60, weightage_reference="r")
            svc.verify_assessment_weightage(r.id, "doc", confirmed=True)
        assert "more than 100" in svc.get_subject_record(algo.id).weighted_score.reason

    def test_correction_preserves_history(self, svc, algo):
        r = svc.add_assessment_result(algo.id, "quiz", 6, 10)
        with pytest.raises(ConfirmationRequiredError) as exc:
            svc.correct_assessment_result(r.id, {"obtained_marks": 8})
        assert exc.value.preview.changed_fields == ["obtained_marks"]
        new = svc.correct_assessment_result(r.id, {"obtained_marks": 8}, confirmed=True)
        assert new.supersedes_id == r.id and new.percentage == 80.0
        assert svc.get_result(r.id).status is ResultStatus.SUPERSEDED
        rec = svc.get_subject_record(algo.id)
        assert [x.obtained_marks for x in rec.results] == [8]
        assert len(rec.history) == 2

    def test_editing_verified_weightage_drops_verification(self, svc, algo):
        r = svc.add_assessment_result(algo.id, "quiz", 6, 10, weightage_percent=10, weightage_reference="r")
        svc.verify_assessment_weightage(r.id, "doc", confirmed=True)
        new = svc.correct_assessment_result(r.id, {"weightage_percent": 15}, confirmed=True)
        assert new.weightage_status is WeightageStatus.REPORTED
        kept = svc.correct_assessment_result(new.id, {"obtained_marks": 7}, confirmed=True)
        assert kept.weightage_status is WeightageStatus.REPORTED

    def test_marks_correction_keeps_verified_weightage(self, svc, algo):
        r = svc.add_assessment_result(algo.id, "quiz", 6, 10, weightage_percent=10, weightage_reference="r")
        svc.verify_assessment_weightage(r.id, "doc", confirmed=True)
        new = svc.correct_assessment_result(r.id, {"obtained_marks": 9}, confirmed=True)
        assert new.weightage_status is WeightageStatus.VERIFIED

    def test_cannot_correct_superseded(self, svc, algo):
        r = svc.add_assessment_result(algo.id, "quiz", 6, 10)
        svc.correct_assessment_result(r.id, {"obtained_marks": 8}, confirmed=True)
        with pytest.raises(ProfileValidationError, match="superseded"):
            svc.correct_assessment_result(r.id, {"obtained_marks": 9}, confirmed=True)

    def test_withdraw_keeps_data(self, svc, algo):
        r = svc.add_assessment_result(algo.id, "quiz", 6, 10)
        svc.withdraw_assessment_result(r.id, confirmed=True)
        assert svc.get_result(r.id).obtained_marks == 6
        assert svc.get_subject_record(algo.id).results == ()

    def test_database_constraints_backstop_validation(self, svc, algo):
        with pytest.raises(sqlite3.IntegrityError):
            svc.conn.execute(
                "INSERT INTO academic_results (enrolled_subject_id, assessment_type, obtained_marks, max_marks, "
                "data_source, recorded_at) VALUES (?, 'quiz', 11, 10, 'self_declared', ?)", (algo.id, NOW))


def test_weighted_score_empty():
    assert compute_weighted_score([]).available is False


# =========================================================================== challenges, goals, preferences
class TestChallenges:
    def test_add_edit_remove(self, svc, student):
        c = svc.add_challenge(SID, "academics_placement_balance", "Hard to fit DSA practice around labs",
                              severity="high")
        assert c.category is ChallengeCategory.ACADEMICS_PLACEMENT_BALANCE
        c = svc.update_challenge(c.id, {"severity": "low", "status": "resolved"})
        assert c.status.value == "resolved"
        assert svc.list_challenges(SID, include_resolved=False) == []
        svc.remove_challenge(c.id)
        assert svc.list_challenges(SID) == []

    def test_all_categories_accepted(self, svc, student):
        for cat in ChallengeCategory:
            svc.add_challenge(SID, cat, f"desc {cat.value}")
        assert len(svc.list_challenges(SID)) == len(ChallengeCategory)

    def test_ordered_by_severity(self, svc, student):
        svc.add_challenge(SID, "consistency", "a", severity="low")
        svc.add_challenge(SID, "consistency", "b", severity="high")
        assert [c.description for c in svc.list_challenges(SID)] == ["b", "a"]

    def test_invalid_category(self, svc, student):
        with pytest.raises(ProfileValidationError, match="category must be one of"):
            svc.add_challenge(SID, "laziness", "x")

    def test_course_code_normalised(self, svc, student):
        assert svc.add_challenge(SID, "subject_weakness", "x", related_course_code=" cs2101").related_course_code == "CS2101"


class TestGoals:
    def test_multiple_interests_in_priority_order(self, svc, student):
        out = svc.set_career_interests(SID, ["software_engineering", "data_science", ("other", "Open source")])
        assert [g.priority for g in out] == [1, 2, 3]
        assert [g.title for g in out] == ["Software Engineering", "Data Science", "Open source"]
        assert out[0].career_interest is CareerInterest.SOFTWARE_ENGINEERING

    def test_replacing_interests_needs_confirmation(self, svc, student):
        svc.set_career_interests(SID, ["software_engineering"])
        with pytest.raises(ConfirmationRequiredError):
            svc.set_career_interests(SID, ["ai_ml"])
        assert svc.set_career_interests(SID, ["ai_ml"], confirmed=True)[0].career_interest is CareerInterest.AI_ML

    def test_duplicate_interest_rejected(self, svc, student):
        with pytest.raises(ProfileValidationError, match="only once"):
            svc.set_career_interests(SID, ["ai_ml", "AI_ML"])

    def test_other_requires_text(self, svc, student):
        with pytest.raises(ProfileValidationError):
            svc.set_career_interests(SID, ["other"])

    def test_goal_lifecycle(self, svc, student):
        g = svc.add_goal(SID, "Solve 150 DSA problems", target_date="2027-03-31", priority=1)
        g = svc.update_goal(g.id, {"status": "achieved"})
        assert g.status.value == "achieved"
        assert svc.list_goals(SID, include_closed=False) == []


class TestPreferences:
    def test_set_and_replace(self, svc, student):
        p = svc.set_learning_preferences(SID, preferred_formats=["practice_problems", "video_lectures"],
                                         preferred_study_times=["evening"], session_length_minutes=60,
                                         pace="steady", unavailable_days=["Sunday", "saturday"],
                                         constraints_note="Lab on Wednesdays till 6pm")
        assert p.unavailable_days == ("saturday", "sunday")
        with pytest.raises(ConfirmationRequiredError):
            svc.set_learning_preferences(SID, pace="intensive")
        assert svc.set_learning_preferences(SID, pace="intensive", confirmed=True).pace.value == "intensive"

    def test_all_days_unavailable_rejected(self, svc, student):
        with pytest.raises(ProfileValidationError, match="At least one day"):
            svc.set_learning_preferences(SID, unavailable_days=["monday", "tuesday", "wednesday", "thursday",
                                                                 "friday", "saturday", "sunday"])

    @pytest.mark.parametrize("kwargs", [{"session_length_minutes": 5}, {"pace": "sprint"},
                                        {"unavailable_days": ["funday"]}, {"preferred_formats": ["osmosis"]}])
    def test_invalid_preferences(self, svc, student, kwargs):
        with pytest.raises(ProfileValidationError):
            svc.set_learning_preferences(SID, **kwargs)


# =========================================================================== review & persistence
class TestReview:
    def test_export_contains_everything_with_sources(self, svc, algo):
        svc.add_assessment_result(algo.id, "quiz", 7, 10)
        svc.add_challenge(SID, "consistency", "Skipping weekends")
        data = svc.export_student_data(SID)
        assert data["student"]["student_id"] == SID
        assert data["subjects"][0]["results"][0]["percentage"] == 70.0
        assert data["subjects"][0]["official_credits"] == 4.5
        assert data["challenges"][0]["data_source"] == "self_declared"
        assert "self_declared" in data["data_source_legend"]
        assert [e["entity"] for e in data["change_log"]][:2] == ["student", "enrolled_subject"]

    def test_persists_across_connections(self, tmp_path):
        db = tmp_path / "lm.sqlite3"
        kb = KnowledgeBase.from_dir(REAL_DATA)
        s1 = StudentProfileService(connect(db), kb, clock=lambda: NOW)
        s1.create_student(SID, "P", academic_year=2, current_semester=3, consent=True)
        sub = s1.register_subject(SID, "CS2101")
        s1.add_assessment_result(sub.id, "quiz", 9, 10)
        s1.conn.close()
        s2 = StudentProfileService(connect(db), kb, clock=lambda: NOW)
        assert s2.get_academic_record(SID).subjects[0].results[0].percentage == 90.0

    def test_unknown_ids_raise_not_found(self, svc):
        for call in (lambda: svc.get_student("nope"), lambda: svc.get_subject(999),
                     lambda: svc.get_result(999), lambda: svc.get_challenge(999)):
            with pytest.raises(NotFoundError):
                call()

    def test_record_is_deterministic(self, svc, student):
        for code in ("CS3101", "CS1201", "CS2101"):
            svc.register_subject(SID, code)
        codes = [s.subject.course_code for s in svc.get_academic_record(SID).subjects]
        assert codes == ["CS1201", "CS2101", "CS3101"]


def test_estimate_cpi_from_entered_grades_only():
    from types import SimpleNamespace as N

    from learnmate.profile.academics import estimate_cpi
    from learnmate.profile.models import CompletionStatus as C

    subs = [N(course_code="CS1101", completion_status=C.COMPLETED, previous_grade="AA", official_credits=4.5),
            N(course_code="MA1101", completion_status=C.COMPLETED, previous_grade="BB", official_credits=4.0),
            N(course_code="HS1101", completion_status=C.COMPLETED, previous_grade=None, official_credits=2.5),
            N(course_code="CS2101", completion_status=C.IN_PROGRESS, previous_grade=None, official_credits=4.5)]
    r = estimate_cpi(subs)
    assert r["value"] == round((10 * 4.5 + 8 * 4.0) / 8.5, 2) and r["missing_grades"] == ["HS1101"]
    assert estimate_cpi([])["value"] is None

"""Tests for the Skill Gap Analyzer (Module 4) and its profile additions."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from learnmate.assessment import AssessmentService, QuestionBank
from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.profile import ProfileValidationError, StudentProfileService
from learnmate.skill_gap import (
    CareerMapError,
    CareerSkillMap,
    CourseLink,
    CurrentSkill,
    GapInputs,
    GapStatus,
    PriorityTier,
    SkillGapService,
    UpcomingExam,
    analyse_gaps,
    build_requirements,
    calculate_skill_gap,
    classify,
    estimate_current,
    gap_report_to_dict,
    high_priority_capacity,
)

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-11-06T10:00:00+00:00"
TODAY = NOW[:10]
SID = "2501CS99"


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.from_dir(ROOT / "data")


@pytest.fixture(scope="module")
def cmap(kb):
    return CareerSkillMap.from_file(ROOT / "data" / "career_skill_map.json", [s.id for s in kb.get_skills()])


@pytest.fixture
def svc(kb, cmap):
    conn = connect(":memory:")
    profile = StudentProfileService(conn, kb, clock=lambda: NOW)
    profile.create_student(SID, "Test", academic_year=2, current_semester=3, consent=True, weekly_study_hours=12)
    bank = QuestionBank.from_file(ROOT / "data" / "question_bank.json", [s.id for s in kb.get_skills()])
    return SkillGapService(conn, AssessmentService(conn, profile, kb, bank), cmap, kb)


def make_inputs(kb, cmap, goals=(("software_engineering", 1),), current=None, hours=12.0, links=None,
                upcoming=None, projects=None, academic=()):
    names = {s.id: s.name for s in kb.get_skills()}
    reqs, _ = build_requirements(list(goals), cmap, list(academic), names)
    return GapInputs(
        today=TODAY, current_semester=3, weekly_study_hours=hours, requirements=reqs,
        current=current or {}, skill_names=names,
        skill_parents={s.id: s.parent for s in kb.get_skills()},
        skill_prerequisites={s.id: s.prerequisites for s in kb.get_skills()},
        course_links=links or {}, upcoming_exams=upcoming or {}, projects=projects or {},
    )


def cur(skill, score, rel="medium", rating=None):
    return {skill: CurrentSkill(skill, score, rel, rating)}


# =========================================================================== career map
class TestCareerMap:
    def test_spec_examples_present_and_labelled_guidance(self, cmap):
        se = {s.skill_id for s in cmap.get("software_engineering").skills}
        assert {"programming", "data_structures", "algorithms", "databases", "operating_systems",
                "computer_networks", "software_tools", "problem_solving"} <= se
        ai = {s.skill_id for s in cmap.get("ai_ml").skills}
        assert {"programming", "linear_algebra", "probability", "statistics", "machine_learning",
                "deep_learning", "data_processing"} <= ai
        pm = {s.skill_id for s in cmap.get("product_management").skills}
        assert {"communication", "product_thinking", "analytics", "business_fundamentals", "user_research",
                "problem_solving"} <= pm
        assert "GUIDANCE ONLY" in cmap.disclaimer and "not universal hiring requirements" in cmap.disclaimer

    def test_every_career_interest_has_an_entry(self, cmap):
        from learnmate.profile import CareerInterest
        assert {c.value for c in CareerInterest} <= set(cmap.goals)

    def test_unknown_skill_rejected(self, kb):
        raw = {"_meta": {"disclaimer": "guidance"}, "goals": {"x": {"label": "X", "skills": [
            {"skill_id": "telepathy", "level": "foundation", "relevance": "core"}]}}}
        with pytest.raises(CareerMapError, match="unknown skill"):
            CareerSkillMap.from_dict(raw, [s.id for s in kb.get_skills()])

    def test_disclaimer_required(self):
        with pytest.raises(CareerMapError, match="disclaimer"):
            CareerSkillMap.from_dict({"goals": {}})

    def test_editable_extension(self, cmap, kb, tmp_path):
        ids = [s.id for s in kb.get_skills()]
        edited = cmap.with_goal("other", "Other", [
            {"skill_id": "communication", "level": "advanced", "relevance": "core", "why": "Client work"},
            {"skill_id": "problem_solving", "level": "advanced", "relevance": "core", "why": "Cases"},
        ], ids)
        assert edited.get("other").status == "defined"
        edited.save(tmp_path / "map.json")
        reloaded = CareerSkillMap.from_file(tmp_path / "map.json", ids)
        assert len(reloaded.get("other").skills) == 2
        assert cmap.get("other").status == "not_defined"  # original untouched


# =========================================================================== gap calculation
class TestGapCalculation:
    def test_gap_and_range(self, kb, cmap):
        inputs = make_inputs(kb, cmap, current=cur("algorithms", 60.0, "medium"))
        req = next(r for r in inputs.requirements if r.skill_id == "algorithms")
        g = calculate_skill_gap(req, inputs)
        assert (g.required_score, g.current_score, g.gap) == (80.0, 60.0, 20.0)
        assert g.current_range == (50.0, 70.0) and g.gap_range == (10.0, 30.0)
        assert g.status is GapStatus.WEAK and g.current_display == "about 50-70"

    def test_no_evidence_means_no_precise_claim(self, kb, cmap):
        inputs = make_inputs(kb, cmap)
        req = next(r for r in inputs.requirements if r.skill_id == "databases")
        g = calculate_skill_gap(req, inputs)
        assert g.status is GapStatus.MISSING
        assert g.current_score is None and g.gap is None and g.current_range is None
        assert "unknown" in g.current_display

    def test_parent_skill_estimate_is_downgraded(self, kb, cmap):
        inputs = make_inputs(kb, cmap, goals=[("ai_ml", 1)], current=cur("mathematics", 70.0, "high"))
        score, rng, basis, rel = estimate_current("probability", inputs)
        assert (score, basis, rel) == (70.0, "parent:mathematics", "medium")
        assert rng == (55.0, 85.0)  # medium band (10) widened x1.5

    @pytest.mark.parametrize("score,rel,rng,expected", [
        (None, "none", None, GapStatus.MISSING),
        (60, "high", (55, 65), GapStatus.WEAK),
        (70, "high", (65, 75), GapStatus.STRONG),
        (70, "low", (50, 90), GapStatus.ON_TRACK_UNCONFIRMED),
        (66, "medium", (56, 76), GapStatus.ON_TRACK_UNCONFIRMED),  # margin too small
        (72, "medium", (62, 82), GapStatus.STRONG),
    ])
    def test_classification(self, score, rel, rng, expected):
        assert classify(65.0, score, rel, rng) is expected

    def test_requirements_merge_goal_and_academic(self, kb, cmap):
        names = {s.id: s.name for s in kb.get_skills()}
        reqs, notes = build_requirements([("software_engineering", 1), ("other", 2)], cmap,
                                         [("CS2102", ("computer_architecture",), "in_progress")], names)
        by_id = {r.skill_id: r for r in reqs}
        assert by_id["computer_architecture"].sources[0].kind == "academic"
        assert by_id["algorithms"].target_score == 80.0
        assert any("Other" in n and "no skill mapping" in n for n in notes)

    def test_prerequisites_listed_with_status(self, kb, cmap):
        current = {**cur("programming", 90, "high"), **cur("data_structures", 40, "medium")}
        gaps, _ = analyse_gaps(make_inputs(kb, cmap, current=current))
        algo = next(g for g in gaps if g.skill_id == "algorithms")
        assert [(p.skill_id, p.status) for p in algo.prerequisites] == [("data_structures", "weak")]


# =========================================================================== prioritisation
class TestPrioritisation:
    def test_deterministic(self, kb, cmap):
        inputs = make_inputs(kb, cmap, goals=[("software_engineering", 1), ("ai_ml", 2)],
                             current={**cur("algorithms", 55), **cur("programming", 70, "low")})
        a, b = analyse_gaps(inputs), analyse_gaps(inputs)
        assert a == b
        assert [g.skill_id for g in a[0]] == [g.skill_id for g in b[0]]

    def test_components_sum_and_weights(self, kb, cmap):
        gaps, _ = analyse_gaps(make_inputs(kb, cmap, current=cur("algorithms", 50)))
        for g in gaps:
            assert g.priority_score == round(sum(c.contribution for c in g.components), 4)
            assert {c.name for c in g.components} == {"gap_severity", "career_relevance", "academic_importance",
                                                      "upcoming_exams", "prerequisite_leverage",
                                                      "evidence_uncertainty"}

    def test_bigger_gap_ranks_higher_all_else_equal(self, kb, cmap):
        current = {**cur("databases", 40), **cur("operating_systems", 60)}
        gaps, _ = analyse_gaps(make_inputs(kb, cmap, current=current))
        score = {g.skill_id: g.priority_score for g in gaps}
        assert score["databases"] > score["operating_systems"]

    def test_upcoming_exam_raises_priority(self, kb, cmap):
        links = {"databases": (CourseLink("CS2202", "in_progress", True, 4),)}
        base = make_inputs(kb, cmap, current=cur("databases", 50), links=links)
        soon = replace(base, upcoming_exams={"CS2202": (UpcomingExam("CS2202", "end_semester", "2026-11-15"),)})
        later = replace(base, upcoming_exams={"CS2202": (UpcomingExam("CS2202", "end_semester", "2027-02-01"),)})
        s = {name: next(g for g in analyse_gaps(i)[0] if g.skill_id == "databases")
             for name, i in (("base", base), ("soon", soon), ("later", later))}
        assert s["soon"].priority_score > s["later"].priority_score > s["base"].priority_score
        assert any("in 9 day(s)" in r for r in s["soon"].reasons)

    def test_interest_priority_matters(self, kb, cmap):
        a = analyse_gaps(make_inputs(kb, cmap, goals=[("ai_ml", 1), ("software_engineering", 2)]))[0]
        b = analyse_gaps(make_inputs(kb, cmap, goals=[("software_engineering", 1), ("ai_ml", 2)]))[0]
        ml_a = next(g for g in a if g.skill_id == "machine_learning")
        ml_b = next(g for g in b if g.skill_id == "machine_learning")
        assert ml_a.priority_score > ml_b.priority_score

    @pytest.mark.parametrize("hours,cap", [(None, 3), (4, 1), (12, 2), (18, 3), (40, 5)])
    def test_capacity_from_available_time(self, hours, cap):
        assert high_priority_capacity(hours) == cap

    def test_high_tier_respects_capacity_and_prerequisites(self, kb, cmap):
        current = {**cur("programming", 50), **cur("data_structures", 45), **cur("algorithms", 40)}
        for hours in (6, 12, 18, 30):
            gaps, cap = analyse_gaps(make_inputs(kb, cmap, current=current, hours=hours))
            high = [g for g in gaps if g.tier is PriorityTier.HIGH]
            assert len(high) <= cap
            order = [g.skill_id for g in gaps]
            for g in gaps:
                for pre in kb.get_skill(g.skill_id).prerequisites:
                    if pre in order and next(x for x in gaps if x.skill_id == pre).tier is not PriorityTier.NOT_NEEDED:
                        assert order.index(pre) < order.index(g.skill_id), (hours, pre, g.skill_id)

    def test_dependent_never_above_prerequisite_tier(self, kb, cmap):
        gaps, _ = analyse_gaps(make_inputs(kb, cmap, goals=[("ai_ml", 1)], hours=6))
        rank = {PriorityTier.HIGH: 0, PriorityTier.MEDIUM: 1, PriorityTier.LATER: 2, PriorityTier.NOT_NEEDED: -1}
        tier = {g.skill_id: g.tier for g in gaps}
        for g in gaps:
            for pre in kb.get_skill(g.skill_id).prerequisites:
                if pre in tier and tier[pre] is not PriorityTier.NOT_NEEDED:
                    assert rank[tier[pre]] <= rank[g.tier]

    def test_strong_skills_not_prioritised(self, kb, cmap):
        gaps, _ = analyse_gaps(make_inputs(kb, cmap, current=cur("programming", 95, "high")))
        prog = next(g for g in gaps if g.skill_id == "programming")
        assert prog.tier is PriorityTier.NOT_NEEDED and prog.rank is None
        assert "Meets the advanced target" in prog.reasons[0]

    def test_every_prioritised_skill_is_explained(self, kb, cmap):
        gaps, _ = analyse_gaps(make_inputs(kb, cmap, current=cur("algorithms", 50)))
        for g in gaps:
            assert g.reasons, g.skill_id

    def test_self_rating_and_projects_never_change_scores(self, kb, cmap):
        base = make_inputs(kb, cmap, current=cur("databases", 50))
        claimed = replace(base, current=cur("databases", 50, rating=5), projects={"databases": ("Library DB",)})
        a = next(g for g in analyse_gaps(base)[0] if g.skill_id == "databases")
        b = next(g for g in analyse_gaps(claimed)[0] if g.skill_id == "databases")
        assert (a.priority_score, a.status, a.current_score) == (b.priority_score, b.status, b.current_score)
        assert any("5/5" in r for r in b.reasons) and any("Library DB" in r for r in b.reasons)


# =========================================================================== service integration
class TestService:
    def _setup(self, svc):
        p = svc.profile
        p.set_career_interests(SID, ["software_engineering", "ai_ml"])
        algo = p.register_subject(SID, "CS2101")
        p.add_assessment_result(algo.id, "quiz", 4, 10, assessment_date="2026-08-10")
        p.add_assessment_result(algo.id, "mid_semester", 12, 30, assessment_date="2026-09-20")
        p.add_upcoming_assessment(algo.id, "end_semester", "2026-11-20")
        p.add_project(SID, "Chat app", ["programming", "Software Tools and Development"])
        svc.assessment.declare_skill(SID, "databases", 4)
        return algo

    def test_end_to_end_report(self, svc):
        self._setup(svc)
        report = svc.analyse(SID)
        assert [g["goal_id"] for g in report.goals] == ["software_engineering", "ai_ml"]
        assert "algorithms" in report.weak_skills
        assert "databases" in report.missing_skills  # self-rating alone is not evidence
        assert report.high_priority and len(report.high_priority) <= report.high_priority_capacity == 2
        algo = report.gap("algorithms")
        assert any("end-semester in 14 day(s)" in r for r in algo.reasons)
        assert report.gap("software_tools").projects == ("Chat app",)
        listed = (set(report.strong_skills) | set(report.weak_skills) | set(report.missing_skills)
                  | set(report.unconfirmed_skills))
        assert listed == {g.skill_id for g in report.gaps}
        assert set(report.high_priority) | set(report.medium_priority) | set(report.later) == \
            {g.skill_id for g in report.gaps if g.tier is not PriorityTier.NOT_NEEDED}

    def test_same_inputs_same_output(self, svc):
        self._setup(svc)
        a = gap_report_to_dict(svc.analyse(SID))
        b = gap_report_to_dict(svc.analyse(SID))
        assert a == b and a["input_fingerprint"] == b["input_fingerprint"]

    def test_fingerprint_changes_with_inputs(self, svc):
        self._setup(svc)
        before = svc.analyse(SID).input_fingerprint
        svc.profile.set_weekly_study_hours(SID, 20, confirmed=True)
        assert svc.analyse(SID).input_fingerprint != before

    def test_explicit_goal_and_unknown_goal(self, svc):
        report = svc.analyse(SID, goals=["product_management"])
        assert report.goals[0]["goal_id"] == "product_management"
        assert "product_thinking" in report.missing_skills
        with pytest.raises(ValueError, match="Unknown goal"):
            svc.analyse(SID, goals=["astronaut"])

    def test_undefined_goal_noted_not_invented(self, svc):
        report = svc.analyse(SID, goals=["other"])
        assert report.gaps == ()
        assert any("Other" in n for n in report.notes)

    def test_only_taxonomy_skills_appear(self, svc, kb):
        self._setup(svc)
        ids = {s.id for s in kb.get_skills()}
        assert {g.skill_id for g in svc.analyse(SID).gaps} <= ids

    def test_report_json_contract(self, svc):
        self._setup(svc)
        data = json.loads(json.dumps(gap_report_to_dict(svc.analyse(SID))))
        for key in ("schema_version", "input_fingerprint", "goals", "disclaimer", "gaps", "strong_skills",
                    "weak_skills", "missing_skills", "high_priority", "medium_priority", "later", "notes"):
            assert key in data
        g = data["gaps"][0]
        for key in ("current_score", "required_score", "gap", "reliability", "prerequisites", "components",
                    "tier", "rank", "reasons"):
            assert key in g


# =========================================================================== profile additions
class TestProfileAdditions:
    def test_projects(self, svc):
        p = svc.profile
        proj = p.add_project(SID, "Expense tracker", ["programming", "Databases"], url="https://example.com/x",
                             completed_on="2026-06-01")
        assert proj.skills == ("databases", "programming")
        with pytest.raises(ProfileValidationError, match="Unknown skill"):
            p.add_project(SID, "x", ["juggling"])
        with pytest.raises(ProfileValidationError, match="http"):
            p.add_project(SID, "x", ["programming"], url="ftp://x")
        p.remove_project(proj.id)
        assert p.list_projects(SID) == []

    def test_upcoming_assessments(self, svc):
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        with pytest.raises(ProfileValidationError, match="past"):
            p.add_upcoming_assessment(sub.id, "end_semester", "2026-10-01")
        u = p.add_upcoming_assessment(sub.id, "end_semester", "2026-11-25")
        assert (u.course_code, u.scheduled_date) == ("CS2101", "2026-11-25")
        assert "upcoming_assessments" in p.export_student_data(SID)
        p.remove_upcoming_assessment(u.id)
        assert p.list_upcoming_assessments(SID) == []

"""Tests for the Progress, Mastery and Adaptation Engine (Module 9). No LLM, no network."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from learnmate.assessment import AssessmentService
from learnmate.buddy import BuddyService
from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.llm import LLMClient, LLMSettings
from learnmate.profile import ConfirmationRequiredError, StudentProfileService
from learnmate.progress import (
    EventType,
    MasteryInput,
    MasteryStatus,
    ProgressError,
    ProgressService,
    build_history,
    classify_change,
    decide_mastery,
    diff_tasks,
)
from learnmate.roadmap import RoadmapService
from learnmate.skill_gap import SkillGapService

ROOT = Path(__file__).resolve().parents[1]
SID = "2501CS99"


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.from_dir(ROOT / "data")


class Clock:
    def __init__(self, t="2026-11-02T10:00:00+00:00"):
        self.t = t

    def __call__(self):
        return self.t


def make(kb, hours=10.0, clock=None):
    conn = connect(":memory:")
    clock = clock or Clock()
    profile = StudentProfileService(conn, kb, clock=clock)
    profile.create_student(SID, "Asha Kumari", academic_year=2, current_semester=3, consent=True,
                           weekly_study_hours=hours)
    profile.set_career_interests(SID, ["software_engineering"])
    roadmaps = RoadmapService(conn, SkillGapService(conn, AssessmentService(conn, profile, kb)))
    return ProgressService(conn, roadmaps), clock


def mi(**kw):
    base = dict(skill_id="algorithms", skill_name="Algorithms", score=None, reliability="none", graded_count=0,
                diagnostic_count=0, diagnostic_level_passed=0, high_graded_results=0, completed_courses=())
    base.update(kw)
    return MasteryInput(**base)


# =========================================================================== mastery rules (pure)
class TestMasteryRules:
    def test_no_evidence_is_not_assessed(self):
        assert decide_mastery(mi()).status is MasteryStatus.NOT_ASSESSED

    def test_course_completion_alone_is_not_mastery(self):
        d = decide_mastery(mi(completed_courses=("CS2101",)))
        assert d.status is MasteryStatus.NOT_ASSESSED
        assert "completion alone is not counted" in d.reason

    @pytest.mark.parametrize("score,rel,expected", [
        (40, "high", MasteryStatus.BEGINNER), (60, "medium", MasteryStatus.DEVELOPING),
        (90, "low", MasteryStatus.DEVELOPING), (75, "medium", MasteryStatus.PROFICIENT),
        (90, "high", MasteryStatus.PROFICIENT),
    ])
    def test_thresholds(self, score, rel, expected):
        assert decide_mastery(mi(score=score, reliability=rel, graded_count=2)).status is expected

    def test_demonstrated_mastery_needs_hard_evidence(self):
        assert decide_mastery(mi(score=90, reliability="high", diagnostic_count=1,
                                 diagnostic_level_passed=3)).status is MasteryStatus.DEMONSTRATED_MASTERY
        assert decide_mastery(mi(score=90, reliability="medium", graded_count=2,
                                 high_graded_results=2)).status is MasteryStatus.DEMONSTRATED_MASTERY
        d = decide_mastery(mi(score=90, reliability="high", graded_count=2, high_graded_results=1))
        assert d.status is MasteryStatus.PROFICIENT and "also needs" in d.reason

    def test_deterministic(self):
        x = mi(score=72, reliability="medium", graded_count=3)
        assert decide_mastery(x) == decide_mastery(x)


# =========================================================================== history (pure)
class TestHistory:
    def test_classify(self):
        assert [classify_change(None, 50), classify_change(50, 60), classify_change(60, 40), classify_change(50, 53)] \
            == ["first", "improved", "declined", "stable"]

    def test_superseded_kept_but_not_compared(self):
        raw = [
            {"skill_id": "a", "date": "2026-08-01", "assessment_type": "exam:quiz", "family": "X quiz", "score": 40,
             "source": "self_declared", "ref": "r:1", "status": "superseded"},
            {"skill_id": "a", "date": "2026-08-01", "assessment_type": "exam:quiz", "family": "X quiz", "score": 45,
             "source": "self_declared", "ref": "r:2", "status": "active"},
            {"skill_id": "a", "date": "2026-09-01", "assessment_type": "exam:quiz", "family": "X quiz", "score": 70,
             "source": "self_declared", "ref": "r:3", "status": "active"},
        ]
        h = build_history(raw)
        assert [e.change for e in h] == ["corrected", "first", "improved"]
        assert h[2].previous_score == 45 and h[2].attempt == 2


# =========================================================================== service
class TestEvidenceAndMastery:
    def test_history_never_overwritten(self, kb):
        svc, clock = make(kb)
        p = svc.profile
        sub = p.register_subject(SID, "CS2101")
        r1 = p.add_assessment_result(sub.id, "quiz", 4, 10, assessment_date="2026-08-21")
        p.correct_assessment_result(r1.id, {"obtained_marks": 5}, confirmed=True)
        p.add_assessment_result(sub.id, "quiz", 8, 10, assessment_date="2026-10-01")
        h = svc.evidence_history(SID, "algorithms")
        assert [e.score for e in h] == [40.0, 50.0, 80.0]
        assert h[0].status == "superseded" and h[-1].previous_score == 50.0 and h[-1].change == "improved"
        assert all(e.date and e.source and e.ref for e in h)

    def test_mastery_history_append_only(self, kb):
        svc, clock = make(kb)
        sub = svc.profile.register_subject(SID, "CS2101")
        svc.profile.add_assessment_result(sub.id, "quiz", 4, 10, assessment_date="2026-08-21")
        svc.refresh_mastery(SID)
        n = len(svc.mastery_history(SID))
        svc.refresh_mastery(SID)
        assert len(svc.mastery_history(SID)) == n  # unchanged evidence adds nothing
        svc.profile.add_assessment_result(sub.id, "mid_semester", 27, 30, assessment_date="2026-09-25")
        svc.refresh_mastery(SID)
        assert len(svc.mastery_history(SID, "algorithms")) == 2
        with pytest.raises(sqlite3.DatabaseError):
            svc.conn.execute("UPDATE skill_mastery_history SET status = 'proficient'")

    def test_completed_course_without_results_not_mastery(self, kb):
        svc, _ = make(kb)
        sub = svc.profile.register_subject(SID, "CS2101")
        svc.profile.update_subject(sub.id, {"completion_status": "completed"}, confirmed=True)
        d = next(x for x in svc.compute_mastery(SID) if x.skill_id == "algorithms")
        assert d.status is MasteryStatus.NOT_ASSESSED and d.completed_courses == ("CS2101",)
        dash = svc.dashboard(SID)
        assert any(c["course_code"] == "CS2101" and c["status"] == "completed" for c in dash["course_completion"])
        assert dash["mastery_counts"]["proficient"] == 0


def _with_roadmap(kb):
    svc, clock = make(kb)
    sub = svc.profile.register_subject(SID, "CS2101")
    svc.profile.add_assessment_result(sub.id, "quiz", 4, 10, assessment_date="2026-08-21")
    rm = svc.roadmaps.generate(SID)
    svc.roadmaps.publish(rm.id)
    clock.t = "2026-11-03T10:00:00+00:00"
    return svc, clock, sub, rm


class TestEvents:
    def test_events_idempotent_and_reflected(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        svc.detect_events(SID)
        weak = [e for e in svc.list_events(SID) if e.event_type is EventType.WEAK_EXAM_RESULT]
        assert len(weak) == 1 and weak[0].status == "addressed"  # already reflected in the roadmap
        svc.profile.add_assessment_result(sub.id, "quiz", 9, 10, assessment_date="2026-11-03")
        first = svc.detect_events(SID)
        assert any(e.event_type is EventType.IMPROVED_SCORE for e in first)
        assert svc.detect_events(SID) == []

    def test_all_event_kinds(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        p = svc.profile
        p.set_weekly_study_hours(SID, 6, confirmed=True)
        p.set_career_interests(SID, ["ai_ml"], confirmed=True)
        p.add_project(SID, "Chat app", skills=["programming"], completed_on="2026-11-01")
        svc.memory.set_task_status(rm.id, rm.content["tasks"][0]["id"], "missed")
        svc.memory.set_task_status(rm.id, rm.content["tasks"][1]["id"], "done")
        kinds = {e.event_type for e in svc.detect_events(SID)}
        assert {EventType.AVAILABILITY_CHANGED, EventType.CAREER_GOAL_CHANGED, EventType.PROJECT_COMPLETED,
                EventType.MISSED_TASKS, EventType.TASK_COMPLETED} <= kinds


class TestAdaptation:
    def test_current_when_nothing_changed(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        assert svc.check_for_adaptation(SID)["status"] == "current"

    def test_no_roadmap(self, kb):
        svc, _ = make(kb)
        assert svc.check_for_adaptation(SID)["status"] == "no_active_roadmap"

    def test_pipeline_traceable_and_needs_confirmation(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        svc.profile.set_weekly_study_hours(SID, 6, confirmed=True)
        res = svc.check_for_adaptation(SID)
        assert res["status"] == "proposed" and len(res["steps"]) == 8
        p = res["proposal"]
        assert any(o["kind"] == "hours_changed" for o in p.outdated)
        assert any(e["event_type"] == "availability_changed" for e in p.events)
        assert "stays active" in p.explanation
        assert svc.roadmaps.get_active(SID).id == rm.id  # nothing replaced yet
        with pytest.raises(ConfirmationRequiredError):
            svc.accept_proposal(p.id)
        new = svc.accept_proposal(p.id, confirmed=True)
        assert svc.roadmaps.get_active(SID).id == new.id
        assert svc.roadmaps.get(rm.id).status.value == "superseded"  # old version preserved
        assert svc.get_proposal(p.id).resulting_roadmap_id == new.id
        assert svc.memory.change_reasons(new.id)
        assert all(e.status == "addressed" for e in svc.list_events(SID) if e.proposal_id == p.id)
        with pytest.raises(ProgressError):
            svc.accept_proposal(p.id, confirmed=True)

    def test_same_inputs_same_proposal(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        svc.profile.set_weekly_study_hours(SID, 6, confirmed=True)
        a = svc.check_for_adaptation(SID)["proposal"]
        b = svc.check_for_adaptation(SID)["proposal"]
        assert a.id == b.id and a.diff == b.diff and a.explanation == b.explanation

    def test_declined_not_reproposed(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        svc.profile.set_weekly_study_hours(SID, 6, confirmed=True)
        p = svc.check_for_adaptation(SID)["proposal"]
        svc.decline_proposal(p.id, "I prefer my current plan")
        assert svc.roadmaps.get_active(SID).id == rm.id
        assert any(e.event_type is EventType.RECOMMENDATION_REJECTED for e in svc.list_events(SID))
        assert svc.check_for_adaptation(SID)["status"] == "declined_before"

    def test_missed_task_makes_plan_outdated(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        svc.memory.set_task_status(rm.id, rm.content["tasks"][0]["id"], "missed")
        p = svc.check_for_adaptation(SID)["proposal"]
        assert p and any(o["kind"] == "missed" for o in p.outdated)

    def test_done_task_not_repeated_and_not_mastery(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        task = next(t for t in rm.content["tasks"] if t["kind"] == "academic" and "part" not in t["topic"])
        before = {d.skill_id: d.status for d in svc.compute_mastery(SID)}
        svc.memory.set_task_status(rm.id, task["id"], "done")
        p = svc.check_for_adaptation(SID)["proposal"]
        new = svc.accept_proposal(p.id, confirmed=True) if p else svc.roadmaps.generate(SID)
        assert task["topic_id"] not in {t.get("topic_id") for t in new.content["tasks"] if t["kind"] == "academic"}
        assert any("still needed before they count as mastered" in n for n in new.content["notes"])
        assert {d.skill_id: d.status for d in svc.compute_mastery(SID)} == before

    def test_diff(self):
        old = [{"kind": "academic", "topic_id": "t1", "course_code": "C", "estimated_minutes": 60, "topic": "A"}]
        new = old + [{"kind": "placement", "topic_id": "t2", "skill_id": "s", "estimated_minutes": 30, "topic": "B"}]
        d = diff_tasks(old, new)
        assert d["added"] == ["B"] and d["removed"] == [] and d["minutes_after"] == 90


class TestDashboard:
    def test_dashboard_shape(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        svc.memory.set_task_status(rm.id, rm.content["tasks"][0]["id"], "done")
        d = svc.dashboard(SID)
        for key in ("subject_progress", "skill_progress", "weekly_activity", "milestones", "pending_tasks",
                    "mastery_counts", "next_action", "course_completion", "consistency"):
            assert key in d
        assert d["weekly_activity"][-1]["tasks_done"] == 1 and d["weekly_activity"][-1]["minutes_done"] > 0
        assert len(d["pending_tasks"]) == len(rm.content["tasks"]) - 1
        assert "supporting extension" in d["scope_note"]

    def test_next_action_without_hours(self, kb):
        svc, _ = make(kb, hours=None)
        assert svc.dashboard(SID)["next_action"]["action"] == "set_hours"


class TestBuddyIntegration:
    def test_progress_question_proposes_adaptation(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        b = BuddyService(svc.conn, svc.roadmaps, LLMClient(LLMSettings(model=None, api_key=None)))
        b.onboarding.skip(SID)
        svc.profile.set_weekly_study_hours(SID, 6, confirmed=True)
        reply = b.handle(SID, "how am I doing?")
        assert any(c.kind == "progress" for c in reply.cards)
        act = next(a for a in reply.proposed_actions if a.action_type == "accept_adaptation")
        assert b.roadmaps.get_active(SID).id == rm.id
        out = b.confirm_action(SID, act.id)
        assert "now your active roadmap" in out.text and b.roadmaps.get_active(SID).id != rm.id

    def test_cancel_declines(self, kb):
        svc, clock, sub, rm = _with_roadmap(kb)
        b = BuddyService(svc.conn, svc.roadmaps, LLMClient(LLMSettings(model=None, api_key=None)))
        b.onboarding.skip(SID)
        svc.profile.set_weekly_study_hours(SID, 6, confirmed=True)
        act = next(a for a in b.handle(SID, "am I on track?").proposed_actions if a.action_type == "accept_adaptation")
        b.cancel_action(SID, act.id)
        assert b.progress.list_proposals(SID)[-1].status == "declined"
        assert b.roadmaps.get_active(SID).id == rm.id

"""End-to-end student journey (Module 12), on SIMULATED sample data, through the real services.

Register -> Add Academic Records -> Assess Skills -> Identify Gaps -> Generate Learning Roadmap ->
Chat with AI Buddy -> Save Progress -> Update Career Goals -> Receive New Recommendations.

The AI model is a fake LiteLLM completion function: no network, no key.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from learnmate.assessment import AssessmentService
from learnmate.buddy import BuddyService
from learnmate.db import connect
from learnmate.journey import JourneyService
from learnmate.knowledge_base import KnowledgeBase
from learnmate.llm import LLMClient, LLMSettings, UsageLog
from learnmate.profile import ConfirmationRequiredError, ConsentRequiredError, StudentProfileService
from learnmate.roadmap import RoadmapService
from learnmate.skill_gap import SkillGapService

ROOT = Path(__file__).resolve().parents[1]
SID = "SIM-E2E-01"


class Clock:
    def __init__(self, t: str):
        self.t = t

    def __call__(self):
        return self.t


class FakeModel:
    def __init__(self):
        self.calls = 0
        self.fail_next = False

    def __call__(self, **kw):
        self.calls += 1
        if self.fail_next:
            self.fail_next = False
            raise TimeoutError("simulated timeout")
        return {"choices": [{"message": {"content": json.dumps({"reply": "Let's start with recurrences this week."})}}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}}


def services(path, clock, model):
    conn = connect(path)
    kb = KnowledgeBase.from_dir(ROOT / "data")
    profile = StudentProfileService(conn, kb, clock=clock)
    roadmaps = RoadmapService(conn, SkillGapService(conn, AssessmentService(conn, profile, kb)))
    llm = LLMClient(LLMSettings(model="openrouter/test/model", api_key="sk-test", max_retries=0), model,
                    sleep=lambda s: None)
    return BuddyService(conn, roadmaps, llm)


def answer_diagnostic(assessment, sid, skill, correct_first: int):
    """Answer the adaptive diagnostic: the first N questions correctly, then wrongly."""
    session, q = assessment.start_diagnostic(sid, skill, simulated=True)
    n = 0
    while q is not None:
        bank_q = assessment.bank.get(q.id)
        pick = bank_q.answer_index if n < correct_first else (bank_q.answer_index + 1) % len(bank_q.options)
        fb = assessment.submit_answer(session.id, q.id, pick)
        n += 1
        q = fb.next_question
        if fb.session_finished:
            break
    return session.id


def test_full_student_journey(tmp_path):
    db = tmp_path / "journey.sqlite3"
    clock = Clock("2026-11-06T10:00:00+05:30")
    model = FakeModel()
    b = services(db, clock, model)
    p, a, gaps, rs = b.profile, b.roadmaps.assessment, b.roadmaps.gaps, b.roadmaps

    # 1. Register (consent is required; data marked simulated)
    with pytest.raises(ConsentRequiredError):
        p.create_student(SID, "Sim Student", academic_year=2, current_semester=3, consent=False)
    p.create_student(SID, "Sim Student", academic_year=2, current_semester=3, consent=True, data_source="simulated")
    journey = JourneyService(b.conn)
    assert journey.progress(SID)["done"] == 1

    # 2. Add academic records: credits come from the verified knowledge base
    algo = p.register_subject(SID, "CS2101", data_source="simulated")
    dm = p.register_subject(SID, "CS2104", data_source="simulated")
    assert algo.official_credits == 4.5 and algo.official_credits_verified
    p.add_assessment_result(algo.id, "quiz", 6, 10, assessment_date="2026-08-21", data_source="simulated")
    r = p.add_assessment_result(dm.id, "mid_semester", 12, 30, assessment_date="2026-09-25", data_source="simulated")
    assert r.percentage == 40.0
    p.add_challenge(SID, "academics_placement_balance", "Hard to fit DSA practice around coursework",
                    data_source="simulated")
    p.set_career_interests(SID, ["software_engineering"], data_source="simulated")
    p.set_weekly_study_hours(SID, 12, confirmed=True)
    perf = {sp.course_code: sp for sp in a.analyse_exam_performance(SID)}
    assert perf["CS2104"].latest_percentage == 40.0

    # 3. Assess skills (adaptive diagnostic graded in Python)
    sess = answer_diagnostic(a, SID, "algorithms", correct_first=2)
    assert a.get_session(sess).status == "completed"
    report = a.generate_report(SID)
    algo_skill = next(s for s in report.skills if s.skill_id == "algorithms")
    assert algo_skill.diagnostic_count >= 1

    # 4. Identify gaps (deterministic: same inputs, same fingerprint)
    g1, g2 = gaps.analyse(SID), gaps.analyse(SID)
    assert g1.input_fingerprint == g2.input_fingerprint and g1.high_priority
    assert any(g.skill_id == "algorithms" for g in g1.gaps)

    # 5. Generate a learning roadmap, validated by the rule engine, published with confirmation
    rm = rs.generate(SID)
    assert rm.status.value == "validated" and rm.passed_validation
    rs.publish(rm.id)
    assert rs.get_active(SID).id == rm.id
    assert rm.weekly_minutes_scheduled <= rm.weekly_minutes_available

    # 6. Chat with the AI buddy (fake model through LiteLLM's interface), then survive a model failure
    b.onboarding.skip(SID)
    reply = b.handle(SID, "What should I focus on in Algorithm this week?")
    assert reply.text and model.calls == 1
    model.fail_next = True
    fallback = b.handle(SID, "And how should I revise for discrete maths?")
    assert fallback.text                       # deterministic built-in answer instead of an error
    usage = UsageLog(b.conn).summary()
    assert usage["calls"] >= 2 and usage["total_tokens"] >= 940 and usage["errors"]

    # 7. Save progress: a task done and a study preference remembered, then a NEW session sees them
    first = rm.content["tasks"][0]["id"]
    b.memory.store.set_task_status(rm.id, first, "done")
    b.handle(SID, "Please explain things step by step")
    pending = [x for x in b.pending_actions(SID) if x.action_type == "remember"]
    if pending:
        b.confirm_action(SID, pending[0].id)
    clock.t = "2026-11-07T19:00:00+05:30"     # next day: a new session
    b2 = services(db, clock, model)
    assert b2.memory.store.task_statuses(rm.id)[first]["status"] == "done"
    assert b2.history(SID)                     # previous conversation persisted
    assert b2.roadmaps.get_active(SID).id == rm.id

    # 8. Update career goals (replacing needs confirmation)
    with pytest.raises(ConfirmationRequiredError):
        b2.profile.set_career_interests(SID, ["ai_ml", "software_engineering"])
    b2.profile.set_career_interests(SID, ["ai_ml", "software_engineering"], confirmed=True)

    # 9. Receive new recommendations everywhere the goal matters
    g3 = b2.roadmaps.gaps.analyse(SID)
    assert {"machine_learning", "linear_algebra"} & {g.skill_id for g in g3.gaps}
    assert g3.input_fingerprint != g1.input_fingerprint
    check = b2.progress.check_for_adaptation(SID)
    assert check["status"] == "proposed"
    assert any(o["kind"] == "goal_changed" for o in check["proposal"].outdated)
    new_rm = b2.progress.accept_proposal(check["proposal"].id, confirmed=True)
    assert b2.roadmaps.get_active(SID).id == new_rm.id and b2.roadmaps.get(rm.id).status.value == "superseded"
    career = b2.career.preview_roadmap(SID)
    assert career["target_position"][0]["domain"] == "AI and Machine Learning"
    b2.contests.save_profile(SID, experience="tried", self_level="beginner", language="Python",
                             known_topics=["implementation", "sorting"], weekly_practice_hours=3)
    contests = b2.contests.recommendations(SID)
    assert contests["categories"]["recommended"] and all(m["data_status"] == "demo"
                                                         for v in contests["categories"].values() for m in v)
    assert journey.progress(SID)["done"] == 8   # every setup step reached through normal use


def test_incomplete_student_is_never_forced(tmp_path):
    """A student with only a profile can use every service without errors or invented data."""
    b = services(tmp_path / "min.sqlite3", Clock("2026-11-06T10:00:00+05:30"), FakeModel())
    b.profile.create_student(SID, "Min", academic_year=1, current_semester=1, consent=True)
    assert b.progress.dashboard(SID)["next_action"]["action"] == "set_hours"
    assert b.roadmaps.gaps.analyse(SID).gaps == ()
    assert b.career.career_progress(SID)["next_action"]["action"] == "explore"
    assert b.progress.check_for_adaptation(SID)["status"] == "no_active_roadmap"
    j = JourneyService(b.conn)
    j.skip(SID, "exams")
    assert j.progress(SID)["finished"] == 2
    with pytest.raises(ValueError):
        j.skip(SID, "profile")

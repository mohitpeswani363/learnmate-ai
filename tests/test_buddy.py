"""Tests for the Personal AI Buddy (Module 7). The LLM is mocked; no network calls."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from learnmate.assessment import AssessmentService
from learnmate.buddy import BuddyService, Intent, check_reply, detect_intents
from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.llm import LLMClient, LLMSettings
from learnmate.profile import StudentProfileService
from learnmate.roadmap import RoadmapService
from learnmate.skill_gap import SkillGapService

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-11-06T10:00:00+00:00"
SID = "2501CS99"


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.from_dir(ROOT / "data")


class FakeLLM:
    """Completion function returning queued JSON replies and recording every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0) if self.replies else {"reply": "Let's work on it."}
        if isinstance(reply, Exception):
            raise reply
        return {"choices": [{"message": {"content": json.dumps(reply) if isinstance(reply, dict) else reply}}]}


def make_buddy(kb, fake: FakeLLM | None = None, hours=None) -> BuddyService:
    conn = connect(":memory:")
    profile = StudentProfileService(conn, kb, clock=lambda: NOW)
    profile.create_student(SID, "Asha Kumari", academic_year=2, current_semester=3, consent=True,
                           weekly_study_hours=hours)
    roadmaps = RoadmapService(conn, SkillGapService(conn, AssessmentService(conn, profile, kb)))
    settings = LLMSettings(model="openrouter/test/model", api_key="sk-test", max_retries=0) if fake else \
        LLMSettings(model=None, api_key=None)
    return BuddyService(conn, roadmaps, LLMClient(settings, fake, sleep=lambda s: None))


def seed_academics(b: BuddyService):
    p = b.profile
    p.set_career_interests(SID, ["software_engineering"])
    algo = p.register_subject(SID, "CS2101")
    p.add_assessment_result(algo.id, "quiz", 6, 10, assessment_date="2026-08-21")
    p.add_assessment_result(algo.id, "mid_semester", 15, 30, assessment_date="2026-09-24")
    disc = p.register_subject(SID, "CS2104")
    p.add_assessment_result(disc.id, "mid_semester", 12, 30, assessment_date="2026-09-25")
    b.onboarding.skip(SID)
    return algo, disc


def numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


# =========================================================================== intents
@pytest.mark.parametrize("text,intent", [
    ("explain how dijkstra works", Intent.ACADEMIC_DOUBT),
    ("I'm struggling with discrete maths", Intent.SUBJECT_DIFFICULTY),
    ("I got 12/30 in the mid-sem", Intent.EXAM_PERFORMANCE),
    ("I never have time, too much workload", Intent.TIME_MANAGEMENT),
    ("what should i study this week", Intent.STUDY_PLANNING),
    ("should I do an MBA or higher studies?", Intent.CAREER_EXPLORATION),
    ("how do I update my resume", Intent.RESUME_PROJECTS),
    ("my codeforces rating is stuck", Intent.COMPETITIVE_PROGRAMMING),
    ("am I on track?", Intent.PROGRESS_REVIEW),
    ("I keep procrastinating", Intent.MOTIVATION),
    ("hello", Intent.GREETING),
    ("who won the cricket match", Intent.GENERAL),
    ("I feel hopeless and want to die", Intent.WELLBEING),
])
def test_intents(kb, text, intent):
    assert detect_intents(text, kb).primary is intent


def test_course_nicknames_resolve_to_real_courses(kb):
    r = detect_intents("dbms and coa are hard, also CS2101", kb)
    assert set(r.mentioned_courses) == {"CS2202", "CS2102", "CS2101"}
    assert detect_intents("CS9999 is hard", kb).mentioned_courses == ()


# =========================================================================== evidence-based answers
class TestOfflineAnswers:
    def test_exam_answer_uses_only_saved_numbers(self, kb):
        b = make_buddy(kb)
        seed_academics(b)
        r = b.handle(SID, "How am I doing in my exams?")
        assert r.mode == "offline" and Intent.EXAM_PERFORMANCE in r.intents
        assert "6/10" in r.text and "15/30" in r.text and "4.5 credits" in r.text and "3 credits" in r.text
        saved = {"6", "10", "60", "15", "30", "50", "12", "40", "4.5", "3", "2101", "2104"}
        stray = {n for n in numbers(r.text.split("Your next step")[0]) if n not in saved}
        assert stray == set(), stray
        assert "can't tell which topics are weak from overall scores" in r.text
        assert r.recommendations

    def test_recommendation_structure(self, kb):
        b = make_buddy(kb, hours=10)
        seed_academics(b)
        r = b.handle(SID, "I'm struggling with discrete maths")
        rec = r.recommendations[0]
        assert rec.subject_or_skill.startswith("CS2104")
        for field in (rec.problem, rec.action, rec.resource, rec.expected_outcome, rec.progress_measure):
            assert field
        assert rec.evidence and rec.minutes > 0 and rec.priority in ("high", "medium", "low")

    def test_missing_data_is_said_not_invented(self, kb):
        b = make_buddy(kb)
        b.onboarding.skip(SID)
        r = b.handle(SID, "How am I doing in my exams?")
        assert "don't have any subjects or marks saved" in r.text
        assert any(c.source == "missing" for c in r.cards)

    def test_wellbeing_safe_reply_without_llm(self, kb):
        fake = FakeLLM()
        b = make_buddy(kb, fake)
        b.onboarding.skip(SID)
        r = b.handle(SID, "I feel hopeless, I can't go on")
        assert "14416" in r.text and fake.calls == []

    def test_unrelated_redirect(self, kb):
        b = make_buddy(kb)
        b.onboarding.skip(SID)
        assert "coursework" in b.handle(SID, "who won the cricket match").text


# =========================================================================== LLM path
class TestLLMPath:
    def test_llm_reply_used_and_context_is_scoped(self, kb):
        fake = FakeLLM({"reply": "Your CS2104 mid-sem was 12/30 (40%). Start with logic and proofs.",
                        "uncertain": ["No topic marks for CS2104"], "follow_up_question": "Want a plan?",
                        "actions": []})
        b = make_buddy(kb, fake)
        seed_academics(b)
        r = b.handle(SID, "I'm struggling with discrete maths")
        assert r.mode == "llm" and "12/30" in r.text and r.uncertain == ("No topic marks for CS2104",)
        context = fake.calls[0]["messages"][1]["content"]
        assert "CS2104" in context and '"career"' not in context      # only relevant sections
        assert len(context) < 12000                                     # never the whole database
        assert fake.calls[0]["response_format"] == {"type": "json_object"}

    def test_career_question_does_not_send_marks(self, kb):
        fake = FakeLLM({"reply": "You're interested in Software Engineering. Let's look at your skill gaps."})
        b = make_buddy(kb, fake)
        seed_academics(b)
        b.handle(SID, "Which career options fit me?")
        context = fake.calls[0]["messages"][1]["content"]
        assert '"career"' in context and '"results"' not in context

    def test_fabricated_marks_are_withheld(self, kb):
        fake = FakeLLM({"reply": "You scored 95% in CS2104 and got grade AA, great job!"})
        b = make_buddy(kb, fake)
        seed_academics(b)
        r = b.handle(SID, "How did I do in discrete maths exams?")
        assert r.mode == "offline" and "95" not in r.text
        assert any("not in your saved records" in n for n in r.notices)

    def test_fake_course_withheld(self, kb):
        fake = FakeLLM({"reply": "Take CS4999 Advanced Wizardry next semester."})
        b = make_buddy(kb, fake)
        seed_academics(b)
        r = b.handle(SID, "what should I study this week?")
        assert "CS4999" not in r.text and r.mode == "offline"

    def test_false_memory_claim_withheld(self, kb):
        fake = FakeLLM({"reply": "As you mentioned before, you love graphs."})
        b = make_buddy(kb, fake)
        seed_academics(b)
        r = b.handle(SID, "help me stay consistent")
        assert r.mode == "offline" and "mentioned before" not in r.text

    @pytest.mark.parametrize("error,notice", [("Timeout", "timed out"), ("RateLimitError", "rate-limited"),
                                              ("AuthenticationError", "API key")])
    def test_llm_failures_fall_back(self, kb, error, notice):
        exc = type(error, (Exception,), {})("boom")
        b = make_buddy(kb, FakeLLM(exc, exc, exc))
        seed_academics(b)
        r = b.handle(SID, "How am I doing in my exams?")
        assert r.mode == "offline" and "6/10" in r.text and any(notice in n for n in r.notices)

    def test_invalid_llm_json_falls_back(self, kb):
        b = make_buddy(kb, FakeLLM("not json", "still not json"))
        seed_academics(b)
        r = b.handle(SID, "How am I doing in my exams?")
        assert r.mode == "offline" and any("expected format" in n for n in r.notices)

    def test_llm_actions_must_come_from_student_words(self, kb):
        fake = FakeLLM({"reply": "Got it, I can update that.", "actions": [
            {"type": "set_weekly_hours", "params": {"hours": 40}, "reason": "invented"},
            {"type": "add_result", "params": {"subject_id": 1, "assessment_type": "quiz", "obtained": 9, "maximum": 10}},
            {"type": "delete_everything", "params": {}},
        ]})
        b = make_buddy(kb, fake)
        seed_academics(b)
        r = b.handle(SID, "I'm always short of time this month")
        assert [a.action_type for a in r.proposed_actions if a.origin == "llm"] == []

    def test_llm_valid_action_accepted_but_pending(self, kb):
        fake = FakeLLM({"reply": "Noted.", "actions": [{"type": "set_weekly_hours", "params": {"hours": 9}}]})
        b = make_buddy(kb, fake)
        seed_academics(b)
        r = b.handle(SID, "realistically I have maybe 9 hrs total, my schedule is packed")
        llm_actions = [a for a in r.proposed_actions if a.origin == "llm"]
        assert llm_actions and llm_actions[0].params == {"hours": 9.0}
        assert b.profile.get_student(SID).weekly_study_hours is None  # not saved yet


# =========================================================================== safe updates
class TestSafeUpdates:
    def test_hours_need_confirmation(self, kb):
        b = make_buddy(kb)
        seed_academics(b)
        r = b.handle(SID, "I can study 12 hours a week")
        assert [a.action_type for a in r.proposed_actions] == ["set_weekly_hours"]
        assert b.profile.get_student(SID).weekly_study_hours is None
        assert "nothing is saved until you confirm" in r.text
        done = b.handle(SID, "yes")
        assert "12" in done.text and b.profile.get_student(SID).weekly_study_hours == 12

    def test_cancel_saves_nothing(self, kb):
        b = make_buddy(kb)
        seed_academics(b)
        r = b.handle(SID, "I can study 3 hours per day")
        assert r.proposed_actions[0].params == {"hours": 21.0}
        b.handle(SID, "no")
        assert b.profile.get_student(SID).weekly_study_hours is None and b.pending_actions(SID) == []

    def test_result_from_chat_saved_as_self_declared(self, kb):
        b = make_buddy(kb)
        algo, _ = seed_academics(b)
        r = b.handle(SID, "I got 22/30 in the CS2101 end-sem")
        action = next(a for a in r.proposed_actions if a.action_type == "add_result")
        b.confirm_action(SID, action.id)
        latest = b.profile.get_assessment_history(algo.id)[-1]
        assert (latest.obtained_marks, latest.max_marks, latest.data_source.value) == (22, 30, "self_declared")

    def test_reported_credits_flagged_not_overwritten(self, kb):
        b = make_buddy(kb)
        algo, _ = seed_academics(b)
        r = b.handle(SID, "I think CS2101 is 4 credits, my exam was bad")
        action = next(a for a in r.proposed_actions if a.action_type == "report_credits")
        assert "flagged for verification" in action.summary
        b.confirm_action(SID, action.id)
        sub = b.profile.get_subject(algo.id)
        assert sub.official_credits == 4.5 and sub.credits_flag.value == "needs_verification"

    def test_challenge_and_career_proposals(self, kb):
        b = make_buddy(kb)
        seed_academics(b)
        r = b.handle(SID, "I keep procrastinating, I can't focus")
        assert any(a.action_type == "add_challenge" for a in r.proposed_actions)
        r2 = b.handle(SID, "I'm also interested in data science as a career")
        career = next(a for a in r2.proposed_actions if a.action_type == "set_career_interests")
        assert career.params["interests"] == ["software_engineering", "data_science"]

    def test_roadmap_revision_requires_two_confirmations(self, kb):
        b = make_buddy(kb, hours=10)
        seed_academics(b)
        r = b.handle(SID, "please revise my plan")
        regen = next(a for a in r.proposed_actions if a.action_type == "regenerate_roadmap")
        built = b.confirm_action(SID, regen.id)
        assert "Built roadmap" in built.text and b.roadmaps.get_active(SID) is None
        publish = built.proposed_actions[0]
        assert publish.action_type == "publish_roadmap"
        b.confirm_action(SID, publish.id)
        assert b.roadmaps.get_active(SID) is not None

    def test_yes_without_pending(self, kb):
        b = make_buddy(kb)
        seed_academics(b)
        assert "nothing waiting" in b.handle(SID, "yes").text


# =========================================================================== onboarding
class TestOnboarding:
    def test_full_flow_saves_only_after_confirmation(self, kb):
        b = make_buddy(kb)
        opening = b.open(SID)
        assert opening.mode == "onboarding" and "Nothing is saved until you confirm" in opening.text
        answers = ["CS2101 and Discrete Mathematics", "discrete maths, proofs confuse me",
                   "CS2104 mid-sem 13/30", "CS2101", "SDE internships, maybe ML", "2 hours a day",
                   "coding practice and videos", "consistency"]
        replies = [b.handle(SID, a).text for a in answers]
        assert "4.5 credits" in replies[0] and "3 credits" in replies[0]     # official credits shown, not asked
        assert all(len(re.findall(r"\?", r)) <= 2 for r in replies[:-1])      # one or two questions at a time
        summary = replies[-1]
        assert "Shall I save this?" in summary and "14 hours/week" in summary
        assert b.profile.list_subjects(SID) == [] and b.profile.get_student(SID).weekly_study_hours is None
        done = b.handle(SID, "yes")
        assert "Saved" in done.text
        st = b.profile.get_student(SID)
        assert st.weekly_study_hours == 14
        assert {s.course_code for s in b.profile.list_subjects(SID)} == {"CS2101", "CS2104"}
        assert [g.career_interest.value for g in b.profile.get_career_interests(SID)] == ["software_engineering", "ai_ml"]
        assert {c.category.value for c in b.profile.list_challenges(SID)} >= {"subject_weakness", "consistency"}

    def test_question_mid_setup_is_answered_then_resumes(self, kb):
        b = make_buddy(kb)
        b.open(SID)
        b.handle(SID, "CS2101")
        r = b.handle(SID, "What is the master theorem?")
        assert "Recurrences" in r.text and "back to setup" in r.text
        assert b.onboarding.state(SID)[1] == "difficulty"

    def test_change_before_saving(self, kb):
        b = make_buddy(kb)
        b.open(SID)
        for a in ["CS2101", "none", "skip", "CS2101", "exploring", "10 hours", "videos", "nothing"]:
            b.handle(SID, a)
        r = b.handle(SID, "change the hours")
        assert "hours a week" in r.text
        b.handle(SID, "8 hours a week")
        b.handle(SID, "videos")
        b.handle(SID, "nothing")
        b.handle(SID, "yes")
        assert b.profile.get_student(SID).weekly_study_hours == 8

    def test_skip_setup(self, kb):
        b = make_buddy(kb)
        b.open(SID)
        assert "skip setup" in b.handle(SID, "skip setup").text.lower() or not b.onboarding.is_active(SID)
        assert not b.onboarding.is_active(SID)

    def test_unknown_course_not_invented(self, kb):
        b = make_buddy(kb)
        b.open(SID)
        r = b.handle(SID, "CS2101 and CS9876")
        assert "couldn't find CS9876" in r.text


# =========================================================================== memory & history
class TestMemory:
    def test_history_persisted_and_deletable(self, kb):
        b = make_buddy(kb)
        seed_academics(b)
        b.handle(SID, "hello")
        h = b.history(SID)
        assert [m["role"] for m in h] == ["user", "assistant"]
        b.clear_history(SID)
        assert b.history(SID) == []

    def test_llm_gets_saved_history_only(self, kb):
        fake = FakeLLM({"reply": "Hi!"}, {"reply": "Sure."})
        b = make_buddy(kb, fake)
        seed_academics(b)
        b.handle(SID, "hello")
        b.handle(SID, "help me stay consistent")
        roles = [m["role"] for m in fake.calls[1]["messages"]]
        assert roles[:2] == ["system", "system"] and roles[-1] == "user" and "assistant" in roles

    def test_guard_memory_rule(self, kb):
        assert not check_reply("I remember you like graphs", "{}", "", kb).ok
        assert check_reply("I remember you like graphs", "{}", "user: I like graphs", kb).ok


def test_greeting_during_setup_does_not_answer_the_question(tmp_path):
    """Regression: 'hi there' was stored as the answer to a setup question and skipped it."""
    from learnmate.buddy.service import BuddyService
    from learnmate.db import connect
    from learnmate.profile import StudentProfileService

    conn = connect(tmp_path / "t.sqlite3")
    StudentProfileService(conn).create_student("S-GREET", "Test Student", academic_year=2, current_semester=3,
                                               consent=True, data_source="simulated")
    buddy = BuddyService(conn)
    buddy.open("S-GREET")
    before = buddy.onboarding.current_question("S-GREET")
    assert before, "setup should be active for a new student"
    reply = buddy.handle("S-GREET", "hi there")
    assert reply.mode == "onboarding"
    assert buddy.onboarding.current_question("S-GREET") == before
    assert before in reply.text


def test_new_chat_starts_fresh_but_keeps_memory(tmp_path):
    from learnmate.buddy.service import BuddyService
    from learnmate.db import connect
    from learnmate.profile import StudentProfileService

    conn = connect(tmp_path / "t.sqlite3")
    StudentProfileService(conn).create_student("S-NEW", "Test Student", academic_year=2, current_semester=3,
                                               consent=True, weekly_study_hours=10, data_source="simulated")
    buddy = BuddyService(conn)
    buddy.open("S-NEW")
    buddy.onboarding.skip_all("S-NEW") if hasattr(buddy.onboarding, "skip_all") else None
    buddy.handle("S-NEW", "How should I prepare for DSA?")
    assert buddy.session_history("S-NEW")
    total_before = len(buddy.history("S-NEW", 500))
    buddy.new_chat("S-NEW")
    fresh = buddy.session_history("S-NEW")
    assert all(m["role"] == "assistant" for m in fresh)           # only a greeting, no old messages
    assert len(buddy.history("S-NEW", 500)) >= total_before      # nothing deleted
    assert buddy.memory.store.summaries("S-NEW", 5)              # old chat summarised into memory

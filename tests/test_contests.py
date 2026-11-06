"""Tests for the Competitive Programming Contest and Opportunity Engine (Module 11). No network."""

from __future__ import annotations

import json
import socket
import sqlite3
from pathlib import Path

import pytest

from learnmate.assessment import AssessmentService
from learnmate.contests import (
    Category,
    ContestError,
    ContestRepository,
    ContestService,
    DataStatus,
    Level,
    LocalSeedProvider,
    ProviderNotAllowed,
    estimate_level,
    presentable_as_live,
    rating_level,
)
from learnmate.db import connect
from learnmate.knowledge_base import KnowledgeBase
from learnmate.profile import ConfirmationRequiredError, StudentProfileService
from learnmate.profile.errors import ProfileValidationError
from learnmate.roadmap import RoadmapService
from learnmate.skill_gap import SkillGapService

ROOT = Path(__file__).resolve().parents[1]
SID = "2501CS99"
BEGINNER_TOPICS = ["implementation", "arrays_and_strings_basics", "math_basics", "sorting", "greedy"]
INTERMEDIATE_TOPICS = BEGINNER_TOPICS + ["binary_search", "prefix_sums", "two_pointers", "hashing", "graph_traversal",
                                         "dynamic_programming", "number_theory"]


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.from_dir(ROOT / "data")


class Clock:
    def __init__(self, t="2026-11-06T10:00:00+05:30"):
        self.t = t

    def __call__(self):
        return self.t


def make(kb, *, level="beginner", topics=BEGINNER_TOPICS, hours=6.0, year=2, clock=None, **extra):
    conn = connect(":memory:")
    clock = clock or Clock()
    p = StudentProfileService(conn, kb, clock=clock)
    p.create_student(SID, "Asha Kumari", academic_year=year, current_semester=year * 2 - 1, consent=True)
    p.set_career_interests(SID, ["software_engineering"])
    cs = ContestService(conn, RoadmapService(conn, SkillGapService(conn, AssessmentService(conn, p, kb))))
    if level:
        cs.save_profile(SID, language=extra.pop("language", "C++"), experience=extra.pop("experience", "occasional"),
                        platforms=extra.pop("platforms", ["Codeforces"]), self_level=level, known_topics=topics,
                        weekly_practice_hours=hours, **extra)
    return cs, clock


def ids(rec, cat):
    return [x["contest_id"] for x in rec["categories"][cat]]


# =========================================================================== data and providers
class TestData:
    def test_seed_is_valid_and_all_demo(self, kb):
        cs, _ = make(kb, level=None)
        assert cs.repo.problems == []
        contests = cs.repo.all()
        assert len(contests) >= 12
        assert all(c.data_status is DataStatus.DEMO and "(DEMO)" in c.name for c in contests)
        assert all(c.last_verified is None and c.source.get("url") for c in contests)
        raw = json.loads((ROOT / "data" / "opportunities.json").read_text())
        assert "DEMO DATA" in raw["_meta"]["banner"]
        for field in raw["_meta"]["fields"]:
            assert all(field in c for c in raw["contests"]), field

    def test_seed_claiming_verified_is_downgraded(self, kb, tmp_path):
        raw = json.loads((ROOT / "data" / "opportunities.json").read_text())
        raw["contests"][0]["data_status"] = "verified"
        raw["contests"][0]["last_verified"] = "2026-11-05T00:00:00+00:00"
        f = tmp_path / "opps.json"
        f.write_text(json.dumps(raw))
        cs, _ = make(kb, level=None)
        repo = ContestRepository(cs.topics, [LocalSeedProvider(f)])
        assert repo.all()[0].data_status is DataStatus.DEMO

    def test_invalid_records_rejected(self, kb, tmp_path):
        raw = json.loads((ROOT / "data" / "opportunities.json").read_text())
        bad = dict(raw["contests"][0], contest_id="BAD1", end=raw["contests"][0]["start"])
        bad2 = dict(raw["contests"][0], contest_id="BAD2", topics=["telepathy"])
        bad3 = dict(raw["contests"][0], contest_id="BAD3", contest_url="http://insecure.example")
        f = tmp_path / "o.json"
        f.write_text(json.dumps({"_meta": {}, "contests": [bad, bad2, bad3]}))
        cs, _ = make(kb, level=None)
        repo = ContestRepository(cs.topics, [LocalSeedProvider(f)])
        assert repo.all() == [] and len(repo.problems) == 3

    def test_live_provider_refused(self, kb, monkeypatch):
        class Scraper:
            name, kind, authorised = "scraper", "live", False

            def fetch(self):
                return []

        class Authorised(Scraper):
            name, authorised = "approved-feed", True

        cs, _ = make(kb, level=None)
        with pytest.raises(ProviderNotAllowed):
            ContestRepository(cs.topics, [Scraper()])
        monkeypatch.delenv("LEARNMATE_ALLOW_LIVE_CONTEST_DATA", raising=False)
        with pytest.raises(ProviderNotAllowed):
            ContestRepository(cs.topics, [Authorised()])
        monkeypatch.setenv("LEARNMATE_ALLOW_LIVE_CONTEST_DATA", "1")
        assert ContestRepository(cs.topics, [Authorised()]).all() == []

    def test_no_network_calls(self, kb, monkeypatch):
        def boom(*a, **k):
            raise AssertionError("network call attempted")

        monkeypatch.setattr(socket, "create_connection", boom)
        monkeypatch.setattr(socket.socket, "connect", boom)
        cs, _ = make(kb)
        cs.recommendations(SID)
        cs.roadmap(SID)


# =========================================================================== demo data is never live
class TestNeverLive:
    def test_ended_contests_never_upcoming_or_recommended(self, kb):
        cs, _ = make(kb)
        upcoming = {c["contest_id"] for c in cs.upcoming()}
        past = {c["contest_id"] for c in cs.past()}
        assert {"DEMO-CF-DIV3-OLD", "DEMO-LC-WEEKLY-OLD"} <= past
        assert not upcoming & past
        rec = cs.recommendations(SID)
        listed = {x["contest_id"] for cat in rec["categories"].values() for x in cat}
        assert not listed & past and rec["excluded_ended"] == len(past)

    def test_demo_labelled_never_open(self, kb):
        cs, _ = make(kb)
        now = cs.now()
        for c in cs.repo.all():
            assert not presentable_as_live(c, now)
        for c in cs.upcoming():
            assert c["availability"].startswith("DEMO DATA")
            assert "open" not in c["availability"].lower() and "live" not in c["availability"].lower()

    def test_time_moves_contests_to_past(self, kb):
        cs, clock = make(kb)
        assert "DEMO-CC-STARTERS-A" in {c["contest_id"] for c in cs.upcoming()}
        clock.t = "2026-11-12T10:00:00+05:30"
        assert "DEMO-CC-STARTERS-A" not in {c["contest_id"] for c in cs.upcoming()}
        assert "DEMO-CC-STARTERS-A" not in {x["contest_id"] for v in cs.recommendations(SID)["categories"].values()
                                            for x in v}

    def test_ended_contest_cannot_be_saved(self, kb):
        cs, _ = make(kb)
        with pytest.raises(ContestError):
            cs.save_contest(SID, "DEMO-CF-DIV3-OLD")


# =========================================================================== level estimate
class TestLevel:
    def test_rating_bands(self):
        assert rating_level("Codeforces", 1100) is Level.BEGINNER
        assert rating_level("codeforces", 1500) is Level.INTERMEDIATE
        assert rating_level("CodeChef", 1900) is Level.ADVANCED
        assert rating_level("HackerRank", 1500) is None

    def test_not_from_degree_or_year(self, kb):
        a, _ = make(kb, year=1)
        b, _ = make(kb, year=4)
        ra, rb = a.recommendations(SID), b.recommendations(SID)
        assert ra["level"] == rb["level"] == "beginner"
        assert ra["categories"] == rb["categories"]
        assert any("academic year are not used" in x for x in ra["level_explanation"])

    def test_history_lowers_overconfident_estimate(self):
        hist = [{"problems_total": 6, "problems_solved": 1, "difficulty": "beginner"},
                {"problems_total": 6, "problems_solved": 1, "difficulty": "beginner"}]
        est = estimate_level(Level.ADVANCED, [], hist, {})
        assert est.level.rank < Level.ADVANCED.rank and est.discrepancy

    def test_rating_overrides_self_level(self, kb):
        cs, _ = make(kb, level="beginner")
        cs.add_rating(SID, "Codeforces", 1700)
        assert cs.recommendations(SID)["level"] == "advanced"
        assert cs.ratings(SID)[0]["verification"] == "self_reported"
        with pytest.raises(sqlite3.DatabaseError):
            cs.conn.execute("UPDATE cp_ratings SET rating = 3000")

    def test_diagnostics_can_lower_estimate(self):
        est = estimate_level(Level.ADVANCED, [], [], {"data_structures": "beginner", "algorithms": "developing"})
        assert est.level is Level.INTERMEDIATE


# =========================================================================== matching
class TestMatching:
    def test_beginner_ranking_and_explanations(self, kb):
        cs, _ = make(kb, level="beginner", topics=BEGINNER_TOPICS, hours=6)
        rec = cs.recommendations(SID)
        r = ids(rec, "recommended")
        assert r and all(cs.repo.get(i).difficulty.rank <= Level.BEGINNER.rank for i in r)
        assert "DEMO-CF-DIV1-A" in ids(rec, "future_target") + ids(rec, "not_suitable")
        top = rec["categories"]["recommended"][0]
        assert any("difficulty" in x for x in top["reasons"]) and any("topics you know" in x for x in top["reasons"])

    def test_intermediate(self, kb):
        cs, _ = make(kb, level="intermediate", topics=INTERMEDIATE_TOPICS, hours=8)
        rec = cs.recommendations(SID)
        first = rec["categories"]["recommended"][0]["contest_id"]
        assert cs.repo.get(first).difficulty is Level.INTERMEDIATE
        assert "DEMO-CF-DIV4-A" in ids(rec, "not_suitable")

    def test_topics_change_category(self, kb):
        few, _ = make(kb, level="beginner", topics=["implementation"])
        many, _ = make(kb, level="beginner", topics=BEGINNER_TOPICS + ["binary_search", "prefix_sums", "two_pointers"])
        assert "DEMO-CF-DIV3-A" in ids(many.recommendations(SID), "recommended")
        assert "DEMO-CF-DIV3-A" not in ids(few.recommendations(SID), "recommended")

    def test_time_blocks(self, kb):
        cs, _ = make(kb, hours=1)
        rec = cs.recommendations(SID)
        div3 = next(x for v in rec["categories"].values() for x in v if x["contest_id"] == "DEMO-CF-DIV3-A")
        assert div3["category"] == "not_suitable" and any("weekly practice time" in c for c in div3["concerns"])

    def test_language_blocks(self, kb):
        cs, _ = make(kb, language="JavaScript")
        rec = cs.recommendations(SID)
        abc = next(x for v in rec["categories"].values() for x in v if x["contest_id"] == "DEMO-AC-ABC-A")
        assert abc["category"] == "not_suitable"

    def test_preferred_difficulty_shifts(self, kb):
        matched, _ = make(kb, level="beginner", topics=INTERMEDIATE_TOPICS)
        harder, _ = make(kb, level="beginner", topics=INTERMEDIATE_TOPICS, preferred_difficulty="harder")
        assert "DEMO-CF-DIV2-A" not in ids(matched.recommendations(SID), "recommended")
        assert "DEMO-CF-DIV2-A" in ids(harder.recommendations(SID), "recommended")

    def test_previous_participation_and_exam_clash(self, kb):
        cs, clock = make(kb)
        clock.t = "2026-10-22T10:00:00+05:30"
        cs.log_participation(SID, contest_id="DEMO-CF-DIV3-OLD", problems_total=6, problems_solved=3)
        clock.t = "2026-11-06T10:00:00+05:30"
        sub = cs.profile.register_subject(SID, "CS2101")
        cs.profile.add_upcoming_assessment(sub.id, "quiz", "2026-11-18")
        div3 = next(x for v in cs.recommendations(SID)["categories"].values() for x in v
                    if x["contest_id"] == "DEMO-CF-DIV3-A")
        assert any("this format before" in r for r in div3["reasons"])
        assert any("coursework comes first" in c for c in div3["concerns"])

    def test_deterministic(self, kb):
        cs, _ = make(kb)
        assert cs.recommendations(SID) == cs.recommendations(SID)

    def test_profile_needed_and_validated(self, kb):
        cs, _ = make(kb, level=None)
        with pytest.raises(ContestError):
            cs.recommendations(SID)
        with pytest.raises(ProfileValidationError):
            cs.save_profile(SID, experience="some", self_level="beginner")
        with pytest.raises(ProfileValidationError):
            cs.save_profile(SID, experience="none", self_level="beginner", known_topics=["teleportation"])

    def test_profile_update_needs_confirmation(self, kb):
        cs, _ = make(kb)
        with pytest.raises(ConfirmationRequiredError):
            cs.save_profile(SID, weekly_practice_hours=9)
        assert cs.save_profile(SID, weekly_practice_hours=9, confirmed=True)["weekly_practice_hours"] == 9


# =========================================================================== roadmap
class TestRoadmap:
    def test_beginner_roadmap(self, kb):
        cs, _ = make(kb, level="complete_beginner", topics=[], hours=4)
        rm = cs.roadmap(SID)
        assert rm["group"] == "beginner" and rm["recommended_contests"]
        assert rm["prerequisite_topics"] and rm["warmup_problems"] and rm["post_contest_review"]
        assert sum(x["minutes"] for x in rm["weekly_plan"]) == 240
        names = [t["id"] for t in rm["prerequisite_topics"]]
        pre = {t: cs.topics[t]["prerequisites"] for t in names}
        assert all(names.index(p) < names.index(t) for t in names for p in pre[t] if p in names)

    def test_intermediate_roadmap(self, kb):
        cs, _ = make(kb, level="intermediate", topics=INTERMEDIATE_TOPICS, hours=8)
        cs.add_rating(SID, "Codeforces", 1450)
        rm = cs.roadmap(SID)
        assert rm["group"] == "intermediate" and rm["timed_practice"] and rm["weak_topics"]
        assert rm["rating_target"]["next_band"] == 1600 and "not a prediction" in rm["rating_target"]["note"]

    def test_advanced_roadmap_tracks_goal(self, kb):
        cs, _ = make(kb, level="advanced", topics=INTERMEDIATE_TOPICS + ["segment_trees", "dsu"], hours=12,
                     goal_rating={"platform": "Codeforces", "rating": 2100})
        cs.add_rating(SID, "Codeforces", 1850)
        rm = cs.roadmap(SID)
        assert rm["group"] == "advanced" and rm["specialised_topics"] and rm["higher_targets"] is not None
        assert rm["goal_progress"]["remaining"] == 250

    def test_blocked_without_practice_hours(self, kb):
        cs, _ = make(kb, hours=None)
        assert "weekly practice hours" in cs.roadmap(SID)["blocked"]


# =========================================================================== saved, reminders, history
class TestReminders:
    def test_reminder_lifecycle(self, kb):
        cs, clock = make(kb)
        cs.save_contest(SID, "DEMO-CF-DIV3-A")           # starts 2026-11-18 20:05 IST
        assert cs.due_reminders(SID) == []
        clock.t = "2026-11-17T09:00:00+05:30"           # 2 days before -> registration due
        due = cs.due_reminders(SID)
        assert [d["kind"] for d in due] == ["registration"] and "DEMO DATA" in due[0]["text"]
        cs.set_saved_status(SID, "DEMO-CF-DIV3-A", "registered")
        clock.t = "2026-11-18T18:30:00+05:30"           # within 2 hours of start
        assert [d["kind"] for d in cs.due_reminders(SID)] == ["starting"]
        clock.t = "2026-11-19T12:00:00+05:30"           # 12 h after the end
        due = cs.due_reminders(SID)
        assert [d["kind"] for d in due] == ["review"]
        cs.log_participation(SID, contest_id="DEMO-CF-DIV3-A", problems_total=6, problems_solved=2,
                             notes="Stuck on binary search on the answer", topics_struggled=["binary_search"])
        assert cs.due_reminders(SID) == []
        assert cs.participations(SID)[-1]["data_source"] == "simulated"   # a DEMO contest did not really happen

    def test_alert_preferences(self, kb):
        cs, clock = make(kb)
        cs.save_contest(SID, "DEMO-CF-DIV3-A")
        cs.set_alert_prefs(SID, registration=False)
        clock.t = "2026-11-17T09:00:00+05:30"
        assert cs.due_reminders(SID) == []
        cs.set_alert_prefs(SID, enabled=False)
        clock.t = "2026-11-18T18:30:00+05:30"
        assert cs.due_reminders(SID) == []
        with pytest.raises(ProfileValidationError):
            cs.set_alert_prefs(SID, starting_hours_before=100)

    def test_dismiss_and_unsave(self, kb):
        cs, clock = make(kb)
        cs.save_contest(SID, "DEMO-CF-DIV3-A")
        clock.t = "2026-11-17T09:00:00+05:30"
        r = cs.due_reminders(SID)[0]
        cs.dismiss_reminder(SID, r["id"])
        assert cs.due_reminders(SID) == []
        cs.unsave(SID, "DEMO-CF-DIV3-A")
        assert cs.saved(SID) == []

    def test_participation_validation_and_review(self, kb):
        cs, clock = make(kb)
        with pytest.raises(ContestError):
            cs.log_participation(SID, contest_id="DEMO-CF-DIV3-A", problems_total=6, problems_solved=1)  # not ended
        with pytest.raises(ProfileValidationError):
            cs.log_participation(SID, contest_name="Real round", platform="Codeforces", contest_date="2026-11-01",
                                 problems_total=3, problems_solved=4)
        p = cs.log_participation(SID, contest_name="Codeforces Round (real)", platform="Codeforces",
                                 contest_date="2026-11-01", difficulty="beginner", problems_total=6, problems_solved=2)
        assert p["data_source"] == "self_declared" and not p["reviewed"]
        done = cs.review_participation(SID, p["id"], notes="Learn two pointers", topics_struggled=["two_pointers"],
                                       upsolved=1)
        assert done["reviewed"] == 1 and done["topics_struggled"] == ["two_pointers"]

    def test_repeated_struggles_become_weak_topics(self, kb):
        cs, _ = make(kb)
        for d in ("2026-10-01", "2026-10-15"):
            cs.log_participation(SID, contest_name="Round", platform="Codeforces", contest_date=d,
                                 topics_struggled=["binary_search"])
        assert "binary_search" in cs.snapshot(SID).weak_topics

    def test_delete_student_removes_cp_data(self, kb):
        cs, _ = make(kb)
        cs.add_rating(SID, "Codeforces", 1100)
        cs.save_contest(SID, "DEMO-CF-DIV3-A")
        cs.profile.delete_student(SID, confirmed=True)
        for t in ("cp_profiles", "cp_ratings", "cp_participation", "cp_saved", "cp_reminders", "cp_alert_prefs"):
            assert cs.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0  # noqa: S608


def test_acceptance_ranks_and_explains(kb):
    """Given level, time and topics, the engine ranks sample contests and explains why."""
    cs, _ = make(kb, level="beginner", topics=BEGINNER_TOPICS, hours=5)
    rec = cs.recommendations(SID)
    assert set(rec["categories"]) == {c.value for c in Category}
    for cat in rec["categories"].values():
        for m in cat:
            assert m["reasons"] and m["availability"] != "Ended" and m["data_status"] == "demo"
    scores = [m["score"] for m in rec["categories"]["recommended"]]
    assert scores == sorted(scores, reverse=True)
    assert "DEMO DATA" in rec["banner"] and "ended" in rec["method"].lower()


class TestBuddy:
    def test_contest_question_and_welcome_back(self, kb):
        from learnmate.buddy import BuddyService
        from learnmate.llm import LLMClient, LLMSettings

        cs, clock = make(kb)
        b = BuddyService(cs.conn, cs.roadmaps, LLMClient(LLMSettings(model=None, api_key=None)))
        b.onboarding.skip(SID)
        reply = b.handle(SID, "which codeforces contest should I do next?")
        card = next(c for c in reply.cards if c.kind == "contests")
        assert any("DEMO DATA" in line for line in card.lines) and "later LearnMate module" not in reply.text
        assert "DEMO DATA" in reply.text
        cs.save_contest(SID, "DEMO-CF-DIV3-A")
        clock.t = "2026-11-17T09:00:00+05:30"
        assert "Contest reminder" in (b.welcome_back(SID) or "")


def test_beginner_roadmap_includes_struggled_topics(kb):
    cs, _ = make(kb)
    cs.log_participation(SID, contest_name="Round", platform="Codeforces", contest_date="2026-10-01",
                         topics_struggled=["binary_search"])
    assert cs.roadmap(SID)["prerequisite_topics"][0]["id"] == "binary_search"

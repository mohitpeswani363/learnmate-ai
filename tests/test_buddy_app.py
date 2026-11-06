"""Headless UI tests for the Streamlit buddy app (streamlit.testing AppTest). No LLM, no network."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from learnmate.db import connect  # noqa: E402
from learnmate.profile import StudentProfileService  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "app" / "buddy_app.py")


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "ui.sqlite3"
    monkeypatch.setenv("LEARNMATE_DB_PATH", str(path))
    for var in ("LLM_API_KEY", "LLM_MODEL", "OPENROUTER_API_KEY", "LEARNMATE_LLM_MODEL"):
        monkeypatch.setenv(var, "")
    return path


def seed(path, hours=None):
    p = StudentProfileService(connect(path))
    p.create_student("S1", "Ravi Singh", academic_year=2, current_semester=3, consent=True, weekly_study_hours=hours)
    sub = p.register_subject("S1", "CS2101")
    p.add_assessment_result(sub.id, "quiz", 7, 10, assessment_date="2026-08-21")
    return p


def app(page: str | None = "AI Buddy") -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60).run()
    if page and any(b.key == "nav_Dashboard" for b in at.button) and not at.exception:
        go(at, page)
    return at


def go(at: AppTest, page: str) -> AppTest:
    """Navigate with the sidebar (the first radio is the section list)."""
    return next(b for b in at.button if b.key == f"nav_{page}").click().run()


def text_of(at: AppTest) -> str:
    return " ".join(m.value for m in at.markdown)


def test_new_profile_requires_consent(db):
    at = app(None)
    assert not at.exception
    assert "Set up your profile" in text_of(at)
    at.text_input[0].set_value("Meera")
    at.text_input[1].set_value("2501CS07")
    at.button[0].click().run()  # form submit without consent
    assert any("consent" in e.value.lower() for e in at.error)
    at.checkbox[0].check()
    at.button[0].click().run()
    assert not at.exception and "Meera" in text_of(at)


def test_sidebar_shows_official_credits_and_sources(db):
    seed(db)
    at = app()
    page = text_of(at)
    assert "CS2101 Algorithm" in page and "4.5 credits" in page
    assert "src--verified_official" in page and "src--self_declared" in page
    assert "Built-in answers only" in page


def test_onboarding_opens_and_starters_render(db):
    seed(db)
    at = app()
    assert len(at.chat_message) == 1 and "Nothing is saved until you confirm" in at.chat_message[0].markdown[0].value
    labels = [b.label for b in at.button]
    assert "How am I doing in my subjects?" in labels


def test_confirmation_buttons_save_and_cancel(db):
    seed(db)
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    at.chat_input[0].set_value("I can study 15 hours a week").run()
    assert "Save this change?" in text_of(at)
    save = next(b for b in at.button if b.label == "Save")
    save.click().run()
    assert not at.exception and "15 h a week" in text_of(at)
    at.chat_input[0].set_value("I can study 20 hours a week").run()
    next(b for b in at.button if b.label == "Not now").click().run()
    assert "15 h a week" in text_of(at) and "Save this change?" not in text_of(at)


def test_recommendation_slips_and_context(db):
    seed(db, hours=10)
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    at.chat_input[0].set_value("How am I doing in my exams?").run()
    page = text_of(at)
    assert not at.exception
    assert "7/10" in page and "slip-subject" in page and "Done when" in page
    assert any(e.label == "What I looked at" for e in at.expander)


def test_memory_view_controls(db):
    seed(db, hours=10)
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    at.chat_input[0].set_value("Please explain things step by step").run()
    next(b for b in at.button if b.label == "Save").click().run()
    go(at, "Settings")
    page = text_of(at)
    assert not at.exception and "What I remember" in page
    assert "saved facts" in page and "Prefers step-by-step explanations." in page
    assert any(b.label == "Export my records (JSON)" for b in at.get("download_button"))
    remove = next(b for b in at.button if b.label == "Remove" and "memory_items" in b.key)
    remove.click().run()
    assert "This cannot be undone." in text_of(at)
    next(b for b in at.button if b.label == "Yes, remove").click().run()
    assert "Prefers step-by-step explanations." not in text_of(at)


def test_returning_student_sees_welcome_back(db):
    p = seed(db, hours=10)
    from learnmate.buddy import BuddyService
    b = BuddyService(p.conn)
    b.onboarding.skip("S1")
    b.open("S1")
    b.handle("S1", "How am I doing in my exams?")
    sid = b.memory.store.current_session("S1")
    p.conn.execute("UPDATE buddy_sessions SET last_activity_at = '2020-01-01T00:00:00+00:00' WHERE id = ?", (sid,))
    p.conn.commit()
    at = app()
    assert any("Welcome back, Ravi" in m.markdown[0].value for m in at.chat_message)


def test_user_text_is_escaped(db):
    seed(db)
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    at.chat_input[0].set_value("<script>alert(1)</script> hello").run()
    assert "<script>" not in text_of(at) and "&lt;script&gt;" in text_of(at)


def test_progress_view_proposal_flow(db):
    from learnmate.assessment import AssessmentService
    from learnmate.roadmap import RoadmapService
    from learnmate.skill_gap import SkillGapService

    p = seed(db, hours=10)
    p.set_career_interests("S1", ["software_engineering"])
    conn = p.conn
    rs = RoadmapService(conn, SkillGapService(conn, AssessmentService(conn, p)))
    rm = rs.generate("S1")
    rs.publish(rm.id)
    p.set_weekly_study_hours("S1", 6, confirmed=True)
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    go(at, "Progress Centre")
    page = text_of(at)
    assert not at.exception and "Course completion" in page and "never counts as mastery" in page
    next(b for b in at.button if b.label == "Check whether my plan is still current").click().run()
    assert "Suggested update to your plan" in text_of(at)
    next(b for b in at.button if b.label == "Use the updated plan").click().run()
    assert not at.exception
    assert rs.get_active("S1").id != rm.id and rs.get(rm.id).status.value == "superseded"


def test_career_page_explore_soft_resume(db):
    p = seed(db, hours=10)
    p.set_career_interests("S1", ["software_engineering", "product_management"])
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    go(at, "Career Explorer")
    assert not at.exception, at.exception
    page = text_of(at)
    assert "Guidance, not a mandatory list" in page and "Recommended skills, not mandatory qualifications" in page
    next(b for b in at.button if b.label == "Build my career roadmap").click().run()
    assert not at.exception, at.exception
    assert "Learning sequence" in text_of(at) and "not a promised role" in text_of(at)
    go(at, "Soft Skills")
    next(b for b in at.button if b.label == "Start").click().run()
    assert not at.exception, at.exception
    assert "Self-declared" in text_of(at) and "not an objective assessment" in text_of(at)
    go(at, "Resume Studio")
    next(b for b in at.button if b.label == "Add").click().run()   # education from the profile record
    assert not at.exception, at.exception
    assert "From your institute record in LearnMate" in text_of(at)


def test_contests_page(db):
    seed(db, hours=10)
    at = app()
    at.chat_input[0].set_value("skip setup").run()
    go(at, "Contest Hub")
    assert not at.exception, at.exception
    page = text_of(at)
    assert "DEMO DATA" in page and "Set up your coding profile first" in page
    next(b for b in at.button if b.label == "Save coding profile").click().run()
    assert not at.exception, at.exception
    page = text_of(at)
    assert "Estimated level" in page and "Recommended for you" in page
    assert "past sample" not in page          # ended sample contests are not listed
    next(b for b in at.button if b.label == "Save").click().run()
    assert not at.exception, at.exception


# =========================================================================== Module 12: unified app
SECTIONS = ("Dashboard", "Academic Hub", "My Learning Roadmap", "AI Buddy", "Career Explorer", "Soft Skills",
            "Resume Studio", "Contest Hub", "Resources", "Progress Centre", "Settings")


def test_every_section_renders(db):
    seed(db, hours=10)
    at = app("Dashboard")
    for page in SECTIONS:
        go(at, page)
        assert not at.exception, (page, at.exception)
    assert tuple(b.label for b in at.button if b.key and b.key.startswith("nav_")) == SECTIONS


def test_dashboard_setup_guide_and_skip(db):
    p = StudentProfileService(connect(db))
    p.create_student("S1", "Ravi Singh", academic_year=2, current_semester=3, consent=True)
    at = app("Dashboard")
    page = text_of(at)
    assert "Get set up" in page and "1 of 8 done" in page and "Only the profile is required" in page
    next(b for b in at.button if b.label == "Skip for now").click().run()
    assert not at.exception and "1 of 8 done" in text_of(at)
    next(b for b in at.button if b.label == "Hide the setup guide").click().run()
    assert "Get set up" not in text_of(at)


def test_academic_hub_add_result_and_diagnostic(db):
    seed(db, hours=10)
    at = app("Academic Hub")
    assert "CS2101" in text_of(at) and not at.exception
    form_numbers = [n for n in at.number_input if n.label in ("Marks", "Out of")]
    form_numbers[0].set_value(18.0)
    form_numbers[1].set_value(30.0)
    next(b for b in at.button if b.label == "Add result").click().run()
    assert not at.exception and "18/30" in text_of(at) and "= 60%" in text_of(at)
    next(b for b in at.button if b.label == "Start" and b.key == "ah_diag_start").click().run()
    assert not at.exception
    for _ in range(12):   # answer until the adaptive diagnostic finishes
        if "Diagnostic finished" in text_of(at):
            break
        nxt = [b for b in at.button if b.label == "Next question"]
        if nxt:
            nxt[0].click().run()
            continue
        answer = next(r for r in at.radio if r.label == "Your answer")
        answer.set_value(0).run()
        next(b for b in at.button if b.label == "Submit").click().run()
        assert not at.exception, at.exception
    assert "Diagnostic finished" in text_of(at)


def test_roadmap_generate_publish_and_mark_done(db):
    seed(db, hours=10)
    at = app("My Learning Roadmap")
    next(b for b in at.button if b.label == "Build a new version from my latest records").click().run()
    assert not at.exception and "Use this plan?" in text_of(at)
    next(b for b in at.button if b.label == "Use this plan").click().run()
    assert not at.exception and "academic rule check" in text_of(at)
    status = next(s for s in at.selectbox if s.key and s.key.startswith("rm_st_"))
    status.set_value("done").run()
    assert not at.exception and "1 of" in text_of(at)


def test_settings_profile_edit_needs_confirmation(db):
    seed(db, hours=10)
    at = app("Settings")
    name = next(t for t in at.text_input if t.label == "Display name")
    name.set_value("Ravi S")
    next(b for b in at.button if b.label == "Review changes").click().run()
    assert "Save these changes?" in text_of(at)
    assert StudentProfileService(connect(db)).get_student("S1").display_name == "Ravi Singh"
    next(b for b in at.button if b.label == "Save" and b.key == "st_save").click().run()
    assert StudentProfileService(connect(db)).get_student("S1").display_name == "Ravi S"


def test_dashboard_tiles_are_honest_and_shortcuts_work(db):
    p = seed(db, hours=10)
    at = app("Dashboard")
    page = text_of(at)
    assert "Hey, Ravi!" in page and "Add grades" in page and "70%" in page   # quiz 7/10 is the last result
    p.update_subject(p.list_subjects("S1")[0].id, {"completion_status": "completed", "previous_grade": "AB"},
                     confirmed=True)
    at = app("Dashboard")
    assert "Estimated CGPA" in text_of(at) and "9.00" in text_of(at)
    next(b for b in at.button if b.key == "db_ss_leadership").click().run()
    assert not at.exception and "Soft Skills" in text_of(at)
    assert next(s for s in at.selectbox if s.key == "ss_pick").value == "leadership"


def test_dashboard_hero_sends_to_buddy(db):
    seed(db, hours=10)
    at = app("Dashboard")
    box = next(t for t in at.text_input if t.label == "Describe your problems")
    box.set_value("I keep missing my DSA practice")
    next(b for b in at.button if b.key and "FormSubmitter:hero_form" in b.key).click().run()
    assert not at.exception
    assert "I keep missing my DSA practice" in text_of(at)          # now on the AI Buddy page with the message


def test_resources_search(db):
    seed(db, hours=10)
    at = app("Resources")
    assert not at.exception and "resources" in text_of(at)
    next(t for t in at.text_input if t.key == "res_q").set_value("SQL").run()
    assert "SQLBolt" in text_of(at)


def test_new_chat_button_and_floating_buddy(db):
    seed(db, hours=10)
    at = app("AI Buddy")
    assert not at.exception
    at = next(b for b in at.button if b.key == "new_chat").click().run()
    assert not at.exception
    at = go(at, "Dashboard")
    assert not at.exception
    assert any(b.key == "fab_open" for b in at.button)          # floating buddy on other pages
    at = go(at, "AI Buddy")
    assert not any(b.key == "fab_open" for b in at.button)      # but not on the chat page itself

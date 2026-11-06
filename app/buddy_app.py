"""LearnMate AI: the unified student app (Streamlit).

Run:  streamlit run app/buddy_app.py

Ten sections share one database and one set of services, so a change made in one section
(a mark, a goal, weekly hours) is what every other section reads next.
"""

from __future__ import annotations

import base64

import html
import json
import os
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from learnmate.buddy import BuddyService  # noqa: E402
from learnmate.db import connect  # noqa: E402
from learnmate.profile import ConsentRequiredError, ProfileValidationError  # noqa: E402

sys.path.insert(0, str(ROOT / "app"))
from contests_view import contests_view  # noqa: E402  (Module 11)
from ui import logo, mascot  # noqa: E402

SOURCE_LABEL = {"verified_official": "Verified", "self_declared": "Self-declared", "simulated": "Simulated",
                "diagnostic": "Diagnostic", "derived": "LearnMate analysis", "missing": "Not saved",
                "conversation": "From our chats"}
FONTS = ("<link href='https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:wght@400;700&"
         "family=Space+Grotesk:wght@500;600&display=swap' rel='stylesheet'>")

st.set_page_config(page_title="LearnMate", page_icon="📘", layout="wide")
css = (ROOT / "app" / "theme.css").read_text(encoding="utf-8")
st.markdown((FONTS if os.getenv("LEARNMATE_UI_WEB_FONTS") == "1" else "") + f"<style>{css}</style>",
            unsafe_allow_html=True)


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def chip(source: str) -> str:
    return f"<span class='src src--{esc(source)}'>{esc(SOURCE_LABEL.get(source, source))}</span>"


def get_buddy() -> BuddyService:
    # A fresh connection per run: SQLite connections must not cross Streamlit's script threads.
    return BuddyService(connect())


buddy = get_buddy()
profile = buddy.profile


# --------------------------------------------------------------------------- sidebar
SECTIONS = ("Dashboard", "Academic Hub", "My Learning Roadmap", "AI Buddy", "Career Explorer", "Soft Skills",
            "Resume Studio", "Contest Hub", "Resources", "Progress Centre", "Settings")
ICONS = {"Dashboard": ":material/home:", "Academic Hub": ":material/school:", "My Learning Roadmap": ":material/route:",
         "AI Buddy": ":material/smart_toy:", "Career Explorer": ":material/explore:",
         "Soft Skills": ":material/record_voice_over:", "Resume Studio": ":material/description:",
         "Contest Hub": ":material/emoji_events:", "Resources": ":material/local_library:",
         "Progress Centre": ":material/insights:", "Settings": ":material/settings:"}


def go(section: str) -> None:
    """Navigate on the next run (a widget's own key cannot be changed after it is drawn)."""
    st.session_state["nav_target"] = section
    st.rerun()


def sidebar() -> str | None:
    with st.sidebar:
        st.markdown(f"<div class='brand'>{logo(44)}<div><p class='lm-wordmark'>LearnMate</p>"
                    "<p class='lm-tagline'>Plan · Learn · Grow</p></div></div>", unsafe_allow_html=True)
        students = buddy.conn.execute("SELECT student_id, display_name FROM student ORDER BY display_name").fetchall()
        options = [s["student_id"] for s in students] + ["__new__"]
        labels = {s["student_id"]: s["display_name"] for s in students} | {"__new__": "Set up a new profile"}
        current = st.session_state.get("student_id")
        index = options.index(current) if current in options else 0
        choice = st.selectbox("Student", options, index=index, format_func=lambda o: labels[o])
        if choice == "__new__":
            new_profile_form()
            return None
        st.session_state["student_id"] = choice
        if "nav_target" in st.session_state:
            st.session_state["nav"] = st.session_state.pop("nav_target")
        active = st.session_state.setdefault("nav", "Dashboard")
        with st.container(key="navbox"):
            for section in SECTIONS:
                if st.button(section, key=f"nav_{section}", icon=ICONS[section], use_container_width=True,
                             type="primary" if section == active else "secondary"):
                    st.session_state["nav"] = section
                    st.rerun()
        render_profile(choice)
        st.markdown(f"<div class='promo'><div class='promo-title'>Dream bigger!</div><div class='promo-text'>Your "
                    f"buddy is here to guide you.</div>{mascot(118, uid='side')}</div>", unsafe_allow_html=True)
        if st.button("Chat with your buddy", key="promo_chat", icon=":material/chat:", use_container_width=True):
            go("AI Buddy")
        return choice


def new_profile_form() -> None:
    with st.form("new_profile"):
        name = st.text_input("Display name", help="A first name or nickname is enough.")
        sid = st.text_input("Student ID", help="Your roll number, or any short ID (letters, digits, - and _).")
        c1, c2 = st.columns(2)
        year = c1.number_input("Year", 1, 6, 2)
        semester = c2.number_input("Semester", 1, 12, 3)
        consent = st.checkbox("I agree that LearnMate stores this profile and what I share in chat on this "
                              "device, so it can personalise advice. I can review or delete it at any time.")
        if st.form_submit_button("Create profile", type="primary"):
            try:
                profile.create_student(sid, name, int(year), int(semester), consent=consent)
                st.session_state["student_id"] = sid.strip()
                st.rerun()
            except (ConsentRequiredError, ProfileValidationError) as exc:
                st.error(str(exc))


def render_profile(student_id: str) -> None:
    s = profile.get_student(student_id)
    hours = f"{s.weekly_study_hours:g} h a week" if s.weekly_study_hours else "study hours not saved"
    on, _ = buddy.llm_status()
    st.markdown(
        f"<div class='nav-me'><p class='lm-fact'><b>{esc(s.display_name)}</b> {chip(s.data_source.value)}</p>"
        f"<p class='lm-subject-meta'>{esc(s.programme)}, semester {s.current_semester} · {esc(hours)}</p>"
        f"<p class='lm-status lm-status--{'on' if on else 'off'}'>"
        f"{esc('AI explanations on' if on else 'Built-in answers only (AI model not connected)')}</p></div>",
        unsafe_allow_html=True)


def this_semester(student_id: str) -> None:
    """Compact subject list (credits from the verified course list) shown beside the chat."""
    subjects = [x for x in profile.list_subjects(student_id) if x.completion_status.value in ("in_progress", "failed_backlog")]
    st.markdown("<p class='lm-section'>This semester</p>", unsafe_allow_html=True)
    if not subjects:
        st.markdown("<p class='lm-subject-meta'>No subjects saved. Tell the buddy what you're taking, or add them in "
                    "Academic Hub.</p>", unsafe_allow_html=True)
    blocks = []
    for sub in subjects:
        history = profile.get_assessment_history(sub.id, include_inactive=False)
        latest = history[-1] if history else None
        credits = f"{sub.official_credits:g} credits" if sub.official_credits is not None else "credits not in catalogue"
        marks = (f"Latest: {latest.assessment_type.value.replace('_', '-')} {latest.obtained_marks:g}/"
                 f"{latest.max_marks:g} {chip(latest.data_source.value)}") if latest else "No marks yet"
        blocks.append(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(sub.course_code)} "
                      f"{esc(sub.subject_name)}</div><div class='lm-subject-meta'>{esc(credits)} "
                      f"{chip('verified_official') if sub.official_credits_verified else ''}</div>"
                      f"<div class='lm-subject-meta'>{marks}</div></div>")
    st.markdown("".join(blocks), unsafe_allow_html=True)
    st.markdown("<p class='lm-section'>Where facts come from</p><div class='lm-legend'>"
                + "".join(chip(k) for k in ("verified_official", "self_declared", "diagnostic", "simulated"))
                + "</div>", unsafe_allow_html=True)


# --------------------------------------------------------------------------- message rendering
def render_slip(r: dict) -> str:
    link = f"<a href='{esc(r['resource_url'])}' target='_blank' rel='noopener'>{esc(r['resource'])}</a>" \
        if r.get("resource_url") else esc(r["resource"])
    evidence = " ".join(esc(e) for e in r.get("evidence", []))
    return (f"<div class='slip slip--{esc(r['priority'])}'><div class='slip-head'>"
            f"<span class='slip-subject'>{esc(r['subject_or_skill'])}</span>"
            f"<span class='slip-meta'>{esc(r['priority'].capitalize())} priority, {r['minutes']} min</span></div>"
            f"<p class='slip-problem'>{esc(r['problem'])}</p><dl>"
            f"<dt>Do this</dt><dd>{esc(r['action'])}</dd>"
            f"<dt>Use</dt><dd>{link}</dd>"
            f"<dt>Done when</dt><dd>{esc(r['progress_measure'])}</dd>"
            f"<dt>Based on</dt><dd>{evidence}</dd>"
            f"<dt>Expect</dt><dd>{esc(r['expected_outcome'])}</dd></dl></div>")


def render_cards(cards: list[dict]) -> str:
    if not cards:
        return ""
    items = "".join(
        f"<div class='lm-card'><div class='lm-card-title'><span>{esc(c['title'])}</span>{chip(c['source'])}</div>"
        + "".join(f"<div>{esc(line)}</div>" for line in c["lines"]) + "</div>" for c in cards[:6])
    return f"<div class='lm-cards'>{items}</div>"


def render_message(m: dict) -> None:
    with st.chat_message("user" if m["role"] == "user" else "assistant",
                         avatar=None if m["role"] == "user" else "📘"):
        st.markdown(esc(m["content"]).replace("\n", "<br>"), unsafe_allow_html=True)
        p = m.get("payload") or {}
        if p.get("uncertain"):
            st.markdown("<div class='lm-uncertain'>Not confirmed from your records: "
                        + esc("; ".join(p["uncertain"])) + "</div>", unsafe_allow_html=True)
        for r in p.get("recommendations", []):
            st.markdown(render_slip(r), unsafe_allow_html=True)
        if p.get("cards"):
            with st.expander("What I looked at"):
                st.markdown(render_cards(p["cards"]), unsafe_allow_html=True)
        for n in p.get("notices", []):
            st.markdown(f"<p class='lm-notice'>{esc(n)}</p>", unsafe_allow_html=True)


def render_pending(student_id: str) -> None:
    for a in buddy.pending_actions(student_id):
        st.markdown(f"<div class='lm-confirm'><div class='lm-confirm-title'>Save this change?</div>"
                    f"<p>{esc(a.summary)}</p></div>", unsafe_allow_html=True)
        c1, c2, _ = st.columns([1, 1, 4])
        if c1.button("Save", key=f"save_{a.id}", type="primary"):
            buddy.confirm_action(student_id, a.id)
            st.rerun()
        if c2.button("Not now", key=f"cancel_{a.id}"):
            buddy.cancel_action(student_id, a.id)
            st.rerun()


# --------------------------------------------------------------------------- page
student_id = sidebar()
if student_id is None:
    st.markdown("<h1 class='lm-heading'>Set up your profile</h1><p class='lm-sub'>Create a profile in the sidebar to "
                "start. Only a display name and an ID are needed.</p>", unsafe_allow_html=True)
    st.stop()

opened = st.session_state.setdefault("opened", set())
if student_id not in opened:
    buddy.open(student_id)
    opened.add(student_id)


# --------------------------------------------------------------------------- memory view (Module 8)
TIER_NOTE = ("<p class='lm-sub'>Three kinds of memory, kept separate: <b>saved facts</b> (confirmed by you or from "
             "official records), <b>summaries of earlier conversations</b>, and <b>this conversation</b>, which only "
             "becomes a fact when you press Save.</p>")


def memory_view(student_id: str) -> None:
    memory = buddy.memory
    st.markdown("<p class='lm-section'>What I remember</p>" + TIER_NOTE, unsafe_allow_html=True)
    snapshot = memory.snapshot(student_id)
    pending_remove = st.session_state.get("pending_remove")
    for category, records in snapshot.items():
        with st.expander(f"{category.label} ({len(records)})", expanded=category.value == "personal"):
            for i, rec in enumerate(records):
                when = f" <span class='lm-subject-meta'>{esc(rec.recorded_at[:10])}</span>" if rec.recorded_at else ""
                history = "".join(f"<div class='lm-subject-meta'>Earlier: {esc(h)}</div>" for h in rec.history[:3])
                st.markdown(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(rec.title)} "
                            f"{chip(rec.source if rec.source in SOURCE_LABEL else 'derived')}{when}</div>"
                            f"<div>{esc(rec.detail)}</div>{history}</div>", unsafe_allow_html=True)
                key = f"{category.value}_{i}_{rec.ref}"
                cols = st.columns([1, 1, 4])
                if rec.correctable and rec.kind not in ("roadmap_task", "weekly_hours"):
                    with cols[0].popover("Correct"):
                        new = st.text_input("Correct this to", value=rec.detail.replace(" (self-declared, not verified)", ""),
                                            key=f"fix_{key}")
                        if st.button("Save correction", key=f"fixsave_{key}", type="primary"):
                            try:
                                memory.store.correct(int(rec.ref.split(":")[1]), new)
                                st.rerun()
                            except ValueError as exc:
                                st.error(str(exc))
                if rec.kind == "weekly_hours":
                    with cols[0].popover("Correct"):
                        hours = st.number_input("Hours per week", 1.0, 112.0,
                                                float(profile.get_student(student_id).weekly_study_hours or 10), 0.5,
                                                key=f"hours_{key}")
                        if st.button("Save hours", key=f"hourssave_{key}", type="primary"):
                            profile.set_weekly_study_hours(student_id, hours, confirmed=True)
                            st.rerun()
                if rec.kind == "roadmap_task":
                    _, rid, tid = rec.ref.split(":")
                    with cols[0].popover("Update"):
                        status = st.radio("Status", ["done", "in_progress", "missed", "skipped"], key=f"ts_{key}")
                        if st.button("Save status", key=f"tssave_{key}", type="primary"):
                            memory.store.set_task_status(int(rid), tid, status)
                            st.rerun()
                if rec.removable:
                    label = "Withdraw" if rec.kind == "exam_result" else "Remove"
                    if pending_remove == rec.ref:
                        st.markdown(f"<div class='lm-confirm'><p>{esc(label)} “{esc(rec.title)}”? "
                                    + ("The result stays in your history as evidence but is no longer used."
                                       if rec.kind == "exam_result" else "This cannot be undone.") + "</p></div>",
                                    unsafe_allow_html=True)
                        c1, c2, _ = st.columns([1, 1, 4])
                        if c1.button(f"Yes, {label.lower()}", key=f"yes_{key}", type="primary"):
                            st.session_state.pop("pending_remove", None)
                            st.toast(memory.remove(student_id, rec.ref))
                            st.rerun()
                        if c2.button("Keep it", key=f"keep_{key}"):
                            st.session_state.pop("pending_remove", None)
                            st.rerun()
                    elif cols[1].button(label, key=f"rm_{key}"):
                        st.session_state["pending_remove"] = rec.ref
                        st.rerun()
    st.markdown("<p class='lm-section'>Your records</p>", unsafe_allow_html=True)
    export = json.dumps(memory.export(student_id), indent=2, default=str, ensure_ascii=False)
    st.download_button("Export my records (JSON)", export, file_name=f"learnmate-{student_id}.json",
                       mime="application/json")
    st.caption("LearnMate never stores passwords, API keys or ID numbers; they are removed from messages before saving.")

# --------------------------------------------------------------------------- progress view (Module 9)
RUNGS = [("beginner", "Beginner"), ("developing", "Developing"), ("proficient", "Proficient"),
         ("demonstrated_mastery", "Mastery")]


def ladder(status: str, previous: str | None) -> str:
    order = [k for k, _ in RUNGS]
    reached = order.index(status) if status in order else -1
    was = order.index(previous) if previous in order else -1
    cells = []
    for i, (_, label) in enumerate(RUNGS):
        cls = "rung rung--on" if i <= reached else ("rung rung--was" if i <= was else "rung")
        cells.append(f"<span class='{cls}' title='{esc(label)}'></span>")
    return "<span class='ladder' aria-hidden='true'>" + "".join(cells) + "</span>"


def progress_view(student_id: str) -> None:
    prog = buddy.progress
    st.markdown("<h1 class='lm-heading'>Progress Centre</h1><p class='lm-sub'>Mastery comes only from graded results and "
                "diagnostics. Finishing a course is shown separately and never counts as mastery on its own.</p>",
                unsafe_allow_html=True)
    if st.button("Check whether my plan is still current", type="primary"):
        st.session_state["adapt_result"] = prog.check_for_adaptation(student_id)
    dash = prog.dashboard(student_id)
    result = st.session_state.get("adapt_result")
    proposal = prog.open_proposal(student_id)
    if result and result["status"] != "proposed":
        st.info(result["message"])
    if proposal:
        diff = proposal.diff
        body = "".join(f"<p>{esc(line)}</p>" for line in proposal.explanation.splitlines())
        st.markdown(f"<div class='lm-confirm'><div class='lm-confirm-title'>Suggested update to your plan</div>{body}"
                    "</div>", unsafe_allow_html=True)
        with st.expander("What would change"):
            for head, items in (("Added", diff.get("added", [])), ("Dropped", diff.get("removed", []))):
                if items:
                    st.markdown(f"<div class='lm-diff-head'>{head}</div>"
                                + "".join(f"<div class='lm-fact'>{esc(t)}</div>" for t in items), unsafe_allow_html=True)
            if result and result.get("steps"):
                st.markdown("<p class='lm-section'>How this was worked out</p>", unsafe_allow_html=True)
                for step in result["steps"]:
                    st.markdown(f"<div class='lm-subject-meta'>{esc(step)}</div>", unsafe_allow_html=True)
        c1, c2, _ = st.columns([1.6, 1.6, 2])
        if c1.button("Use the updated plan", key="adapt_yes", type="primary"):
            rm = prog.accept_proposal(proposal.id, confirmed=True)
            st.session_state.pop("adapt_result", None)
            st.toast(f"{rm.roadmap_code} is now your active plan. The previous version is kept.")
            st.rerun()
        if c2.button("Keep my current plan", key="adapt_no"):
            prog.decline_proposal(proposal.id)
            st.session_state.pop("adapt_result", None)
            st.rerun()

    nxt = dash["next_action"]
    st.markdown(f"<div class='lm-next'><div class='lm-next-label'>Next step</div><div class='lm-next-text'>"
                f"{esc(nxt['text'])}</div><div class='lm-subject-meta'>{esc(nxt['why'])}</div></div>",
                unsafe_allow_html=True)

    # weekly activity strip
    weeks = dash["weekly_activity"]
    top = max([w["tasks_done"] + w["results_added"] + w["diagnostics"] for w in weeks] + [1])
    bars = "".join(
        f"<div class='wk'><div class='wk-bar' style='height:{max(4, 56 * (w['tasks_done'] + w['results_added'] + w['diagnostics']) / top):.0f}px'"
        f" title='{w['tasks_done']} tasks done, {w['tasks_missed']} missed, {w['results_added']} results, "
        f"{w['diagnostics']} diagnostics'></div><div class='wk-label'>{esc(w['week_start'][5:])}</div></div>"
        for w in weeks)
    c = dash["consistency"]
    st.markdown("<p class='lm-section'>Weekly activity</p>"
                f"<div class='wk-strip'>{bars}</div><div class='lm-subject-meta'>Active in {c['active_weeks_last_4']} "
                f"of the last {c['of']} weeks; current streak {c['current_streak_weeks']} week(s). {esc(c['note'])}</div>",
                unsafe_allow_html=True)

    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown("<p class='lm-section'>Skill mastery</p>", unsafe_allow_html=True)
        src = "simulated" if dash["data_is_simulated"] else "derived"
        if not dash["skill_progress"]:
            st.markdown("<div class='lm-subject-meta'>No graded results or diagnostics yet, so every skill is "
                        "<b>not assessed</b>. Add a result or take a diagnostic to start.</div>", unsafe_allow_html=True)
        for s in dash["skill_progress"]:
            prev = s["previous_status"]
            moved = f" <span class='lm-subject-meta'>was {esc(prev.replace('_', ' '))}</span>" \
                if prev and prev != s["status"] else ""
            done = (f"<div class='lm-subject-meta'>Completed {esc(', '.join(s['completed_courses']))}: recorded, "
                    "not counted as mastery.</div>") if s["completed_courses"] else ""
            st.markdown(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(s['skill_name'])} "
                        f"{ladder(s['status'], prev)} {esc(s['status_label'])}{moved}</div>"
                        f"<div class='lm-subject-meta'>{esc(s['basis'])}</div>{done}</div>", unsafe_allow_html=True)
            with st.expander(f"Evidence history: {s['skill_name']}"):
                for e in prog.evidence_history(student_id, s["skill_id"]):
                    prev_txt = f" (was {e.previous_score:.0f}%)" if e.previous_score is not None else ""
                    st.markdown(f"<div class='lm-fact'>{esc(e.date or 'no date')} · {esc(e.family)}: <b>{e.score:.0f}%</b>"
                                f"{esc(prev_txt)} <span class='lm-subject-meta'>{esc(e.change)}, attempt {e.attempt or '-'}"
                                f", {esc(e.source)}</span></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='lm-legend'>{chip(src)}</div>", unsafe_allow_html=True)

        st.markdown("<p class='lm-section'>Subjects</p>", unsafe_allow_html=True)
        for sp in dash["subject_progress"]:
            change = sp["change_since_first"]
            delta = f"{change:+g} points since the first result" if change is not None else "one result so far" \
                if sp["results"] == 1 else "no results yet"
            latest = f"latest {sp['latest']:g}%" if sp["latest"] is not None else "no valid result"
            st.markdown(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(sp['course_code'])} "
                        f"{esc(sp['subject_name'])}</div><div class='lm-subject-meta'>{esc(latest)}, {esc(delta)}. "
                        f"{esc(sp['trend_note'])}</div></div>", unsafe_allow_html=True)
    with right:
        st.markdown("<p class='lm-section'>Course completion</p>", unsafe_allow_html=True)
        for cc in dash["course_completion"]:
            st.markdown(f"<div class='lm-fact'>{esc(cc['course_code'])} <span class='lm-subject-meta'>"
                        f"{esc(cc['status'].replace('_', ' '))}</span></div>", unsafe_allow_html=True)
        st.markdown("<div class='lm-subject-meta'>Completion is a record, not proof of skill.</div>",
                    unsafe_allow_html=True)
        st.markdown("<p class='lm-section'>This week's tasks</p>", unsafe_allow_html=True)
        if not dash["pending_tasks"]:
            st.markdown("<div class='lm-subject-meta'>Nothing pending.</div>", unsafe_allow_html=True)
        for t in dash["pending_tasks"][:8]:
            mark = " <span class='lm-missed'>missed</span>" if t["status"] == "missed" else ""
            st.markdown(f"<div class='lm-fact'>{esc(t['title'])} <span class='lm-subject-meta'>{t['minutes']} min"
                        f"</span>{mark}</div>", unsafe_allow_html=True)
        st.markdown("<p class='lm-section'>Milestones</p>", unsafe_allow_html=True)
        if not dash["milestones"]:
            st.markdown("<div class='lm-subject-meta'>None yet.</div>", unsafe_allow_html=True)
        for m in dash["milestones"][:6]:
            st.markdown(f"<div class='lm-fact'>{esc(m['title'])} <span class='lm-subject-meta'>{esc(m['date'])}"
                        f"</span></div>", unsafe_allow_html=True)
    st.caption(dash["scope_note"])


def buddy_page(student_id: str) -> None:
    first_name = profile.get_student(student_id).display_name.split(" ")[0]
    main, side = st.columns([3, 1], gap="large")
    with side:
        this_semester(student_id)
        sessions = buddy.memory.store.summaries(student_id, limit=5)
        st.markdown("<p class='lm-section'>Previous conversations</p>", unsafe_allow_html=True)
        if not sessions:
            st.markdown("<p class='lm-subject-meta'>None yet. Summaries appear here after a session ends.</p>",
                        unsafe_allow_html=True)
        for ss in sessions:
            st.markdown(f"<div class='lm-fact'><span class='lm-subject-meta'>{esc(ss.created_at[:10])}</span> "
                        f"{esc(ss.summary[:160])}</div>", unsafe_allow_html=True)
    with main:
        title, action = st.columns([3, 1], vertical_alignment="center")
        title.markdown(f"<h1 class='lm-heading'>What's on your mind, {esc(first_name)}?</h1>",
                       unsafe_allow_html=True)
        if action.button("New chat", key="new_chat", icon=":material/add_comment:", use_container_width=True,
                         help="Start a fresh conversation. I still remember your profile, plan and earlier chats."):
            buddy.new_chat(student_id)
            st.rerun()
        st.markdown("<p class='lm-sub'>Ask about a subject, your marks, your week or your career. Every number I use "
                    "comes from your saved records, and I'll ask before saving anything.</p>", unsafe_allow_html=True)

    history = buddy.session_history(student_id)
    with main:
        for message in history:
            render_message(message)

        if len(history) <= 1:
            st.markdown("<p class='lm-starters-label'>Try one of these</p>", unsafe_allow_html=True)
            cols = st.columns(2)
            for i, starter in enumerate(buddy.starters(student_id)):
                if cols[i % 2].button(starter, key=f"starter_{i}", use_container_width=True):
                    buddy.handle(student_id, starter)
                    st.rerun()
        render_pending(student_id)

    prompt = st.chat_input("Tell me what's going on, or ask a question")
    if prompt:
        buddy.handle(student_id, prompt)
        st.rerun()


# --------------------------------------------------------------------------- dispatch
from academic_view import academic_view  # noqa: E402  (Module 12 pages)
from career_view import explore_tab, progress_tab, resume_tab, roadmap_tab, soft_tab  # noqa: E402
from dashboard_view import dashboard_view  # noqa: E402
from roadmap_view import roadmap_view  # noqa: E402
from resources_view import resources_view  # noqa: E402
from settings_view import settings_view  # noqa: E402


def page_header(title: str, sub: str) -> None:
    st.markdown(f"<h1 class='lm-heading'>{esc(title)}</h1><p class='lm-sub'>{esc(sub)}</p>", unsafe_allow_html=True)


def progress_centre(student_id: str) -> None:
    progress_view(student_id)
    st.markdown("<p class='lm-section'>Career readiness</p>", unsafe_allow_html=True)
    progress_tab(student_id, buddy.career)


def career_explorer(student_id: str) -> None:
    page_header("Career Explorer", "Directions beyond your curriculum: what each needs, how they compare, and a "
                "roadmap for the ones you choose. Guidance, not a mandatory list.")
    t1, t2 = st.tabs(["Explore directions", "My career roadmap"])
    with t1:
        explore_tab(student_id, buddy.career)
    with t2:
        roadmap_tab(student_id, buddy.career)


def soft_skills(student_id: str) -> None:
    page_header("Soft Skills", "Weekly practice for communication, public speaking, leadership and more. Progress "
                "here is self-reported and never shown as verified.")
    soft_tab(student_id, buddy.career)


def resume_studio(student_id: str) -> None:
    page_header("Resume Studio", "A resume built only from what you entered or confirmed. Missing details become "
                "requests, never guesses.")
    resume_tab(student_id, buddy.career)


PAGES = {
    "Dashboard": lambda sid: dashboard_view(sid, buddy, go),
    "Academic Hub": lambda sid: academic_view(sid, buddy),
    "My Learning Roadmap": lambda sid: roadmap_view(sid, buddy),
    "AI Buddy": buddy_page,
    "Career Explorer": career_explorer,
    "Soft Skills": soft_skills,
    "Resume Studio": resume_studio,
    "Contest Hub": lambda sid: contests_view(sid, buddy.contests),
    "Resources": lambda sid: resources_view(sid, buddy),
    "Progress Centre": progress_centre,
    "Settings": lambda sid: settings_view(sid, buddy, memory_view),
}
# --------------------------------------------------------------------------- floating buddy (every page but the chat)
def floating_buddy(student_id: str) -> None:
    """A small robot in the bottom-right corner that opens a quick chat with the buddy."""
    icon = base64.b64encode(mascot(64, wave=False, uid="fab").encode()).decode()
    st.markdown(f"<style>.st-key-fab [data-testid='stPopoverButton'] {{ background-image: "
                f"url('data:image/svg+xml;base64,{icon}'); }}</style>", unsafe_allow_html=True)
    with st.container(key="fab"):
        with st.popover("Ask your buddy"):
            st.markdown("<p class='fab-title'>Hi! I'm your LearnMate buddy.</p><p class='lm-subject-meta'>Ask a "
                        "quick question here, or open the full chat.</p>", unsafe_allow_html=True)
            with st.form("fab_form", clear_on_submit=True, border=False):
                question = st.text_input("Your question", placeholder="e.g. What should I study today?",
                                         label_visibility="collapsed")
                sent = st.form_submit_button("Send", icon=":material/send:", use_container_width=True,
                                             type="primary")
            if sent and question.strip():
                with st.spinner("Thinking..."):
                    buddy.handle(student_id, question)
            recent = buddy.session_history(student_id, 4)
            if recent:
                with st.container(height=260, border=False):
                    for m in recent:
                        who = "You" if m["role"] == "user" else "Buddy"
                        st.markdown(f"<div class='fab-msg fab-msg--{esc(m['role'])}'><b>{who}</b><br>"
                                    f"{esc(m['content']).replace(chr(10), '<br>')}</div>", unsafe_allow_html=True)
            if st.button("Open full chat", key="fab_open", icon=":material/open_in_full:", use_container_width=True):
                go("AI Buddy")


current_page = st.session_state.get("nav", "Dashboard")
PAGES.get(current_page, PAGES["Dashboard"])(student_id)
if current_page != "AI Buddy":
    floating_buddy(student_id)

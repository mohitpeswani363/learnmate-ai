"""Settings (Module 12): profile, memory, privacy controls, notifications and AI status."""

from __future__ import annotations

import json

import streamlit as st

from learnmate.journey import JourneyService
from learnmate.llm import UsageLog
from learnmate.profile import ConfirmationRequiredError
from learnmate.profile.errors import ProfileError, ProfileValidationError
from ui import esc, header, md, section


def settings_view(student_id: str, buddy, memory_view) -> None:
    header("Settings", "Your profile, what LearnMate remembers, your privacy and your reminders.")
    t1, t2, t3, t4, t5 = st.tabs(["Profile", "Memory", "Privacy", "Notifications", "AI and usage"])
    with t1:
        profile_tab(student_id, buddy)
    with t2:
        memory_view(student_id)
    with t3:
        privacy_tab(student_id, buddy)
    with t4:
        notifications_tab(student_id, buddy)
    with t5:
        ai_tab(buddy)


def profile_tab(student_id: str, buddy) -> None:
    s = buddy.profile.get_student(student_id)
    with st.form("st_profile"):
        name = st.text_input("Display name", s.display_name)
        c1, c2, c3 = st.columns(3)
        year = c1.number_input("Year", 1, 6, s.academic_year)
        sem = c2.number_input("Semester", 1, 12, s.current_semester)
        hours = c3.number_input("Weekly study hours", 0.0, 80.0, float(s.weekly_study_hours or 0), 0.5,
                                help="Your real study time outside classes. 0 means not saved.")
        objective = st.text_input("Career objective (optional)", s.career_objective or "")
        submitted = st.form_submit_button("Review changes", type="primary")
    changes = {k: v for k, v in {"display_name": name.strip(), "academic_year": int(year), "current_semester": int(sem),
                                  "weekly_study_hours": hours or None, "career_objective": objective.strip() or None}.items()
               if v != getattr(s, k)}
    if submitted:
        if not changes:
            st.info("Nothing changed.")
        else:
            st.session_state["st_pending"] = changes
    pending = st.session_state.get("st_pending")
    if pending:
        lines = "".join(f"<li>{esc(k.replace('_', ' '))}: {esc(getattr(s, k))} → {esc(v)}</li>" for k, v in pending.items())
        md(f"<div class='lm-confirm'><div class='lm-confirm-title'>Save these changes?</div><ul>{lines}</ul>"
           "<p>Every page uses the new values straight away. The change is kept in your change log.</p></div>")
        a, b, _ = st.columns([1, 1, 4])
        if a.button("Save", key="st_save", type="primary"):
            try:
                buddy.profile.update_student(student_id, pending, confirmed=True)
                st.session_state.pop("st_pending", None)
                st.rerun()
            except (ProfileError, ProfileValidationError, ValueError) as exc:
                st.error(str(exc))
        if b.button("Not now", key="st_cancel"):
            st.session_state.pop("st_pending", None)
            st.rerun()
    j = JourneyService(buddy.conn)
    if j.progress(student_id)["hidden"] and st.button("Show the setup guide on the Dashboard again", key="st_guide"):
        j.set_hidden(student_id, False)
        st.rerun()


def privacy_tab(student_id: str, buddy) -> None:
    md("<div class='cv-note'>LearnMate stores your data only in the local database on this device. It never stores "
       "passwords, API keys or ID numbers, and removes them from messages before saving. The AI model (when "
       "connected) receives only the records needed for your question.</div>")
    section("Download everything")
    data = {"profile": buddy.profile.export_student_data(student_id), "memory": buddy.memory.export(student_id),
            "career": buddy.career.export(student_id), "contests": buddy.contests.export(student_id)}
    st.download_button("Export all my data (JSON)", json.dumps(data, indent=2, default=str, ensure_ascii=False),
                       file_name=f"learnmate-all-{student_id}.json", mime="application/json", key="pv_export")
    section("Conversation history")
    md("<div class='lm-subject-meta'>Saved so the buddy can refer back to earlier conversations.</div>")
    if st.button("Delete conversation history", key="clear_history"):
        buddy.clear_history(student_id)
        st.toast("Conversation history deleted.")
    section("Delete my profile")
    md("<div class='lm-subject-meta'>Erases your profile and everything linked to it: marks, roadmaps, memory, "
       "career, resume and contest data. This cannot be undone.</div>")
    typed = st.text_input(f"Type your student ID ({student_id}) to confirm", key="pv_del")
    if st.button("Delete my profile permanently", key="pv_del_btn", disabled=typed.strip() != student_id):
        buddy.profile.delete_student(student_id, confirmed=True)
        st.session_state.pop("student_id", None)
        st.rerun()


def notifications_tab(student_id: str, buddy) -> None:
    cs = buddy.contests
    p = cs.alert_prefs(student_id)
    md("<div class='lm-subject-meta'>Reminders appear inside LearnMate only (Dashboard, Contest Hub and when you "
       "return to the buddy). Nothing is sent by email, SMS or push.</div>")
    with st.form("st_notify"):
        on = st.toggle("Contest reminders", value=p["enabled"])
        c1, c2, c3 = st.columns(3)
        reg = c1.checkbox("Registration", value=p["registration"])
        regd = c1.number_input("days before", 0, 14, p["registration_days_before"])
        sta = c2.checkbox("Starting soon", value=p["starting"])
        stah = c2.number_input("hours before", 0, 48, p["starting_hours_before"])
        rev = c3.checkbox("Post-contest review", value=p["review"])
        revh = c3.number_input("hours after", 0, 168, p["review_hours_after"])
        if st.form_submit_button("Save reminder settings"):
            cs.set_alert_prefs(student_id, enabled=on, registration=reg, registration_days_before=int(regd), starting=sta,
                               starting_hours_before=int(stah), review=rev, review_hours_after=int(revh))
            st.toast("Saved.")


def ai_tab(buddy) -> None:
    on, status = buddy.llm_status()
    md(f"<div class='lm-fact'><b>{'Connected' if on else 'Not connected'}</b></div>"
       f"<div class='lm-subject-meta'>{esc(status)}</div>"
       "<div class='lm-subject-meta'>Configured with environment variables (LLM_MODEL, LLM_API_KEY, LLM_API_BASE). "
       "Every call goes through LiteLLM to OpenRouter. Without a key, LearnMate uses its built-in answers.</div>")
    u = UsageLog(buddy.conn).summary()
    section("Token usage (this device)")
    if not u["calls"]:
        md("<div class='lm-subject-meta'>No AI calls recorded yet.</div>")
        return
    md(f"<div class='lm-fact'>{u['calls']} calls, {u['succeeded']} succeeded · {u['total_tokens']} tokens "
       f"({u['prompt_tokens']} prompt, {u['completion_tokens']} completion) · average {u['avg_latency_ms']} ms</div>"
       + "".join(f"<div class='lm-subject-meta'>{esc(p['purpose'])}: {p['calls']} calls, {p['tokens']} tokens</div>"
                 for p in u["by_purpose"])
       + "".join(f"<div class='cv-ask'>{esc(e['error_kind'])}: {e['n']} failed calls</div>" for e in u["errors"])
       + "<div class='lm-subject-meta'>Only counts are logged, never your messages.</div>")

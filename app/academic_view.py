"""Academic Hub (Module 12): subjects, credits, exam records, analytics, skill assessments, weak areas."""

from __future__ import annotations

import datetime as dt

import pandas as pd
import streamlit as st

from learnmate.assessment import AssessmentError
from learnmate.profile import ConfirmationRequiredError
from learnmate.profile.errors import NotFoundError, ProfileError, ProfileValidationError
from learnmate.profile.models import AssessmentType, ChallengeCategory, CompletionStatus
from ui import bar_chart, chip, esc, header, line_chart, md, section

ERRORS = (ProfileError, ProfileValidationError, NotFoundError, AssessmentError, ValueError)
TYPE_LABEL = {t.value: t.value.replace("_", "-").capitalize() for t in AssessmentType}


def academic_view(student_id: str, buddy) -> None:
    header("Academic Hub", "Your subjects, marks and skill assessments. Credits come from the verified IIT Patna "
           "course list; marks and percentages are calculated from what you enter.")
    t1, t2, t3, t4 = st.tabs(["Subjects and marks", "Performance", "Skill assessments", "Weak areas"])
    with t1:
        subjects_tab(student_id, buddy)
    with t2:
        performance_tab(student_id, buddy)
    with t3:
        assessments_tab(student_id, buddy)
    with t4:
        weak_tab(student_id, buddy)


# --------------------------------------------------------------------------- subjects and marks
def subjects_tab(student_id: str, buddy) -> None:
    profile, kb = buddy.profile, buddy.kb
    subjects = profile.list_subjects(student_id)
    taken = {s.course_code for s in subjects}
    with st.expander("Add a subject", expanded=not subjects):
        courses = [c for c in kb.get_all_courses() if c.code not in taken]
        with st.form("ah_add_subject", clear_on_submit=True):
            code = st.selectbox("Course", [c.code for c in courses],
                                format_func=lambda c: f"{c} {kb.get_course_by_code(c).title} (semester "
                                                      f"{kb.get_course_by_code(c).semester}, "
                                                      f"{kb.get_course_by_code(c).credits:g} credits)")
            status = st.selectbox("Status", [s.value for s in CompletionStatus],
                                  format_func=lambda s: s.replace("_", " ").capitalize())
            if st.form_submit_button("Add subject", type="primary"):
                try:
                    profile.register_subject(student_id, code, completion_status=status)
                    st.rerun()
                except ERRORS as exc:
                    st.error(str(exc))
        md("<div class='lm-subject-meta'>Only courses in LearnMate's verified knowledge base can be added, so credits "
           "are never typed in by hand.</div>")
    if not subjects:
        return
    perf = {sp.course_code: sp for sp in buddy.roadmaps.assessment.analyse_exam_performance(student_id)}
    rows = []
    for s in subjects:
        sp = perf.get(s.course_code)
        rows.append({"Course": s.course_code, "Subject": s.subject_name,
                     "Credits": s.official_credits, "Verified credits": "yes" if s.official_credits_verified else "no",
                     "Status": s.completion_status.value.replace("_", " "),
                     "Results": len(sp.valid_percentages) if sp else 0,
                     "Latest %": sp.latest_percentage if sp else None,
                     "Trend": sp.trend.value.replace("_", " ") if sp else "",
                     "Grade": s.previous_grade or ""})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                 column_config={"Credits": st.column_config.NumberColumn(format="%.1f"),
                                "Latest %": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%")})
    current = [s for s in subjects if s.completion_status in (CompletionStatus.IN_PROGRESS, CompletionStatus.FAILED_BACKLOG)]
    md(f"<div class='lm-subject-meta'>This semester: {len(current)} subjects, "
       f"{sum(s.official_credits or 0 for s in current):g} credits {chip('verified_official')}</div>")

    section("Exam records")
    ordered = sorted(subjects, key=lambda s: (s.completion_status not in (CompletionStatus.IN_PROGRESS,
                                                                         CompletionStatus.FAILED_BACKLOG), s.course_code))
    pick = st.selectbox("Subject", [s.id for s in ordered], key="ah_subject",
                        format_func=lambda i: next(f"{s.course_code} {s.subject_name}" for s in subjects if s.id == i))
    with st.form("ah_add_result", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns([2, 1, 1, 2])
        kind = c1.selectbox("Assessment", list(TYPE_LABEL), format_func=TYPE_LABEL.get)
        got = c2.number_input("Marks", 0.0, 1000.0, 0.0, 0.5)
        out_of = c3.number_input("Out of", 0.5, 1000.0, 30.0, 0.5)
        day = c4.date_input("Date", value=dt.date.fromisoformat(buddy.profile._today()))  # noqa: SLF001
        if st.form_submit_button("Add result", type="primary"):
            try:
                buddy.profile.add_assessment_result(pick, kind, got, out_of, assessment_date=day.isoformat())
                st.rerun()
            except ERRORS as exc:
                st.error(str(exc))
    history = buddy.profile.get_assessment_history(pick, include_inactive=True)
    if not history:
        md("<div class='lm-subject-meta'>No results for this subject yet.</div>")
    for r in reversed(history):
        state = "" if r.status.value == "active" else f" <span class='lm-subject-meta'>({esc(r.status.value)}, kept as history)</span>"
        md(f"<div class='lm-fact'>{esc(r.assessment_date or r.recorded_at[:10])} · {esc(TYPE_LABEL[r.assessment_type.value])}: "
           f"<b>{r.obtained_marks:g}/{r.max_marks:g}</b> = {r.percentage:g}% {chip(r.data_source.value)}{state}</div>")
    with st.expander("Add an upcoming exam"):
        with st.form("ah_upcoming", clear_on_submit=True):
            c1, c2 = st.columns(2)
            kind = c1.selectbox("Assessment", list(TYPE_LABEL), format_func=TYPE_LABEL.get, key="ah_up_kind")
            day = c2.date_input("Date", key="ah_up_day",
                                value=dt.date.fromisoformat(buddy.profile._today()) + dt.timedelta(days=7))  # noqa: SLF001
            if st.form_submit_button("Add"):
                try:
                    buddy.profile.add_upcoming_assessment(pick, kind, day.isoformat())
                    st.rerun()
                except ERRORS as exc:
                    st.error(str(exc))
    with st.expander("Record a difficulty you are facing"):
        with st.form("ah_challenge", clear_on_submit=True):
            cat = st.selectbox("What kind", [c.value for c in ChallengeCategory],
                               format_func=lambda c: c.replace("_", " ").capitalize())
            text = st.text_input("Describe it", placeholder="e.g. I can't balance DSA practice with coursework")
            if st.form_submit_button("Save"):
                try:
                    buddy.profile.add_challenge(student_id, cat, text)
                    st.toast("Saved.")
                except ERRORS as exc:
                    st.error(str(exc))


# --------------------------------------------------------------------------- performance analytics
def performance_tab(student_id: str, buddy) -> None:
    perf = buddy.roadmaps.assessment.analyse_exam_performance(student_id)
    points = []
    for sp in perf:
        for p in sp.history:
            if getattr(p, "percentage", None) is not None and getattr(p, "date", None):
                points.append({"subject": sp.course_code, "date": p.date, "percentage": p.percentage,
                               "type": TYPE_LABEL.get(getattr(p, "assessment_type", ""), "")})
    if not points:
        md("<div class='lm-subject-meta'>Add dated exam results to see your performance over time.</div>")
        return
    df = pd.DataFrame(points)
    section("Marks over time")
    st.altair_chart(line_chart(df, "date", "percentage", "subject", "Percentage"), use_container_width=True)
    with st.expander("Show as a table"):
        st.dataframe(df.rename(columns={"subject": "Course", "date": "Date", "percentage": "%", "type": "Assessment"}),
                     hide_index=True, use_container_width=True)
    latest = pd.DataFrame([{"course": sp.course_code, "latest": sp.latest_percentage} for sp in perf
                           if sp.latest_percentage is not None])
    if not latest.empty:
        section("Latest result by subject")
        st.altair_chart(bar_chart(latest, "course", "latest", "Course", "Latest %", max_y=100), use_container_width=True)
    section("What the numbers say")
    for sp in perf:
        if sp.valid_percentages:
            by_type = ", ".join(f"{TYPE_LABEL.get(k, k)} {v:g}%" for k, v in sp.average_by_type.items())
            md(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(sp.course_code)} {esc(sp.subject_name)}</div>"
               f"<div class='lm-subject-meta'>{esc(sp.trend_note)} Averages: {esc(by_type)}.</div>"
               + "".join(f"<div class='cv-ask'>{esc(m)}</div>" for m in sp.missing_data[:2]) + "</div>")


# --------------------------------------------------------------------------- skill assessments
def assessments_tab(student_id: str, buddy) -> None:
    a = buddy.roadmaps.assessment
    key = f"diag_{student_id}"
    state = st.session_state.get(key)
    if state:
        _run_diagnostic(student_id, buddy, key, state)
        return
    section("Take a diagnostic")
    md("<div class='lm-subject-meta'>About 6–8 questions that adapt to your answers. They are graded in Python and "
       "count as objective evidence for the Skill Gap Analyzer. LearnMate-authored questions, not IIT Patna exams."
       "</div>")
    skills = list(a.bank.skills)
    c1, c2 = st.columns([3, 1])
    skill = c1.selectbox("Skill", skills, format_func=lambda s: buddy.kb.get_skill(s).name if buddy.kb.get_skill(s) else s,
                         key="ah_diag_skill", label_visibility="collapsed")
    if c2.button("Start", key="ah_diag_start", type="primary"):
        try:
            session, q = a.start_diagnostic(student_id, skill)
            st.session_state[key] = {"session": session.id, "question": q, "feedback": None}
            st.rerun()
        except ERRORS as exc:
            st.error(str(exc))
    report = a.generate_report(student_id)
    rows = [{"Skill": s.skill_name, "Score": s.score, "Reliability": s.reliability.value,
             "Graded results": s.graded_count, "Diagnostics": s.diagnostic_count,
             "Your self-rating": s.self_declared_rating} for s in report.skills
            if s.graded_count or s.diagnostic_count or s.self_declared_rating]
    section("Skill evidence")
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                     column_config={"Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f")})
        md("<div class='lm-subject-meta'>Self-ratings are shown but never count towards a score.</div>")
    else:
        md("<div class='lm-subject-meta'>No skill evidence yet. Take a diagnostic or add exam results.</div>")
    done = [s for s in a.list_sessions(student_id) if s.status == "completed"]
    if done:
        section("Completed diagnostics")
        for s in reversed(done[-6:]):
            res = a.get_session_result(s.id).get(s.target_skill_id)
            if res:
                md(f"<div class='lm-fact'>{esc(s.completed_at[:10] if s.completed_at else '')} · "
                   f"{esc(buddy.kb.get_skill(s.target_skill_id).name)}: <b>{res.score:.0f}%</b> "
                   f"<span class='lm-subject-meta'>{res.correct}/{res.answered} correct, level {esc(res.level_label)}"
                   f"</span> {chip(s.data_source)}</div>")


def _run_diagnostic(student_id: str, buddy, key: str, state: dict) -> None:
    a = buddy.roadmaps.assessment
    fb = state.get("feedback")
    if fb is not None:
        md(f"<div class='{'dg-ok' if fb.is_correct else 'dg-no'}'><b>{'Correct' if fb.is_correct else 'Not quite'}.</b> "
           f"{esc(fb.explanation)}</div>")
        if fb.session_finished:
            res = a.get_session_result(state["session"])
            for skill_id, r in res.items():
                md(f"<div class='db-next'><div class='db-next-label'>Diagnostic finished</div><div class='db-next-text'>"
                   f"{esc(buddy.kb.get_skill(skill_id).name)}: {r.score:.0f}%</div><div class='lm-subject-meta'>"
                   f"{r.correct} of {r.answered} correct; highest level passed: {esc(r.level_label)}. Saved as "
                   "diagnostic evidence; your skill gaps now use it.</div></div>")
            if st.button("Done", key="dg_done", type="primary"):
                st.session_state.pop(key, None)
                st.rerun()
            return
        if st.button("Next question", key="dg_next", type="primary"):
            state["feedback"] = None
            st.rerun()
        return
    q = state["question"]
    md(f"<div class='dg-q'><div class='lm-subject-meta'>{esc(q.difficulty_label)} · {esc(q.topic.replace('_', ' '))}</div>"
       f"<div class='dg-stem'>{esc(q.stem)}</div></div>")
    choice = st.radio("Your answer", list(range(len(q.options))), format_func=lambda i: q.options[i],
                      index=None, key=f"dg_ans_{q.id}")
    c1, c2, _ = st.columns([1, 1, 4])
    if c1.button("Submit", key=f"dg_sub_{q.id}", type="primary", disabled=choice is None):
        fb = a.submit_answer(state["session"], q.id, int(choice))
        state["feedback"] = fb
        if fb.next_question is not None:
            state["question"] = fb.next_question
        st.rerun()
    if c2.button("Stop", key=f"dg_stop_{q.id}"):
        a.abandon_diagnostic(state["session"])
        st.session_state.pop(key, None)
        st.rerun()


# --------------------------------------------------------------------------- weak areas
def weak_tab(student_id: str, buddy) -> None:
    perf = buddy.roadmaps.assessment.analyse_exam_performance(student_id)
    weak = [sp for sp in perf if sp.latest_percentage is not None and
            (sp.latest_percentage < 50 or sp.trend.value == "declining")]
    section("Subjects needing attention")
    if not weak:
        md("<div class='lm-subject-meta'>No subject is below 50% or declining in your saved results.</div>")
    for sp in weak:
        why = "below 50%" if sp.latest_percentage < 50 else "declining"
        md(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(sp.course_code)} {esc(sp.subject_name)}</div>"
           f"<div class='lm-subject-meta'>Latest {sp.latest_percentage:g}% ({why}). {esc(sp.trend_note)}</div></div>")
    report = buddy.roadmaps.assessment.generate_report(student_id)
    section("Repeatedly weak topics")
    if not report.weak_topics:
        md("<div class='lm-subject-meta'>None found. Topic weaknesses come only from topic-level marks or tagged "
           "diagnostic questions, never from an overall score.</div>")
    for t in report.weak_topics:
        md(f"<div class='lm-fact'>{esc(t.topic.replace('_', ' '))} <span class='lm-subject-meta'>{t.percentage:g}%, weak in "
           f"{t.weak_in_assessments} of {t.assessments} assessments ({esc(t.source.replace('_', ' '))})</span></div>")

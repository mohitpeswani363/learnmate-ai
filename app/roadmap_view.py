"""My Learning Roadmap (Module 12 page over Modules 5, 6, 8 and 9).

Plans are generated, checked by the academic rule engine and published only after confirmation.
"""

from __future__ import annotations

import datetime as dt

import streamlit as st

from learnmate.profile import ConfirmationRequiredError
from learnmate.roadmap import RoadmapBlockedError, RoadmapError
from ui import chip, esc, header, md, meter, section

STATUS_LABEL = {"done": "Done", "in_progress": "In progress", "missed": "Missed", "skipped": "Skipped"}
KIND_LABEL = {"academic": "Coursework", "placement": "Placement preparation", "revision": "Revision",
              "assessment": "Check your level", "review": "Weekly review"}


def roadmap_view(student_id: str, buddy) -> None:
    header("My Learning Roadmap", "A week of study built from your subjects, exam results, skill gaps and real study "
           "hours, checked against academic rules before it can be used.")
    rs, profile = buddy.roadmaps, buddy.profile
    student = profile.get_student(student_id)
    if student.weekly_study_hours is None:
        section("First, how much time do you have?")
        md("<div class='lm-subject-meta'>LearnMate never guesses your study time. Enter the hours you can really study "
           "in a week, outside classes.</div>")
        c1, c2 = st.columns([1, 3])
        hours = c1.number_input("Hours per week", 1.0, 80.0, 10.0, 0.5, key="rm_hours")
        if c2.button("Save my hours", key="rm_hours_save", type="primary"):
            profile.set_weekly_study_hours(student_id, hours, confirmed=True)  # the button is the confirmation
            st.rerun()
        return

    active = rs.get_active(student_id)
    versions = rs.list_roadmaps(student_id)
    c1, c2 = st.columns([3, 2])
    if c1.button("Build a new version from my latest records", key="rm_generate", type="primary"):
        try:
            rm = rs.generate(student_id)
            st.session_state["rm_draft"] = rm.id
            if rm.status.value != "validated":
                st.error("This version did not pass validation, so it was saved as rejected and cannot be used. "
                         "See the reasons below.")
            st.rerun()
        except (RoadmapBlockedError, RoadmapError, ValueError) as exc:
            st.error(str(exc))
    c2.markdown(f"<div class='lm-subject-meta'>{len(versions)} version(s) saved; earlier versions are never "
                "overwritten.</div>", unsafe_allow_html=True)

    draft_id = st.session_state.get("rm_draft")
    draft = rs.get(draft_id) if draft_id else None
    if draft and (not active or draft.id != active.id):
        _validation(draft)
        if draft.status.value == "validated":
            msg = (f"{draft.roadmap_code} replaces {active.roadmap_code}, which stays in your history." if active
                   else f"{draft.roadmap_code} becomes your plan for the week of {draft.week_start}.")
            md(f"<div class='lm-confirm'><div class='lm-confirm-title'>Use this plan?</div><p>{esc(msg)}</p></div>")
            a, b, _ = st.columns([1.2, 1, 3])
            if a.button("Use this plan", key="rm_publish", type="primary"):
                try:
                    rs.publish(draft.id)
                except ConfirmationRequiredError:
                    rs.publish(draft.id, confirmed=True)   # replacing: the strip above was the confirmation
                st.session_state.pop("rm_draft", None)
                st.rerun()
            if b.button("Not now", key="rm_discard"):
                st.session_state.pop("rm_draft", None)
                st.rerun()
        _plan(student_id, buddy, draft, preview=True)
        return
    if active is None:
        md("<div class='lm-subject-meta'>No active plan yet. Build one with the button above.</div>")
        return
    _validation(active)
    _plan(student_id, buddy, active, preview=False)


WHY_ORDER = (("why_now", "Why now"), ("marks_influence", "Your marks"), ("why_important", "Why it matters"),
             ("activity_rationale", "Why this activity"), ("expected_improvement", "Expected result"))


def _why(t: dict) -> str:
    """Practice and the task's explanation, folded away so the list stays scannable."""
    exp = t.get("explanation") or {}
    rows = [(label, exp[key]) for key, label in WHY_ORDER if isinstance(exp, dict) and exp.get(key)]
    if isinstance(exp, str):
        rows = [("Why", exp)]
    if t.get("practice_activity"):
        rows.insert(0, ("Practice", t["practice_activity"]))
    if not rows:
        return ""
    body = "".join(f"<div class='lm-subject-meta'><b>{esc(k)}:</b> {esc(v)}</div>" for k, v in rows)
    return f"<details class='rm-why'><summary>Practice and why this task</summary>{body}</details>"


def _validation(rm) -> None:
    v = rm.validation
    verdict = v.get("verdict", "VALID" if v.get("passed") else "INVALID")
    cls = {"VALID": "verified_official", "NEEDS_VERIFICATION": "self_declared"}.get(verdict, "missing")
    md(f"<div class='lm-fact'><b>{esc(rm.roadmap_code)}</b> · week of {esc(rm.week_start)} · academic rule check: "
       f"<span class='src src--{cls}'>{esc(verdict.replace('_', ' ').capitalize())}</span>"
       + (" " + chip("simulated") if rm.data_is_simulated else "") + "</div>")
    issues = v.get("issues") or []
    for i in issues[:4]:
        text = i if isinstance(i, str) else i.get("message") or i.get("reason") or str(i)
        md(f"<div class='cv-ask'>{esc(text)}</div>")


def _plan(student_id: str, buddy, rm, preview: bool) -> None:
    c = rm.content
    tasks = c["tasks"]
    statuses = {} if preview else {k: v["status"] for k, v in buddy.memory.store.task_statuses(rm.id).items()}
    done = [t for t in tasks if statuses.get(t["id"]) == "done"]
    md(meter(len(done), len(tasks) or 1, "Completed this week", f"{len(done)} of {len(tasks)} tasks")
       + meter(rm.weekly_minutes_scheduled, rm.weekly_minutes_available or 1, "Time planned",
               f"{rm.weekly_minutes_scheduled} of {rm.weekly_minutes_available} min (the rest is buffer)"))

    section("Subject priorities")
    cols = st.columns(min(3, len(c.get("focus", [])) or 1), gap="medium")
    for col, f in zip(cols, c.get("focus", [])[:3]):
        top = sorted(f.get("components", []), key=lambda x: -x["contribution"])[:2]
        col.markdown(f"<div class='db-subj'><div class='db-subj-code'>#{f.get('rank', '')} {esc(f['course_code'])}</div>"
                     f"<div class='lm-subject-title'>{esc(f['subject_name'])}</div>"
                     + "".join(f"<div class='lm-subject-meta'>{esc(x['explanation'])}</div>" for x in top) + "</div>",
                     unsafe_allow_html=True)

    t1, t2, t3 = st.tabs(["This week's targets", "Daily schedule", "Resources"])
    with t1:
        for kind in ("academic", "placement", "revision", "assessment", "review"):
            group = [t for t in tasks if t.get("kind") == kind]
            if not group:
                continue
            section(KIND_LABEL.get(kind, kind))
            for t in group:
                s = statuses.get(t["id"])
                left, right = st.columns([5, 1.4])
                left.markdown(
                    f"<div class='rm-task {'rm-task--done' if s == 'done' else ''}'><div class='lm-subject-title'>"
                    f"{esc(t.get('subject_or_skill', ''))}: {esc(t.get('topic', ''))}"
                    f" <span class='lm-subject-meta'>{t.get('estimated_minutes', '')} min"
                    + (f" · {esc(STATUS_LABEL[s])}" if s else "") + "</span></div>"
                    f"<div class='lm-subject-meta'>{esc(t.get('what_to_study') or t.get('instructions') or '')}</div>"
                    + (f"<div class='lm-subject-meta'>Done when: {esc(t['completion_criteria'])}</div>"
                       if t.get("completion_criteria") else "")
                    + _why(t)
                    + "</div>", unsafe_allow_html=True)
                if not preview:
                    new = right.selectbox("Status", ["not started", "in_progress", "done", "missed", "skipped"],
                                          index=["not started", "in_progress", "done", "missed", "skipped"].index(s or "not started"),
                                          key=f"rm_st_{rm.id}_{t['id']}", label_visibility="collapsed",
                                          format_func=lambda x: STATUS_LABEL.get(x, "Not started"))
                    if new != (s or "not started") and new != "not started":
                        buddy.memory.store.set_task_status(rm.id, t["id"], new)
                        st.rerun()
    with t2:
        sched = c.get("schedule", {})
        days = sched.get("days", [])
        cols = st.columns(min(4, len(days)) or 1, gap="small")
        for i, d in enumerate(days):
            with cols[i % len(cols)]:
                label = dt.date.fromisoformat(d["date"]).strftime("%a %d %b")
                body = "".join(f"<div class='rm-slot'><b>{s['minutes']}m</b> {esc(s['title'])}"
                               f"<div class='lm-subject-meta'>{esc(s.get('time_of_day', ''))}</div></div>"
                               for s in d.get("sessions", []))
                if not d.get("available", True):
                    body = "<div class='lm-subject-meta'>Unavailable</div>"
                exams = "".join(f"<div class='cv-ask'>{esc(e if isinstance(e, str) else e.get('label', e))}</div>"
                                for e in d.get("exams", []))
                md(f"<div class='rm-day'><div class='rm-day-head'>{esc(label)}</div>{exams}"
                   f"{body or '<div class=lm-subject-meta>Rest or buffer</div>'}</div>")
    with t3:
        seen = set()
        for t in tasks:
            r = t.get("resource") or {}
            if not r or r.get("resource_id") in seen:
                continue
            seen.add(r.get("resource_id"))
            link = f"<a href='{esc(r['url'])}' target='_blank'>{esc(r['title'])}</a>" if r.get("url") else esc(r.get("title"))
            md(f"<div class='lm-fact'>{link} <span class='lm-subject-meta'>{esc(r.get('verification', '').replace('_', ' '))}"
               f" · for {esc(t.get('topic', ''))}</span></div>")
        md("<div class='lm-subject-meta'>Open resources are well-known free providers; links were not re-checked "
           "in this offline build.</div>")
    for n in c.get("notes", [])[:4]:
        md(f"<div class='lm-subject-meta'>{esc(n)}</div>")

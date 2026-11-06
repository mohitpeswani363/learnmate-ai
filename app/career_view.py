"""Career page for the LearnMate Streamlit app (Module 10).

Explore directions, build a career roadmap, practise soft skills, keep an evidence-based resume
and see career progress. Rendering only: every decision is made by learnmate.career.
"""

from __future__ import annotations

import html
import json

import streamlit as st

from learnmate.career import SECTIONS, CareerError, CareerService, ResumeError
from learnmate.profile import ConfirmationRequiredError
from learnmate.profile.errors import NotFoundError, ProfileValidationError
from learnmate.roadmap import RoadmapBlockedError

ERRORS = (CareerError, ResumeError, ProfileValidationError, NotFoundError, RoadmapBlockedError, ValueError)
STATUS_MARK = {"missing": ("Not assessed", "mk mk--missing"), "weak": ("Below target", "mk mk--weak"),
               "on_track_unconfirmed": ("Needs confirming", "mk mk--confirm"), "strong": ("Meets target", "mk mk--strong")}
VERIFY_CLASS = {"institute_record": "verified_official", "learnmate_record": "derived", "proof_link": "diagnostic",
                "unverified": "self_declared"}
SECTION_LABEL = {"education": "Education", "academic_achievement": "Academic achievement",
                 "technical_skill": "Technical skills", "project": "Project", "internship": "Internship / experience",
                 "position_of_responsibility": "Position of responsibility", "certification": "Certification",
                 "competition": "Competition", "extracurricular": "Extracurricular"}


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def tag(label: str, cls: str) -> str:
    return f"<span class='src src--{esc(cls)}'>{esc(label)}</span>"


def segbar(value: float, of: float, n: int = 10) -> str:
    filled = 0 if not of else round(n * min(1.0, value / of))
    return "<span class='seg' aria-hidden='true'>" + "".join(
        f"<i class='{'on' if i < filled else ''}'></i>" for i in range(n)) + "</span>"


def _confirmable(key: str, run, label: str) -> None:
    """Run an action; if it needs confirmation, show the amber strip with Save / Not now."""
    pending = st.session_state.get(f"pending_{key}")
    if pending:
        st.markdown(f"<div class='lm-confirm'><div class='lm-confirm-title'>{esc(label)}</div>"
                    f"<p>{esc(pending)}</p></div>", unsafe_allow_html=True)
        c1, c2, _ = st.columns([1, 1, 3])
        if c1.button("Save", key=f"{key}_yes", type="primary"):
            try:
                run(True)
                st.session_state.pop(f"pending_{key}", None)
                st.rerun()
            except ERRORS as exc:
                st.error(str(exc))
        if c2.button("Not now", key=f"{key}_no"):
            st.session_state.pop(f"pending_{key}", None)
            st.rerun()


def _try(key: str, run, summary) -> bool:
    try:
        run(False)
        return True
    except ConfirmationRequiredError as exc:
        st.session_state[f"pending_{key}"] = summary(exc.preview)
        st.rerun()
    except ERRORS as exc:
        st.error(str(exc))
    return False


# =========================================================================== page
def career_view(student_id: str, career: CareerService) -> None:
    st.markdown("<h1 class='lm-heading'>Career</h1><p class='lm-sub'>Explore directions beyond your curriculum and "
                "collect the evidence for them. Everything here is guidance, not a mandatory list, and nothing here "
                "promises an internship or placement.</p>", unsafe_allow_html=True)
    tabs = st.tabs(["Explore", "Roadmap", "Soft skills", "Resume", "Progress"])
    with tabs[0]:
        explore_tab(student_id, career)
    with tabs[1]:
        roadmap_tab(student_id, career)
    with tabs[2]:
        soft_tab(student_id, career)
    with tabs[3]:
        resume_tab(student_id, career)
    with tabs[4]:
        progress_tab(student_id, career)


# --------------------------------------------------------------------------- explore
def explore_tab(student_id: str, career: CareerService) -> None:
    data = career.data
    cats = career.explorer.categories()
    labels = {d["id"]: f"{c['label']}: {d['label']}" for c in cats for d in c["domains"]}
    selected = career.selected_domains(student_id)
    st.markdown("<p class='lm-section'>Your directions</p>", unsafe_allow_html=True)
    choice = st.multiselect("Pick one or more, most important first", list(labels), default=selected,
                            format_func=lambda d: labels[d], key="career_domains", label_visibility="collapsed")
    other = st.text_input("Describe your own goal", key="career_other") if "other" in choice else None
    if st.button("Save my directions", disabled=not choice or choice == selected):
        def run(ok):
            career.set_domains(student_id, choice, other=other, confirmed=ok)
        _try("domains", run, lambda p: "Replace your current directions with: "
             + ", ".join(labels[d].split(": ", 1)[1] for d in choice) + ". The old ones stay in your change history.")
    _confirmable("domains", lambda ok: career.set_domains(student_id, choice, other=other, confirmed=ok),
                 "Replace your career directions")

    st.markdown("<p class='lm-section'>Look at a direction</p>", unsafe_allow_html=True)
    look = st.selectbox("Direction", [d for d in labels if d != "other"], format_func=lambda d: labels[d],
                        index=0, key="career_look", label_visibility="collapsed")
    p = career.explorer.profile(look)
    st.markdown(f"<div class='cv-domain'><div class='cv-domain-title'>{esc(p['label'])}</div>"
                f"<div class='lm-subject-meta'>{esc(p['summary'])}</div>"
                f"<div class='lm-subject-meta'>Typical starting roles: {esc(', '.join(p['entry_roles']) or 'not listed')}"
                f"</div></div>", unsafe_allow_html=True)
    st.markdown(f"<div class='cv-note'>Recommended skills, not mandatory qualifications. {esc(p['qualifications_note'])}"
                "</div>", unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3, gap="large")
    for col, title, rows in ((c1, "Technical skills", p["technical_skills"]),
                             (c2, "Business and professional skills", p["business_skills"] + p["exam_skills"])):
        with col:
            st.markdown(f"<p class='lm-section'>{title}</p>", unsafe_allow_html=True)
            if not rows:
                st.markdown("<div class='lm-subject-meta'>None listed for this direction.</div>", unsafe_allow_html=True)
            for s in rows:
                st.markdown(f"<div class='lm-fact'><b>{esc(s['name'])}</b> <span class='lm-subject-meta'>"
                            f"{esc(s['level'])}, {esc(s['relevance'])}</span><div class='lm-subject-meta'>"
                            f"{esc(s['why'])}</div></div>", unsafe_allow_html=True)
    with c3:
        st.markdown("<p class='lm-section'>Soft skills</p>", unsafe_allow_html=True)
        for s in p["soft_skills"]:
            st.markdown(f"<div class='lm-fact'><b>{esc(s['name'])}</b><div class='lm-subject-meta'>{esc(s['why'])}"
                        "</div></div>", unsafe_allow_html=True)
    with st.expander(f"Projects and activities for {p['label']}"):
        for pr in p["projects"]:
            st.markdown(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(pr['title'])} "
                        f"<span class='lm-subject-meta'>{esc(pr['level'])}</span></div><div class='lm-subject-meta'>"
                        f"{esc(pr['description'])}</div><div class='lm-subject-meta'>Shows: {esc(pr['evidence'])}"
                        "</div></div>", unsafe_allow_html=True)
        for a in p["activities"]:
            st.markdown(f"<div class='lm-fact'>{esc(a['title'])}: <span class='lm-subject-meta'>{esc(a['detail'])}"
                        "</span></div>", unsafe_allow_html=True)
    with st.expander("Related IIT Patna courses and open resources"):
        for c in p["iitp_courses"]:
            st.markdown(f"<div class='lm-fact'>{esc(c['code'])} {esc(c['name'])} "
                        f"{tag('Verified course', 'verified_official')}</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='lm-subject-meta'>{esc(p['electives_note'])} Course relevance is LearnMate's "
                    "judgement.</div>", unsafe_allow_html=True)
        for r in p["open_resources"]:
            link = f"<a href='{esc(r['url'])}' target='_blank'>{esc(r['title'])}</a>" if r.get("url") else esc(r["title"])
            st.markdown(f"<div class='lm-fact'>{link} <span class='lm-subject-meta'>{esc(r.get('provider') or '')}"
                        "</span></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='lm-subject-meta'>{esc(data.domain_meta.get('open_resource_verification', ''))}</div>",
                    unsafe_allow_html=True)

    st.markdown("<p class='lm-section'>Compare directions</p>", unsafe_allow_html=True)
    comp = st.multiselect("Compare", [d for d in labels if d != "other"], default=[d for d in selected if d != "other"][:3],
                          format_func=lambda d: labels[d].split(": ", 1)[1], max_selections=4, key="career_compare",
                          label_visibility="collapsed")
    if len(comp) >= 2:
        c = career.explorer.compare(comp)
        head = "".join(f"<th>{esc(d['label'])}</th>" for d in c["domains"])
        body = ""
        for r in c["rows"]:
            cells = "".join(f"<td>{esc((r['domains'][d['id']]['level'] or 'yes') if d['id'] in r['domains'] else '')}</td>"
                            for d in c["domains"])
            body += f"<tr><th scope='row'>{esc(r['name'])} <span class='lm-subject-meta'>{esc(r['group'])}</span></th>{cells}</tr>"
        st.markdown(f"<div class='cv-table-wrap'><table class='cv-table'><thead><tr><th>Skill</th>{head}</tr></thead>"
                    f"<tbody>{body}</tbody></table></div><div class='lm-subject-meta'>{esc(c['note'])}</div>",
                    unsafe_allow_html=True)
    else:
        st.markdown("<div class='lm-subject-meta'>Pick two or more directions to compare them.</div>",
                    unsafe_allow_html=True)


# --------------------------------------------------------------------------- roadmap
def roadmap_tab(student_id: str, career: CareerService) -> None:
    active = career.active_roadmap(student_id)
    drafts = [r for r in career.list_roadmaps(student_id) if r["status"] == "draft"]
    latest_draft = career.get_roadmap(drafts[-1]["id"]) if drafts else None
    if st.button("Build my career roadmap", type="primary", key="cr_build"):
        try:
            rm = career.generate_roadmap(student_id)
            if active is None:
                career.activate_roadmap(rm["id"])
            st.rerun()
        except ERRORS as exc:
            st.error(str(exc))
    if latest_draft and active and latest_draft["id"] != active["id"]:
        st.markdown(f"<div class='lm-confirm'><div class='lm-confirm-title'>A new version is ready</div><p>"
                    f"{esc(latest_draft['code'])} reflects your latest evidence. {esc(active['code'])} stays active "
                    "until you switch, and it is kept either way.</p></div>", unsafe_allow_html=True)
        c1, c2, _ = st.columns([1.4, 1, 3])
        if c1.button("Use the new version", key="cr_switch", type="primary"):
            career.activate_roadmap(latest_draft["id"], confirmed=True)
            st.rerun()
        if c2.button("Preview it", key="cr_preview"):
            st.session_state["cr_show"] = latest_draft["id"]
    show_id = st.session_state.get("cr_show")
    rm = career.get_roadmap(show_id) if show_id else active
    if rm is None:
        st.markdown("<div class='lm-subject-meta'>No career roadmap yet. Pick your directions in Explore, make sure "
                    "your weekly study hours are saved, then build one.</div>", unsafe_allow_html=True)
        return
    cur = rm["current_position"]
    st.markdown(f"<p class='lm-subject-meta'>{esc(rm['code'])} ({esc(rm['status'])}) "
                + (tag("Simulated", "simulated") if rm["data_is_simulated"] else "") + "</p>", unsafe_allow_html=True)
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("<p class='lm-section'>Where you are</p>", unsafe_allow_html=True)
        st.markdown(f"<div class='lm-fact'>{esc(cur['programme'])}, year {cur['year']}, semester {cur['semester']}</div>"
                    f"<div class='lm-fact'>{cur['career_minutes_per_week']} min a week for career work "
                    f"<span class='lm-subject-meta'>of your {cur['weekly_hours']:g} h</span></div>"
                    f"<div class='lm-fact'>Meets target: {esc(', '.join(cur['strong_skills']) or 'none yet')}</div>"
                    f"<div class='lm-fact'>To build: {cur['skills_to_build']} skills ({cur['not_assessed']} not assessed)"
                    f"</div><div class='lm-fact'>Resume completeness {cur['resume_completeness']}%</div>",
                    unsafe_allow_html=True)
    with c2:
        st.markdown("<p class='lm-section'>Where you are heading</p>", unsafe_allow_html=True)
        for t in rm["target_position"]:
            st.markdown(f"<div class='lm-fact'><b>{esc(t['domain'])}</b>: {esc(', '.join(t['entry_roles']))}</div>",
                        unsafe_allow_html=True)
        st.markdown("<div class='lm-subject-meta'>A direction to work towards, not a promised role.</div>",
                    unsafe_allow_html=True)
        st.markdown("<p class='lm-section'>Learn first</p>", unsafe_allow_html=True)
        for s in rm["skills_first"]:
            st.markdown(f"<div class='lm-fact'><b>{esc(s['name'])}</b><div class='lm-subject-meta'>{esc(s['why'])}"
                        "</div></div>", unsafe_allow_html=True)

    st.markdown("<p class='lm-section'>Learning sequence</p>", unsafe_allow_html=True)
    phases = rm["learning_sequence"]
    shown = phases[:3]
    cols = st.columns(len(shown) or 1, gap="medium")
    for col, ph in zip(cols, shown):
        with col:
            st.markdown(_phase_html(ph), unsafe_allow_html=True)
    if len(phases) > 3:
        with st.expander(f"Later phases ({len(phases) - 3})"):
            for ph in phases[3:]:
                st.markdown(_phase_html(ph), unsafe_allow_html=True)
    legend = "".join(f"<span class='{cls}'></span> {esc(lbl)}" for lbl, cls in STATUS_MARK.values()) + \
        " <span class='mk mk--build'></span> Project"
    st.markdown(f"<div class='cv-legend'>{legend}</div><div class='lm-subject-meta'>{esc(rm['timeline']['basis'])} "
                f"Roughly {rm['timeline']['total_weeks']} weeks, to about {esc(rm['timeline']['approx_end'])}.</div>",
                unsafe_allow_html=True)
    for e in rm["timeline"]["exam_weeks"]:
        st.markdown(f"<div class='lm-subject-meta'>{esc(e)}</div>", unsafe_allow_html=True)
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("<p class='lm-section'>Milestones</p>", unsafe_allow_html=True)
        for m in rm["milestones"][:10]:
            st.markdown(f"<div class='lm-fact'><span class='lm-subject-meta'>week {m['week']}</span> {esc(m['milestone'])}"
                        "</div>", unsafe_allow_html=True)
    with c2:
        st.markdown("<p class='lm-section'>Experience to gain</p>", unsafe_allow_html=True)
        for e in rm["experience_to_gain"][:8]:
            st.markdown(f"<div class='lm-fact'>{esc(e['item'])}<div class='lm-subject-meta'>{esc(e['domain'])}. "
                        f"{esc(e['when'])}</div></div>", unsafe_allow_html=True)
        if rm["soft_skills"]:
            st.markdown("<p class='lm-section'>Soft skills to practise</p>", unsafe_allow_html=True)
            for s in rm["soft_skills"][:5]:
                st.markdown(f"<div class='lm-fact'>{esc(s['name'])} <span class='lm-subject-meta'>{esc(s['status'])}"
                            "</span></div>", unsafe_allow_html=True)
    st.caption(rm["disclaimer"])


def _phase_html(ph: dict) -> str:
    rows = []
    for s in ph["skills"]:
        label, cls = STATUS_MARK.get(s["status"], ("", "mk"))
        rows.append(f"<li><span class='{cls}' title='{esc(label)}'></span><div><b>{esc(s['name'])}</b>"
                    f"<div class='lm-subject-meta'>to {esc(s['target_level'])} · about {s['estimated_hours']} h · "
                    f"weeks {s['weeks'][0]}–{s['weeks'][1]}</div></div></li>")
    for p in ph["projects"]:
        rows.append(f"<li><span class='mk mk--build' title='Project'></span><div><b>Build: {esc(p['title'])}</b>"
                    f"<div class='lm-subject-meta'>about {p['estimated_hours']} h · weeks {p['weeks'][0]}–{p['weeks'][1]}"
                    f"</div></div></li>")
    return (f"<div class='cv-phase'><div class='cv-phase-title'>{esc(ph['title'])}</div><ul>{''.join(rows)}</ul>"
            "</div>")


# --------------------------------------------------------------------------- soft skills
def soft_tab(student_id: str, career: CareerService) -> None:
    soft = career.soft
    st.markdown(f"<div class='cv-note'>{esc(career.data.soft_meta.get('evidence_policy', ''))}</div>",
                unsafe_allow_html=True)
    plans = soft.overview(student_id)
    started = {p["skill_id"] for p in plans}
    cat = {s["id"]: s for s in soft.catalogue()}
    with st.expander("Start a soft skill", expanded=not plans or "ss_pick" in st.session_state):
        options = [s for s in cat if s not in started]
        if st.session_state.get("ss_pick") not in options:   # e.g. chosen on the Dashboard but already started
            st.session_state.pop("ss_pick", None)
        if options:
            pick = st.selectbox("Skill", options, format_func=lambda s: cat[s]["name"], key="ss_pick")
            rating = st.radio("Where are you now? (your own assessment)", [1, 2, 3, 4], horizontal=False, key="ss_rate",
                              format_func=lambda r: f"{r}. {cat[pick]['rubric'][r - 1]['descriptor']}")
            goal = st.text_input("Your objective (optional)", key="ss_goal",
                                 placeholder="Leave blank to use LearnMate's suggestion for your level")
            if st.button("Start", key="ss_start", type="primary"):
                try:
                    soft.start(student_id, pick, rating, objective=goal or None)
                    st.rerun()
                except ERRORS as exc:
                    st.error(str(exc))
    for p in plans:
        sid = p["skill_id"]
        sa, prog, week = p["self_assessment"], p["progress"], p["this_week"]
        with st.expander(f"{p['name']}: self-rated {sa['rating']}/4 ({sa['label']}), target {p['target_rating']}/4",
                         expanded=len(plans) == 1):
            st.markdown(f"<div class='lm-fact'><b>Objective:</b> {esc(p['objective'])}</div>"
                        f"<div class='lm-subject-meta'>Now: {esc(sa['descriptor'])} {tag('Self-declared', 'self_declared')}"
                        "</div>", unsafe_allow_html=True)
            st.markdown(f"<p class='lm-section'>This week ({week['planned_minutes']} min planned)</p>"
                        f"<div class='lm-subject-meta'>{esc(week['budget_reason'])}</div>", unsafe_allow_html=True)
            for t in week["tasks"]:
                c1, c2 = st.columns([5, 1])
                c1.markdown(f"<div class='lm-fact'>{'✓ ' if t['done'] else ''}<b>{esc(t['title'])}</b> "
                            f"<span class='lm-subject-meta'>{t['minutes']} min</span><div class='lm-subject-meta'>"
                            f"{esc(t['how'])}</div></div>", unsafe_allow_html=True)
                if not t["done"] and c2.button("Done", key=f"ss_done_{sid}_{t['id']}"):
                    soft.log(student_id, sid, "practice", item_id=t["id"])
                    st.rerun()
            if week["challenge"]:
                ch = week["challenge"]
                st.markdown(f"<p class='lm-section'>Challenge</p><div class='lm-fact'><b>{esc(ch['title'])}</b>"
                            f"<div class='lm-subject-meta'>{esc(ch['how'])} Keep: {esc(ch['evidence'])}</div></div>",
                            unsafe_allow_html=True)
            with st.form(f"ss_log_{sid}", clear_on_submit=True):
                kind = st.radio("Add", ["reflection", "feedback", "challenge"], horizontal=True,
                                format_func=lambda k: {"reflection": "Reflection", "feedback": "Feedback from someone",
                                                       "challenge": "Challenge done"}[k])
                who = st.selectbox("Feedback from", ["peer", "senior", "mentor", "faculty", "interviewer", "club",
                                                     "other"], help="Only for feedback.")
                note = st.text_area("Notes", placeholder=p["reflection_prompts"][0])
                if st.form_submit_button("Save entry"):
                    try:
                        soft.log(student_id, sid, kind, notes=note, feedback_from=who if kind == "feedback" else None,
                                 item_id=week["challenge"]["id"] if kind == "challenge" and week["challenge"] else None)
                        st.rerun()
                    except ERRORS as exc:
                        st.error(str(exc))
            st.markdown("<p class='lm-section'>Progress (self-reported)</p>", unsafe_allow_html=True)
            top = max([w["minutes"] for w in prog["weekly"]] + [1])
            bars = "".join(f"<div class='wk'><div class='wk-bar' style='height:{max(4, 40 * w['minutes'] / top):.0f}px'"
                           f" title='{w['minutes']} min'></div><div class='wk-label'>{esc(w['week_start'][5:])}</div></div>"
                           for w in prog["weekly"])
            st.markdown(f"<div class='wk-strip wk-strip--small'>{bars}</div><div class='lm-subject-meta'>"
                        f"Self-rating {prog['self_rating_first']} → {prog['self_rating_latest']}. Feedback entries: "
                        f"{sum(prog['feedback_sources'].values())}. {esc(prog['evidence_label'])}</div>",
                        unsafe_allow_html=True)
            for g in prog["guidance"]:
                st.markdown(f"<div class='lm-fact'>{esc(g)}</div>", unsafe_allow_html=True)
            c1, c2 = st.columns([3, 1])
            new = c1.select_slider("New self-rating", [1, 2, 3, 4], value=sa["rating"], key=f"ss_new_{sid}")
            if c2.button("Save rating", key=f"ss_save_{sid}") and new != sa["rating"]:
                soft.rate(student_id, sid, new)
                st.rerun()
            for r in p["resources"]:
                link = f"<a href='{esc(r['url'])}' target='_blank'>{esc(r['title'])}</a>" if r.get("url") else esc(r["title"])
                st.markdown(f"<div class='lm-subject-meta'>{link} {esc(r.get('note') or '')}</div>",
                            unsafe_allow_html=True)


# --------------------------------------------------------------------------- resume
def resume_tab(student_id: str, career: CareerService) -> None:
    rs = career.resume
    selected = [d for d in career.selected_domains(student_id) if d != "other"]
    c1, c2 = st.columns(2)
    domain = c1.selectbox("Target direction", [None] + selected, key="rs_domain", index=1 if selected else 0,
                          format_func=lambda d: "No specific direction" if d is None else career.data.domains[d]["label"])
    default_fmt = career.data.domains[domain]["resume_format"] if domain else "general"
    fmts = list(career.data.formats)
    fmt = c2.selectbox("Format", fmts, index=fmts.index(default_fmt), key=f"rs_fmt_{domain}",
                       format_func=lambda f: career.data.formats[f]["label"])

    cands = rs.import_candidates(student_id)
    if cands:
        st.markdown("<p class='lm-section'>From your LearnMate records</p>", unsafe_allow_html=True)
        for c in cands:
            a, b = st.columns([5, 1])
            a.markdown(f"<div class='lm-fact'><b>{esc(c['title'])}</b> <span class='lm-subject-meta'>"
                       f"{esc(SECTION_LABEL[c['section']])}</span><div class='lm-subject-meta'>{esc(c['details'])}</div>"
                       + "".join(f"<div class='cv-ask'>{esc(m)}</div>" for m in c["needs_input"]) + "</div>",
                       unsafe_allow_html=True)
            if b.button("Add", key=f"rs_imp_{c['ref']}"):
                rs.import_candidate(student_id, c["ref"], confirmed=True)  # the card above is the preview
                st.rerun()

    with st.expander("Add an entry"):
        with st.form("rs_add", clear_on_submit=True):
            sec = st.selectbox("Section", SECTIONS, format_func=lambda s: SECTION_LABEL[s])
            title = st.text_input("Title", help="Project name, role, certificate, competition...")
            c1, c2 = st.columns(2)
            org = c1.text_input("Organisation")
            role = c2.text_input("Your role")
            c1, c2 = st.columns(2)
            start = c1.text_input("Start (YYYY-MM)")
            end = c2.text_input("End (YYYY-MM or present)")
            desc = st.text_input("Short description or result")
            bullets = st.text_area("Bullets (one per line)")
            skills = st.multiselect("Skills used", [s.id for s in career.kb.get_skills()],
                                    format_func=career.data.skill_name)
            link = st.text_input("Link (repository, demo or certificate)")
            st.markdown("<div class='lm-subject-meta'>Enter only what really happened. LearnMate never adds numbers "
                        "or experience for you.</div>", unsafe_allow_html=True)
            if st.form_submit_button("Add to resume", type="primary"):
                try:
                    rs.add_entry(student_id, sec, title, organisation=org, role=role, start_date=start, end_date=end,
                                 description=desc, bullets=[b for b in bullets.splitlines() if b.strip()],
                                 skills=skills, link=link)
                    st.rerun()
                except ERRORS as exc:
                    st.error(str(exc))

    draft = rs.build(student_id, fmt, domain)
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown(f"<p class='lm-section'>Your entries</p>", unsafe_allow_html=True)
        entries = rs.list_entries(student_id)
        if not entries:
            st.markdown("<div class='lm-subject-meta'>No entries yet. Add one above, or add your records.</div>",
                        unsafe_allow_html=True)
        for e in entries:
            with st.container(border=True):
                st.markdown(f"<div class='lm-subject-title'>{esc(e['title'])} <span class='lm-subject-meta'>"
                            f"{esc(SECTION_LABEL[e['section']])}</span></div>"
                            f"<div>{tag(e['verification_label'], VERIFY_CLASS[e['verification']])}</div>"
                            + "".join(f"<div class='lm-fact'>• {esc(b)}</div>" for b in e["bullets"])
                            + "".join(f"<div class='cv-ask'>{esc(m)}</div>" for m in e["needs_input"]),
                            unsafe_allow_html=True)
                c1, c2 = st.columns(2)
                if e["bullets"] and c1.button("Check bullets", key=f"rs_chk_{e['id']}"):
                    st.session_state[f"rs_check_{e['id']}"] = True
                if c2.button("Remove", key=f"rs_rm_{e['id']}"):
                    st.session_state["pending_rs_rm"] = e["id"]
                if st.session_state.get(f"rs_check_{e['id']}"):
                    cache = st.session_state.setdefault("rs_bullet_cache", {})  # avoid repeat AI calls on rerun
                    for b in e["bullets"]:
                        key = (e["id"], b)
                        if key not in cache:
                            cache[key] = rs.improve_bullet(b, e["section"], e.get("description"))
                        a = cache[key]
                        st.markdown(f"<div class='lm-fact'><b>{esc(b)}</b></div>"
                                    + ("<div class='lm-subject-meta'>Looks good.</div>" if a["ok"] else "")
                                    + "".join(f"<div class='lm-subject-meta'>• {esc(i)}</div>" for i in a["issues"])
                                    + "".join(f"<div class='cv-ask'>{esc(q)}</div>" for q in a["prompts"])
                                    + (f"<div class='lm-fact'>Cleaned up: {esc(a['suggestion'])}</div>"
                                       if a["suggestion"] != b else "")
                                    + (f"<div class='lm-fact'>AI suggestion: {esc(a['ai_suggestion'])}</div>"
                                       if a.get("ai_suggestion") else "")
                                    + (f"<div class='lm-subject-meta'>{esc(a['ai_note'])}</div>" if a.get("ai_note") else ""),
                                    unsafe_allow_html=True)
                if st.session_state.get("pending_rs_rm") == e["id"]:
                    st.markdown("<div class='lm-confirm'><div class='lm-confirm-title'>Remove this entry?</div><p>It "
                                "disappears from your resume. Its history stays in your records.</p></div>",
                                unsafe_allow_html=True)
                    y, n = st.columns(2)
                    if y.button("Remove", key=f"rs_rm_yes_{e['id']}", type="primary"):
                        rs.remove_entry(e["id"], confirmed=True)
                        st.session_state.pop("pending_rs_rm", None)
                        st.rerun()
                    if n.button("Keep", key=f"rs_rm_no_{e['id']}"):
                        st.session_state.pop("pending_rs_rm", None)
                        st.rerun()
    with right:
        comp = draft["completeness"]
        st.markdown(f"<p class='lm-section'>Completeness {comp['score']}%</p>{segbar(comp['score'], 100)}"
                    f"<div class='lm-subject-meta'>{esc(comp['note'])}</div>", unsafe_allow_html=True)
        st.markdown("<p class='lm-section'>Needs your input</p>", unsafe_allow_html=True)
        for r in draft["requests"]:
            st.markdown(f"<div class='cv-ask'>{esc(r)}</div>", unsafe_allow_html=True)
        st.markdown("<p class='lm-section'>Preview</p>", unsafe_allow_html=True)
        st.markdown(_resume_html(draft), unsafe_allow_html=True)
        st.download_button("Download as Markdown", draft["markdown"], file_name=f"resume-{student_id}.md",
                           mime="text/markdown", key="rs_dl", use_container_width=True)
        if st.button("Save this version", key="rs_save", use_container_width=True):
            v = rs.save_version(student_id, fmt, domain)
            st.toast(f"Saved version {v['version']}.")

    st.markdown("<p class='lm-section'>Match against a job description</p>", unsafe_allow_html=True)
    jd = st.text_area("Paste the job description", key="rs_jd", height=140, label_visibility="collapsed",
                      placeholder="Paste the role and requirements. The text is checked here and not stored.")
    if st.button("Match", key="rs_match"):
        try:
            st.session_state["rs_result"] = rs.match_job(student_id, jd, evidence=career._mastery(student_id),  # noqa: SLF001
                                                         domains=selected)
        except ERRORS as exc:
            st.error(str(exc))
    m = st.session_state.get("rs_result")
    if m:
        cov = "no recognised skills" if m["coverage_percent"] is None else f"{m['coverage_percent']}% of recognised skills"
        st.markdown(f"<div class='lm-fact'><b>Keyword coverage: {esc(cov)}</b> ({m['recognised_skills']} recognised)</div>"
                    f"<div class='lm-subject-meta'>{esc(m['note'])}</div>", unsafe_allow_html=True)
        if m["ignored_instructions"]:
            st.markdown("<div class='lm-subject-meta'>The description contained text that looked like instructions; "
                        "it was treated as plain text.</div>", unsafe_allow_html=True)
        c1, c2, c3 = st.columns(3, gap="medium")
        c1.markdown("<p class='lm-section'>On your resume</p>" + "".join(
            f"<div class='lm-fact'>{esc(x['name'])}<div class='lm-subject-meta'>{esc('; '.join(x['where']))}</div></div>"
            for x in m["matched"]), unsafe_allow_html=True)
        c2.markdown("<p class='lm-section'>Evidenced, not on resume</p>" + ("".join(
            f"<div class='lm-fact'>{esc(x['name'])}<div class='lm-subject-meta'>{esc(x['evidence'])}</div></div>"
            for x in m["evidenced_not_on_resume"]) or "<div class='lm-subject-meta'>None</div>"), unsafe_allow_html=True)
        c3.markdown("<p class='lm-section'>Missing</p>" + "".join(
            f"<div class='lm-fact'>{esc(x['name'])}<div class='lm-subject-meta'>"
            + (esc("Project idea: " + x['projects'][0]['title']) if x["projects"] else "Learn it first") + "</div></div>"
            for x in m["missing"]), unsafe_allow_html=True)

    ideas = rs.project_suggestions(student_id, selected)
    if ideas:
        st.markdown("<p class='lm-section'>Project ideas that would add evidence</p>", unsafe_allow_html=True)
        for p in ideas[:4]:
            st.markdown(f"<div class='lm-fact'><b>{esc(p['title'])}</b> <span class='lm-subject-meta'>"
                        f"{esc(p['domain_label'])}, {esc(p['level'])}</span><div class='lm-subject-meta'>"
                        f"{esc(p['description'])} Builds: {esc(', '.join(p['builds']))}.</div></div>",
                        unsafe_allow_html=True)


def _resume_html(draft: dict) -> str:
    parts = [f"<div class='cv-resume'><div class='cv-resume-name'>{esc(draft['name'])}</div>"
             "<div class='cv-resume-contact'>Email and phone: add before sending</div>"]
    for sec in draft["sections"]:
        parts.append(f"<div class='cv-resume-sec'>{esc(sec['title'])}</div>")
        for e in sec["entries"]:
            head = esc(e["title"]) + (f", {esc(e['organisation'])}" if e.get("organisation") else "")
            dates = " – ".join(esc(d) for d in (e.get("start_date"), e.get("end_date")) if d)
            parts.append(f"<div class='cv-resume-entry'><b>{head}</b><span>{dates}</span></div>")
            if e.get("description"):
                parts.append(f"<div class='cv-resume-line'>{esc(e['description'])}</div>")
            parts += [f"<div class='cv-resume-line'>• {esc(b)}</div>" for b in e["bullets"]]
    return "".join(parts) + "</div>"


# --------------------------------------------------------------------------- progress
def progress_tab(student_id: str, career: CareerService) -> None:
    cp = career.career_progress(student_id)
    nxt = cp["next_action"]
    st.markdown(f"<div class='lm-next'><div class='lm-next-label'>Next step</div><div class='lm-next-text'>"
                f"{esc(nxt['text'])}</div><div class='lm-subject-meta'>{esc(nxt['why'])}</div></div>",
                unsafe_allow_html=True)
    if not cp["domains"]:
        return
    cols = st.columns(min(3, len(cp["domains"])), gap="large")
    for col, d in zip(cols * 3, cp["domains"]):
        with col:
            st.markdown(f"<p class='lm-section'>{esc(d['label'])}</p>", unsafe_allow_html=True)
            for i in d["indicators"]:
                val = f"{i['value']}%" if i["percent"] else f"{i['value']} of {i['of']}"
                st.markdown(f"<div class='cv-ind'><div class='lm-fact'>{esc(i['label'])}</div>"
                            f"<div>{segbar(i['value'], i['of'])} <span class='lm-subject-meta'>{esc(val)}</span></div>"
                            "</div>", unsafe_allow_html=True)
            if d["skills_completed"]:
                st.markdown(f"<div class='lm-subject-meta'>Meets target: {esc(', '.join(d['skills_completed']))}</div>",
                            unsafe_allow_html=True)
            if d["skills_not_assessed"]:
                st.markdown(f"<div class='lm-subject-meta'>Not assessed yet: {esc(', '.join(d['skills_not_assessed']))}"
                            "</div>", unsafe_allow_html=True)
            if d["projects_pending"]:
                st.markdown(f"<div class='lm-subject-meta'>Projects to consider: {esc(', '.join(d['projects_pending']))}"
                            "</div>", unsafe_allow_html=True)
    st.caption(cp["note"])
    st.download_button("Export my career data (JSON)", json.dumps(career.export(student_id), indent=2, default=str),
                       file_name=f"career-{student_id}.json", mime="application/json", key="cv_export")

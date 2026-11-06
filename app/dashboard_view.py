"""Dashboard (Module 12): one screen over every module, in the LearnMate dark design.

Every number comes from saved records. Anything LearnMate cannot know (for example a CGPA without grades)
is shown as an invitation to add it, never as a made-up value.
"""

from __future__ import annotations

import datetime as dt

import streamlit as st

from learnmate.journey import JourneyService
from learnmate.profile.academics import estimate_cpi
from learnmate.profile.models import CompletionStatus
from learnmate.roadmap import RoadmapBlockedError, score_subjects
from ui import chip, esc, md, mascot

CATEGORY_FIRST = {"technology": "software_engineering", "management": "product_management",
                  "academic_other": "research_higher_studies"}


def icon(name: str, tone: str = "violet") -> str:
    return f"<span class='tile-ic tile-ic--{tone}'><span class='material-symbols-rounded'>{name}</span></span>"


def tile(ic: str, tone: str, label: str, value: str, sub: str = "", bar: float | None = None, extra: str = "") -> str:
    bar_html = (f"<div class='tile-bar' role='img' aria-label='{esc(label)} {bar * 100:.0f} percent'>"
                f"<div style='width:{max(0, min(1, bar)) * 100:.0f}%'></div></div>") if bar is not None else ""
    return (f"<div class='tile'>{icon(ic, tone)}<div class='tile-body'><div class='tile-label'>{esc(label)}</div>"
            f"<div class='tile-value'>{value}</div><div class='tile-sub'>{sub}</div>{bar_html}{extra}</div></div>")


def dashboard_view(student_id: str, buddy, go) -> None:
    profile, progress = buddy.profile, buddy.progress
    student = profile.get_student(student_id)
    first = student.display_name.split(" ")[0]

    # ------------------------------------------------------------------ top bar
    a, b, c = st.columns([6, 1.7, 0.55], vertical_alignment="center")
    sim = f" {chip('simulated')}" if student.data_source.value == "simulated" else ""
    a.markdown(f"<h1 class='hello'>Hey, {esc(first)}!</h1>"
               f"<p class='hello-sub'>Let's turn your goals into a clear roadmap.{sim}</p>", unsafe_allow_html=True)
    if b.button("Chat with Buddy", key="db_chat_top", icon=":material/support_agent:", use_container_width=True):
        go("AI Buddy")
    c.markdown(f"<div class='avatar' title='{esc(student.display_name)}'>{esc(first[:1].upper())}</div>",
               unsafe_allow_html=True)

    dash = progress.dashboard(student_id)
    _setup_guide(student_id, buddy, go)

    # ------------------------------------------------------------------ row 1: buddy hero + stat tiles
    left, right = st.columns([1.12, 1], gap="medium")
    with left:
        with st.container(key="card_hero"):
            md(f"<div class='hero'>{mascot(170, uid='hero')}<div class='bubble'>Tell me about your current challenges, "
               "and I'll help you build a personalised plan.</div></div>")
            with st.form("hero_form", clear_on_submit=True, border=False):
                x, y = st.columns([8, 1], vertical_alignment="bottom")
                text = x.text_input("Describe your problems", placeholder="Describe your problems...",
                                    label_visibility="collapsed")
                sent = y.form_submit_button("", icon=":material/send:", type="primary", use_container_width=True)
            if sent and text.strip():
                buddy.handle(student_id, text.strip())
                go("AI Buddy")
        nxt = dash["next_action"]
        md(f"<div class='next-strip'><span class='material-symbols-rounded'>bolt</span><div><b>Next step:</b> "
           f"{esc(nxt['text'])}<div class='lm-subject-meta'>{esc(nxt['why'])}</div></div></div>")
    with right:
        subjects = profile.list_subjects(student_id)
        current = [s for s in subjects if s.completion_status in (CompletionStatus.IN_PROGRESS,
                                                                  CompletionStatus.FAILED_BACKLOG)]
        done = [s for s in subjects if s.completion_status is CompletionStatus.COMPLETED]
        cur_cr = sum(s.official_credits or 0 for s in current)
        earned = sum(s.official_credits or 0 for s in done)
        cpi = estimate_cpi(subjects)
        perf = buddy.roadmaps.assessment.analyse_exam_performance(student_id)
        latest = None
        for sp in perf:
            for p in sp.history:
                if p.percentage is not None and p.date and (latest is None or p.date > latest[1].date):
                    latest = (sp, p)
        focus = _focus(student_id, buddy)
        r1, r2 = st.columns(2, gap="small")
        r1.markdown(tile("deployed_code", "violet", "Credits now", f"{cur_cr:g}" if current else "–",
                         (f"{earned:g} earned in completed courses" if done else "From the verified course list")
                         + f" {chip('verified_official')}"), unsafe_allow_html=True)
        if cpi["value"] is not None:
            r2.markdown(tile("star", "teal", "Estimated CGPA", f"{cpi['value']:.2f}",
                             f"From {len(cpi['courses'])} graded courses {chip('self_declared')}", cpi["value"] / 10),
                        unsafe_allow_html=True)
        else:
            r2.markdown(tile("star", "teal", "CGPA", "<span class='tile-empty'>Add grades</span>",
                             "Enter grades for completed courses to estimate it"), unsafe_allow_html=True)
        r3, r4 = st.columns(2, gap="small")
        if latest:
            sp, p = latest
            arrow = {"improving": "<span class='trend up' aria-label='improving'>↗</span>",
                     "declining": "<span class='trend down' aria-label='declining'>↘</span>"}.get(sp.trend.value, "")
            r3.markdown(tile("trophy", "amber", "Last exam", f"{p.percentage:g}% {arrow}",
                             f"{esc(sp.course_code)} {esc(p.assessment_type.replace('_', '-'))}, "
                             f"{dt.date.fromisoformat(p.date[:10]).strftime('%d %b')}",
                             p.percentage / 100), unsafe_allow_html=True)
        else:
            r3.markdown(tile("trophy", "amber", "Last exam", "<span class='tile-empty'>No marks yet</span>",
                             "Add results in Academic Hub"), unsafe_allow_html=True)
        r4.markdown(tile("my_location", "pink", "Focus area", f"<span class='tile-focus'>{esc(focus[0])}</span>",
                         esc(focus[1])), unsafe_allow_html=True)

    # ------------------------------------------------------------------ row 2: roadmap + skill/career cards
    left, right = st.columns([1.12, 1], gap="medium")
    with left:
        with st.container(key="card_roadmap"):
            _roadmap_card(student_id, buddy, go)
    with right:
        with st.container(key="card_skills"):
            md("<div class='card-head'>" + icon("emoji_objects", "violet") + "<div><div class='card-title'>Skill "
               "Builder</div><div class='card-sub'>What would you like to work on?</div></div></div>")
            cols = st.columns([1, 1.35, 1.1], gap="small")
            for col, (sid, label, ic) in zip(cols, (("public_speaking", "Speaking", ":material/campaign:"),
                                                    ("communication", "Communication", ":material/forum:"),
                                                    ("leadership", "Leadership", ":material/groups:"))):
                if col.button(label, key=f"db_ss_{sid}", icon=ic, use_container_width=True):
                    st.session_state["ss_pick"] = sid
                    go("Soft Skills")
            with st.form("db_skill_form", clear_on_submit=True, border=False):
                x, y = st.columns([8, 1], vertical_alignment="bottom")
                want = x.text_input("Or type your own", placeholder="Or type your own, e.g. negotiation",
                                    label_visibility="collapsed")
                ok = y.form_submit_button("", icon=":material/arrow_forward:", use_container_width=True)
            if ok and want.strip():
                match = next((k for k, v in buddy.career.data.soft_skills.items()
                              if want.strip().lower() in v["name"].lower()), None)
                if match:
                    st.session_state["ss_pick"] = match
                    go("Soft Skills")
                st.info("That isn't one of the 12 soft skills yet. Try communication, teamwork, negotiation or "
                        "time management.")
        with st.container(key="card_career"):
            dirs = buddy.career.selected_domains(student_id)
            sub = ("Your directions: " + ", ".join(buddy.career.data.domains[d]["label"] for d in dirs)) if dirs \
                else "Which domain interests you?"
            md("<div class='card-head'>" + icon("explore", "blue") + f"<div><div class='card-title'>Career Explorer</div>"
               f"<div class='card-sub'>{esc(sub)}</div></div></div>")
            cols = st.columns([1, 1.4, 1], gap="small")
            for col, (cat, label, ic) in zip(cols, (("technology", "Tech", ":material/memory:"),
                                                    ("management", "Management", ":material/business_center:"),
                                                    ("academic_other", "Others", ":material/category:"))):
                if col.button(label, key=f"db_cat_{cat}", icon=ic, use_container_width=True):
                    st.session_state["career_look"] = CATEGORY_FIRST[cat]
                    go("Career Explorer")
            if st.button("Get suggestions", key="db_career_go", icon=":material/arrow_forward:"):
                go("Career Explorer")

    # ------------------------------------------------------------------ row 3: contests + quick actions
    left, right = st.columns([1.12, 1], gap="medium")
    with left:
        with st.container(key="card_contests"):
            _contests_card(student_id, buddy, go)
    with right:
        with st.container(key="card_quick"):
            md("<div class='card-head'>" + icon("bolt", "violet") + "<div><div class='card-title'>Quick actions</div>"
               "</div></div>")
            actions = (("Analyze performance", ":material/monitoring:", "Academic Hub"),
                       ("Build resume", ":material/description:", "Resume Studio"),
                       ("Track progress", ":material/task_alt:", "Progress Centre"),
                       ("Ask anything", ":material/chat:", "AI Buddy"))
            for row in (actions[:2], actions[2:]):
                cols = st.columns(2, gap="small")
                for col, (label, ic, dest) in zip(cols, row):
                    if col.button(label, key=f"db_q_{dest}", icon=ic, use_container_width=True):
                        go(dest)
    if dash["open_proposal"]:
        md("<div class='next-strip'><span class='material-symbols-rounded'>update</span><div>A suggested update to "
           "your plan is waiting in Progress Centre.</div></div>")


# --------------------------------------------------------------------------- pieces
def _focus(student_id: str, buddy) -> tuple[str, str]:
    active = buddy.roadmaps.get_active(student_id)
    if active and active.content.get("focus"):
        f = active.content["focus"][0]
        return f["subject_name"], f"{f['course_code']} · top priority in your roadmap"
    gaps = buddy.roadmaps.gaps.analyse(student_id)
    if gaps.high_priority:
        g = gaps.gap(gaps.high_priority[0])
        return g.skill_name, "Top priority in your skill gap analysis"
    try:
        f = score_subjects(buddy.roadmaps.build_inputs(student_id))
        if f:
            return f[0].subject_name, f"{f[0].course_code} · top subject priority"
    except (RoadmapBlockedError, ValueError):
        pass
    return "Not set yet", "Add subjects and goals to find your focus"


def _roadmap_card(student_id: str, buddy, go) -> None:
    active = buddy.roadmaps.get_active(student_id)
    md("<div class='card-head card-head--between'><div class='card-head'>" + icon("route", "violet")
       + "<div class='card-title card-title--lg'>Your personalised roadmap</div></div>"
       + ("<span class='badge'><span class='material-symbols-rounded'>verified</span>Built from your records · "
          "rule-checked</span>" if active else "") + "</div>")
    if active is None:
        md("<div class='empty'>No roadmap yet. LearnMate builds one from your subjects, marks, skill gaps and real "
           "weekly hours, then checks it against academic rules.</div>")
        if st.button("Build my roadmap", key="db_rm_build", type="primary", icon=":material/add:"):
            go("My Learning Roadmap")
        return
    tasks = active.content["tasks"]
    status = {k: v["status"] for k, v in buddy.memory.store.task_statuses(active.id).items()}
    steps = []
    for f in active.content.get("focus", [])[:2]:
        group = [t for t in tasks if t.get("course_code") == f["course_code"]]
        if not group:
            continue
        done = all(status.get(t["id"]) == "done" for t in group)
        prio = f.get("priority_tier") or f.get("tier") or ""
        title = f"Strengthen {f['subject_name']}" + (f" ({prio.capitalize()} priority)" if prio else "")
        steps.append((done, title, group[0].get("what_to_study") or group[0]["topic"],
                      f"{sum(status.get(t['id']) == 'done' for t in group)} of {len(group)} tasks done"))
    place = [t for t in tasks if t.get("kind") == "placement"]
    if place:
        skills = list(dict.fromkeys(t["subject_or_skill"] for t in place))[:2]
        done = all(status.get(t["id"]) == "done" for t in place)
        steps.append((done, "Placement preparation: " + " and ".join(skills), place[0]["topic"],
                      f"{sum(status.get(t['id']) == 'done' for t in place)} of {len(place)} tasks done"))
    if buddy.contests.get_profile(student_id):
        rec = buddy.contests.recommendations(student_id)["categories"]["recommended"]
        if rec:
            steps.append((False, "Take a contest at your level", f"Start with {rec[0]['name']} (sample event)", ""))
    else:
        proj = buddy.career.resume.project_suggestions(student_id, limit=1)
        if proj:
            steps.append((False, "Build a project", proj[0]["title"] + ": " + proj[0]["description"][:90], ""))
    items = "".join(
        f"<li class='tl-item {'tl-done' if d else ''}'><span class='tl-dot'>{'✓' if d else i}</span><div>"
        f"<div class='tl-title'>{esc(t)}</div><div class='tl-sub'>{esc(s)}</div>"
        + (f"<div class='tl-meta'>{esc(m)}</div>" if m else "") + "</div></li>"
        for i, (d, t, s, m) in enumerate(steps[:4], 1))
    md(f"<ol class='timeline'>{items}</ol>")
    if st.button("View full roadmap", key="db_rm_view", icon=":material/arrow_forward:"):
        go("My Learning Roadmap")


def _contests_card(student_id: str, buddy, go) -> None:
    cs = buddy.contests
    head = st.columns([5, 1.3], vertical_alignment="center")
    head[0].markdown("<div class='card-head'>" + icon("calendar_month", "blue") + "<div><div class='card-title'>"
                     "CP contests for you</div><div class='card-sub'>Based on your current level · DEMO DATA samples"
                     "</div></div></div>", unsafe_allow_html=True)
    if head[1].button("View all", key="db_cp_all"):
        go("Contest Hub")
    if not cs.get_profile(student_id):
        md("<div class='empty'>Set up a coding profile (language, level, topics, practice hours) to get contests "
           "matched to you.</div>")
        if st.button("Set up coding profile", key="db_cp_setup", icon=":material/person_add:"):
            go("Contest Hub")
        return
    rec = cs.recommendations(student_id)
    saved = {s["contest_id"] for s in cs.saved(student_id)}
    picks = (rec["categories"]["recommended"] + rec["categories"]["slightly_challenging"])[:2]
    if not picks:
        md("<div class='empty'>No suitable upcoming sample contests right now.</div>")
    for m in picks:
        d = dt.datetime.fromisoformat(m["start"])
        row = st.columns([5, 1.5], vertical_alignment="center")
        row[0].markdown(f"<div class='cp-row'><span class='cp-ic'><span class='material-symbols-rounded'>bar_chart"
                        f"</span></span><div><div class='cp-name'>{esc(m['name'])}</div><div class='cp-meta'>"
                        f"{esc(m['platform'])} · {esc(m['difficulty_label'])} · {d.strftime('%d %b %Y')}</div>"
                        f"<div class='cp-why'>{esc(m['reasons'][0])}</div></div></div>", unsafe_allow_html=True)
        if m["contest_id"] in saved:
            row[1].markdown("<div class='cp-saved'>Saved</div>", unsafe_allow_html=True)
        elif row[1].button("Save", key=f"db_cp_save_{m['contest_id']}", type="primary", use_container_width=True):
            cs.save_contest(student_id, m["contest_id"])
            st.rerun()
    md("<div class='lm-subject-meta'>Sample events only: check the platform for real dates. Saving sets in-app "
       "reminders.</div>")


def _setup_guide(student_id: str, buddy, go) -> None:
    journey = JourneyService(buddy.conn)
    prog = journey.progress(student_id)
    if prog["complete"] or prog["hidden"]:
        return
    steps = "".join(
        f"<li class='sg-step {'sg-done' if s.done else 'sg-skip' if s.skipped else 'sg-next' if prog['next'] and s.id == prog['next'].id else ''}'>"
        f"<span class='sg-num'>{'✓' if s.done else i}</span><span class='sg-title'>{esc(s.title)}</span></li>"
        for i, s in enumerate(prog["steps"], 1))
    with st.container(key="card_setup"):
        md(f"<div class='sg-head'><b>Get set up</b> <span class='lm-subject-meta'>{prog['done']} of "
           f"{prog['total']} done. Only the profile is required; skip anything you want to do later.</span></div>"
           f"<ol class='sg-list'>{steps}</ol>")
        n = prog["next"]
        c1, c2, c3, c4 = st.columns([3, 1, 1.3, 1.6], vertical_alignment="center")
        c1.markdown(f"<div class='lm-subject-meta'>Next: <b>{esc(n.title)}</b>. {esc(n.why)} {esc(n.detail)}</div>",
                    unsafe_allow_html=True)
        if c2.button("Start", key=f"sg_go_{n.id}", type="primary"):
            go(n.section)
        if not n.required and c3.button("Skip for now", key=f"sg_skip_{n.id}"):
            journey.skip(student_id, n.id)
            st.rerun()
        if c4.button("Hide the setup guide", key="sg_hide"):
            journey.set_hidden(student_id, True)
            st.rerun()

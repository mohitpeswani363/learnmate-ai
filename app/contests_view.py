"""Contests page for the LearnMate Streamlit app (Module 11).

Rendering only; matching, levels and reminders are decided by learnmate.contests.
Every contest in this build is DEMO DATA and is labelled so wherever it appears.
"""

from __future__ import annotations

import datetime as dt
import html

import streamlit as st

from learnmate.contests import LANGUAGES, PLATFORMS, ContestError, ContestService
from learnmate.profile import ConfirmationRequiredError
from learnmate.profile.errors import NotFoundError, ProfileValidationError

ERRORS = (ContestError, ProfileValidationError, NotFoundError, ValueError)
LEVELS = {"complete_beginner": "Complete beginner: I have not solved contest problems yet",
          "beginner": "Beginner: I can solve the first one or two problems of easy rounds",
          "intermediate": "Intermediate: I regularly solve the middle problems of standard rounds",
          "advanced": "Advanced: I solve hard problems and compete in top divisions"}
EXPERIENCE = {"none": "None yet", "tried": "Tried a few problems", "occasional": "Occasional contests",
              "regular": "Regular contests"}
CAT_ORDER = ("recommended", "slightly_challenging", "future_target", "not_suitable")
CAT_LABEL = {"recommended": "Recommended for you", "slightly_challenging": "Slightly challenging",
             "future_target": "Future target", "not_suitable": "Not currently suitable"}


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def _datetile(iso: str) -> str:
    d = dt.datetime.fromisoformat(iso)
    try:
        from zoneinfo import ZoneInfo
        d = d.astimezone(ZoneInfo("Asia/Kolkata"))
    except Exception:  # noqa: BLE001
        pass
    return (f"<div class='ct-date'><span class='ct-day'>{d.day}</span><span class='ct-mon'>{d.strftime('%b')}</span>"
            "</div>")


def _duration(minutes: int) -> str:
    if minutes >= 24 * 60:
        days = round(minutes / 1440)
        return f"{days} day{'s' if days != 1 else ''}"
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes % 60 else f"{minutes // 60} h"


def contests_view(student_id: str, cs: ContestService) -> None:
    st.markdown("<h1 class='lm-heading'>Contests</h1><p class='lm-sub'>Coding contests matched to what you can do now, "
                "the topics you know and the time you have.</p>", unsafe_allow_html=True)
    banner = cs.repo.banner.removeprefix("DEMO DATA.").strip()
    st.markdown(f"<div class='ct-demo'><b>DEMO DATA.</b> {esc(banner)}</div>", unsafe_allow_html=True)
    for r in cs.due_reminders(student_id):
        c1, c2 = st.columns([6, 1])
        c1.markdown(f"<div class='ct-remind'>{esc(r['text'])}</div>", unsafe_allow_html=True)
        if c2.button("Dismiss", key=f"ct_dis_{r['id']}"):
            cs.dismiss_reminder(student_id, r["id"])
            st.rerun()
    tabs = st.tabs(["Recommendations", "Roadmap", "Saved and reminders", "Contest log", "My coding profile"])
    profile = cs.get_profile(student_id)
    with tabs[4]:
        profile_tab(student_id, cs, profile)
    if profile is None:
        for t in tabs[:4]:
            with t:
                st.markdown("<div class='lm-subject-meta'>Set up your coding profile first (last tab). LearnMate does "
                            "not guess your level from your degree or year.</div>", unsafe_allow_html=True)
        return
    with tabs[0]:
        recommendations_tab(student_id, cs)
    with tabs[1]:
        roadmap_tab(student_id, cs)
    with tabs[2]:
        saved_tab(student_id, cs)
    with tabs[3]:
        log_tab(student_id, cs)


# --------------------------------------------------------------------------- profile
def profile_tab(student_id: str, cs: ContestService, prof: dict | None) -> None:
    p = prof or {}
    topics = cs.topics
    with st.form("ct_profile"):
        c1, c2 = st.columns(2)
        lang = c1.selectbox("Preferred language", LANGUAGES, index=LANGUAGES.index(p["language"])
                            if p.get("language") in LANGUAGES else 0)
        exp = c2.selectbox("Contest experience", list(EXPERIENCE), format_func=EXPERIENCE.get,
                           index=list(EXPERIENCE).index(p.get("experience", "none")))
        level = st.radio("Your current level (your own view)", list(LEVELS), format_func=LEVELS.get,
                         index=list(LEVELS).index(p.get("self_level", "complete_beginner")))
        plats = st.multiselect("Platforms you prefer", PLATFORMS, default=p.get("platforms", []))
        known = st.multiselect("Data structures and algorithms you know",
                               sorted(topics, key=lambda t: (topics[t]["level"], topics[t]["name"])),
                               default=p.get("known_topics", []), format_func=lambda t: topics[t]["name"])
        c1, c2 = st.columns(2)
        hours = c1.number_input("Weekly practice hours", 0.0, 40.0, float(p.get("weekly_practice_hours") or 0), 0.5,
                                help="Your real practice time. Leave 0 if you are not sure yet.")
        pref = c2.selectbox("Preferred difficulty", ["matched", "easier", "harder"],
                            index=["matched", "easier", "harder"].index(p.get("preferred_difficulty", "matched")),
                            format_func={"matched": "Matched to my level", "easier": "A bit easier",
                                         "harder": "A bit harder"}.get)
        submitted = st.form_submit_button("Save coding profile", type="primary")
    fields = dict(language=lang, experience=exp, self_level=level, platforms=plats, known_topics=known,
                  weekly_practice_hours=hours or None, preferred_difficulty=pref)
    if submitted:
        try:
            cs.save_profile(student_id, **fields)
            st.rerun()
        except ConfirmationRequiredError as exc:
            st.session_state["ct_pending"] = (fields, exc.preview.after)
        except ERRORS as exc:
            st.error(str(exc))
    pending = st.session_state.get("ct_pending")
    if pending:
        changed = ", ".join(k.replace("_", " ") for k in pending[1])
        st.markdown(f"<div class='lm-confirm'><div class='lm-confirm-title'>Update your coding profile?</div>"
                    f"<p>Changes: {esc(changed)}.</p></div>", unsafe_allow_html=True)
        a, b, _ = st.columns([1, 1, 3])
        if a.button("Save", key="ct_yes", type="primary"):
            cs.save_profile(student_id, confirmed=True, **pending[0])
            st.session_state.pop("ct_pending", None)
            st.rerun()
        if b.button("Not now", key="ct_no"):
            st.session_state.pop("ct_pending", None)
            st.rerun()

    st.markdown("<p class='lm-section'>Platform rating</p>", unsafe_allow_html=True)
    with st.form("ct_rating", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 3])
        plat = c1.selectbox("Platform", [x for x in PLATFORMS if x not in ("ICPC", "Other")])
        rating = c2.number_input("Rating", 0, 5000, 0, 10)
        proof = c3.text_input("Profile link (optional)", placeholder="https://...")
        if st.form_submit_button("Add rating"):
            try:
                cs.add_rating(student_id, plat, int(rating), proof or None)
                st.rerun()
            except ERRORS as exc:
                st.error(str(exc))
    for r in reversed(cs.ratings(student_id)):
        note = "proof link given, not opened" if r["verification"] == "proof_link" else "self-reported"
        st.markdown(f"<div class='lm-fact'>{esc(r['platform'])} {r['rating']} <span class='lm-subject-meta'>"
                    f"{esc(r['recorded_at'][:10])}, {note}</span></div>", unsafe_allow_html=True)
    if prof:
        with st.expander("Rating goal (advanced)"):
            g = prof.get("goal_rating") or {}
            c1, c2, c3 = st.columns([2, 1, 1])
            gp = c1.selectbox("Goal platform", ["Codeforces", "CodeChef", "AtCoder", "LeetCode"], key="ct_gp")
            gr = c2.number_input("Target", 0, 5000, int(g.get("rating") or 0), 50, key="ct_gr")
            if c3.button("Set goal", key="ct_goal") and gr:
                try:
                    cs.save_profile(student_id, goal_rating={"platform": gp, "rating": int(gr)}, confirmed=True)
                    st.rerun()
                except ERRORS as exc:
                    st.error(str(exc))


# --------------------------------------------------------------------------- recommendations
def recommendations_tab(student_id: str, cs: ContestService) -> None:
    rec = cs.recommendations(student_id)
    sigs = "".join(f"<div class='lm-subject-meta'>{esc(s['name'])}: {esc(s['detail'])}</div>" for s in rec["signals"])
    st.markdown(f"<div class='lm-next'><div class='lm-next-label'>Estimated level</div><div class='lm-next-text'>"
                f"{esc(rec['level_label'])}</div>"
                + "".join(f"<div class='lm-subject-meta'>{esc(x)}</div>" for x in rec["level_explanation"])
                + "</div>", unsafe_allow_html=True)
    if rec["discrepancy"]:
        st.markdown(f"<div class='cv-note'>{esc(rec['discrepancy'])}</div>", unsafe_allow_html=True)
    with st.expander("What the estimate used"):
        st.markdown(sigs, unsafe_allow_html=True)
    saved = {s["contest_id"] for s in cs.saved(student_id)}
    for cat in CAT_ORDER:
        items = rec["categories"][cat]
        st.markdown(f"<p class='lm-section ct-cat ct-cat--{cat}'>{CAT_LABEL[cat]} <span class='lm-subject-meta'>"
                    f"{len(items)}</span></p>", unsafe_allow_html=True)
        if not items:
            st.markdown("<div class='lm-subject-meta'>None in the sample data.</div>", unsafe_allow_html=True)
            continue
        show = items if cat != "not_suitable" else []
        for m in show:
            _contest_row(student_id, cs, m, m["contest_id"] in saved)
        if cat == "not_suitable":
            with st.expander(f"Show {len(items)} not currently suitable"):
                for m in items:
                    st.markdown(f"<div class='lm-fact'><b>{esc(m['name'])}</b><div class='lm-subject-meta'>"
                                f"{esc(' '.join(m['concerns'][-1:]) or m['reasons'][0])}</div></div>",
                                unsafe_allow_html=True)
    st.caption(f"{rec['method']} {rec['excluded_ended']} ended sample contests are not shown.")


def _contest_row(student_id: str, cs: ContestService, m: dict, is_saved: bool) -> None:
    with st.container(border=True):
        left, mid, right = st.columns([1, 7, 2])
        left.markdown(_datetile(m["start"]), unsafe_allow_html=True)
        reasons = "".join(f"<li>{esc(r)}</li>" for r in m["reasons"][:4])
        concerns = "".join(f"<li class='ct-concern'>{esc(c)}</li>" for c in m["concerns"][:3])
        mid.markdown(f"<div class='lm-subject-title'>{esc(m['name'])}</div><div class='lm-subject-meta'>"
                     f"{esc(m['platform'])} · {esc(m['difficulty_label'])} · {_duration(m['duration_minutes'])} · "
                     f"{esc(m['start_ist'])}</div>"
                     f"<div class='ct-avail'>{esc(m['availability'])}</div><ul class='ct-why'>{reasons}{concerns}</ul>",
                     unsafe_allow_html=True)
        if is_saved:
            right.markdown("<div class='lm-subject-meta'>Saved</div>", unsafe_allow_html=True)
        elif right.button("Save", key=f"ct_save_{m['contest_id']}"):
            try:
                cs.save_contest(student_id, m["contest_id"])
                st.rerun()
            except ERRORS as exc:
                st.error(str(exc))


# --------------------------------------------------------------------------- roadmap
def roadmap_tab(student_id: str, cs: ContestService) -> None:
    rm = cs.roadmap(student_id)
    st.markdown(f"<div class='lm-fact'><b>{esc(rm['level_label'])}</b> roadmap</div>", unsafe_allow_html=True)
    if rm.get("blocked"):
        st.info(rm["blocked"])
        return
    st.markdown("<p class='lm-section'>Each week</p>" + "".join(
        f"<div class='lm-fact'>{x['minutes']} min: {esc(x['activity'])}</div>" for x in rm["weekly_plan"]),
        unsafe_allow_html=True)
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("<p class='lm-section'>Contests to aim for</p>" + "".join(
            f"<div class='lm-fact'>{esc(x['name'])}<div class='lm-subject-meta'>{esc(x['category'])} · "
            f"{esc(x['availability'])}</div></div>" for x in rm.get("recommended_contests", [])), unsafe_allow_html=True)
        if rm["group"] == "intermediate":
            st.markdown(f"<p class='lm-section'>Difficulty</p><div class='lm-fact'>{esc(rm['difficulty_target'])}</div>"
                        f"<p class='lm-section'>Timed practice</p><div class='lm-fact'>{esc(rm['timed_practice'])}</div>",
                        unsafe_allow_html=True)
            if rm.get("rating_target"):
                t = rm["rating_target"]
                st.markdown(f"<div class='lm-fact'>Next band on {esc(t['platform'])}: {t['next_band']} (now "
                            f"{t['current']}). <span class='lm-subject-meta'>{esc(t['note'])}</span></div>",
                            unsafe_allow_html=True)
        if rm["group"] == "advanced":
            g = rm.get("goal_progress")
            if g:
                st.markdown(f"<p class='lm-section'>Goal</p><div class='lm-fact'>{esc(g['goal']['platform'])} "
                            f"{g['goal']['rating']}: now {esc(g['current'] if g['current'] is not None else 'no rating')}"
                            + (f", {g['remaining']} to go" if g.get("remaining") is not None else "")
                            + f"</div><div class='lm-subject-meta'>{esc(g['note'])}</div>", unsafe_allow_html=True)
            elif rm.get("goal_prompt"):
                st.markdown(f"<div class='lm-subject-meta'>{esc(rm['goal_prompt'])}</div>", unsafe_allow_html=True)
    with c2:
        key = {"beginner": ("prerequisite_topics", "Learn these first"), "intermediate": ("weak_topics", "Weak topics"),
               "advanced": ("specialised_topics", "Specialised topics")}[rm["group"]]
        st.markdown(f"<p class='lm-section'>{key[1]}</p>", unsafe_allow_html=True)
        for t in rm.get(key[0], []):
            warm = "; ".join(f"{w['title']} ({w['where']})" for w in t["warmups"])
            st.markdown(f"<div class='lm-fact'><b>{esc(t['name'])}</b>"
                        + (f"<div class='lm-subject-meta'>{esc(t['study'])}</div>" if t.get("study") else "")
                        + f"<div class='lm-subject-meta'>Practice: {esc(warm)}</div></div>", unsafe_allow_html=True)
        if rm.get("warmup_problems"):
            st.markdown("<p class='lm-section'>Warm-up problems</p>" + "".join(
                f"<div class='lm-fact'><a href='{esc(w['url'])}' target='_blank'>{esc(w['title'])}</a> "
                f"<span class='lm-subject-meta'>{esc(w['where'])} · {esc(w['topic'])}</span></div>"
                for w in rm["warmup_problems"]), unsafe_allow_html=True)
    with st.expander("After each contest: review"):
        st.markdown("".join(f"<div class='lm-fact'>{i}. {esc(s)}</div>" for i, s in
                            enumerate(rm["post_contest_review"], 1)), unsafe_allow_html=True)
    st.caption(rm["note"])


# --------------------------------------------------------------------------- saved and reminders
def saved_tab(student_id: str, cs: ContestService) -> None:
    saved = cs.saved(student_id)
    if not saved:
        st.markdown("<div class='lm-subject-meta'>No saved contests. Save one from Recommendations to get reminders."
                    "</div>", unsafe_allow_html=True)
    for s in saved:
        with st.container(border=True):
            c1, c2, c3 = st.columns([4, 2, 1.4])
            c1.markdown(f"<div class='lm-subject-title'>{esc(s['name'])}</div><div class='lm-subject-meta'>"
                        f"{esc(s.get('start_ist', ''))}</div><div class='ct-avail'>{esc(s['availability'])}</div>",
                        unsafe_allow_html=True)
            opts = ["saved", "registered", "participated", "dismissed"]
            new = c2.selectbox("Status", opts, index=opts.index(s["status"]), key=f"ct_st_{s['contest_id']}",
                               label_visibility="collapsed")
            if new != s["status"]:
                cs.set_saved_status(student_id, s["contest_id"], new)
                st.rerun()
            if c3.button("Remove", key=f"ct_un_{s['contest_id']}"):
                cs.unsave(student_id, s["contest_id"])
                st.rerun()
    st.markdown("<p class='lm-section'>Reminder settings</p>", unsafe_allow_html=True)
    p = cs.alert_prefs(student_id)
    with st.form("ct_prefs"):
        on = st.toggle("In-app contest reminders", value=p["enabled"])
        c1, c2, c3 = st.columns(3)
        reg = c1.checkbox("Registration", value=p["registration"])
        regd = c1.number_input("days before", 0, 14, p["registration_days_before"])
        sta = c2.checkbox("Starting soon", value=p["starting"])
        stah = c2.number_input("hours before", 0, 48, p["starting_hours_before"])
        rev = c3.checkbox("Post-contest review", value=p["review"])
        revh = c3.number_input("hours after", 0, 168, p["review_hours_after"])
        if st.form_submit_button("Save settings"):
            cs.set_alert_prefs(student_id, enabled=on, registration=reg, registration_days_before=int(regd),
                               starting=sta, starting_hours_before=int(stah), review=rev, review_hours_after=int(revh))
            st.toast("Reminder settings saved.")
    st.markdown("<div class='lm-subject-meta'>Reminders appear inside LearnMate only. Nothing is sent by email or "
                "phone.</div>", unsafe_allow_html=True)
    st.markdown("<p class='lm-section'>All upcoming sample contests</p>", unsafe_allow_html=True)
    for c in cs.upcoming():
        st.markdown(f"<div class='lm-fact'>{esc(c['start_ist'])} · <b>{esc(c['name'])}</b> "
                    f"<span class='lm-subject-meta'>{esc(c['difficulty_label'])}, {esc(c['availability'])}. Source: "
                    f"{esc(c['source']['name'])}; never verified.</span></div>", unsafe_allow_html=True)


# --------------------------------------------------------------------------- log
def log_tab(student_id: str, cs: ContestService) -> None:
    st.markdown("<div class='lm-subject-meta'>Log real contests you took part in. Results are self-reported and keep "
                "your level estimate and weak topics accurate.</div>", unsafe_allow_html=True)
    topics = cs.topics
    with st.form("ct_log", clear_on_submit=True):
        c1, c2, c3 = st.columns([3, 2, 2])
        name = c1.text_input("Contest name")
        plat = c2.selectbox("Platform", PLATFORMS)
        day = c3.date_input("Date", value=dt.date.fromisoformat(cs.profile._today()))  # noqa: SLF001
        c1, c2, c3, c4 = st.columns(4)
        diff = c1.selectbox("Difficulty", ["complete_beginner", "beginner", "intermediate", "advanced"],
                            format_func=lambda x: x.replace("_", " ").capitalize(), index=1)
        total = c2.number_input("Problems", 1, 20, 6)
        solved = c3.number_input("Solved", 0, 20, 0)
        up = c4.number_input("Upsolved later", 0, 20, 0)
        struggled = st.multiselect("Topics you struggled with", list(topics), format_func=lambda t: topics[t]["name"])
        notes = st.text_area("Review notes", placeholder="Where did you get stuck, and what will you practise?")
        if st.form_submit_button("Log contest", type="primary"):
            try:
                cs.log_participation(student_id, contest_name=name, platform=plat, contest_date=day.isoformat(),
                                     difficulty=diff, problems_total=int(total), problems_solved=int(solved),
                                     upsolved=int(up), topics_struggled=struggled, notes=notes or None)
                st.rerun()
            except ERRORS as exc:
                st.error(str(exc))
    for p in reversed(cs.participations(student_id)):
        tag = " (simulated: DEMO contest)" if p["data_source"] == "simulated" else ""
        st.markdown(f"<div class='lm-subject'><div class='lm-subject-title'>{esc(p['contest_name'])}{esc(tag)}</div>"
                    f"<div class='lm-subject-meta'>{esc(p['contest_date'])} · {esc(p['platform'])} · solved "
                    f"{p['problems_solved']}/{p['problems_total'] or '?'}, upsolved {p['upsolved']}"
                    + (f" · struggled with {esc(', '.join(topics[t]['name'] for t in p['topics_struggled']))}"
                       if p["topics_struggled"] else "")
                    + "</div>"
                    + (f"<div class='lm-fact'>{esc(p['review_notes'])}</div>" if p["review_notes"] else
                       "<div class='cv-ask'>No review yet: write what you learnt.</div>")
                    + "</div>", unsafe_allow_html=True)

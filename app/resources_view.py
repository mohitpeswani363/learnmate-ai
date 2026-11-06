"""Resources (Module 12): every learning resource LearnMate recommends, in one searchable place."""

from __future__ import annotations

import json

import streamlit as st

from ui import esc, header, md, section

VERIFY = {"institute_verified": ("Official IIT Patna page", "verified_official"),
          "institute_material": ("From your course instructor", "verified_official"),
          "known_open_resource": ("Well-known free resource (link not re-checked)", "derived"),
          "library_book": ("Library book", "derived"), "offline_practice": ("Practice you do yourself", "derived")}


def _all(buddy) -> list[dict]:
    data = buddy.career.data
    out = []
    for r in data.resources.values():
        skills = [s for s in r.get("skills", []) if s != "*"]
        out.append({"title": r["title"], "provider": r.get("provider") or "", "url": r.get("url"),
                    "verification": r.get("verification", "known_open_resource"),
                    "topics": [data.skill_name(s) for s in skills] or ["Any course"], "kind": "Course and skill"})
    for s in data.soft_skills.values():
        for r in s.get("resources", []):
            out.append({"title": r["title"], "provider": r.get("provider") or "", "url": r.get("url"),
                        "verification": r.get("verification", "known_open_resource"), "topics": [s["name"]],
                        "kind": "Soft skills"})
    for t in buddy.contests.topics.values():
        for w in t["warmups"]:
            out.append({"title": f"{w['title']}", "provider": w["where"], "url": w.get("url"),
                        "verification": "known_open_resource", "topics": [t["name"]], "kind": "Competitive programming"})
    seen, unique = set(), []
    for r in out:
        key = (r["title"], r["url"])
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def resources_view(student_id: str, buddy) -> None:
    header("Resources", "Course material, open courses, books, soft-skill guides and practice problem sets that "
           "LearnMate recommends, with where each one comes from.")
    items = _all(buddy)
    c1, c2 = st.columns([3, 2])
    q = c1.text_input("Search", placeholder="Search a topic or title, e.g. graphs, SQL, public speaking",
                      key="res_q", label_visibility="collapsed")
    kinds = ["All"] + sorted({r["kind"] for r in items})
    kind = c2.selectbox("Type", kinds, key="res_kind", label_visibility="collapsed")
    # Personal shortcut: resources for the student's current roadmap tasks first
    active = buddy.roadmaps.get_active(student_id)
    if active and not q and kind == "All":
        section("For this week's roadmap")
        shown = set()
        for t in active.content["tasks"]:
            r = t.get("resource") or {}
            if r.get("title") and r["title"] not in shown:
                shown.add(r["title"])
                link = f"<a href='{esc(r['url'])}' target='_blank'>{esc(r['title'])}</a>" if r.get("url") else esc(r["title"])
                md(f"<div class='res-row'><div>{link}<div class='lm-subject-meta'>{esc(t.get('subject_or_skill', ''))}: "
                   f"{esc(t.get('topic', ''))}</div></div></div>")
    needle = q.strip().lower()
    hits = [r for r in items if (kind == "All" or r["kind"] == kind) and
            (not needle or needle in (r["title"] + " " + r["provider"] + " " + " ".join(r["topics"])).lower())]
    section(f"{len(hits)} resource{'s' if len(hits) != 1 else ''}")
    for r in hits[:80]:
        label, cls = VERIFY.get(r["verification"], ("Resource", "derived"))
        link = f"<a href='{esc(r['url'])}' target='_blank' rel='noopener'>{esc(r['title'])}</a>" if r.get("url") \
            else esc(r["title"])
        md(f"<div class='res-row'><div>{link} <span class='lm-subject-meta'>{esc(r['provider'])}</span>"
           f"<div class='lm-subject-meta'>{esc(', '.join(r['topics'][:4]))} · {esc(r['kind'])}</div></div>"
           f"<span class='src src--{cls}'>{esc(label)}</span></div>")
    if len(hits) > 80:
        md("<div class='lm-subject-meta'>Showing the first 80. Search to narrow the list.</div>")
    st.download_button("Download the list (JSON)", json.dumps(hits, indent=2, ensure_ascii=False),
                       file_name="learnmate-resources.json", mime="application/json", key="res_dl")

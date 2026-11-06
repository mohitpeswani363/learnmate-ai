"""Deterministic replies, used when the LLM is not configured, fails, or its reply fails the fact check.

Every sentence is built from the context pack, so nothing here can invent marks or credits.
"""

from __future__ import annotations

from .context import ContextPack
from .models import Intent, Recommendation

WELLBEING_TEXT = (
    "I'm really sorry you're feeling this way. You don't have to handle it alone. Please talk to someone you "
    "trust today, a friend, family member, or your institute's counselling or wellness centre. If you feel you "
    "might act on thoughts of harming yourself, contact emergency services (112 in India) or the national "
    "Tele-MANAS mental health helpline on 14416. Studies can wait; how are you doing right now?"
)


def _next_action(recs: list[Recommendation]) -> str:
    if not recs:
        return ""
    r = recs[0]
    return (f"\n\nYour next step: {r.subject_or_skill}: {r.action} ({r.minutes} min, using {r.resource}). "
            f"You'll know it worked when: {r.progress_measure}")


def offline_reply(intent: Intent, pack: ContextPack, recs: list[Recommendation], user_text: str) -> str:
    name = pack.student.get("name", "there").split(" ")[0]
    subjects = pack.sections.get("subjects") or []
    gaps = pack.sections.get("skill_gaps") or []
    roadmap = pack.sections.get("roadmap")
    hours = pack.student.get("weekly_study_hours")

    if intent is Intent.WELLBEING:
        return WELLBEING_TEXT
    if intent is Intent.GREETING:
        return (f"Hi {name}! I can look at your marks and skill gaps, plan your week, or talk through career "
                "options. What's on your mind?")
    if intent is Intent.GENERAL:
        return ("I'm best at helping with your IIT Patna coursework, study planning and career direction, so I'll "
                "leave that one aside. Is there a subject, exam or goal you'd like to work on?")

    lines: list[str] = []
    if intent in (Intent.EXAM_PERFORMANCE, Intent.SUBJECT_DIFFICULTY, Intent.PROGRESS_REVIEW):
        if not subjects:
            lines.append("I don't have any subjects or marks saved for you yet. Tell me your subjects and recent "
                         "marks (e.g. 'CS2101 mid-sem 18/30') and I'll save them once you confirm.")
        for s in subjects[:3]:
            res = [r for r in s.get("results", []) if r.get("percentage") is not None]
            credits = f"{s['official_credits']:g} credits" if s.get("official_credits") is not None else "credits not in catalogue"
            if res:
                recent = ", ".join(f"{r['type'].replace('_', '-')} {r['marks']} ({r['percentage']:g}%)" for r in res[-3:])
                trend = s.get("trend", "insufficient_data").replace("_", " ")
                line = f"{s['course_code']} {s['title']} ({credits}): {recent}; trend {trend}."
                if s.get("weak_topics_from_topic_marks"):
                    line += " Your topic marks show " + ", ".join(t.replace("_", " ") for t in s["weak_topics_from_topic_marks"]) + " as repeatedly weak."
                if any(r.get("source") == "simulated" for r in res):
                    line += " (These marks are simulated sample data.)"
            else:
                line = f"{s['course_code']} {s['title']} ({credits}): no marks saved yet."
            lines.append(line)
        if subjects and not any(s.get("weak_topics_from_topic_marks") for s in subjects[:3]):
            lines.append("I can't tell which topics are weak from overall scores alone; if you share marks per topic "
                         "or question, I can pinpoint them.")
    elif intent is Intent.ACADEMIC_DOUBT:
        topic = pack.sections.get("matching_study_topic")
        if topic:
            res = topic["resources"][0]
            lines.append(f"This sounds like {topic['topic']}. In your syllabus that covers: {topic['syllabus_summary']} "
                         f"A good way in: {topic['practice']} Start with {res['title']}"
                         + (f" ({res['url']})." if res.get("url") else "."))
        else:
            lines.append("I couldn't match that to a topic in your study catalogue. Which subject is it from?")
        lines.append("Step-by-step AI explanations need the AI model to be connected; ask whoever runs LearnMate to set "
                     "LLM_API_KEY and LLM_MODEL.")
    elif intent in (Intent.TIME_MANAGEMENT, Intent.STUDY_PLANNING):
        if hours is None:
            lines.append("I don't know how many hours a week you can study yet. Tell me (e.g. '12 hours a week') and "
                         "I'll build a plan that fits it exactly.")
        elif roadmap:
            lines.append(f"Your roadmap {roadmap['code']} plans {roadmap['minutes_scheduled']} of your "
                         f"{roadmap['minutes_available']} available minutes for the week of {roadmap['week_start']}, "
                         f"leaving the rest free as a buffer.")
            if roadmap["top_tasks"]:
                t = roadmap["top_tasks"][0]
                lines.append(f"Start with {t['subject_or_skill']}: {t['topic']} ({t['minutes']} min). Done when: "
                             f"{t['done_when']}")
        else:
            lines.append(f"You have {hours:g} hours a week saved. Ask me to build your roadmap and I'll split them "
                         "between coursework, placement prep and revision.")
        for c in (pack.sections.get("challenges") or [])[:1]:
            lines.append(f"You've told me before (saved): \"{c['description'][:120]}\". The plan keeps sessions short "
                         "and leaves a buffer for that reason.")
    elif intent in (Intent.SKILL_DEVELOPMENT, Intent.COMPETITIVE_PROGRAMMING):
        if gaps:
            top = gaps[:3]
            lines.append("Your highest-priority skills right now: " + "; ".join(
                f"{g['skill']} ({g['status'].replace('_', ' ')}, now {g['current_estimate']}, target {g['target']})"
                for g in top) + ".")
        if intent is Intent.COMPETITIVE_PROGRAMMING:
            cp = pack.sections.get("contests") or {}
            if cp.get("top"):
                lines.append(f"Your estimated contest level is {cp['level']}. Best match in the sample data: "
                             f"{cp['top']} ({cp['why']}). Contest entries are DEMO DATA, so check the platform for "
                             "real dates.")
            else:
                lines.append("Set up your coding profile on the Contests page (language, level, topics, practice "
                             "hours) and I'll match contests to it.")
    elif intent in (Intent.CAREER_EXPLORATION, Intent.RESUME_PROJECTS):
        career = pack.sections.get("career") or {}
        interests = career.get("interests_in_priority_order") or []
        lines.append(("Your saved career interests: " + ", ".join(interests) + ".") if interests
                     else "You haven't saved any career interests yet; it's fine to explore several.")
        if career.get("domains_without_skill_maps_yet"):
            lines.append("I have skill maps for " + ", ".join(career.get("domains_with_skill_maps", [])) +
                         "; others (" + ", ".join(career["domains_without_skill_maps_yet"]) + ") aren't mapped yet, "
                         "so I won't guess their requirements.")
        if intent is Intent.RESUME_PROJECTS:
            projects = career.get("projects") or []
            lines.append(f"You have {len(projects)} project(s) saved." if projects else
                         "No projects are saved yet. A small project in a high-priority skill is the quickest resume win.")
        lines.append("Detailed career planning arrives with the Career Intelligence module.")
    elif intent is Intent.MOTIVATION:
        lines.append("Consistency usually beats intensity. Pick one short session today rather than a big plan.")
        for c in (pack.sections.get("challenges") or [])[:1]:
            lines.append(f"Saved challenge: \"{c['description'][:120]}\".")
    text = " ".join(lines) if lines else "Here's what I'd focus on next."
    return text + _next_action(recs)

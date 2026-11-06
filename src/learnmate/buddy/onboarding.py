"""Guided onboarding conversation: one or two questions at a time, confirm before saving."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable

from learnmate.profile import CompletionStatus, ProfileError
from learnmate.roadmap import RoadmapService

from .extract import ASSESSMENT_WORDS, career_interests_in, challenge_categories_in
from .intents import mentioned_courses

STEPS = ("subjects", "difficulty", "exams", "priority", "goal", "time", "methods", "problems", "confirm")
SKIP_WORDS = ("skip", "none", "nothing", "no", "nope", "not now", "n/a", "na")
FORMAT_WORDS = {
    "video_lectures": ("video", "lecture", "youtube"), "notes": ("notes",), "textbook_reading": ("book", "reading", "read"),
    "practice_problems": ("coding", "practice", "problems", "solving"), "quizzes": ("quiz", "test myself", "mcq"),
    "hands_on_projects": ("project", "build"), "interactive_explanations": ("interactive", "visual", "animation"),
    "group_study": ("group", "friends", "peer"), "doubt_sessions": ("doubt", "office hours", "ta"),
}
CHANGE_WORDS = {"subjects": ("subject", "course"), "difficulty": ("difficult", "hard"), "exams": ("exam", "marks", "result"),
                "priority": ("priority", "important"), "goal": ("goal", "career"), "time": ("time", "hour"),
                "methods": ("method", "learn", "format", "video", "notes"), "problems": ("problem", "challenge")}
_MARKS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:/|out of)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")
_CREDITS_RE = re.compile(r"\b([A-Za-z]{2}\d{4})\b[^,;\n]*?\b(\d+(?:\.\d+)?)\s*credits?\b", re.IGNORECASE)


class Onboarding:
    def __init__(self, conn: sqlite3.Connection, roadmaps: RoadmapService, clock: Callable[[], str]) -> None:
        self.conn = conn
        self.roadmaps = roadmaps
        self.profile = roadmaps.profile
        self.kb = roadmaps.kb
        self._clock = clock

    # ------------------------------------------------------------------ state
    def state(self, student_id: str) -> tuple[str | None, str | None, dict]:
        row = self.conn.execute("SELECT * FROM buddy_onboarding WHERE student_id = ?", (student_id,)).fetchone()
        if row is None:
            return None, None, {}
        return row["status"], row["step"], json.loads(row["draft_json"])

    def _save(self, student_id: str, status: str, step: str, draft: dict) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO buddy_onboarding (student_id, step, draft_json, status, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(student_id) DO UPDATE SET step = excluded.step, draft_json = excluded.draft_json, "
                "status = excluded.status, updated_at = excluded.updated_at",
                (student_id, step, json.dumps(draft), status, self._clock()))

    def is_active(self, student_id: str) -> bool:
        status, _, _ = self.state(student_id)
        return status in ("in_progress", "awaiting_confirmation")

    def current_question(self, student_id: str) -> str | None:
        status, step, draft = self.state(student_id)
        if status == "awaiting_confirmation":
            return "Shall I save the setup summary? Reply 'yes', or tell me what to change."
        if status != "in_progress" or step is None:
            return None
        if step == "subjects":
            return "Which subjects are you taking this semester?"
        return self._question(step, draft).split("\n\n")[-1]

    @staticmethod
    def looks_like_question(text: str) -> bool:
        """A real question asked mid-setup should be answered, not parsed as a setup answer."""
        lower = text.strip().lower()
        return lower.endswith("?") or bool(re.match(
            r"^(what|why|how|explain|can you|could you|tell me|help me|should i|which|when|where|is it|do i)\b", lower))

    def needs_onboarding(self, student_id: str) -> bool:
        status, _, _ = self.state(student_id)
        return status is None

    def skip(self, student_id: str) -> str:
        self._save(student_id, "skipped", "subjects", {})
        return "No problem, we can skip setup. You can tell me things any time and I'll offer to save them."

    # ------------------------------------------------------------------ questions
    def start(self, student_id: str) -> str:
        st = self.profile.get_student(student_id)
        current = [s for s in self.profile.list_subjects(student_id) if s.completion_status is CompletionStatus.IN_PROGRESS]
        draft = {"subjects": [s.course_code for s in current], "reported_credits": {}, "difficult": [],
                 "difficulty_note": "", "results": [], "priority": None, "interests": [], "exploring": False,
                 "goal": None, "hours": st.weekly_study_hours, "formats": [], "challenges": [], "unknown_subjects": []}
        self._save(student_id, "in_progress", "subjects", draft)
        first = st.display_name.split(" ")[0]
        intro = (f"Hi {first}, I'm your LearnMate buddy. A few quick questions so my advice is about you, not a "
                 "generic student. Nothing is saved until you confirm at the end, and you can say 'skip setup' anytime.\n\n")
        if current:
            listed = ", ".join(f"{s.course_code} {s.subject_name}" for s in current)
            return intro + f"I already have these as your current subjects: {listed}. Anything to add? (or 'no')"
        return intro + ("Which subjects are you taking this semester? Course codes like CS2101 or names like "
                        "'Algorithm' both work.")

    def _question(self, step: str, draft: dict) -> str:
        if step == "difficulty":
            listed = []
            for code in draft["subjects"]:
                c = self.kb.get_course_by_code(code)
                listed.append(f"{code} {c.title} ({c.credits:g} credits)" if c and c.credits is not None else code)
            note = ""
            if draft["unknown_subjects"]:
                note = (" I couldn't find " + ", ".join(draft["unknown_subjects"]) + " in the verified catalogue, "
                        "so I've left it out.")
            return (("Got it: " + "; ".join(listed) + ". Credits come from the official IIT Patna curriculum; "
                     "tell me if your department says otherwise." if listed else "No subjects noted yet.") + note
                    + "\n\nWhich of these feel hardest right now, and what makes them hard?")
        return {
            "exams": "How did your recent exams go? If you have marks, share them like 'CS2101 mid-sem 18/30' "
                     "(several are fine), or say 'skip'.",
            "priority": "Which subject matters most to you this semester?",
            "goal": "What are you aiming for: internships or placements in a field, research, something else? "
                    "It's completely fine to say you're still exploring.",
            "time": "Roughly how many hours a week can you study outside classes? An honest number works best; "
                    "you can change it later.",
            "methods": "What helps you learn best: videos, notes, books, coding practice, quizzes, projects or "
                       "interactive explanations? Pick any.",
            "problems": "Last one: is anything else getting in the way, like time, consistency or placement pressure? "
                        "Say 'nothing' if not.",
        }[step]

    # ------------------------------------------------------------------ answers
    def handle(self, student_id: str, text: str) -> tuple[str, bool]:
        """Process an answer. Returns (reply, finished)."""
        status, step, draft = self.state(student_id)
        lower = text.strip().lower()
        if "skip setup" in lower or "skip onboarding" in lower:
            return self.skip(student_id), True
        if status == "awaiting_confirmation":
            return self._confirm_step(student_id, draft, text)
        parse = getattr(self, f"_parse_{step}")
        error = parse(draft, text)
        if error:
            self._save(student_id, "in_progress", step, draft)
            return error, False
        nxt = STEPS[STEPS.index(step) + 1]
        if nxt == "confirm":
            self._save(student_id, "awaiting_confirmation", "confirm", draft)
            return self.summary(draft) + "\n\nShall I save this? Reply 'yes' to save, or tell me what to change.", False
        self._save(student_id, "in_progress", nxt, draft)
        return self._question(nxt, draft), False

    def _skip(self, text: str) -> bool:
        return text.strip().lower().strip(".!") in SKIP_WORDS

    def _parse_subjects(self, draft: dict, text: str) -> str | None:
        if self._skip(text):
            return None if draft["subjects"] else "I need at least one subject to tailor advice. Which are you taking?"
        found = mentioned_courses(text, self.kb)
        for code in found:
            if code not in draft["subjects"]:
                draft["subjects"].append(code)
        for code, credits in _CREDITS_RE.findall(text):
            draft["reported_credits"][code.upper()] = float(credits)
        unknown = [w for w in re.findall(r"\b[A-Za-z]{2}\d{4}\b", text) if w.upper() not in found]
        draft["unknown_subjects"] = sorted(set(draft["unknown_subjects"]) | {u.upper() for u in unknown})
        if not draft["subjects"]:
            return ("I couldn't match those to courses in the verified catalogue. Try course codes like CS2101 or "
                    "full names like 'Discrete Mathematics'.")
        return None

    def _parse_difficulty(self, draft: dict, text: str) -> str | None:
        if self._skip(text):
            return None
        draft["difficult"] = [c for c in mentioned_courses(text, self.kb)]
        draft["difficulty_note"] = text.strip()[:300]
        return None

    def _parse_exams(self, draft: dict, text: str) -> str | None:
        if self._skip(text):
            return None
        parsed = 0
        for part in re.split(r"[\n;,]+|\band\b", text):
            m = _MARKS_RE.search(part)
            codes = mentioned_courses(part, self.kb)
            a_type = next((t for t, words in ASSESSMENT_WORDS if any(w in part.lower() for w in words)), None)
            if m and codes and a_type:
                draft["results"].append({"course_code": codes[0], "assessment_type": a_type,
                                         "obtained": float(m.group(1)), "maximum": float(m.group(2))})
                parsed += 1
        if parsed == 0 and _MARKS_RE.search(text):
            return ("I want to save marks exactly, so please include the course and exam type with each, like "
                    "'CS2101 mid-sem 18/30'. Or say 'skip'.")
        draft["exam_note"] = text.strip()[:300]
        return None

    def _parse_priority(self, draft: dict, text: str) -> str | None:
        codes = mentioned_courses(text, self.kb)
        draft["priority"] = codes[0] if codes else None
        return None

    def _parse_goal(self, draft: dict, text: str) -> str | None:
        lower = text.lower()
        draft["interests"] = career_interests_in(text)
        draft["exploring"] = any(w in lower for w in ("explor", "not sure", "don't know", "dont know", "undecided"))
        if not self._skip(text):
            draft["goal"] = text.strip()[:200]
        return None

    def _parse_time(self, draft: dict, text: str) -> str | None:
        lower = text.lower()
        if any(w in lower for w in ("not sure", "don't know", "dont know", "skip")):
            draft["hours"] = None
            return None
        m = _NUMBER_RE.search(text)
        if not m:
            return "A rough number is enough, e.g. '12 hours a week' or '2 hours a day'."
        value = float(m.group(1))
        hours = value * 7 if "day" in lower else value
        if not 0 < hours <= 112:
            return "That seems outside a realistic range. How many hours per week, roughly?"
        draft["hours"] = round(hours, 1)
        return None

    def _parse_methods(self, draft: dict, text: str) -> str | None:
        lower = text.lower()
        draft["formats"] = [f for f, words in FORMAT_WORDS.items() if any(w in lower for w in words)]
        return None

    def _parse_problems(self, draft: dict, text: str) -> str | None:
        if self._skip(text):
            return None
        cats = challenge_categories_in(text) or ["other"]
        draft["challenges"] = [{"category": c, "description": text.strip()[:300]} for c in cats[:2]]
        return None

    # ------------------------------------------------------------------ summary & save
    def summary(self, draft: dict) -> str:
        def title(code: str) -> str:
            c = self.kb.get_course_by_code(code)
            return f"{code} {c.title} ({c.credits:g} credits, official)" if c and c.credits is not None else code
        lines = ["Here's what I understood:"]
        lines.append("• Subjects: " + ("; ".join(title(c) for c in draft["subjects"]) or "none"))
        for code, credits in draft["reported_credits"].items():
            lines.append(f"• You said {code} has {credits:g} credits; I'll save that as your note and flag it for "
                         "verification (the official value stays).")
        if draft["difficult"] or draft["difficulty_note"]:
            lines.append("• Hardest: " + (", ".join(draft["difficult"]) or "-") +
                         (f" ({draft['difficulty_note'][:80]})" if draft["difficulty_note"] else ""))
        if draft["results"]:
            lines.append("• Marks to save (self-declared): " + "; ".join(
                f"{r['course_code']} {r['assessment_type'].replace('_', '-')} {r['obtained']:g}/{r['maximum']:g}"
                for r in draft["results"]))
        if draft["priority"]:
            lines.append(f"• Top priority: {draft['priority']}")
        if draft["interests"]:
            lines.append("• Career interests: " + ", ".join(i.replace("_", " ") for i in draft["interests"])
                         + (" (still exploring)" if draft["exploring"] else ""))
        elif draft["exploring"]:
            lines.append("• Career: still exploring (that's fine)")
        lines.append("• Study time: " + (f"{draft['hours']:g} hours/week" if draft["hours"] else "not given yet"))
        if draft["formats"]:
            lines.append("• Learns best with: " + ", ".join(f.replace("_", " ") for f in draft["formats"]))
        for c in draft["challenges"]:
            lines.append(f"• Challenge: {c['category'].replace('_', ' ')}")
        return "\n".join(lines)

    def _confirm_step(self, student_id: str, draft: dict, text: str) -> tuple[str, bool]:
        lower = text.strip().lower()
        if lower.strip(".!") in ("yes", "y", "save", "yes save", "confirm", "ok", "okay", "yes please", "sure"):
            saved, problems = self._apply(student_id, draft)
            self._save(student_id, "completed", "confirm", draft)
            msg = "Saved: " + ", ".join(saved) + "." if saved else "Nothing new needed saving."
            if problems:
                msg += " I couldn't save: " + "; ".join(problems)
            msg += ("\n\nYou're all set. Try asking 'What should I study this week?' or 'How am I doing in my "
                    "subjects?'")
            return msg, True
        for step, words in CHANGE_WORDS.items():
            if any(w in lower for w in words):
                self._save(student_id, "in_progress", step, draft)
                return "Sure, let's redo that. " + (self._question(step, draft) if step != "subjects" else
                                                    "Which subjects are you taking this semester?"), False
        return "Reply 'yes' to save, or tell me which part to change (subjects, marks, goal, time, methods...).", False

    def _apply(self, student_id: str, draft: dict) -> tuple[list[str], list[str]]:
        saved: list[str] = []
        problems: list[str] = []
        p = self.profile

        def attempt(label: str, fn) -> None:
            try:
                fn()
                saved.append(label)
            except ProfileError as exc:
                problems.append(f"{label} ({exc})")

        registered = {s.course_code: s for s in p.list_subjects(student_id)
                      if s.completion_status in (CompletionStatus.IN_PROGRESS, CompletionStatus.PLANNED)}
        for code in draft["subjects"]:
            if code not in registered:
                attempt(f"subject {code}", lambda c=code: registered.__setitem__(c, p.register_subject(student_id, c)))
        for code, credits in draft["reported_credits"].items():
            if code in registered:
                attempt(f"your credit note for {code}", lambda c=code, cr=credits: p.update_subject(
                    registered[c].id, {"student_reported_credits": cr}, confirmed=True))
        for r in draft["results"]:
            if r["course_code"] in registered:
                existing = p.get_assessment_history(registered[r["course_code"]].id, include_inactive=False)
                if any(e.assessment_type.value == r["assessment_type"] and e.obtained_marks == r["obtained"]
                       and e.max_marks == r["maximum"] for e in existing):
                    saved.append(f"{r['course_code']} {r['assessment_type'].replace('_', '-')} marks (already saved)")
                    continue
                attempt(f"{r['course_code']} {r['assessment_type'].replace('_', '-')} marks",
                        lambda r=r: p.add_assessment_result(registered[r["course_code"]].id, r["assessment_type"],
                                                            r["obtained"], r["maximum"]))
        if draft["interests"]:
            attempt("career interests", lambda: p.set_career_interests(student_id, draft["interests"], confirmed=True))
        if draft["goal"] and not draft["exploring"]:
            attempt("career objective", lambda: p.update_student(student_id, {"career_objective": draft["goal"]},
                                                                 confirmed=True))
        if draft["priority"]:
            attempt("top-priority subject", lambda: p.add_goal(student_id, f"Prioritise {draft['priority']} this semester"))
        if draft["hours"] and draft["hours"] != p.get_student(student_id).weekly_study_hours:
            attempt("weekly study hours", lambda: p.set_weekly_study_hours(student_id, draft["hours"], confirmed=True))
        if draft["formats"]:
            existing = p.get_learning_preferences(student_id)
            attempt("learning preferences", lambda: p.set_learning_preferences(
                student_id, preferred_formats=draft["formats"],
                preferred_study_times=[t.value for t in existing.preferred_study_times] if existing else [],
                session_length_minutes=existing.session_length_minutes if existing else None,
                unavailable_days=list(existing.unavailable_days) if existing else [], confirmed=True))
        for code in draft["difficult"]:
            attempt(f"difficulty in {code}", lambda c=code: p.add_challenge(
                student_id, "subject_weakness", draft["difficulty_note"] or f"Finds {c} difficult", related_course_code=c))
        for c in draft["challenges"]:
            attempt(f"challenge ({c['category'].replace('_', ' ')})",
                    lambda c=c: p.add_challenge(student_id, c["category"], c["description"]))
        return saved, problems

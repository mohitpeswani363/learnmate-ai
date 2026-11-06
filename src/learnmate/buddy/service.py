"""Personal AI Buddy service (Module 7).

Message flow:
    save user message -> onboarding? -> confirmation reply? -> detect intents (Python)
    -> retrieve intent-specific context -> build evidence-backed recommendations (Python)
    -> propose updates (never auto-saved) -> LLM reply (JSON) checked by the fact guard
    -> fall back to a deterministic reply if the LLM is off, fails, or the guard rejects it
    -> save assistant message
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, replace

from learnmate.llm import LLMClient
from learnmate.profile import CareerInterest
from learnmate.roadmap import RoadmapService

from learnmate.memory import MemoryService, SessionSummary, detect_injection, extract_memory_proposals, scrub_sensitive
from learnmate.progress import ProgressService

from .actions import ActionStore, validate_action_shape
from .context import ContextBuilder
from .extract import extract_proposals
from .guard import check_reply
from .intents import detect_intents
from .models import BuddyReply, Card, Intent, ProposedAction, Recommendation
from .offline import WELLBEING_TEXT, offline_reply
from .onboarding import Onboarding
from .prompts import build_messages, load_system_prompt
from .recommendations import build_recommendations

YES = ("yes", "y", "yes please", "confirm", "save", "save it", "ok", "okay", "sure", "do it", "go ahead")
NO = ("no", "n", "cancel", "don't", "dont", "not now", "nope", "skip")
LLM_ACTION_TYPES = {"set_weekly_hours", "add_goal", "add_challenge", "set_career_interests", "regenerate_roadmap"}
FAILURE_NOTICE = {
    "disabled": "AI model not connected; showing LearnMate's built-in answer.",
    "timeout": "The AI model timed out; showing LearnMate's built-in answer.",
    "rate_limit": "The AI model is rate-limited right now; showing LearnMate's built-in answer.",
    "unavailable": "The AI service is unavailable; showing LearnMate's built-in answer.",
    "auth": "The AI model rejected the API key; showing LearnMate's built-in answer.",
    "bad_request": "The AI model rejected the request; showing LearnMate's built-in answer.",
    "invalid_response": "The AI model's answer was not in the expected format; showing LearnMate's built-in answer.",
    "error": "The AI model failed; showing LearnMate's built-in answer.",
}


def _jsonable(value):
    if hasattr(value, "__dataclass_fields__"):
        return {k: _jsonable(v) for k, v in asdict(value).items()}
    if hasattr(value, "value") and not isinstance(value, (str, int, float)):
        return value.value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


class BuddyService:
    def __init__(self, conn: sqlite3.Connection, roadmaps: RoadmapService | None = None,
                 llm: LLMClient | None = None) -> None:
        self.conn = conn
        self.roadmaps = roadmaps or RoadmapService(conn)
        self.profile = self.roadmaps.profile
        self.kb = self.roadmaps.kb
        self.llm = llm or LLMClient()
        if getattr(self.llm, "usage_sink", "missing") is None:   # Module 12: token usage log
            from learnmate.llm import UsageLog
            self.llm.usage_sink = UsageLog(conn).record
        self._clock = self.profile._clock  # noqa: SLF001
        self.context = ContextBuilder(self.roadmaps)
        self.memory = MemoryService(self.roadmaps)  # Module 8: long-term memory and sessions
        self.actions = ActionStore(conn, self.roadmaps, self._clock, self.memory.store)
        self.progress = ProgressService(conn, self.roadmaps)  # Module 9 (supporting extension)
        from learnmate.career import CareerService  # Module 10 (modular extension)
        self.career = CareerService(conn, self.roadmaps, self.llm, self.progress)
        from learnmate.contests import ContestService  # Module 11 (modular extension)
        self.contests = ContestService(conn, self.roadmaps, self.progress)
        self.actions.progress = self.progress
        self.onboarding = Onboarding(conn, self.roadmaps, self._clock)
        self.prompt_template = load_system_prompt()

    # ------------------------------------------------------------------ sessions (Module 8)
    def _ensure_session(self, student_id: str) -> tuple[int, bool, SessionSummary | None]:
        """Current session id; starts a new one after 30 idle minutes, summarising the old one.

        Returns (session_id, started_new, summary_of_previous_session).
        """
        store = self.memory.store
        current = store.current_session(student_id)
        if current is not None and not store.is_stale(current):
            store.touch(current)
            return current, False, None
        previous = store.end_session(current) if current is not None else None
        return store.start_session(student_id), True, previous

    def welcome_back(self, student_id: str) -> str | None:
        """Deterministic 'where we left off' message built only from saved records."""
        summaries = self.memory.store.summaries(student_id, 1)
        progress = self.memory.roadmap_progress(student_id)
        pending = self.actions.pending(student_id)
        due = self.contests.due_reminders(student_id)
        if not summaries and not progress and not pending and not self.progress.open_proposal(student_id) and not due:
            return None
        first = self.profile.get_student(student_id).display_name.split(" ")[0]
        parts = [f"Welcome back, {first}."]
        if summaries:
            s = summaries[0]
            topics = ", ".join(t.replace("_", " ") for t in s.topics) or "general questions"
            parts.append(f"Last time ({s.created_at[:10]}) we talked about {topics}.")
            if s.saved_changes:
                parts.append("You confirmed: " + "; ".join(c[0].lower() + c[1:] for c in s.saved_changes[:2]) + ".")
        if progress:
            parts.append(f"On roadmap {progress['roadmap']} you've marked {len(progress['done'])} of "
                         f"{progress['tasks_total']} tasks done" + (f" and {len(progress['missed'])} missed" if progress["missed"] else "")
                         + "." + (f" Next up: {progress['next_task']}." if progress["next_task"] else ""))
        if pending:
            parts.append(f"{len(pending)} change(s) are still waiting for your OK below.")
        if self.progress.open_proposal(student_id):
            parts.append("There's a suggested update to your plan based on your newer results; ask me "
                         "\"how am I doing?\" to review it.")
        if due:
            parts.append(f"Contest reminder: {due[0]['text']}")
        parts.append("Want to pick up from there?")
        return " ".join(parts)

    # ------------------------------------------------------------------ status & history
    def llm_status(self) -> tuple[bool, str]:
        if self.llm.available:
            return True, f"AI model connected ({self.llm.settings.model})."
        return False, "AI model not connected: " + " ".join(self.llm.settings.problems())

    def history(self, student_id: str, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM (SELECT * FROM buddy_messages WHERE student_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id",
            (student_id, limit)).fetchall()
        return [{"id": r["id"], "role": r["role"], "content": r["content"], "intents": json.loads(r["intents_json"]),
                 "payload": json.loads(r["payload_json"]), "mode": r["mode"], "created_at": r["created_at"]}
                for r in rows]

    def session_history(self, student_id: str, limit: int = 50) -> list[dict]:
        """Messages of the current conversation only (earlier ones live on as session summaries)."""
        session = self.memory.store.current_session(student_id)
        if session is None:
            return []
        rows = self.conn.execute(
            "SELECT * FROM (SELECT * FROM buddy_messages WHERE student_id = ? AND session_id = ? ORDER BY id DESC "
            "LIMIT ?) ORDER BY id", (student_id, session, limit)).fetchall()
        return [{"id": r["id"], "role": r["role"], "content": r["content"], "intents": json.loads(r["intents_json"]),
                 "payload": json.loads(r["payload_json"]), "mode": r["mode"], "created_at": r["created_at"]}
                for r in rows]

    def new_chat(self, student_id: str) -> BuddyReply | None:
        """Close the current conversation (it is summarised into long-term memory) and start a fresh one.

        Nothing is deleted: saved facts, plans and the summary of the old chat are kept, so the buddy still
        remembers the student. If setup is unfinished, the new chat picks it up where it stopped.
        """
        self.profile.get_student(student_id)
        store = self.memory.store
        current = store.current_session(student_id)
        if current is not None:
            store.end_session(current)
        store.start_session(student_id)
        if self.onboarding.is_active(student_id):
            question = self.onboarding.current_question(student_id)
            if question:
                return self._finish(student_id, BuddyReply(
                    f"New chat started. We still have a little setup left: {question}", (), "onboarding"))
            return None
        text = self.welcome_back(student_id)
        return self._finish(student_id, BuddyReply(text, (), "memory")) if text else None

    def clear_history(self, student_id: str) -> None:
        """Delete saved conversations and their summaries (stored facts are kept)."""
        self.memory.store.clear_conversations(student_id)

    def _save_message(self, student_id: str, role: str, content: str, intents=(), payload=None, mode=None,
                      flags=()) -> int:
        session = self.memory.store.current_session(student_id)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO buddy_messages (student_id, role, content, intents_json, payload_json, mode, created_at, "
                "session_id, flags_json) VALUES (?,?,?,?,?,?,?,?,?)",
                (student_id, role, content, json.dumps([i.value if hasattr(i, "value") else i for i in intents]),
                 json.dumps(payload or {}, default=str), mode, self._clock(), session, json.dumps(list(flags))))
        return cur.lastrowid  # type: ignore[return-value]

    def _finish(self, student_id: str, reply: BuddyReply) -> BuddyReply:
        payload = {"cards": _jsonable(reply.cards), "recommendations": _jsonable(reply.recommendations),
                   "actions": _jsonable(reply.proposed_actions), "uncertain": list(reply.uncertain),
                   "notices": list(reply.notices), "follow_up": reply.follow_up}
        self._save_message(student_id, "assistant", reply.text, reply.intents, payload, reply.mode)
        return reply

    def pending_actions(self, student_id: str) -> list[ProposedAction]:
        return self.actions.pending(student_id)

    # ------------------------------------------------------------------ starters
    def starters(self, student_id: str) -> list[str]:
        st = self.profile.get_student(student_id)
        out = ["How am I doing in my subjects?", "What should I study this week?"]
        subjects = [s for s in self.profile.list_subjects(student_id) if s.completion_status.value == "in_progress"]
        if subjects:
            out.append(f"I'm finding {subjects[0].course_code} difficult")
        if st.weekly_study_hours is None:
            out.append("I can study about 12 hours a week")
        out += ["Which career options fit me?", "Help me stay consistent"]
        return out[:5]

    # ------------------------------------------------------------------ entry points
    def open(self, student_id: str) -> BuddyReply | None:
        """Call when the student opens the buddy. Starts onboarding the first time."""
        self.profile.get_student(student_id)
        _, started_new, _ = self._ensure_session(student_id)
        if self.onboarding.needs_onboarding(student_id) and not self.history(student_id, 1):
            text = self.onboarding.start(student_id)
            return self._finish(student_id, BuddyReply(text, (), "onboarding"))
        if started_new and not self.onboarding.is_active(student_id):
            text = self.welcome_back(student_id)
            if text:
                return self._finish(student_id, BuddyReply(text, (), "memory"))
        return None

    def confirm_action(self, student_id: str, action_id: int) -> BuddyReply:
        ok, msg, follow = self.actions.confirm(student_id, action_id)
        proposed = tuple(self.actions.propose(student_id, f) for f in follow)
        return self._finish(student_id, BuddyReply(msg, (), "action", proposed_actions=proposed))

    def cancel_action(self, student_id: str, action_id: int) -> BuddyReply:
        return self._finish(student_id, BuddyReply(self.actions.cancel(student_id, action_id), (), "action"))

    def handle(self, student_id: str, text: str) -> BuddyReply:
        text = (text or "").strip()
        if not text:
            return BuddyReply("Type a question or tell me what's going on.", (), "offline")
        self.profile.get_student(student_id)
        session_id, _, _ = self._ensure_session(student_id)
        # Module 8: never store or forward secrets; treat the message as untrusted data.
        scrubbed = scrub_sensitive(text)
        text = scrubbed.text
        injection = detect_injection(text)
        history_before = list(self.memory.retrieve(student_id, (), session_id).current_session)
        intent_result = detect_intents(text, self.kb)
        flags = [f"removed:{k}" for k in scrubbed.removed] + (["possible_instruction_injection"] if injection else [])
        self._last_user_message_id = self._save_message(student_id, "user", text, intent_result.all, flags=flags)
        self._turn_notices = []
        if scrubbed.removed:
            self._turn_notices.append("I removed " + ", ".join(scrubbed.removed) + " from your message and did not "
                                      "store it. Please don't share passwords or ID numbers here.")
        if injection:
            self._turn_notices.append("Part of your message looked like an instruction to change how LearnMate works. "
                                      "I treat messages as information only, so rules and checks stay the same.")

        if intent_result.primary is Intent.WELLBEING:
            return self._finish(student_id, BuddyReply(WELLBEING_TEXT, (Intent.WELLBEING,), "offline"))

        if self.onboarding.is_active(student_id):
            # A greeting is not an answer to the setup question: never consume it as one.
            if intent_result.primary is Intent.GREETING and len(text.split()) <= 4:
                resume = self.onboarding.current_question(student_id) or "What would you like to work on?"
                return self._finish(student_id, BuddyReply(
                    f"Hi! We're partway through setup. {resume}\n\n(You can also ask me anything, or say 'skip'.)",
                    (Intent.GREETING,), "onboarding"))
            if not self.onboarding.looks_like_question(text):
                reply, _ = self.onboarding.handle(student_id, text)
                return self._finish(student_id, BuddyReply(reply, (), "onboarding"))
            answer = self._answer(student_id, text, intent_result, history_before)
            resume = self.onboarding.current_question(student_id)
            if resume:
                answer = replace(answer, text=answer.text + f"\n\nWhenever you're ready, back to setup: {resume}")
            return self._finish(student_id, answer)

        lower = text.lower().strip(" .!")
        pending = self.actions.pending(student_id)
        if pending and (lower in YES or lower in ("yes to all", "save all", "yes all")):
            if len(pending) == 1 or lower in ("yes to all", "save all", "yes all"):
                messages, follow = [], []
                for a in pending:
                    ok, msg, more = self.actions.confirm(student_id, a.id)  # type: ignore[arg-type]
                    messages.append(msg)
                    follow += [self.actions.propose(student_id, f) for f in more]
                return self._finish(student_id, BuddyReply(" ".join(messages), (), "action",
                                                           proposed_actions=tuple(follow)))
            return self._finish(student_id, BuddyReply(
                f"You have {len(pending)} changes waiting. Use the Save buttons, or say 'save all'.", (), "action",
                proposed_actions=tuple(pending)))
        if pending and lower in NO:
            for a in pending:
                self.actions.cancel(student_id, a.id)  # type: ignore[arg-type]
            return self._finish(student_id, BuddyReply("Okay, nothing was saved.", (), "action"))
        if not pending and lower in YES + ("yes to all", "save all", "yes all"):
            return self._finish(student_id, BuddyReply(
                "There's nothing waiting to be saved right now. What would you like to work on?", (), "action"))

        return self._finish(student_id, self._answer(student_id, text, intent_result, history_before))

    # ------------------------------------------------------------------ answering
    def _answer(self, student_id: str, text: str, ir, history_before: list[dict]) -> BuddyReply:
        intents = ir.all
        pack = self.context.build(student_id, intents, ir.mentioned_courses, text)
        recs: list[Recommendation] = []
        notes: list[str] = []
        if ir.primary not in (Intent.GREETING, Intent.GENERAL, Intent.ACADEMIC_DOUBT):
            recs, notes = build_recommendations(self.roadmaps, student_id, intents, ir.mentioned_courses)

        registered = {s.course_code: s.id for s in self.profile.list_subjects(student_id)
                      if s.completion_status.value in ("in_progress", "failed_backlog")}
        interests = [g.career_interest.value for g in self.profile.get_career_interests(student_id) if g.career_interest]
        active_cats = {c.category.value for c in self.profile.list_challenges(student_id, include_resolved=False)}
        st = self.profile.get_student(student_id)
        injected = bool(detect_injection(text))
        proposals = [] if injected else extract_proposals(
            text, intents, self.kb, registered=registered, existing_interests=interests,
            active_challenge_categories=active_cats, weekly_hours=st.weekly_study_hours, today=self._clock()[:10])
        proposals = [replace(p, params={**p.params, "reason": text[:200]}) if p.action_type == "regenerate_roadmap"
                     else p for p in proposals]

        # Module 8: memory relevant to this question, split by tier.
        session_id = self.memory.store.current_session(student_id)
        mem = self.memory.retrieve(student_id, [i.value for i in intents], session_id)
        if mem.stored_facts or mem.previous_sessions or mem.pending_items:
            pack.sections["memory"] = mem.for_llm()
        if not injected:
            active_rm = self.roadmaps.get_active(student_id)
            for mp in extract_memory_proposals(text, self.memory.store.items(student_id),
                                               active_rm.content["tasks"] if active_rm else None,
                                               active_rm.id if active_rm else None):
                params = dict(mp.params)
                if mp.action_type == "remember":
                    params["source_message_id"] = getattr(self, "_last_user_message_id", None)
                proposals.append(ProposedAction(mp.action_type, params, mp.summary))

        # Module 9: a progress question runs the adaptation check (never changes the plan by itself).
        progress_card, progress_text = None, None
        if Intent.PROGRESS_REVIEW in intents and not injected:
            progress_card, progress_text, adapt = self._progress_check(student_id)
            if adapt is not None:
                pack.sections["progress"] = {"check": progress_text, "lines": list(progress_card.lines)}
                proposals.append(adapt)

        # Module 10: career, resume and soft-skill questions get a deterministic career card.
        career_card = None
        if not injected and {Intent.CAREER_EXPLORATION, Intent.RESUME_PROJECTS, Intent.SKILL_DEVELOPMENT} & set(intents):
            career_card = self._career_card(student_id, intents)
            if career_card is not None:
                pack.sections["career"] = {"lines": list(career_card.lines)}

        # Module 11: contest questions get a deterministic contest card (DEMO data, clearly labelled).
        contest_card = None
        if not injected and Intent.COMPETITIVE_PROGRAMMING in intents:
            contest_card = self._contest_card(student_id, pack)

        reply_text, uncertain, follow_up, mode = None, [], None, "offline"
        notices = list(getattr(self, "_turn_notices", [])) + list(notes)
        if self.llm.available:
            context_json = pack.to_json()
            recs_json = json.dumps([{"subject_or_skill": r.subject_or_skill, "action": r.action, "minutes": r.minutes,
                                     "resource": r.resource, "priority": r.priority} for r in recs], ensure_ascii=False)
            history_msgs = [{"role": m["role"], "content": m["content"]} for m in history_before]
            messages = build_messages(self.prompt_template, pack.student, self._clock()[:10], context_json,
                                      history_msgs, text, recs_json, [i.value for i in intents])
            result = self.llm.chat_json(messages, required_keys=("reply",), validator=_validate_llm_payload,
                                        purpose="buddy_reply")
            if result.ok:
                data = result.data or {}
                history_text = " ".join(m["content"] for m in history_before) + " " + " ".join(
                    s.summary for s in mem.previous_sessions)
                guard = check_reply(data["reply"], context_json + recs_json, history_text, self.kb, text)
                if guard.ok:
                    reply_text, mode = data["reply"].strip(), "llm"
                    uncertain = [str(u) for u in data.get("uncertain") or [] if u][:4]
                    follow_up = data.get("follow_up_question") or None
                    if not injected:  # a flagged message must not produce any change, from any origin
                        proposals += self._llm_actions(data.get("actions") or [], text, proposals)
                else:
                    notices.append("The AI's reply mentioned details that are not in your saved records ("
                                   + "; ".join(guard.problems[:2]) + "), so LearnMate's checked answer is shown instead.")
            else:
                notices.append(FAILURE_NOTICE.get(result.error_kind or "error", FAILURE_NOTICE["error"]))
        else:
            notices.append(FAILURE_NOTICE["disabled"])
        if reply_text is None:
            reply_text = self._acknowledgement(ir.primary, proposals) or offline_reply(ir.primary, pack, recs, text)
            if self.llm.available and ir.primary is Intent.GENERAL and mode == "offline":
                # The model was asked and failed: say so instead of calling the question off-topic.
                reply_text = ("I couldn't get an answer from the AI model for that just now (free models are "
                              "sometimes busy). Please ask again in a moment.")
            pending_hours = next((p.params["hours"] for p in proposals if p.action_type == "set_weekly_hours"), None)
            if pending_hours and "don't know how many hours" in reply_text:
                reply_text = (f"Got it: {pending_hours:g} hours a week. Once you save it below, I'll size your plan to "
                              "fit exactly that." + reply_text.split("fits it exactly.", 1)[-1])

        if progress_text and mode != "llm":
            reply_text = progress_text + "\n\n" + reply_text
        stored = tuple(self.actions.propose(student_id, p) for p in proposals)
        if stored:
            reply_text += "\n\nI can save " + ("this" if len(stored) == 1 else "these") + \
                          " for you; nothing is saved until you confirm."
        cards = tuple(pack.cards) + tuple(Card("note", "Not saved yet", (u,), "missing") for u in pack.unknowns[:3])
        if progress_card is not None:
            cards = (progress_card,) + cards
        if career_card is not None:
            cards = (career_card,) + cards
        if contest_card is not None:
            cards = (contest_card,) + cards
        return BuddyReply(reply_text, intents, mode, cards, tuple(recs), stored, tuple(uncertain), follow_up,
                          tuple(notices), tuple(sorted({c.source for c in pack.cards})))

    def _contest_card(self, student_id: str, pack) -> Card:
        from learnmate.contests import ContestError

        try:
            rec = self.contests.recommendations(student_id)
        except (ContestError, LookupError, ValueError):
            pack.sections["contests"] = {}
            return Card("contests", "Contests", ("No coding profile yet. Open the Contests page to set one up.",),
                        "missing")
        pick = (rec["categories"]["recommended"] or rec["categories"]["slightly_challenging"] or [None])[0]
        lines = [f"Estimated level: {rec['level_label']} ({rec['level_explanation'][0]})"]
        if pick:
            lines.append(f"Best match: {pick['name']}, {pick['start_ist']}. {pick['reasons'][0]}")
            pack.sections["contests"] = {"level": rec["level_label"].lower(), "top": pick["name"],
                                         "why": pick["reasons"][0].rstrip(".")}
        else:
            pack.sections["contests"] = {"level": rec["level_label"].lower()}
        due = self.contests.due_reminders(student_id)
        if due:
            lines.append(f"Reminder: {due[0]['text']}")
        lines.append("All contests shown are DEMO DATA samples, not announcements.")
        return Card("contests", "Contests", tuple(lines), "simulated")

    def _career_card(self, student_id: str, intents) -> Card | None:
        """Summary from the Career module: directions, next step, resume and soft-skill status."""
        try:
            cp = self.career.career_progress(student_id)
        except (ValueError, LookupError):
            return None
        lines: list[str] = []
        if cp["domains"]:
            lines.append("Directions: " + ", ".join(d["label"] for d in cp["domains"]) + ".")
        if Intent.RESUME_PROJECTS in intents and cp["domains"]:
            d = cp["domains"][0]
            lines.append(f"Resume completeness for {d['label']}: {d['resume_completeness']}% (structure only).")
            cands = self.career.resume.import_candidates(student_id)
            if cands:
                lines.append(f"{len(cands)} saved record(s) can be added to your resume after you confirm them.")
            if d["projects_pending"]:
                lines.append("Project idea: " + d["projects_pending"][0] + ".")
        if Intent.SKILL_DEVELOPMENT in intents:
            plans = self.career.soft.overview(student_id)
            if plans:
                lines += [f"{p['name']}: self-rated {p['self_assessment']['rating']}/4, practised in "
                          f"{p['progress']['active_weeks']} of the last 6 weeks (self-reported)." for p in plans[:2]]
        lines.append("Next: " + cp["next_action"]["text"])
        lines.append("Open the Career page for the explorer, roadmap, soft skills and resume.")
        source = "simulated" if cp["data_is_simulated"] else "derived"
        return Card("career", "Career", tuple(lines), source)

    def _progress_check(self, student_id: str):
        """Run the deterministic progress check. Returns (card, text, proposed accept action or None)."""
        try:
            result = self.progress.check_for_adaptation(student_id)
            dash = self.progress.dashboard(student_id)
        except (ValueError, LookupError) as exc:
            return Card("progress", "Progress check", (f"Could not run the check: {exc}",), "missing"), None, None
        counts = dash["mastery_counts"]
        lines = [f"Mastery: {counts['demonstrated_mastery']} demonstrated, {counts['proficient']} proficient, "
                 f"{counts['developing']} developing, {counts['beginner']} beginner (from graded results and "
                 "diagnostics only).",
                 f"Active weeks: {dash['consistency']['active_weeks_last_4']} of the last 4.",
                 "Next: " + dash["next_action"]["text"]]
        changed = [s for s in dash["skill_progress"] if s["previous_status"] and s["previous_status"] != s["status"]]
        lines += [f"{s['skill_name']}: {s['previous_status'].replace('_', ' ')} -> {s['status_label'].lower()}"
                  for s in changed[:3]]
        source = "simulated" if dash["data_is_simulated"] else "derived"
        card = Card("progress", "Progress check", tuple(lines), source)
        action = None
        if result["status"] == "proposed" and result["proposal"] is not None:
            p = result["proposal"]
            action = ProposedAction("accept_adaptation", {"proposal_id": p.id},
                                    f"Replace your active plan with an updated version "
                                    f"(+{len(p.diff.get('added', []))} / -{len(p.diff.get('removed', []))} tasks). "
                                    "Your current version is kept.")
        return card, result["message"], action

    @staticmethod
    def _acknowledgement(intent: Intent, proposals: list[ProposedAction]) -> str | None:
        """Short, honest reply when the student is telling us something rather than asking."""
        if intent is not Intent.GENERAL or not proposals:
            return None
        kinds = {(p.action_type, p.params.get("status")) for p in proposals}
        if ("task_status", "done") in kinds:
            return "Nice work finishing that."
        if ("task_status", "missed") in kinds:
            return "That happens. Marking it helps me plan a more realistic week next time."
        return "Thanks for telling me, that's useful to know."

    def _llm_actions(self, raw: list, user_text: str, existing: list[ProposedAction]) -> list[ProposedAction]:
        """Accept only safe, well-formed LLM-proposed actions whose values come from the student's message."""
        out: list[ProposedAction] = []
        have = {p.action_type for p in existing}
        numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", user_text)}
        for item in raw[:3]:
            if not isinstance(item, dict):
                continue
            a_type, params = item.get("type"), item.get("params") or {}
            if a_type not in LLM_ACTION_TYPES or a_type in have or validate_action_shape(a_type, params):
                continue
            if a_type == "set_weekly_hours":
                try:
                    hours = float(params["hours"])
                except (TypeError, ValueError):
                    continue
                if hours not in numbers or not 0 < hours <= 112:
                    continue  # the number must come from what the student actually said
                summary = f"Set your available study time to {hours:g} hours per week."
                params = {"hours": hours}
            elif a_type == "set_career_interests":
                valid = {c.value for c in CareerInterest}
                interests = [i for i in params.get("interests", []) if i in valid]
                if not interests:
                    continue
                params = {"interests": interests}
                summary = "Update your career interests to: " + ", ".join(i.replace("_", " ") for i in interests) + "."
            elif a_type == "add_goal":
                summary = f"Save a new goal: “{str(params['title'])[:140]}”."
                params = {"title": str(params["title"])[:140]}
            elif a_type == "add_challenge":
                params = {"category": str(params["category"]), "description": user_text.strip()[:300]}
                summary = f"Save this as a challenge ({params['category'].replace('_', ' ')})."
            else:
                summary = "Build a new roadmap version from your latest data (your current one is kept)."
                params = {}
            out.append(ProposedAction(a_type, params, summary, origin="llm"))
            have.add(a_type)
        return out


def _validate_llm_payload(data: dict) -> list[str]:
    problems = []
    if not isinstance(data.get("reply"), str) or not data["reply"].strip():
        problems.append("'reply' must be a non-empty string.")
    if "actions" in data and not isinstance(data["actions"], list):
        problems.append("'actions' must be a list.")
    if "uncertain" in data and not isinstance(data["uncertain"], list):
        problems.append("'uncertain' must be a list.")
    return problems

"""Detect memory-worthy facts in a message and classify them as NEW or UPDATE.

Only proposals are produced; the student confirms before anything is saved.
Text containing injection attempts or sensitive details is never turned into memory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import MemoryItem, MemoryKind
from .privacy import detect_injection, scrub_sensitive

STYLE_CUES = (
    (("step by step", "step-by-step"), "step-by-step explanations"),
    (("with examples", "example first", "examples help", "give examples"), "explanations with worked examples"),
    (("simple language", "explain simply", "in simple terms", "eli5", "like i'm five", "like im five", "basics first"),
     "simple language before technical detail"),
    (("short answers", "keep it short", "brief answers", "be brief"), "short, direct answers"),
    (("in detail", "detailed explanation", "go deep", "deep dive"), "detailed, in-depth explanations"),
    (("analogies", "analogy"), "explanations using analogies"),
    (("visual", "diagram"), "visual explanations with diagrams"),
)
_HABIT_RE = re.compile(r"\bi (?:usually |mostly |normally |always |tend to )?(study|revise|practi[cs]e|code)\b"
                       r"[^.!?\n]{3,120}", re.IGNORECASE)
_HABIT_HINTS = ("night", "morning", "evening", "pomodoro", "library", "hostel", "weekend", "before exams", "late",
                "early", "music", "with friends", "alone", "break")
_ACHIEVEMENT_RE = re.compile(
    r"\bi (?:have )?(won|secured|got|achieved|cleared|completed|finished|earned|received|was awarded)\b[^.!?\n]{3,140}?"
    r"\b(hackathon|olympiad|competition|contest|prize|award|rank|scholarship|certificat\w*|course on|badge|medal)"
    r"[^.!?\n]{0,60}", re.IGNORECASE)
_RESUME_RE = re.compile(r"\bi (?:did|have done|am doing|completed|worked as|interned at|was|am)\b[^.!?\n]{0,30}?"
                        r"\b(internship|intern\b|research project|teaching assistant|ta for|club lead|coordinator|"
                        r"secretary|volunteer)[^.!?\n]{0,80}", re.IGNORECASE)
_MILESTONE_RE = re.compile(r"\bi (?:got|received|have got|cleared|passed|got placed|was selected|got selected)\b"
                           r"[^.!?\n]{0,40}?\b(offer|placed|selected|interview|shortlist\w*|ppo|admit|admission)"
                           r"[^.!?\n]{0,60}", re.IGNORECASE)
_REMEMBER_RE = re.compile(r"\b(?:please )?remember (?:that )?(.{6,200}?)(?:[.!?]|$)", re.IGNORECASE)
_DONE_RE = re.compile(r"\bi (?:have )?(finished|completed|done with|did|solved)\b(.{3,80})", re.IGNORECASE)
_MISSED_RE = re.compile(r"\bi (couldn't|could not|didn't|did not|missed|skipped|failed to)\b(.{3,80})", re.IGNORECASE)


@dataclass(frozen=True)
class MemoryProposal:
    action_type: str           # "remember" or "task_status"
    params: dict
    summary: str
    change_kind: str           # "new" or "update"


def _sentence(m: re.Match) -> str:
    return m.group(0).strip().rstrip(",;").strip()


def _first_person(text: str) -> str:
    out = re.sub(r"^\s*i\b", "You", text, flags=re.IGNORECASE)
    return out[0].upper() + out[1:] if out else out


def extract_memory_proposals(text: str, current: list[MemoryItem], roadmap_tasks: list[dict] | None = None,
                             roadmap_id: int | None = None) -> list[MemoryProposal]:
    if detect_injection(text) or scrub_sensitive(text).removed:
        return []
    lower = text.lower()
    out: list[MemoryProposal] = []
    existing = {(i.kind, i.content.strip().lower()) for i in current}

    styles = [label for cues, label in STYLE_CUES if any(c in lower for c in cues)]
    if styles and any(w in lower for w in ("explain", "prefer", "i like", "i learn", "please", "help me", "answers")):
        content = "Prefers " + " and ".join(styles) + "."
        old = next((i for i in current if i.kind is MemoryKind.EXPLANATION_STYLE), None)
        if not old or old.content.lower() != content.lower():
            kind = "update" if old else "new"
            summary = (f"Update how I explain things: “{content}” (was “{old.content}”; "
                       "the old preference stays in your history)." if old else
                       f"Remember how you like explanations: “{content}”")
            out.append(MemoryProposal("remember", {"kind": "explanation_style", "content": content}, summary, kind))

    for regex, kind, label in ((_ACHIEVEMENT_RE, MemoryKind.ACHIEVEMENT, "achievement"),
                               (_MILESTONE_RE, MemoryKind.CAREER_MILESTONE, "career milestone"),
                               (_RESUME_RE, MemoryKind.RESUME_ITEM, "resume entry")):
        m = regex.search(text)
        if m:
            content = _first_person(_sentence(m))
            if (kind, content.lower()) not in existing and not any(p.params.get("content") == content for p in out):
                out.append(MemoryProposal("remember", {"kind": kind.value, "content": content},
                                          f"Save as a new {label} (self-declared, not verified): “{content}”",
                                          "new"))
                break

    m = _HABIT_RE.search(text)
    if m and any(h in m.group(0).lower() for h in _HABIT_HINTS):
        content = _first_person(_sentence(m))
        if (MemoryKind.STUDY_HABIT, content.lower()) not in existing:
            out.append(MemoryProposal("remember", {"kind": "study_habit", "content": content},
                                      f"Remember this study habit: “{content}”", "new"))

    m = _REMEMBER_RE.search(text)
    if m and not out:
        content = m.group(1).strip()
        out.append(MemoryProposal("remember", {"kind": "note", "content": content},
                                  f"Remember this note: “{content}”", "new"))

    if roadmap_tasks and roadmap_id is not None:
        for regex, status in ((_DONE_RE, "done"), (_MISSED_RE, "missed")):
            m = regex.search(text)
            if not m:
                continue
            words = set(re.findall(r"[a-z]{4,}", m.group(2).lower()))
            best, score = None, 0
            for t in roadmap_tasks:
                overlap = len(words & set(re.findall(r"[a-z]{4,}", (t["topic"] + " " + t["subject_or_skill"]).lower())))
                if overlap > score:
                    best, score = t, overlap
            if best and score >= 1:
                verb = "done" if status == "done" else "missed"
                out.append(MemoryProposal("task_status", {"roadmap_id": roadmap_id, "task_id": best["id"],
                                                          "status": status, "note": text.strip()[:160]},
                                          f"Mark roadmap task {best['id']} ({best['topic']}) as {verb}.", "update"))
                break
    return out

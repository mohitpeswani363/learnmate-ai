"""Models for the Long-Term Memory and Context Engine (Module 8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class MemoryCategory(str, Enum):
    ACADEMIC = "academic"
    PERSONAL = "personal"
    CAREER = "career"
    CONVERSATION = "conversation"
    ROADMAP = "roadmap"

    @property
    def label(self) -> str:
        return {"academic": "Academic", "personal": "Personal learning", "career": "Career",
                "conversation": "Conversations", "roadmap": "Roadmap"}[self.value]


class MemoryKind(str, Enum):
    """Kinds stored in memory_items (facts with no structured table elsewhere)."""

    EXPLANATION_STYLE = "explanation_style"   # single value: updates supersede
    STUDY_HABIT = "study_habit"               # many
    ACHIEVEMENT = "achievement"               # many (resume information)
    RESUME_ITEM = "resume_item"               # many (internships, certifications, positions)
    CAREER_MILESTONE = "career_milestone"     # many
    NOTE = "note"                             # many: anything else the student asks to remember

    @property
    def category(self) -> MemoryCategory:
        return {"explanation_style": MemoryCategory.PERSONAL, "study_habit": MemoryCategory.PERSONAL,
                "achievement": MemoryCategory.CAREER, "resume_item": MemoryCategory.CAREER,
                "career_milestone": MemoryCategory.CAREER, "note": MemoryCategory.PERSONAL}[self.value]

    @property
    def single_valued(self) -> bool:
        return self is MemoryKind.EXPLANATION_STYLE

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()


class Tier(str, Enum):
    """How a piece of context is known. The buddy must never blur these."""

    STORED = "stored_fact"            # saved, confirmed records
    PREVIOUS_SESSION = "previous_session"  # summaries of earlier conversations
    CURRENT_SESSION = "current_session"    # this conversation only; not saved as a fact


@dataclass(frozen=True)
class MemoryItem:
    id: int
    student_id: str
    category: MemoryCategory
    kind: MemoryKind
    content: str
    status: str
    supersedes_id: int | None
    source: str
    source_message_id: int | None
    data_source: str
    created_at: str


@dataclass(frozen=True)
class MemoryRecord:
    """One line in the student's memory view, wherever it is stored."""

    category: MemoryCategory
    kind: str              # e.g. exam_result, weekly_hours, explanation_style, roadmap_task
    title: str
    detail: str
    source: str            # verified_official / self_declared / simulated / diagnostic / derived / conversation
    recorded_at: str | None
    ref: str               # "<table>:<id>" so the UI can correct or remove it
    removable: bool = False
    correctable: bool = False
    history: tuple[str, ...] = ()   # earlier values kept for evidence


@dataclass(frozen=True)
class SessionSummary:
    id: int
    session_id: int
    summary: str
    topics: tuple[str, ...]
    saved_changes: tuple[str, ...]
    open_items: tuple[str, ...]
    message_count: int
    created_at: str


@dataclass(frozen=True)
class MemoryContext:
    """What the buddy may use for one reply, split by tier."""

    stored_facts: dict = field(default_factory=dict)
    previous_sessions: tuple[SessionSummary, ...] = ()
    current_session: tuple[dict, ...] = ()   # recent messages of this session
    pending_items: tuple[str, ...] = ()       # unconfirmed changes waiting for the student

    def for_llm(self) -> dict:
        return {
            "stored_facts (saved, confirmed)": self.stored_facts,
            "previous_sessions (summaries of earlier conversations)": [
                {"date": s.created_at[:10], "summary": s.summary, "open_items": list(s.open_items)}
                for s in self.previous_sessions],
            "pending_unconfirmed_changes (NOT saved)": list(self.pending_items),
        }

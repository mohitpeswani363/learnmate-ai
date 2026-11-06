"""Progress, Mastery and Adaptation Engine (Module 9).

A supporting extension of the Personalisation track; not a claim that the full Adaptation track is implemented.
"""

from .adaptation import diff_tasks, explain, find_outdated, task_key
from .history import build_history, classify_change, improvements
from .mastery import decide_mastery
from .models import (
    ADAPTIVE_EVENTS,
    AdaptationEvent,
    AdaptationProposal,
    EventType,
    EvidenceEntry,
    MasteryDecision,
    MasteryInput,
    MasteryRecord,
    MasteryStatus,
    OutdatedItem,
)
from .service import COMPLETION_NOTE, SCOPE_NOTE, ProgressError, ProgressService

__all__ = [
    "ADAPTIVE_EVENTS", "COMPLETION_NOTE", "SCOPE_NOTE", "AdaptationEvent", "AdaptationProposal", "EventType",
    "EvidenceEntry", "MasteryDecision", "MasteryInput", "MasteryRecord", "MasteryStatus", "OutdatedItem",
    "ProgressError", "ProgressService", "build_history", "classify_change", "decide_mastery", "diff_tasks", "explain",
    "find_outdated", "improvements", "task_key",
]

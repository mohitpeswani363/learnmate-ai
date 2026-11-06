"""Resource and study-topic catalogues, and preference-aware resource selection."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from pathlib import Path

from learnmate.knowledge_base import Course
from learnmate.knowledge_base.repository import DEFAULT_DATA_DIR

from .models import Resource, ResourcePick, StudyTopic

RESOURCES_FILE = "learning_resources.json"
TOPICS_FILE = "study_topics.json"

#: Student learning preference -> resource formats, best first.
PREFERENCE_FORMATS = {
    "video_lectures": ("video",),
    "textbook_reading": ("book", "notes"),
    "notes": ("notes", "book"),
    "practice_problems": ("coding_practice", "quiz"),
    "quizzes": ("quiz", "coding_practice"),
    "hands_on_projects": ("project", "coding_practice"),
    "interactive_explanations": ("interactive", "video"),
    "group_study": ("quiz", "notes"),
    "doubt_sessions": ("doubt_session",),
}
DEFAULT_FORMAT_ORDER = ("coding_practice", "notes", "video", "interactive", "quiz", "book", "project", "doubt_session")


class CatalogueError(ValueError):
    pass


class Catalogue:
    def __init__(self, resources: Iterable[Resource], topics: Iterable[StudyTopic], version: str) -> None:
        self.resources = {r.id: r for r in sorted(resources, key=lambda r: r.id)}
        self.topics = {t.id: t for t in topics}
        self._topic_order = [t.id for t in topics]
        self.version = version

    @classmethod
    def from_files(cls, data_dir: str | Path | None = None, known_skill_ids: Iterable[str] | None = None) -> Catalogue:
        directory = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        try:
            raw_r = json.loads((directory / RESOURCES_FILE).read_text(encoding="utf-8"))
            raw_t = json.loads((directory / TOPICS_FILE).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            raise CatalogueError(f"Could not load roadmap catalogues: {exc}") from None
        resources = [Resource(r["id"], r["title"], r["provider"], r.get("url"), r["kind"], r["verification"],
                              tuple(r["formats"]), tuple(r["skills"]), r.get("cost", "")) for r in raw_r["resources"]]
        topics = [StudyTopic(t["id"], t["skill_id"], int(t["level"]), t["title"], t["study"], t["practice"],
                             int(t["minutes"]), t["completion"], tuple(t["resources"])) for t in raw_t["topics"]]
        cat = cls(resources, topics, f"{raw_r['_meta']['version']}/{raw_t['_meta']['version']}")
        problems = cat.validate(known_skill_ids)
        if problems:
            raise CatalogueError("Invalid roadmap catalogue: " + "; ".join(problems))
        return cat

    def validate(self, known_skill_ids: Iterable[str] | None = None) -> list[str]:
        known = set(known_skill_ids) if known_skill_ids is not None else None
        problems: list[str] = []
        if len(self.topics) != len(self._topic_order):
            problems.append("duplicate topic ids")
        for t in self.topics.values():
            if known is not None and t.skill_id not in known:
                problems.append(f"topic {t.id}: unknown skill {t.skill_id}")
            if t.level not in (1, 2, 3) or t.minutes <= 0:
                problems.append(f"topic {t.id}: bad level or minutes")
            if not (t.study and t.practice and t.completion and t.resources):
                problems.append(f"topic {t.id}: study, practice, completion and resources are required")
            for rid in t.resources:
                if rid not in self.resources:
                    problems.append(f"topic {t.id}: unknown resource {rid}")
        for r in self.resources.values():
            if r.url and not r.url.startswith("https://"):
                problems.append(f"resource {r.id}: url must use https")
        return problems

    def topics_for(self, skill_id: str) -> list[StudyTopic]:
        """Topics for a skill in learning order."""
        return [self.topics[i] for i in self._topic_order if self.topics[i].skill_id == skill_id]


def format_order(preferences: Sequence[str]) -> tuple[str, ...]:
    """Resource formats in the order this student prefers them."""
    order: list[str] = []
    for pref in preferences:
        for f in PREFERENCE_FORMATS.get(pref, ()):
            if f not in order:
                order.append(f)
    for f in DEFAULT_FORMAT_ORDER:
        if f not in order:
            order.append(f)
    return tuple(order)


def _pick(resource: Resource, why: str) -> ResourcePick:
    return ResourcePick(resource.id, resource.title, resource.url, resource.verification, why)


def choose_resources(
    catalogue: Catalogue,
    topic: StudyTopic,
    preferences: Sequence[str],
    course: Course | None = None,
) -> tuple[ResourcePick, tuple[ResourcePick, ...]]:
    """Primary resource (best match to preferences) plus alternatives. Deterministic.

    For a current course, the instructor's own material and the official
    IIT Patna syllabus page are always included as alternatives.
    """
    order = format_order(preferences)
    candidates = [catalogue.resources[r] for r in topic.resources]

    def rank(r: Resource) -> tuple[int, int]:
        best = min((order.index(f) for f in r.formats if f in order), default=len(order))
        return best, topic.resources.index(r.id)

    ranked = sorted(candidates, key=rank)
    primary = ranked[0]
    matching_prefs = [p for p in preferences if set(PREFERENCE_FORMATS.get(p, ())) & set(primary.formats)]
    if matching_prefs:
        why = f"Matches your preference for {', '.join(p.replace('_', ' ') for p in matching_prefs)}."
    elif preferences:
        why = ("None of the resources for this topic match your preferred formats; this is the best available "
               f"({', '.join(primary.formats)}).")
    else:
        why = "Best available fit for this topic (no learning preferences set)."
    alternatives = [_pick(r, "Alternative format.") for r in ranked[1:3]]
    if course is not None:
        alternatives.insert(0, _pick(catalogue.resources["IITP-COURSE-NOTES"],
                                     f"Your {course.code} lecture material covers this in the way your exams will test it."))
        alternatives.append(ResourcePick(f"IITP-SYLLABUS-{course.code}", f"Official IIT Patna syllabus: {course.code} {course.title}",
                                         course.provenance.source_url, "institute_verified",
                                         "Check which syllabus units this topic belongs to."))
    return _pick(primary, why), tuple(alternatives)

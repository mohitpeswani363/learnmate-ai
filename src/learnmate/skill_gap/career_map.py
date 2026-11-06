"""Editable career-goal-to-skill guidance map (data/career_skill_map.json)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from learnmate.knowledge_base.repository import DEFAULT_DATA_DIR

CAREER_MAP_FILE = "career_skill_map.json"
DEFAULT_LEVELS = {"foundation": 50.0, "intermediate": 65.0, "advanced": 80.0}
DEFAULT_RELEVANCE = {"core": 1.0, "important": 0.7, "useful": 0.4}


class CareerMapError(ValueError):
    """The career skill map is malformed."""


@dataclass(frozen=True)
class GoalSkill:
    skill_id: str
    level: str
    relevance: str
    why: str


@dataclass(frozen=True)
class GoalMapping:
    goal_id: str
    label: str
    status: str  # "defined" or "not_defined"
    skills: tuple[GoalSkill, ...]


class CareerSkillMap:
    def __init__(self, goals: dict[str, GoalMapping], version: str, disclaimer: str,
                 levels: dict[str, float] | None = None, relevance: dict[str, float] | None = None,
                 raw: dict | None = None) -> None:
        self.goals = dict(sorted(goals.items()))
        self.version = version
        self.disclaimer = disclaimer
        self.levels = levels or dict(DEFAULT_LEVELS)
        self.relevance = relevance or dict(DEFAULT_RELEVANCE)
        self._raw = raw

    @classmethod
    def from_file(cls, path: str | Path | None = None, known_skill_ids: Iterable[str] | None = None) -> CareerSkillMap:
        file = Path(path) if path else DEFAULT_DATA_DIR / CAREER_MAP_FILE
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise CareerMapError(f"Career skill map not found: {file}") from None
        except json.JSONDecodeError as exc:
            raise CareerMapError(f"Career skill map is not valid JSON: {exc}") from None
        return cls.from_dict(raw, known_skill_ids)

    @classmethod
    def from_dict(cls, raw: dict, known_skill_ids: Iterable[str] | None = None) -> CareerSkillMap:
        meta = raw.get("_meta", {})
        levels = {k: float(v["target_score"]) for k, v in meta.get("levels", {}).items()} or dict(DEFAULT_LEVELS)
        relevance = {k: float(v["weight"]) for k, v in meta.get("relevance", {}).items()} or dict(DEFAULT_RELEVANCE)
        goals: dict[str, GoalMapping] = {}
        for goal_id, g in (raw.get("goals") or {}).items():
            skills = tuple(
                GoalSkill(s.get("skill_id", ""), s.get("level", ""), s.get("relevance", ""), s.get("why", ""))
                for s in g.get("skills", [])
            )
            goals[goal_id] = GoalMapping(goal_id, g.get("label", goal_id), g.get("status", "defined"), skills)
        cmap = cls(goals, str(meta.get("version", "unversioned")), str(meta.get("disclaimer", "")),
                   levels, relevance, raw)
        problems = cmap.validate(known_skill_ids)
        if problems:
            raise CareerMapError("Invalid career skill map: " + "; ".join(problems))
        return cmap

    def validate(self, known_skill_ids: Iterable[str] | None = None) -> list[str]:
        known = set(known_skill_ids) if known_skill_ids is not None else None
        problems: list[str] = []
        if not self.disclaimer:
            problems.append("a guidance disclaimer is required in _meta.disclaimer")
        for goal in self.goals.values():
            if goal.status not in ("defined", "not_defined"):
                problems.append(f"{goal.goal_id}: status must be 'defined' or 'not_defined'")
            if goal.status == "defined" and not goal.skills:
                problems.append(f"{goal.goal_id}: a defined goal needs at least one skill")
            seen: set[str] = set()
            for s in goal.skills:
                if known is not None and s.skill_id not in known:
                    problems.append(f"{goal.goal_id}: unknown skill '{s.skill_id}'")
                if s.skill_id in seen:
                    problems.append(f"{goal.goal_id}: skill '{s.skill_id}' listed twice")
                seen.add(s.skill_id)
                if s.level not in self.levels:
                    problems.append(f"{goal.goal_id}/{s.skill_id}: unknown level '{s.level}'")
                if s.relevance not in self.relevance:
                    problems.append(f"{goal.goal_id}/{s.skill_id}: unknown relevance '{s.relevance}'")
        return problems

    def get(self, goal_id: str) -> GoalMapping | None:
        return self.goals.get(goal_id)

    def with_goal(self, goal_id: str, label: str, skills: Iterable[dict],
                  known_skill_ids: Iterable[str] | None = None) -> CareerSkillMap:
        """Return a copy with one goal added or replaced (validated). Use save() to persist."""
        raw = json.loads(json.dumps(self._raw or {"_meta": {"disclaimer": self.disclaimer, "version": self.version},
                                                   "goals": {}}))
        raw.setdefault("goals", {})[goal_id] = {"label": label, "status": "defined", "skills": list(skills)}
        return CareerSkillMap.from_dict(raw, known_skill_ids)

    def save(self, path: str | Path) -> None:
        if self._raw is None:
            raise CareerMapError("Only maps loaded from JSON can be saved.")
        Path(path).write_text(json.dumps(self._raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

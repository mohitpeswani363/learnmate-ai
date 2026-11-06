"""Loading and validating the diagnostic question bank."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from learnmate.knowledge_base.repository import DEFAULT_DATA_DIR

from .models import Question

QUESTION_BANK_FILE = "question_bank.json"
LEVELS = (1, 2, 3)


class QuestionBankError(ValueError):
    """The question bank is malformed."""


class QuestionBank:
    """Validated, immutable set of diagnostic questions."""

    def __init__(
        self,
        questions: Iterable[Question],
        skill_prerequisites: dict[str, list[str]],
        version: str,
        review_status: str = "unknown",
    ) -> None:
        self._questions = {q.id: q for q in sorted(questions, key=lambda q: q.id)}
        self.skill_prerequisites = {k: tuple(v) for k, v in skill_prerequisites.items()}
        self.version = version
        self.review_status = review_status
        self._by_stage: dict[tuple[str, int], list[Question]] = defaultdict(list)
        for q in self._questions.values():
            self._by_stage[(q.skill_id, q.difficulty)].append(q)

    @classmethod
    def from_file(cls, path: str | Path | None = None, known_skill_ids: Iterable[str] | None = None) -> QuestionBank:
        file = Path(path) if path else DEFAULT_DATA_DIR / QUESTION_BANK_FILE
        try:
            payload = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise QuestionBankError(f"Question bank not found: {file}") from None
        except json.JSONDecodeError as exc:
            raise QuestionBankError(f"Question bank is not valid JSON: {exc}") from None
        meta = payload.get("_meta", {})
        bank = cls(
            [_parse_question(q) for q in payload.get("questions", [])],
            payload.get("skill_prerequisites", {}),
            version=str(meta.get("version", "unversioned")),
            review_status=str(meta.get("review_status", "unknown")),
        )
        problems = bank.validate(known_skill_ids, raw_ids=[q.get("id") for q in payload.get("questions", [])])
        if problems:
            raise QuestionBankError("Invalid question bank: " + "; ".join(problems))
        return bank

    # ------------------------------------------------------------------ queries
    @property
    def skills(self) -> tuple[str, ...]:
        return tuple(sorted(self.skill_prerequisites))

    def get(self, question_id: str) -> Question | None:
        return self._questions.get(question_id)

    def questions_for(self, skill_id: str, level: int) -> list[Question]:
        """Questions for a skill and difficulty level, in a fixed (id) order."""
        return list(self._by_stage.get((skill_id, level), []))

    def all_questions(self) -> list[Question]:
        return list(self._questions.values())

    # ------------------------------------------------------------------ validation
    def validate(self, known_skill_ids: Iterable[str] | None = None, raw_ids: list | None = None,
                 min_per_level: int = 2) -> list[str]:
        problems: list[str] = []
        if raw_ids is not None:
            seen: set = set()
            for qid in raw_ids:
                if qid in seen:
                    problems.append(f"duplicate question id {qid}")
                seen.add(qid)
        known = set(known_skill_ids) if known_skill_ids is not None else None
        for q in self._questions.values():
            if known is not None and q.skill_id not in known:
                problems.append(f"{q.id}: unknown skill '{q.skill_id}'")
            if q.skill_id not in self.skill_prerequisites:
                problems.append(f"{q.id}: skill '{q.skill_id}' missing from skill_prerequisites")
            if q.difficulty not in LEVELS:
                problems.append(f"{q.id}: difficulty must be 1-3")
            if len(q.options) < 2 or len(set(q.options)) != len(q.options):
                problems.append(f"{q.id}: needs at least two distinct options")
            if not 0 <= q.answer_index < len(q.options):
                problems.append(f"{q.id}: answer_index out of range")
            if not q.stem.strip() or not q.topic.strip():
                problems.append(f"{q.id}: stem and topic are required")
        for skill in self.skill_prerequisites:
            for level in LEVELS:
                if len(self.questions_for(skill, level)) < min_per_level:
                    problems.append(f"skill '{skill}' needs at least {min_per_level} level-{level} questions")
            for pre in self.skill_prerequisites[skill]:
                if pre not in self.skill_prerequisites:
                    problems.append(f"skill '{skill}' has unknown prerequisite '{pre}'")
        if _has_cycle(self.skill_prerequisites):
            problems.append("skill_prerequisites contains a cycle")
        return problems


def _parse_question(raw: dict) -> Question:
    try:
        return Question(
            id=str(raw["id"]),
            skill_id=str(raw["skill_id"]),
            topic=str(raw["topic"]),
            difficulty=int(raw["difficulty"]),
            stem=str(raw["stem"]),
            options=tuple(str(o) for o in raw["options"]),
            answer_index=int(raw["answer_index"]),
            explanation=str(raw.get("explanation", "")),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise QuestionBankError(f"Malformed question {raw.get('id', '?')}: {exc}") from None


def _has_cycle(graph: dict[str, tuple[str, ...]]) -> bool:
    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        if state.get(node) == 1:
            return True
        if state.get(node) == 2:
            return False
        state[node] = 1
        if any(visit(n) for n in graph.get(node, ()) if n in graph):
            return True
        state[node] = 2
        return False

    return any(visit(n) for n in sorted(graph))

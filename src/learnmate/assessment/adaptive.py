"""Deterministic adaptive testing.

The plan is a pure function of the question bank, the target skill and the
responses so far. Replaying the same responses always gives the same next
question, which keeps sessions resumable and results reproducible.

Rules (one "block" = ``BLOCK_SIZE`` questions at one skill and level):

* Start the target skill at level 1 (foundation).
* All correct in a block  -> move up one level (finish after passing level 3).
* Some but not all correct -> finish; the student is placed at the last passed level.
* None correct at level 1 -> offer one foundation block for each prerequisite
  skill (LearnMate's pedagogical ordering), then finish.
* None correct above level 1 -> finish; the lower level already passed stands.
"""

from __future__ import annotations

from collections.abc import Sequence

from .models import AdaptivePlan, Response, SkillDiagnosticResult, Stage
from .question_bank import QuestionBank

BLOCK_SIZE = 2
MAX_LEVEL = 3
DIFFICULTY_WEIGHT = {1: 1, 2: 2, 3: 3}


def plan_next(bank: QuestionBank, target_skill: str, responses: Sequence[Response]) -> AdaptivePlan:
    """Replay ``responses`` and decide what happens next."""
    if target_skill not in bank.skill_prerequisites:
        raise ValueError(f"No diagnostic is available for skill '{target_skill}'.")

    stage = Stage(target_skill, 1, "target")
    prereq_queue: list[str] = []
    path: list[str] = [f"start {target_skill} L1"]
    block: list[Response] = []
    finished_reason: str | None = None

    for index, resp in enumerate(responses):
        if finished_reason is not None:
            raise ValueError(f"Response {index + 1} was recorded after the test finished.")
        if (resp.skill_id, resp.difficulty, resp.stage_role) != (stage.skill_id, stage.level, stage.role):
            raise ValueError(
                f"Response {index + 1} ({resp.question_id}) does not match the planned stage "
                f"{stage.skill_id} L{stage.level} {stage.role}."
            )
        block.append(resp)
        if len(block) < BLOCK_SIZE:
            continue
        correct = sum(r.is_correct for r in block)
        block = []
        stage, finished_reason, note = _transition(bank, stage, correct, prereq_queue)
        path.append(note)

    if finished_reason is not None:
        return AdaptivePlan(True, None, None, finished_reason, tuple(path))

    asked = {r.question_id for r in responses}
    remaining = [q for q in bank.questions_for(stage.skill_id, stage.level) if q.id not in asked]
    if not remaining:
        return AdaptivePlan(True, None, None, "Question bank exhausted for this stage.", tuple(path))
    return AdaptivePlan(False, stage, remaining[0], "in_progress", tuple(path))


def _transition(bank: QuestionBank, stage: Stage, correct: int, prereq_queue: list[str]) -> tuple[Stage, str | None, str]:
    label = f"{stage.skill_id} L{stage.level} {stage.role}: {correct}/{BLOCK_SIZE}"
    if stage.role == "prerequisite":
        if prereq_queue:
            nxt = prereq_queue.pop(0)
            return Stage(nxt, 1, "prerequisite"), None, f"{label} -> prerequisite {nxt} L1"
        return stage, "Prerequisite check complete.", f"{label} -> finish"

    if correct == BLOCK_SIZE:
        if stage.level >= MAX_LEVEL:
            return stage, "Passed the advanced level.", f"{label} -> finish (advanced passed)"
        return Stage(stage.skill_id, stage.level + 1, "target"), None, f"{label} -> harder L{stage.level + 1}"

    if correct == 0 and stage.level == 1:
        prereq_queue.extend(bank.skill_prerequisites.get(stage.skill_id, ()))
        if prereq_queue:
            nxt = prereq_queue.pop(0)
            return Stage(nxt, 1, "prerequisite"), None, f"{label} -> prerequisite {nxt} L1"
        return stage, "Struggled at foundation level; no prerequisite skills to check.", f"{label} -> finish"

    if correct == 0:
        return stage, f"Struggled at level {stage.level}; level {stage.level - 1} result stands.", f"{label} -> finish"
    return stage, f"Partially correct at level {stage.level}; placed at this boundary.", f"{label} -> finish"


def score_responses(responses: Sequence[Response]) -> dict[str, SkillDiagnosticResult]:
    """Per-skill results from responses (target and prerequisite skills alike)."""
    by_skill: dict[str, list[Response]] = {}
    for r in responses:
        by_skill.setdefault(r.skill_id, []).append(r)
    results: dict[str, SkillDiagnosticResult] = {}
    for skill_id, rs in sorted(by_skill.items()):
        earned = sum(DIFFICULTY_WEIGHT[r.difficulty] for r in rs if r.is_correct)
        possible = sum(DIFFICULTY_WEIGHT[r.difficulty] for r in rs)
        highest = 0
        for level in range(1, MAX_LEVEL + 1):
            at_level = [r for r in rs if r.difficulty == level]
            if len(at_level) >= BLOCK_SIZE and all(r.is_correct for r in at_level[:BLOCK_SIZE]):
                highest = level
            else:
                break
        topics: dict[str, tuple[int, int]] = {}
        for r in rs:
            c, a = topics.get(r.topic, (0, 0))
            topics[r.topic] = (c + int(r.is_correct), a + 1)
        results[skill_id] = SkillDiagnosticResult(
            skill_id=skill_id,
            answered=len(rs),
            correct=sum(r.is_correct for r in rs),
            score=round(earned / possible * 100, 2) if possible else 0.0,
            highest_level_passed=highest,
            topics=dict(sorted(topics.items())),
        )
    return results

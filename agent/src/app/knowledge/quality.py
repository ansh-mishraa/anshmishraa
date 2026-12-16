"""Retrieval quality score over your own question set; every run is stored so regressions show.

Deterministic and free: it grades *retrieval* (no LLM call), so it can run in CI and after every
re-index. Question kinds:
  answerable     pass if some returned passage contains one of `expect_any` (and, when given,
                 comes from a file whose path contains one of `expect_doc`)
  unknown        pass if retrieval reports no answer (the corpus does not contain it)
  contradiction  pass if a conflict is surfaced (optionally on `expect_unit`)
Entries with "todo": true are skipped, so the file can ship before every fact is filled in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import QualityRun
from app.knowledge.retrieval import RetrievalResult, Retriever

DEFAULT_QUESTIONS = Path(__file__).with_name("questions.seed.json")


@dataclass
class QuestionOutcome:
    id: str
    kind: str
    passed: bool
    detail: str

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def load_questions(path: Path | None = None) -> list[dict]:
    data = json.loads((path or DEFAULT_QUESTIONS).read_text(encoding="utf-8"))
    return [q for q in data.get("questions", []) if not q.get("todo")]


def grade(question: dict, result: RetrievalResult) -> QuestionOutcome:
    qid, kind = str(question["id"]), str(question["kind"])
    if kind == "unknown":
        ok = result.no_answer
        return QuestionOutcome(qid, kind, ok, "no answer returned" if ok else f"returned {len(result.passages)} passages")
    if kind == "contradiction":
        units = {c.unit for c in result.conflicts}
        want = question.get("expect_unit")
        ok = bool(result.conflicts) and (want is None or want in units)
        return QuestionOutcome(qid, kind, ok, f"conflicts on {sorted(units)}" if units else "no conflict surfaced")
    # answerable
    needles = [n.lower() for n in question.get("expect_any", [])]
    docs = [d.lower() for d in question.get("expect_doc", [])]
    for p in result.passages:
        if needles and not any(n in p.text.lower() for n in needles):
            continue
        if docs and not any(d in p.rel_path.lower() for d in docs):
            continue
        return QuestionOutcome(qid, kind, True, f"found in {p.rel_path}")
    return QuestionOutcome(qid, kind, False, "expected fact/source not in retrieved passages")


class QualityService:
    def __init__(self, session: AsyncSession, retriever: Retriever | None = None) -> None:
        self.session = session
        self.retriever = retriever or Retriever(session)

    async def run(self, questions: list[dict] | None = None) -> QualityRun:
        questions = questions if questions is not None else load_questions()
        outcomes: list[QuestionOutcome] = []
        for q in questions:
            result = await self.retriever.search(q["question"])
            outcomes.append(grade(q, result))
        passed = sum(o.passed for o in outcomes)
        total = len(outcomes)
        previous = await self.session.scalar(select(QualityRun).order_by(QualityRun.created_at.desc()).limit(1))
        score = round(passed / total, 4) if total else 0.0
        run = QualityRun(
            embedder=self.retriever.embedder.name,
            total=total,
            passed=passed,
            score=score,
            details={
                "outcomes": [o.as_dict() for o in outcomes],
                "previous_score": previous.score if previous else None,
                "regression": bool(previous and score < previous.score),
            },
        )
        self.session.add(run)
        await self.session.flush()
        return run

    async def history(self, limit: int = 20) -> list[QualityRun]:
        rows = await self.session.scalars(select(QualityRun).order_by(QualityRun.created_at.desc()).limit(limit))
        return list(rows)

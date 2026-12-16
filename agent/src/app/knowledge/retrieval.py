"""Hybrid retrieval: Postgres FTS + pgvector cosine, merged with Reciprocal Rank Fusion.

Rerank method (gap G9):
  score = 1/(K + rank_fts) + 1/(K + rank_vec)  +  COVERAGE_WEIGHT * term_coverage
  * K = 60 (standard RRF constant) so neither retriever's raw scale matters.
  * term_coverage = share of the query's content words found in the passage; a small tie-breaker
    that prefers passages that actually contain the asked-about words.
  A passage is only returned if vec_similarity >= rag_min_similarity OR term_coverage >= 0.6.
  Otherwise the answer is "no hits" and the assistant must say it does not know (no LLM guess).
Also: byte-identical copies collapse into one passage (`also_in` lists the copies), sibling
versions of the top documents are pulled in so contradictions can be seen, and everything is
filtered by sensitivity and the allowlisted roots.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.knowledge.boundary import path_is_allowed
from app.knowledge.catalog import allowed_sensitivities
from app.knowledge.contradictions import Conflict, DocText, find_conflicts
from app.knowledge.embeddings import Embedder, get_embedder, to_pg_vector
from app.settings import get_settings

logger = logging.getLogger(__name__)

RRF_K = 60
COVERAGE_WEIGHT = 0.005
MIN_COVERAGE = 0.6

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an the and or of to in on at for by with from is are was were be been being do does did "
    "what which who whom whose when where why how this that these those it its as if then than "
    "about into over under can could should would will shall may might my our your their i we you "
    "he she they me us them tell show give find me please".split()
)


def content_tokens(query: str) -> list[str]:
    seen: list[str] = []
    for t in _WORD.findall(query.lower()):
        if len(t) > 1 and t not in _STOP and t not in seen:
            seen.append(t)
    return seen


def build_or_tsquery(tokens: list[str]) -> str:
    return " | ".join(tokens)


def term_coverage(tokens: list[str], passage_text: str) -> float:
    if not tokens:
        return 0.0
    words = set(_WORD.findall(passage_text.lower()))
    # crude stem tolerance: prefix match on 5+ letter tokens
    hit = sum(1 for t in tokens if t in words or (len(t) >= 5 and any(w.startswith(t[:5]) for w in words)))
    return hit / len(tokens)


def rrf_merge(fts_ids: list[str], vec_ids: list[str], k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranked in (fts_ids, vec_ids):
        for rank, cid in enumerate(ranked, 1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


@dataclass
class Passage:
    chunk_id: str
    document_id: str
    path: str
    rel_path: str
    title: str
    section: str
    text: str
    sha256: str
    family_key: str
    sensitivity: str
    group_name: str | None
    project: str | None
    score: float = 0.0
    fts_rank: int | None = None
    vec_rank: int | None = None
    vec_similarity: float | None = None
    coverage: float = 0.0
    sibling: bool = False
    also_in: list[str] = field(default_factory=list)
    source_id: str = ""  # S1, S2 ... assigned after ranking (used for citations)

    def explanation(self) -> str:
        bits = []
        if self.fts_rank is not None:
            bits.append(f"keyword rank #{self.fts_rank}")
        if self.vec_rank is not None:
            sim = f" (sim {self.vec_similarity:.2f})" if self.vec_similarity is not None else ""
            bits.append(f"semantic rank #{self.vec_rank}{sim}")
        bits.append(f"term coverage {self.coverage:.0%}")
        if self.sibling:
            bits.append("added as another version of a matched document")
        return ", ".join(bits)

    def as_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "path": self.path,
            "rel_path": self.rel_path,
            "title": self.title,
            "section": self.section,
            "text": self.text,
            "score": round(self.score, 5),
            "sensitivity": self.sensitivity,
            "group": self.group_name,
            "project": self.project,
            "also_in": self.also_in,
            "explanation": self.explanation(),
        }


@dataclass
class RetrievalResult:
    query: str
    passages: list[Passage]
    conflicts: list[Conflict] = field(default_factory=list)
    no_answer: bool = False
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "query": self.query,
            "no_answer": self.no_answer,
            "reason": self.reason,
            "passages": [p.as_dict() for p in self.passages],
            "conflicts": [c.as_dict() for c in self.conflicts],
        }


_COLUMNS = (
    "c.id AS chunk_id, c.document_id, c.section, c.text, d.path, d.rel_path, d.title, d.sha256, "
    "d.family_key, d.sensitivity, d.group_name, d.project"
)
_BASE_FILTER = "d.status = 'indexed' AND d.sensitivity = ANY(:allowed)"


class Retriever:
    def __init__(self, session: AsyncSession, embedder: Embedder | None = None) -> None:
        self.session = session
        self.embedder = embedder or get_embedder()

    async def search(
        self,
        query: str,
        *,
        top_k: int | None = None,
        max_sensitivity: str | None = None,
        document_ids: list[str] | None = None,
        within: list[Path] | None = None,
    ) -> RetrievalResult:
        """`within` narrows the boundary further for one caller (e.g. an assistant limited to one
        folder). The global workspace boundary always applies as well."""
        s = get_settings()
        top_k = top_k or s.rag_top_k
        allowed = allowed_sensitivities(max_sensitivity or s.rag_max_sensitivity)
        tokens = content_tokens(query)
        if not tokens:
            return RetrievalResult(query, [], no_answer=True, reason="empty_query")

        rows, fts_order, vec_order, vec_sim = await self._candidates(
            query, tokens, allowed, s.rag_candidates, document_ids
        )
        if not rows:
            reason = await self._explain_no_candidates(allowed)
            logger.info("retrieval no answer query=%r reason=%s", query, reason)
            return RetrievalResult(query, [], no_answer=True, reason=reason)

        scores = rrf_merge(fts_order, vec_order)
        passages: list[Passage] = []
        blocked = weak = 0
        for cid, row in rows.items():
            if not path_is_allowed(row["path"], within=within):
                blocked += 1  # boundary re-checked at read time (root removed / folder now denied)
                continue
            cov = term_coverage(tokens, row["text"])
            sim = vec_sim.get(cid)
            if not ((sim is not None and sim >= s.rag_min_similarity) or cov >= MIN_COVERAGE):
                weak += 1
                continue
            p = Passage(
                chunk_id=cid, document_id=row["document_id"], path=row["path"], rel_path=row["rel_path"],
                title=row["title"], section=row["section"], text=row["text"], sha256=row["sha256"],
                family_key=row["family_key"], sensitivity=row["sensitivity"],
                group_name=row["group_name"], project=row["project"],
                score=scores.get(cid, 0.0) + COVERAGE_WEIGHT * cov,
                fts_rank=fts_order.index(cid) + 1 if cid in fts_order else None,
                vec_rank=vec_order.index(cid) + 1 if cid in vec_order else None,
                vec_similarity=sim, coverage=cov,
            )
            passages.append(p)

        passages.sort(key=lambda p: p.score, reverse=True)
        passages = self._collapse_copies(passages)[:top_k]
        if not passages:
            if blocked and not weak:
                reason = (
                    f"outside_boundary: {blocked} matching passage(s) were found but their files "
                    "are not under WORKSPACE_ROOTS (or are in KNOWLEDGE_DENIED_DIRS) for this "
                    "process - check WORKSPACE_ROOTS in the API's environment"
                )
            else:
                reason = f"below_threshold: {weak} weak match(es), {blocked} outside boundary"
            logger.info("retrieval no answer query=%r reason=%s", query, reason)
            return RetrievalResult(query, [], no_answer=True, reason=reason)

        if not document_ids:
            passages += await self._sibling_versions(query, passages, allowed, within)
        for i, p in enumerate(passages, 1):
            p.source_id = f"S{i}"
        conflicts = find_conflicts(
            [DocText(p.document_id, p.rel_path, p.sha256, p.family_key, p.text) for p in passages]
        )
        return RetrievalResult(query, passages, conflicts)

    # -- internals ------------------------------------------------------

    async def _explain_no_candidates(self, allowed: list[str]) -> str:
        """Say WHY nothing matched: empty index, hidden by sensitivity, or just no match."""
        row = (
            await self.session.execute(
                text(
                    "SELECT count(*) FILTER (WHERE status = 'indexed') AS indexed, "
                    "count(*) FILTER (WHERE status = 'indexed' AND NOT sensitivity = ANY(:allowed)) AS hidden "
                    "FROM documents"
                ),
                {"allowed": allowed},
            )
        ).mappings().one()
        if not row["indexed"]:
            return "no_candidates: nothing is indexed yet (run POST /v1/knowledge/index)"
        if row["hidden"]:
            return (
                f"no_candidates: {row['hidden']} indexed document(s) are above the allowed sensitivity "
                f"({allowed[-1]}); raise RAG_MAX_SENSITIVITY or pass max_sensitivity"
            )
        return "no_candidates: no indexed passage matched the query words or meaning"

    async def _candidates(self, query, tokens, allowed, limit, document_ids):
        doc_filter = " AND d.id = ANY(:doc_ids)" if document_ids else ""
        params: dict = {"allowed": allowed, "limit": limit}
        if document_ids:
            params["doc_ids"] = document_ids

        fts_sql = text(
            f"SELECT {_COLUMNS}, ts_rank_cd(c.search_vector, q) AS rank "
            "FROM chunks c JOIN documents d ON d.id = c.document_id, to_tsquery('english', :tsq) q "
            f"WHERE c.search_vector @@ q AND {_BASE_FILTER}{doc_filter} ORDER BY rank DESC LIMIT :limit"
        )
        vec = (await _embed_one(self.embedder, query))
        vec_sql = text(
            f"SELECT {_COLUMNS}, 1 - (e.embedding <=> CAST(CAST(:qv AS text) AS vector)) AS sim "
            "FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id JOIN documents d ON d.id = c.document_id "
            f"WHERE e.model = :model AND {_BASE_FILTER}{doc_filter} "
            "ORDER BY e.embedding <=> CAST(CAST(:qv AS text) AS vector) LIMIT :limit"
        )
        fts_rows = (await self.session.execute(fts_sql, {**params, "tsq": build_or_tsquery(tokens)})).mappings().all()
        vec_rows = (
            await self.session.execute(vec_sql, {**params, "qv": to_pg_vector(vec), "model": self.embedder.name})
        ).mappings().all()

        rows: dict[str, dict] = {}
        for r in [*fts_rows, *vec_rows]:
            rows.setdefault(r["chunk_id"], dict(r))
        return (
            rows,
            [r["chunk_id"] for r in fts_rows],
            [r["chunk_id"] for r in vec_rows],
            {r["chunk_id"]: float(r["sim"]) for r in vec_rows},
        )

    @staticmethod
    def _collapse_copies(passages: list[Passage]) -> list[Passage]:
        """Same text in several files (e.g. x and x-copy) counts once; list the other files."""
        kept: dict[str, Passage] = {}
        for p in passages:
            key = hashlib.sha1(re.sub(r"\s+", " ", p.text).strip().lower().encode()).hexdigest()
            if key in kept:
                if p.rel_path not in kept[key].also_in and p.rel_path != kept[key].rel_path:
                    kept[key].also_in.append(p.rel_path)
            else:
                kept[key] = p
        return list(kept.values())

    async def _sibling_versions(
        self, query: str, passages: list[Passage], allowed: list[str], within: list[Path] | None = None
    ) -> list[Passage]:
        """For matched documents that have other *versions*, fetch each version's best passage."""
        have_docs = {p.document_id for p in passages}
        families = {p.family_key for p in passages if p.family_key}
        if not families:
            return []
        rows = (
            await self.session.execute(
                text(
                    "SELECT id, sha256, path FROM documents WHERE family_key = ANY(:fams) "
                    "AND status = 'indexed' AND sensitivity = ANY(:allowed)"
                ),
                {"fams": list(families), "allowed": allowed},
            )
        ).mappings().all()
        matched_hashes = {p.sha256 for p in passages}
        extra_ids = [
            r["id"] for r in rows
            if r["id"] not in have_docs and r["sha256"] not in matched_hashes and path_is_allowed(r["path"], within=within)
        ]
        if not extra_ids:
            return []
        tokens = content_tokens(query)
        s = get_settings()
        cand, fts_order, vec_order, vec_sim = await self._candidates(query, tokens, allowed, 10, extra_ids)
        scores = rrf_merge(fts_order, vec_order)
        best: dict[str, Passage] = {}
        for cid, row in cand.items():
            p = Passage(
                chunk_id=cid, document_id=row["document_id"], path=row["path"], rel_path=row["rel_path"],
                title=row["title"], section=row["section"], text=row["text"], sha256=row["sha256"],
                family_key=row["family_key"], sensitivity=row["sensitivity"], group_name=row["group_name"],
                project=row["project"], score=scores.get(cid, 0.0),
                fts_rank=fts_order.index(cid) + 1 if cid in fts_order else None,
                vec_rank=vec_order.index(cid) + 1 if cid in vec_order else None,
                vec_similarity=vec_sim.get(cid), coverage=term_coverage(tokens, row["text"]), sibling=True,
            )
            if p.coverage < MIN_COVERAGE and (p.vec_similarity or 0) < s.rag_min_similarity:
                continue
            cur = best.get(p.document_id)
            if cur is None or p.score > cur.score:
                best[p.document_id] = p
        return list(best.values())


async def _embed_one(embedder: Embedder, query: str) -> list[float]:
    import asyncio

    return (await asyncio.to_thread(embedder.embed, [query]))[0]

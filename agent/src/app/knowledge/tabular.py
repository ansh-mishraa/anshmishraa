"""Spreadsheet-style questions over indexed CSV/XLSX files.

All arithmetic happens here in code (never in the LLM). Tables are the indexed documents with
kind='tabular'; rows are re-read from disk (cached by sha256) so numbers are exact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document
from app.errors import NotFoundError, ValidationAppError
from app.knowledge.boundary import path_is_allowed
from app.knowledge.catalog import allowed_sensitivities
from app.knowledge.loaders import load_document
from app.settings import get_settings

_NUM = re.compile(r"^[\s$€£]*(-?\d[\d,]*(?:\.\d+)?)\s*(%|k|m)?\s*$", re.IGNORECASE)
OPS = {"sum", "avg", "min", "max", "count"}
MAX_TABLES_IN_PROMPT = 20


@dataclass
class Table:
    document_id: str
    name: str  # rel_path
    columns: list[str]
    rows: list[dict[str, str]]
    sha: str = ""


_cache: dict[str, Table] = {}


def parse_number(raw: str) -> float | None:
    m = _NUM.match(raw or "")
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    suffix = (m.group(2) or "").lower()
    return value * {"k": 1e3, "m": 1e6}.get(suffix, 1.0)


def _resolve_column(table: Table, name: str) -> str:
    for c in table.columns:
        if c.lower() == str(name).lower():
            return c
    raise ValidationAppError(f"Unknown column '{name}'. Columns: {', '.join(table.columns)}")


def _filter(table: Table, where: dict[str, Any] | None) -> list[dict[str, str]]:
    rows = table.rows
    for col, want in (where or {}).items():
        c = _resolve_column(table, col)
        rows = [r for r in rows if r.get(c, "").strip().lower() == str(want).strip().lower()]
    return rows


def aggregate(
    table: Table, *, column: str, op: str, group_by: str | None = None, where: dict[str, Any] | None = None
) -> dict[str, Any]:
    op = op.lower()
    if op not in OPS:
        raise ValidationAppError(f"Unsupported op '{op}'. Use one of: {', '.join(sorted(OPS))}")
    col = _resolve_column(table, column)
    rows = _filter(table, where)

    def calc(rs: list[dict[str, str]]) -> float | int | None:
        if op == "count":
            return sum(1 for r in rs if r.get(col, "").strip() != "")
        nums = [n for n in (parse_number(r.get(col, "")) for r in rs) if n is not None]
        if not nums:
            return None
        return {"sum": sum(nums), "avg": sum(nums) / len(nums), "min": min(nums), "max": max(nums)}[op]

    if group_by:
        g = _resolve_column(table, group_by)
        groups: dict[str, list[dict[str, str]]] = {}
        for r in rows:
            groups.setdefault(r.get(g, "") or "(blank)", []).append(r)
        return {"table": table.name, "op": op, "column": col, "group_by": g, "rows_used": len(rows),
                "result": {k: calc(v) for k, v in sorted(groups.items())}}
    return {"table": table.name, "op": op, "column": col, "rows_used": len(rows), "result": calc(rows)}


def top_rows(
    table: Table, *, column: str, n: int = 5, descending: bool = True, where: dict[str, Any] | None = None
) -> dict[str, Any]:
    col = _resolve_column(table, column)
    scored = [(parse_number(r.get(col, "")), r) for r in _filter(table, where)]
    scored = [(v, r) for v, r in scored if v is not None]
    scored.sort(key=lambda x: x[0], reverse=descending)
    return {"table": table.name, "column": col, "rows": [r for _, r in scored[: max(1, min(n, 50))]]}


def describe(table: Table) -> dict[str, Any]:
    numeric = [c for c in table.columns if sum(parse_number(r.get(c, "")) is not None for r in table.rows) > len(table.rows) / 2]
    return {"table": table.name, "columns": table.columns, "numeric_columns": numeric,
            "row_count": len(table.rows), "sample": table.rows[:3]}


class TabularService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _docs(self) -> list[Document]:
        allowed = allowed_sensitivities(get_settings().rag_max_sensitivity)
        rows = await self.session.scalars(
            select(Document).where(
                Document.kind == "tabular", Document.status == "indexed", Document.sensitivity.in_(allowed)
            ).order_by(Document.rel_path)
        )
        return [d for d in rows if path_is_allowed(d.path)]

    async def list_tables(self) -> list[dict[str, str]]:
        return [{"name": d.rel_path, "title": d.title, "sensitivity": d.sensitivity} for d in await self._docs()]

    async def get_table(self, name: str) -> Table:
        needle = name.strip().lower()
        docs = await self._docs()
        match = [d for d in docs if d.rel_path.lower() == needle] or [d for d in docs if needle in d.rel_path.lower()]
        if not match:
            raise NotFoundError(f"No tabular document matches '{name}'")
        if len(match) > 1:
            raise ValidationAppError(
                "Table name is ambiguous; use one of: " + ", ".join(d.rel_path for d in match[:10])
            )
        doc = match[0]
        cached = _cache.get(doc.id)
        if cached is not None and cached.sha == doc.sha256:
            return cached
        loaded = load_document(Path(doc.path))
        table = Table(doc.id, doc.rel_path, loaded.columns, loaded.rows, doc.sha256)
        _cache[doc.id] = table
        return table

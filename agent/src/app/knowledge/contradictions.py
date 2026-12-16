"""Heuristic contradiction detection between versions/copies of the same document family.

Method (deliberately simple and explainable):
  1. Documents share a `family_key` (charter-v1/v2, policy-2025/2026, name / name-copy).
  2. Identical content (same sha256) is a *copy*, never a contradiction.
  3. For distinct versions, extract unit-bearing facts ("25 days", "$1,200", "15%", ISO dates)
     from the passages we retrieved for the question.
  4. For every unit both versions mention, if each side has a value the other lacks, report a
     conflict with the sentence that carries each value.
Limits: numeric/date facts only; paraphrased contradictions in prose are not detected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_UNIT_ALIASES = {
    "day": "day", "days": "day", "hour": "hour", "hours": "hour", "hrs": "hour",
    "week": "week", "weeks": "week", "month": "month", "months": "month",
    "year": "year", "years": "year", "%": "percent", "percent": "percent",
    "usd": "usd", "eur": "eur", "gbp": "gbp", "people": "people", "users": "users",
}
_FACT = re.compile(
    r"(?P<cur>[$€£])\s?(?P<money>\d[\d,]*(?:\.\d+)?)(?P<mk>[kKmM])?"
    r"|(?P<date>\b20\d{2}-\d{2}-\d{2}\b)"
    r"|(?P<num>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>%|percent\b|days?\b|hours?\b|hrs\b|weeks?\b|months?\b|years?\b|usd\b|eur\b|gbp\b|people\b|users\b)",
    re.IGNORECASE,
)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_CUR = {"$": "usd", "€": "eur", "£": "gbp"}


@dataclass
class Fact:
    unit: str
    value: str
    sentence: str


@dataclass
class DocText:
    """One document version's retrieved text."""

    doc_id: str
    label: str  # human label, e.g. rel_path
    sha256: str
    family: str
    text: str


@dataclass
class Conflict:
    family: str
    unit: str
    sides: list[dict] = field(default_factory=list)  # [{doc_id,label,values:{value:sentence}}]

    def describe(self) -> str:
        parts = []
        for s in self.sides:
            vals = ", ".join(sorted(s["values"]))
            parts.append(f"{s['label']}: {vals}")
        return f"'{self.unit}' differs across versions ({'; '.join(parts)})"

    def as_dict(self) -> dict:
        return {"family": self.family, "unit": self.unit, "sides": self.sides, "summary": self.describe()}


def _norm_value(raw: str) -> str:
    v = raw.replace(",", "")
    if "." in v:
        v = v.rstrip("0").rstrip(".")
    return v


def extract_facts(text: str) -> list[Fact]:
    facts: list[Fact] = []
    for sentence in _SENT_SPLIT.split(text):
        s = sentence.strip()
        if not s:
            continue
        for m in _FACT.finditer(s):
            if m.group("money"):
                val = _norm_value(m.group("money")) + (m.group("mk") or "").lower()
                facts.append(Fact(_CUR[m.group("cur")], val, s[:300]))
            elif m.group("date"):
                facts.append(Fact("date", m.group("date"), s[:300]))
            else:
                unit = _UNIT_ALIASES.get(m.group("unit").lower(), m.group("unit").lower())
                facts.append(Fact(unit, _norm_value(m.group("num")), s[:300]))
    return facts


def _by_unit(facts: list[Fact]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for f in facts:
        out.setdefault(f.unit, {}).setdefault(f.value, f.sentence)
    return out


def find_conflicts(docs: list[DocText]) -> list[Conflict]:
    """Compare distinct versions within each family. Copies (same sha256) are collapsed first."""
    by_family: dict[str, dict[str, DocText]] = {}
    for d in docs:
        by_family.setdefault(d.family, {}).setdefault(d.sha256, d)  # one representative per content

    conflicts: list[Conflict] = []
    for family, versions in by_family.items():
        if len(versions) < 2:
            continue
        reps = list(versions.values())
        units = [_by_unit(extract_facts(r.text)) for r in reps]
        shared = set.intersection(*(set(u) for u in units)) if units else set()
        for unit in sorted(shared):
            value_sets = [set(u[unit]) for u in units]
            if len({frozenset(v) for v in value_sets}) == 1:
                continue
            # every side must hold a value that the other sides lack => true disagreement
            differs = all(vs - set.union(*(o for j, o in enumerate(value_sets) if j != i)) for i, vs in enumerate(value_sets))
            if not differs:
                continue
            others_union = [set.union(*(o for j, o in enumerate(value_sets) if j != i)) for i in range(len(reps))]
            sides = []
            for i, (rep, u) in enumerate(zip(reps, units, strict=True)):
                unique = value_sets[i] - others_union[i]
                sides.append({"doc_id": rep.doc_id, "label": rep.label, "values": {v: u[unit][v] for v in sorted(unique)}})
            conflicts.append(Conflict(family=family, unit=unit, sides=sides))
    return conflicts

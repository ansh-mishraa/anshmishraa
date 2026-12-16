"""M6 logic tests that need no database, network or model download."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from app.errors import ValidationAppError
from app.knowledge.boundary import (
    KnowledgeBoundaryError,
    is_denied,
    path_is_allowed,
    resolve_root,
)
from app.knowledge.catalog import (
    Catalog,
    CatalogEntry,
    allowed_sensitivities,
    family_key,
    load_catalog,
    sensitivity_rank,
)
from app.knowledge.chunking import chunk_text
from app.knowledge.contradictions import DocText, extract_facts, find_conflicts
from app.knowledge.embeddings import HashEmbedder, to_pg_vector
from app.knowledge.loaders import LoaderError, UnsupportedFormat, load_document
from app.knowledge.quality import grade
from app.knowledge.retrieval import (
    RetrievalResult,
    build_or_tsquery,
    content_tokens,
    rrf_merge,
    term_coverage,
)
from app.knowledge.tabular import Table, aggregate, parse_number, top_rows
from app.settings import get_settings, get_settings_manager


def _set_roots(*roots: Path) -> None:
    manager = get_settings_manager()
    manager._settings = manager.settings.model_copy(
        update={"workspace_roots": ";".join(str(r) for r in roots)}
    )


# -- chunking / embeddings -------------------------------------------------


def test_chunking_tracks_sections() -> None:
    text = "# Leave\n\nAnnual leave is 25 days.\n\n# Travel\n\nBook flights early."
    chunks = chunk_text(text, size=40, overlap=5)
    assert {c.section for c in chunks} == {"Leave", "Travel"}
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))


def test_chunking_splits_long_blocks_with_overlap() -> None:
    body = " ".join(f"word{i}." for i in range(400))
    chunks = chunk_text(body, size=300, overlap=50)
    assert len(chunks) > 3
    assert all(len(c.text) <= 320 for c in chunks)


def test_hash_embedder_is_deterministic_and_normalised() -> None:
    emb = HashEmbedder()
    a1, a2 = emb.embed(["annual leave policy"] * 2)
    assert a1 == a2
    assert len(a1) == 384
    assert math.isclose(sum(x * x for x in a1), 1.0, rel_tol=1e-6)

    def cos(u, v):
        return sum(x * y for x, y in zip(u, v))

    near = emb.embed(["annual leave days policy"])[0]
    far = emb.embed(["quarterly sales revenue chart"])[0]
    assert cos(a1, near) > cos(a1, far)
    assert to_pg_vector([0.5, -1.0]).startswith("[0.5,-1")


# -- catalog / families ----------------------------------------------------


def test_sensitivity_levels() -> None:
    assert sensitivity_rank("Public") < sensitivity_rank("Restricted")
    assert allowed_sensitivities("Internal") == ["Public", "Internal"]
    assert sensitivity_rank("weird-label") == sensitivity_rank("Restricted")  # fail closed


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("work/alpha/alpha-project-charter-v1.docx", "work/alpha/alpha-project-charter-v2.docx", True),
        ("work/hr/lumora-leave-policy-2025.pdf", "work/hr/lumora-leave-policy-2026.pdf", True),
        ("work/alpha/alpha-risk-register.csv", "work/alpha/alpha-risk-register-copy.csv", True),
        ("work/alpha/alpha-status-report-2026-02.pdf", "work/alpha/alpha-status-report-2026-02-copy.pdf", True),
        ("work/alpha/alpha-risk-register.csv", "work/beacon/alpha-risk-register.csv", False),
        ("work/alpha/alpha-meeting-notes-2026-02-18.md", "work/alpha/alpha-budget-tracker.xlsx", False),
    ],
)
def test_family_key(a: str, b: str, same: bool) -> None:
    assert (family_key(a) == family_key(b)) is same


def test_catalog_lookup_relative_to_documents(tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents-catalog.json").write_text(
        '{"documents":[{"path":"work/hr/pay.pdf","group":"Work","project":"General",'
        '"category":"HR","sensitivity":"Restricted"}]}',
        encoding="utf-8",
    )
    cat = load_catalog(tmp_path / "documents")  # found one level up, as in the seed tree
    assert cat.lookup("work/hr/pay.pdf").sensitivity == "Restricted"
    assert cat.lookup("documents/work/hr/pay.pdf").group == "Work"  # root one level higher
    assert cat.lookup("work/hr/other.pdf") is None
    assert isinstance(Catalog({"x": CatalogEntry(None, None, None, "Public")}), Catalog)


# -- boundary --------------------------------------------------------------


def test_boundary_allowlist_and_denied_dirs(tmp_path: Path) -> None:
    root = tmp_path / "files"
    (root / "research").mkdir(parents=True)
    (root / "accountant").mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _set_roots(root)

    assert resolve_root(root / "research") == (root / "research").resolve()
    with pytest.raises(KnowledgeBoundaryError):
        resolve_root(outside)
    with pytest.raises(KnowledgeBoundaryError):
        resolve_root(root / ".." / "elsewhere")  # traversal is resolved first

    assert is_denied(root / "accountant" / "tax.md", root)
    assert not is_denied(root / "research" / "notes.md", root)
    assert path_is_allowed(root / "research" / "notes.md")
    assert not path_is_allowed(root / "accountant" / "tax.md")
    assert not path_is_allowed(outside / "x.md")


def test_within_narrows_but_never_widens(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    _set_roots(root)
    assert path_is_allowed(root / "a" / "x.md", within=[root / "a"])
    assert not path_is_allowed(root / "b" / "x.md", within=[root / "a"])  # narrowed
    assert not path_is_allowed(outside / "x.md", within=[outside])  # cannot widen past workspace


def test_boundary_requires_configured_roots() -> None:
    _set_roots()
    with pytest.raises(KnowledgeBoundaryError):
        resolve_root(".")


def test_explicitly_allowlisted_denied_name_is_allowed(tmp_path: Path) -> None:
    """If the user explicitly allowlists 'accountant' as a root, only *nested* names are denied."""
    root = tmp_path / "accountant"
    root.mkdir()
    _set_roots(root)
    assert path_is_allowed(root / "tax.md")


def test_discovery_skips_denied_hidden_and_catalog(tmp_path: Path) -> None:
    from app.knowledge.indexer import discover_files

    root = tmp_path / "kb"
    for d in ("a", "accountant", "Journal", ".git", "workspace-old/deep"):
        (root / d).mkdir(parents=True)
    (root / "a" / "ok.md").write_text("x", encoding="utf-8")
    (root / "a" / "photo.png").write_bytes(b"\x89PNG")
    (root / "accountant" / "tax.md").write_text("x", encoding="utf-8")
    (root / "Journal" / "day.md").write_text("x", encoding="utf-8")  # case-insensitive deny
    (root / ".git" / "cfg.md").write_text("x", encoding="utf-8")
    (root / "workspace-old" / "deep" / "old.md").write_text("x", encoding="utf-8")
    (root / "documents-catalog.json").write_text("{}", encoding="utf-8")

    files, unsupported = discover_files(root)
    assert [f.name for f in files] == ["ok.md"]
    assert [f.name for f in unsupported] == ["photo.png"]


# -- loaders ---------------------------------------------------------------


def test_loaders_text_html_json_csv(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# Title\n\nbody", encoding="utf-8")
    (tmp_path / "b.html").write_text(
        "<html><script>evil()</script><h1>Head</h1><p>Para one</p></html>", encoding="utf-8"
    )
    (tmp_path / "c.json").write_text('{"k": [1, 2]}', encoding="utf-8")
    (tmp_path / "d.csv").write_text("name,amount\nAlpha,10\nBeta,20\n", encoding="utf-8")

    assert "body" in load_document(tmp_path / "a.md").text
    html = load_document(tmp_path / "b.html").text
    assert "Para one" in html and "evil" not in html
    assert '"k"' in load_document(tmp_path / "c.json").text
    csv_doc = load_document(tmp_path / "d.csv")
    assert csv_doc.kind == "tabular" and csv_doc.columns == ["name", "amount"] and len(csv_doc.rows) == 2


def test_loaders_office_formats(tmp_path: Path) -> None:
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    d = Document()
    d.add_heading("Charter", 1)
    d.add_paragraph("Budget is 100 usd.")
    d.save(tmp_path / "x.docx")

    wb = Workbook()
    ws = wb.active
    ws.append(["item", "cost"])
    ws.append(["a", 5])
    wb.save(tmp_path / "y.xlsx")

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Architecture"
    prs.save(tmp_path / "z.pptx")

    assert "# Charter" in load_document(tmp_path / "x.docx").text
    xl = load_document(tmp_path / "y.xlsx")
    assert xl.kind == "tabular" and xl.rows[0]["cost"] == "5"
    assert "Architecture" in load_document(tmp_path / "z.pptx").text


@pytest.mark.parametrize("name", ["broken.pdf", "broken.docx", "broken.xlsx", "broken.pptx"])
def test_damaged_files_raise_loader_error(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_bytes(b"\x00not really an office file\xff" * 10)
    with pytest.raises(LoaderError):
        load_document(tmp_path / name)


def test_unsupported_extension(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01")
    with pytest.raises(UnsupportedFormat):
        load_document(tmp_path / "blob.bin")


# -- retrieval maths -------------------------------------------------------


def test_query_tokens_and_tsquery() -> None:
    tokens = content_tokens("What is the annual leave policy for 2026?")
    assert tokens == ["annual", "leave", "policy", "2026"]
    assert build_or_tsquery(tokens) == "annual | leave | policy | 2026"
    assert content_tokens("what is the") == []


def test_term_coverage() -> None:
    assert term_coverage(["annual", "leave"], "Annual leave is 25 days") == 1.0
    assert term_coverage(["annual", "leave"], "Quarterly revenue") == 0.0
    assert term_coverage(["policies"], "policy document") == 1.0  # prefix tolerance


def test_rrf_prefers_agreement() -> None:
    scores = rrf_merge(["a", "b", "c"], ["c", "a", "d"])
    ranked = sorted(scores, key=scores.get, reverse=True)
    assert ranked[:2] == ["a", "c"]  # in both lists beats single-list hits
    assert scores["b"] < scores["a"] and scores["d"] < scores["c"]


# -- contradictions --------------------------------------------------------


def _doc(i: str, label: str, sha: str, text: str, family: str = "hr/leave-policy") -> DocText:
    return DocText(i, label, sha, family, text)


def test_extract_facts() -> None:
    facts = {(f.unit, f.value) for f in extract_facts("Leave is 25 days. Budget $1,200. Due 2026-03-01. Margin 15%.")}
    assert {("day", "25"), ("usd", "1200"), ("date", "2026-03-01"), ("percent", "15")} <= facts


def test_conflict_between_versions_is_surfaced() -> None:
    conflicts = find_conflicts(
        [
            _doc("1", "hr/leave-policy-2025.pdf", "h1", "Employees get 20 days of annual leave."),
            _doc("2", "hr/leave-policy-2026.pdf", "h2", "Employees get 25 days of annual leave."),
        ]
    )
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c.unit == "day"
    assert {tuple(s["values"]) for s in c.sides} == {("20",), ("25",)}
    assert "leave-policy-2025" in c.describe() and "leave-policy-2026" in c.describe()


def test_copies_do_not_conflict() -> None:
    same = "Employees get 20 days of annual leave."
    assert find_conflicts([_doc("1", "a.pdf", "h", same), _doc("2", "a-copy.pdf", "h", same)]) == []


def test_extra_detail_is_not_a_conflict() -> None:
    older = "Leave is 20 days."
    newer = "Leave is 20 days. Sick leave is 10 days."
    assert find_conflicts([_doc("1", "v1", "h1", older), _doc("2", "v2", "h2", newer)]) == []


def test_different_families_never_compared() -> None:
    assert (
        find_conflicts(
            [_doc("1", "a", "h1", "Budget 10 days.", "fam/a"), _doc("2", "b", "h2", "Budget 20 days.", "fam/b")]
        )
        == []
    )


# -- tabular ---------------------------------------------------------------


def _table() -> Table:
    rows = [
        {"region": "North", "sales": "$1,200", "status": "open"},
        {"region": "North", "sales": "800", "status": "closed"},
        {"region": "South", "sales": "2.5k", "status": "open"},
        {"region": "South", "sales": "n/a", "status": "open"},
    ]
    return Table("id", "sales.csv", ["region", "sales", "status"], rows)


def test_parse_number() -> None:
    assert parse_number("$1,200") == 1200
    assert parse_number("2.5k") == 2500
    assert parse_number("15%") == 15
    assert parse_number("n/a") is None


def test_aggregate_exact_numbers() -> None:
    t = _table()
    assert aggregate(t, column="sales", op="sum")["result"] == 4500
    assert aggregate(t, column="Sales", op="count", where={"status": "open"})["result"] == 3
    grouped = aggregate(t, column="sales", op="sum", group_by="region")["result"]
    assert grouped == {"North": 2000, "South": 2500}
    assert aggregate(t, column="sales", op="avg", where={"region": "north"})["result"] == 1000


def test_aggregate_rejects_bad_input() -> None:
    with pytest.raises(ValidationAppError):
        aggregate(_table(), column="nope", op="sum")
    with pytest.raises(ValidationAppError):
        aggregate(_table(), column="sales", op="median")


def test_top_rows() -> None:
    top = top_rows(_table(), column="sales", n=2)["rows"]
    assert [r["region"] for r in top] == ["South", "North"] and top[0]["sales"] == "2.5k"


# -- quality grading -------------------------------------------------------


def test_quality_grading() -> None:
    empty = RetrievalResult("q", [], no_answer=True, reason="no_candidates")
    assert grade({"id": "u", "kind": "unknown"}, empty).passed
    assert not grade({"id": "a", "kind": "answerable", "expect_any": ["25 days"]}, empty).passed
    assert not grade({"id": "c", "kind": "contradiction"}, empty).passed


def test_default_settings_are_sane() -> None:
    s = get_settings()
    assert s.rag_chunk_overlap < s.rag_chunk_chars
    assert s.rag_max_sensitivity in {"Public", "Internal", "Confidential", "Restricted"}

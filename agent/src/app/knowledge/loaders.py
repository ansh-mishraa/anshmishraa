"""File loaders. Every loader either returns text or raises LoaderError (never crashes the index)."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

from app.errors import AppError


class LoaderError(AppError):
    """File is damaged or unreadable."""


class UnsupportedFormat(AppError):
    """No loader for this extension (not an error; the file is just skipped)."""


@dataclass
class LoadedDocument:
    text: str
    kind: str = "text"  # text | tabular
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, str]] = field(default_factory=list)


TEXT_EXT = {".md", ".markdown", ".txt", ".log", ".rst"}
HTML_EXT = {".html", ".htm"}
TABULAR_EXT = {".csv", ".tsv", ".xlsx", ".xlsm"}
SUPPORTED = TEXT_EXT | HTML_EXT | TABULAR_EXT | {".json", ".pdf", ".docx", ".pptx"}

MAX_ROWS_FOR_TEXT = 5000


def _read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise LoaderError(f"Cannot decode {path.name}")


def _table_to_text(columns: list[str], rows: list[dict[str, str]]) -> str:
    """One line per row, 'col: value' pairs, so keyword + vector search can hit individual rows."""
    header = "Columns: " + ", ".join(columns)
    lines = [
        "; ".join(f"{c}: {row.get(c, '')}" for c in columns if row.get(c, "") != "")
        for row in rows[:MAX_ROWS_FOR_TEXT]
    ]
    lines = [ln for ln in lines if ln]
    return header + ("\n\n" + "\n".join(lines) if lines else "")


def _load_csv(path: Path, delimiter: str) -> LoadedDocument:
    text = _read_text_file(path)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    columns = [c.strip() for c in (reader.fieldnames or []) if c is not None]
    if not columns:
        raise LoaderError(f"{path.name}: no header row")
    rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k is not None} for r in reader]
    return LoadedDocument(_table_to_text(columns, rows), "tabular", columns, rows)


def _load_xlsx(path: Path) -> LoadedDocument:
    try:
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise LoaderError(f"{path.name}: unreadable workbook ({type(exc).__name__})") from None
    columns: list[str] = []
    rows: list[dict[str, str]] = []
    parts: list[str] = []
    for ws in wb.worksheets:
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        if not header:
            continue
        cols = [str(c).strip() if c is not None else f"col{i+1}" for i, c in enumerate(header)]
        sheet_rows = []
        for r in it:
            if r is None or all(v is None for v in r):
                continue
            sheet_rows.append({cols[i]: ("" if v is None else str(v)) for i, v in enumerate(r) if i < len(cols)})
        parts.append(f"Sheet: {ws.title}\n" + _table_to_text(cols, sheet_rows))
        if not columns:
            columns = cols
        rows.extend(sheet_rows)
    if not parts:
        raise LoaderError(f"{path.name}: empty workbook")
    return LoadedDocument("\n\n".join(parts), "tabular", columns, rows)


def _load_pdf(path: Path) -> LoadedDocument:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception as exc:  # noqa: BLE001
        raise LoaderError(f"{path.name}: unreadable PDF ({type(exc).__name__})") from None
    text = "\n\n".join(f"[page {i+1}]\n{t}" for i, t in enumerate(pages) if t.strip())
    return LoadedDocument(text)


def _load_docx(path: Path) -> LoadedDocument:
    try:
        from docx import Document

        doc = Document(str(path))
    except Exception as exc:  # noqa: BLE001
        raise LoaderError(f"{path.name}: unreadable DOCX ({type(exc).__name__})") from None
    out: list[str] = []
    for p in doc.paragraphs:
        if not p.text.strip():
            continue
        style = (p.style.name or "") if p.style is not None else ""
        if style.startswith("Heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            out.append(f"{'#' * int(level)} {p.text.strip()}")
        else:
            out.append(p.text.strip())
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                out.append(" | ".join(cells))
    return LoadedDocument("\n\n".join(out))


def _load_pptx(path: Path) -> LoadedDocument:
    try:
        from pptx import Presentation

        prs = Presentation(str(path))
    except Exception as exc:  # noqa: BLE001
        raise LoaderError(f"{path.name}: unreadable PPTX ({type(exc).__name__})") from None
    out: list[str] = []
    for i, slide in enumerate(prs.slides, 1):
        texts = [sh.text_frame.text.strip() for sh in slide.shapes if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip()]
        if texts:
            out.append(f"# Slide {i}\n\n" + "\n".join(texts))
    return LoadedDocument("\n\n".join(out))


def _load_html(path: Path) -> LoadedDocument:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(_read_text_file(path), "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    out: list[str] = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "td", "th", "pre"]):
        t = el.get_text(" ", strip=True)
        if not t:
            continue
        out.append(f"{'#' * int(el.name[1])} {t}" if el.name.startswith("h") and len(el.name) == 2 else t)
    return LoadedDocument("\n\n".join(out))


def _load_json(path: Path) -> LoadedDocument:
    try:
        data = json.loads(_read_text_file(path))
    except json.JSONDecodeError as exc:
        raise LoaderError(f"{path.name}: invalid JSON ({exc.msg})") from None
    return LoadedDocument(json.dumps(data, indent=2, ensure_ascii=False))


def load_document(path: Path) -> LoadedDocument:
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise UnsupportedFormat(f"Unsupported format: {ext or '(none)'}")
    if ext in TEXT_EXT:
        return LoadedDocument(_read_text_file(path))
    if ext in HTML_EXT:
        return _load_html(path)
    if ext == ".json":
        return _load_json(path)
    if ext == ".csv":
        return _load_csv(path, ",")
    if ext == ".tsv":
        return _load_csv(path, "\t")
    if ext in {".xlsx", ".xlsm"}:
        return _load_xlsx(path)
    if ext == ".pdf":
        return _load_pdf(path)
    if ext == ".docx":
        return _load_docx(path)
    return _load_pptx(path)

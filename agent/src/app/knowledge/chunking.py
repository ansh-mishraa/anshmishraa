from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


@dataclass
class TextChunk:
    ordinal: int
    section: str
    text: str


def _split_long(text: str, size: int, overlap: int) -> list[str]:
    """Split one oversized block on sentence/space boundaries with overlap."""
    if len(text) <= size:
        return [text]
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind(". "), window.rfind("\n"), window.rfind(" "))
            if cut > size // 2:
                end = start + cut + 1
        pieces.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [p for p in pieces if p]


def chunk_text(text: str, *, size: int = 1200, overlap: int = 150) -> list[TextChunk]:
    """Paragraph-aware chunking that tracks the current markdown heading as `section`."""
    chunks: list[TextChunk] = []
    section = ""
    buf: list[str] = []
    buf_len = 0
    buf_section = ""

    def flush() -> None:
        nonlocal buf, buf_len
        if not buf:
            return
        body = "\n\n".join(buf).strip()
        for piece in _split_long(body, size, overlap):
            chunks.append(TextChunk(len(chunks), buf_section, piece))
        buf, buf_len = [], 0

    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        m = _HEADING.match(para.splitlines()[0])
        if m:
            flush()
            section = m.group(2)
        if not buf:
            buf_section = section
        if buf_len + len(para) > size and buf:
            flush()
            buf_section = section
        buf.append(para)
        buf_len += len(para)
    flush()
    return chunks

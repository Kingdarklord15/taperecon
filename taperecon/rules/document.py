"""Prospectus text, page anchors and chunks.

The 424B5 is one HTML file. Page breaks appear in the text as '<page number> Table of Contents'
(the printed page number followed by the running link back to the table of contents), so the
page of any character offset can be recovered. Chunks are built from block-level elements,
packed up to ~``max_chars`` and never split mid-paragraph, each carrying its page and the most
recent heading-like line as a section anchor.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from pathlib import Path

from lxml import html

_PAGE_MARK = re.compile(r"(\d{1,3}) Table of Contents")
_BLOCK_TAGS = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    page: int | None
    section: str
    text: str
    start: int  # offset in Document.text


@dataclass
class Document:
    path: Path
    text: str  # whitespace-normalized full text
    page_starts: list[tuple[int, int]]  # (offset where page begins, page number)
    blocks: list[tuple[int, str]]  # (offset, block text)

    def page_at(self, offset: int) -> int | None:
        if not self.page_starts:
            return None
        i = bisect.bisect_right([o for o, _ in self.page_starts], offset) - 1
        return self.page_starts[i][1] if i >= 0 else None


def _norm(s: str) -> str:
    return " ".join(s.split())


def load_document(path: Path) -> Document:
    root = html.fromstring(path.read_bytes())
    blocks_raw: list[str] = []
    for el in root.iter():
        if not isinstance(el.tag, str) or el.tag not in _BLOCK_TAGS:
            continue
        # only leaf-ish blocks: skip containers whose children are blocks themselves
        if any(isinstance(c.tag, str) and c.tag in _BLOCK_TAGS for c in el):
            continue
        t = _norm("".join(str(x) for x in el.itertext()))
        if t:
            blocks_raw.append(t)
    text = ""
    blocks: list[tuple[int, str]] = []
    for b in blocks_raw:
        blocks.append((len(text), b))
        text += b + " "
    text = text.rstrip()
    # A mark "N Table of Contents" ends page N, so page N+1 starts after it.
    page_starts = [(0, 1)] + [(m.end(), int(m.group(1)) + 1) for m in _PAGE_MARK.finditer(text)]
    return Document(path=path, text=text, page_starts=page_starts, blocks=blocks)


def _is_heading(block: str) -> bool:
    words = block.split()
    return (
        1 <= len(words) <= 9
        and block[:1].isupper()
        and not block.endswith(".")
        and not block[:1].isdigit()
        and "Table of Contents" not in block
    )


def chunk_document(doc: Document, max_chars: int = 1200) -> list[Chunk]:
    chunks: list[Chunk] = []
    section = ""
    buf: list[str] = []
    buf_start = 0
    buf_section = ""

    def flush() -> None:
        if buf:
            t = " ".join(buf)
            chunks.append(
                Chunk(f"c{len(chunks):04d}", doc.page_at(buf_start), buf_section, t, buf_start)
            )
            buf.clear()

    for off, b in doc.blocks:
        if _PAGE_MARK.fullmatch(b) or b == "Table of Contents":
            continue
        if _is_heading(b):
            flush()
            section = b
            continue
        if not buf:
            buf_start, buf_section = off, section
        if sum(len(x) for x in buf) + len(b) > max_chars and buf:
            flush()
            buf_start, buf_section = off, section
        buf.append(b)
    flush()
    return chunks

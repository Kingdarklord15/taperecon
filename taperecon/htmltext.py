"""Text of an HTML element, identical on every operating system."""

from __future__ import annotations

from typing import Any

# SEC filings often write curly quotes as &#147; and &#148;, the old Windows-1252 numbers. New
# versions of libxml2 turn them into “ and ”. Older ones, such as the copy inside lxml's Windows
# package, return invisible control characters instead, so a quote isn't found in the document.
_WINDOWS_1252 = {
    code: bytes([code]).decode("cp1252")
    for code in range(0x80, 0xA0)
    if code not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)  # not defined in Windows-1252
}


def element_text(element: Any) -> str:
    """All text inside ``element``, with every run of whitespace reduced to one space."""
    text = "".join(str(t) for t in element.itertext())
    return " ".join(text.translate(_WINDOWS_1252).split())

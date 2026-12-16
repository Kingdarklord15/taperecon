"""Text files must be read and written as UTF-8 explicitly.

Without ``encoding=``, Python uses the operating system's default. On Windows that is cp1252,
which can't read the curly quotes in the gold rules and can't write "Σ" or "✅" into a report.
The code then works on Linux and in CI but crashes on a Windows laptop.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _missing_encoding(source: str) -> list[int]:
    """Line numbers of text-mode file calls that don't say which encoding they use."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr in ("read_text", "write_text"):
            text_mode = True
        elif node.func.attr == "open" and node.args and isinstance(node.args[0], ast.Constant):
            mode = str(node.args[0].value)
            text_mode = mode in ("r", "w", "a", "r+", "w+", "a+")
        else:
            text_mode = False
        if text_mode and not any(k.arg == "encoding" for k in node.keywords):
            lines.append(node.lineno)
    return lines


def test_detector_finds_a_missing_encoding() -> None:
    assert _missing_encoding("p.read_text()\np.read_text(encoding='utf-8')\np.open('rb')") == [1]


def test_every_text_file_call_names_its_encoding() -> None:
    problems = [
        f"{path.relative_to(ROOT)}:{line}"
        for folder in ("taperecon", "scripts", "tests", "migrations")
        for path in sorted((ROOT / folder).rglob("*.py"))
        for line in _missing_encoding(path.read_text(encoding="utf-8"))
    ]
    assert problems == [], "add encoding='utf-8' to these calls"

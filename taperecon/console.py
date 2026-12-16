"""Printing that works on every operating system."""

from __future__ import annotations

import io
import sys


def use_utf8_output() -> None:
    """Let ``print`` write symbols such as "Σ" and "≥" wherever the output goes.

    A Windows console already copes, but output sent to a file or another program
    (``python script.py > out.txt``) uses cp1252 and crashes on those symbols.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")

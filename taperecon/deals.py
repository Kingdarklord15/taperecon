"""Registry of deals this project knows about. One entry per trust."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Deal:
    slug: str  # folder name under data/sample and data/processed
    name: str
    cik: str  # 10-digit issuing-entity CIK


DEALS: dict[str, Deal] = {
    "carmax-2025-2": Deal("carmax-2025-2", "CarMax Auto Owner Trust 2025-2", "0002063979"),
}


def get_deal(slug: str) -> Deal:
    try:
        return DEALS[slug]
    except KeyError:
        raise KeyError(f"unknown deal {slug!r}; known: {sorted(DEALS)}") from None

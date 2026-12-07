"""Registry of deals this project knows about. One entry per trust."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Deal:
    slug: str  # folder name under data/sample and data/processed
    name: str
    cik: str  # 10-digit issuing-entity CIK
    cutoff_date: date | None = None
    # Filings to ignore, e.g. the alternative pool that was *not* sold to the trust when the
    # depositor filed two cutoff-date pools (see docs/data_dictionary.md F8).
    excluded_accessions: tuple[str, ...] = ()


DEALS: dict[str, Deal] = {
    "carmax-2025-2": Deal(
        "carmax-2025-2",
        "CarMax Auto Owner Trust 2025-2",
        "0002063979",
        cutoff_date=date(2025, 3, 31),
        # 'small pool' cutoff tape (65,118 loans); the 'large pool' (0001259380-25-000017,
        # 79,102 loans, $1,410,579,421.74 = certificate line 7) is the one sold to the trust.
        excluded_accessions=("0001259380-25-000015",),
    ),
}


def get_deal(slug: str) -> Deal:
    try:
        return DEALS[slug]
    except KeyError:
        raise KeyError(f"unknown deal {slug!r}; known: {sorted(DEALS)}") from None

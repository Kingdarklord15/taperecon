"""Reference solution — RateLimiter (M0). Copied verbatim from taperecon/ingest/edgar.py.

Exercise: delete the body in the package, make
tests/unit/test_edgar.py::TestRateLimiter pass, then diff against this file.
"""

from __future__ import annotations

import time
from collections.abc import Callable


class RateLimiter:
    """Enforce a minimum spacing between consecutive calls.

    TODO(keshav): exercise — see docs/notes/M0.md. Reference implementation in place;
    re-implement against tests/unit/test_edgar.py::TestRateLimiter.

    ``wait()`` blocks (via the injected ``sleep``) until at least ``1 / max_rps`` seconds
    have passed since the previous ``wait()`` returned. The first call never sleeps.
    ``clock`` and ``sleep`` are injectable so tests run instantly with a fake clock.
    """

    def __init__(
        self,
        max_rps: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_rps <= 0:
            raise ValueError("max_rps must be positive")
        self.min_interval = 1.0 / max_rps
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last is not None:
            remaining = self.min_interval - (now - self._last)
            if remaining > 0:
                self._sleep(remaining)
                now = self._clock()
        self._last = now

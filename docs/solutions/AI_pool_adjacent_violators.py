"""Reference solution for taperecon.ingest.calibrate.pool_adjacent_violators (TODO(keshav))."""

from collections.abc import Sequence


def pool_adjacent_violators(ys: Sequence[float], ws: Sequence[float] | None = None) -> list[float]:
    w = list(ws) if ws is not None else [1.0] * len(ys)
    if len(w) != len(ys):
        raise ValueError("ys and ws must have the same length")
    blocks: list[list[float]] = []  # [mean, weight, size]
    for y, wi in zip(ys, w, strict=True):
        blocks.append([float(y), float(wi), 1.0])
        # Merge backwards while the newest block breaks monotonicity. One merge can expose a
        # new violation with the block before it, hence the loop.
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            m2, w2, n2 = blocks.pop()
            m1, w1, n1 = blocks.pop()
            blocks.append([(m1 * w1 + m2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    out: list[float] = []
    for m, _, n in blocks:
        out += [m] * int(n)
    return out

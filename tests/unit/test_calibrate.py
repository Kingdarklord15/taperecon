"""Hand-computed tests for isotonic calibration."""

import pytest

from taperecon.ingest.calibrate import IsotonicCalibrator, pool_adjacent_violators


def test_pav_already_monotone_is_unchanged() -> None:
    assert pool_adjacent_violators([0, 0.5, 1]) == [0, 0.5, 1]


def test_pav_merges_violators() -> None:
    # 1, 0 violate -> both become 0.5; then 0.5 <= 1 is fine
    assert pool_adjacent_violators([1, 0, 1]) == [0.5, 0.5, 1]
    # 3, 1, 2: merge 3,1 -> 2,2; then 2 <= 2 ok -> [2, 2, 2]
    assert pool_adjacent_violators([3, 1, 2]) == [2, 2, 2]


def test_pav_respects_weights() -> None:
    # weighted mean of 1 (w=3) and 0 (w=1) = 0.75
    assert pool_adjacent_violators([1, 0], [3, 1]) == [0.75, 0.75]


def test_pav_length_mismatch() -> None:
    with pytest.raises(ValueError):
        pool_adjacent_violators([1, 0], [1])


def test_isotonic_calibrator_fit_and_predict() -> None:
    # scores 0.2 (wrong), 0.5 (right), 0.5 (wrong), 0.9 (right)
    # unique scores: 0.2 -> 0, 0.5 -> 0.5 (w=2), 0.9 -> 1; already monotone
    cal = IsotonicCalibrator.fit([0.5, 0.2, 0.9, 0.5], [True, False, True, False])
    assert cal.xs == [0.2, 0.5, 0.9] and cal.ps == [0, 0.5, 1]
    assert cal.predict(0.1) == 0 and cal.predict(0.6) == 0.5 and cal.predict(1.0) == 1

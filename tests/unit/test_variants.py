"""Hand-computed tests for the investigator's alternative metric definitions."""

from decimal import Decimal

import pandas as pd

from taperecon.recon.tools import METRIC_VARIANTS

END = "reportingPeriodActualEndBalanceAmount"


def _df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            END: [Decimal("100"), Decimal("300"), Decimal("0")],
            "remainingTermToMaturityNumber": [10, 20, 5],
            "gracePeriodNumber": [1, 0, 0],
            "paymentExtendedNumber": [0, 2, None],
        }
    )


def test_wa_remaining_term_payments() -> None:
    # ((10-1+1)*100 + (20-0+1)*300 + (5+1)*0) / 400 = (1000 + 6300) / 400 = 18.25
    _, fn = METRIC_VARIANTS["wa_remaining_term_payments"]
    assert fn(_df()) == Decimal("18.25")


def test_extended_balance_end() -> None:
    # only loan 2 has paymentExtendedNumber > 0 -> its end balance, 300
    _, fn = METRIC_VARIANTS["extended_balance_end"]
    assert fn(_df()) == Decimal("300")

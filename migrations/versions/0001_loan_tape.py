"""loan_tape: one row per loan per reporting period (Schedule AL fields + provenance)

Columns mirror taperecon.schema.loan / autoloan_fields.json (generated from the SEC XSD).
tests/unit/test_store.py checks this migration stays in sync with the schema.

Revision ID: 0001
Revises:
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "loan_tape",
        sa.Column("deal", sa.Text(), nullable=False),
        sa.Column("period", sa.Date(), nullable=False),
        sa.Column("source_file", sa.Text(), nullable=False),
        sa.Column("source_row", sa.BigInteger(), nullable=False),
        sa.Column("assetTypeNumber", sa.Text(), nullable=True),
        sa.Column("assetNumber", sa.Text(), nullable=False),
        sa.Column("reportingPeriodBeginningDate", sa.Date(), nullable=True),
        sa.Column("reportingPeriodEndingDate", sa.Date(), nullable=True),
        sa.Column("originatorName", sa.Text(), nullable=True),
        sa.Column("originationDate", sa.Date(), nullable=True),
        sa.Column("originalLoanAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("originalLoanTerm", sa.BigInteger(), nullable=True),
        sa.Column("loanMaturityDate", sa.Date(), nullable=True),
        sa.Column("originalInterestRatePercentage", sa.Numeric(20, 8), nullable=True),
        sa.Column("interestCalculationTypeCode", sa.Text(), nullable=True),
        sa.Column("originalInterestRateTypeCode", sa.Text(), nullable=True),
        sa.Column("originalInterestOnlyTermNumber", sa.BigInteger(), nullable=True),
        sa.Column("originalFirstPaymentDate", sa.Date(), nullable=True),
        sa.Column("underwritingIndicator", sa.Boolean(), nullable=True),
        sa.Column("gracePeriodNumber", sa.BigInteger(), nullable=True),
        sa.Column("paymentTypeCode", sa.Text(), nullable=True),
        sa.Column("subvented", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("vehicleManufacturerName", sa.Text(), nullable=True),
        sa.Column("vehicleModelName", sa.Text(), nullable=True),
        sa.Column("vehicleNewUsedCode", sa.Text(), nullable=True),
        sa.Column("vehicleModelYear", sa.Text(), nullable=True),
        sa.Column("vehicleTypeCode", sa.Text(), nullable=True),
        sa.Column("vehicleValueAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("vehicleValueSourceCode", sa.Text(), nullable=True),
        sa.Column("obligorCreditScoreType", sa.Text(), nullable=True),
        sa.Column("obligorCreditScore", sa.Text(), nullable=True),
        sa.Column("obligorIncomeVerificationLevelCode", sa.Text(), nullable=True),
        sa.Column("obligorEmploymentVerificationCode", sa.Text(), nullable=True),
        sa.Column("coObligorIndicator", sa.Boolean(), nullable=True),
        sa.Column("paymentToIncomePercentage", sa.Numeric(20, 8), nullable=True),
        sa.Column("obligorGeographicLocation", sa.Text(), nullable=True),
        sa.Column("assetAddedIndicator", sa.Boolean(), nullable=True),
        sa.Column("remainingTermToMaturityNumber", sa.BigInteger(), nullable=True),
        sa.Column("reportingPeriodModificationIndicator", sa.Boolean(), nullable=True),
        sa.Column("servicingAdvanceMethodCode", sa.Text(), nullable=True),
        sa.Column("reportingPeriodBeginningLoanBalanceAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("nextReportingPeriodPaymentAmountDue", sa.Numeric(20, 8), nullable=True),
        sa.Column("reportingPeriodInterestRatePercentage", sa.Numeric(20, 8), nullable=True),
        sa.Column("nextInterestRatePercentage", sa.Numeric(20, 8), nullable=True),
        sa.Column("servicingFeePercentage", sa.Numeric(20, 8), nullable=True),
        sa.Column("servicingFlatFeeAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("otherServicerFeeRetainedByServicer", sa.Numeric(20, 8), nullable=True),
        sa.Column("otherAssessedUncollectedServicerFeeAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("scheduledInterestAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("scheduledPrincipalAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("otherPrincipalAdjustmentAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("reportingPeriodActualEndBalanceAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("reportingPeriodScheduledPaymentAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("totalActualAmountPaid", sa.Numeric(20, 8), nullable=True),
        sa.Column("actualInterestCollectedAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("actualPrincipalCollectedAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("actualOtherCollectedAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("servicerAdvancedAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("interestPaidThroughDate", sa.Date(), nullable=True),
        sa.Column("zeroBalanceEffectiveDate", sa.Date(), nullable=True),
        sa.Column("zeroBalanceCode", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("currentDelinquencyStatus", sa.BigInteger(), nullable=True),
        sa.Column("primaryLoanServicerName", sa.Text(), nullable=True),
        sa.Column("mostRecentServicingTransferReceivedDate", sa.Date(), nullable=True),
        sa.Column("assetSubjectDemandIndicator", sa.Boolean(), nullable=True),
        sa.Column("assetSubjectDemandStatusCode", sa.Text(), nullable=True),
        sa.Column("repurchaseAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("demandResolutionDate", sa.Date(), nullable=True),
        sa.Column("repurchaserName", sa.Text(), nullable=True),
        sa.Column("repurchaseReplacementReasonCode", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("chargedoffPrincipalAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("recoveredAmount", sa.Numeric(20, 8), nullable=True),
        sa.Column("modificationTypeCode", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("paymentExtendedNumber", sa.BigInteger(), nullable=True),
        sa.Column("repossessedIndicator", sa.Boolean(), nullable=True),
        sa.Column("repossessedProceedsAmount", sa.Numeric(20, 8), nullable=True),
        sa.PrimaryKeyConstraint("deal", "period", "assetNumber", name="pk_loan_tape"),
    )
    op.create_index("ix_loan_tape_deal_period", "loan_tape", ["deal", "period"])


def downgrade() -> None:
    op.drop_index("ix_loan_tape_deal_period", table_name="loan_tape")
    op.drop_table("loan_tape")

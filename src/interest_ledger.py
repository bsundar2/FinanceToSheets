"""
Interest income tracking from SimpleFIN transactions, for every linked
account (banks, savings, brokerage cash).

Works like the dividend ledger (src/dividend_ledger.py): SimpleFIN only
returns roughly the last 90 days of transactions, so each run merges the
interest it sees into a persistent `interest_ledger` tab, keyed by
transaction id. Rows already in the ledger are never rewritten, so a row
added by hand (e.g. interest earned before the ledger started) stays put
and counts toward YTD like any other. The tab opens with a summary of
totals by account, YTD and all time, above the table.

What counts as interest earned:
- Wells Fargo brokerage: the cash sweep. It has the same shape as a
  dividend, "BANK DEPOSIT SWEEP <MMDDYY pay date> <shares>", which the
  dividend ledger leaves out.
- Fidelity: "INTEREST EARNED ...". Amount signs are unreliable there, so
  the absolute value is used.
- Any other account: a positive amount whose description has the word
  "interest" or the abbreviation "INT PMT" (e.g. "INTEREST PAYMENT",
  "Interest Paid", Synchrony's "INT PMT"). Accounts with a
  negative balance (credit cards, loans) are skipped, and so are
  descriptions about charges, mortgages or loans, so interest you pay is
  never counted as interest you earn.
"""

import logging
import re

import pandas as pd

from src.dividend_ledger import (
    HEADER_ROW,
    _iso_date,
    merge_ledger,
    summary_cells,
    wells_fargo_sweep,
)
from src.external_services.simplefin import account_balance, to_float

logger = logging.getLogger(__name__)

LEDGER_COLUMNS = [
    "Transaction ID",
    "Posted",
    "Institution",
    "Account Name",
    "Description",
    "Amount",
]

_INTEREST = re.compile(r"\b(interest|int pmt)\b", re.IGNORECASE)
_NOT_EARNED = re.compile(r"\b(charge[sd]?|mortgage|loan|principal)\b", re.IGNORECASE)
_FIDELITY_INTEREST = "INTEREST EARNED"


def _is_wells_fargo_brokerage(account: dict) -> bool:
    org = str((account.get("org") or {}).get("name", "")).lower()
    return "wells fargo" in org and bool(account.get("holdings"))


def _is_fidelity(account: dict) -> bool:
    return "fidelity" in str((account.get("org") or {}).get("name", "")).lower()


def interest_earned(account: dict, description: str, amount: float) -> float | None:
    """The interest amount if this transaction is interest earned in
    `account`, else None."""
    if _is_wells_fargo_brokerage(account):
        return amount if wells_fargo_sweep(description, amount) else None
    if _is_fidelity(account):
        if description.upper().startswith(_FIDELITY_INTEREST):
            return abs(amount)
        return None
    balance = account_balance(account)
    if balance is not None and balance < 0:
        return None
    if (
        amount > 0
        and _INTEREST.search(description)
        and not _NOT_EARNED.search(description)
    ):
        return amount
    return None


def extract_interest(accounts: list[dict]) -> pd.DataFrame:
    """Settled interest transactions from the given accounts, as ledger rows."""
    rows = []
    for account in accounts:
        institution = (account.get("org") or {}).get("name", "")
        for txn in account.get("transactions") or []:
            description = txn.get("description") or ""
            amount = to_float(txn.get("amount")) or 0.0
            earned = interest_earned(account, description, amount)
            if earned is None or not txn.get("id") or txn.get("pending"):
                continue
            rows.append(
                {
                    "Transaction ID": str(txn["id"]),
                    "Posted": _iso_date(txn.get("posted")),
                    "Institution": institution,
                    "Account Name": account.get("name", ""),
                    "Description": description,
                    "Amount": earned,
                }
            )
    return pd.DataFrame(rows, columns=LEDGER_COLUMNS)


def merge_interest(existing: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Existing ledger rows plus any new transaction ids, oldest first."""
    return merge_ledger(existing, new, columns=LEDGER_COLUMNS, name="Interest")


def interest_summary_cells(ledger: pd.DataFrame) -> dict[str, str]:
    """Totals by account, this year and all time, for the rows above the
    table."""
    return summary_cells(ledger, columns=LEDGER_COLUMNS, title="Interest")


__all__ = [
    "HEADER_ROW",
    "LEDGER_COLUMNS",
    "extract_interest",
    "interest_earned",
    "interest_summary_cells",
    "merge_interest",
]

"""
Interest tracking from SimpleFIN transactions for the individual Synchrony
Bank account(s) - a persistent ledger tab in RH_Sheets, like the dividend
ledger. The merge, summary and tab-writing live in transaction_ledger.py;
this module only says which transactions are Synchrony interest.

Only positive amounts whose description mentions "interest" count, so
reversals and unrelated Synchrony transactions (transfers, fees) are left
out. The Synchrony description wording hasn't been checked against real
transactions yet - if interest posts under another wording, extend
_is_interest().
"""

import logging
import os
from datetime import date

import pandas as pd

from src import transaction_ledger as tl
from src.transaction_ledger import is_interest_description
from src.constants.gsheets import (
    INTEREST_LEDGER_SHEET_NAME,
    PORTFOLIO_TAB_SUFFIX_ENV_VAR,
)
from src.external_services.google_sheets import read_from_sheets
from src.external_services.simplefin import to_float

logger = logging.getLogger(__name__)

SYNCHRONY_INSTITUTION = "Synchrony Bank"

LEDGER_COLUMNS = [
    "Transaction ID",
    "Posted",
    "Institution",
    "Account Name",
    "Description",
    "Amount",
]

HEADER_ROW = tl.HEADER_ROW


def _is_interest(institution: str, description: str, amount: float) -> bool:
    return (
        institution == SYNCHRONY_INSTITUTION
        and amount > 0
        and is_interest_description(description)
    )


def extract_interest(accounts: list[dict]) -> pd.DataFrame:
    """Settled interest transactions from the Synchrony accounts in this
    response, as ledger rows. Pending transactions are skipped, since they
    can still change before they post."""
    rows = []
    for account in accounts:
        institution = (account.get("org") or {}).get("name", "")
        for txn in account.get("transactions") or []:
            description = txn.get("description") or ""
            amount = to_float(txn.get("amount")) or 0.0
            if not txn.get("id") or txn.get("pending"):
                continue
            if not _is_interest(institution, description, amount):
                continue
            rows.append(
                {
                    "Transaction ID": str(txn["id"]),
                    "Posted": tl.iso_date(txn.get("posted")),
                    "Institution": institution,
                    "Account Name": account.get("name", ""),
                    "Description": description,
                    "Amount": amount,
                }
            )
    return pd.DataFrame(rows, columns=LEDGER_COLUMNS)


def merge_ledger(existing: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    return tl.merge(existing, new, LEDGER_COLUMNS)


def summary_cells(ledger: pd.DataFrame) -> dict[str, str]:
    return tl.summary_cells(ledger, LEDGER_COLUMNS, "Interest")


def ytd_interest(ledger: pd.DataFrame, today: date | None = None) -> float:
    """This year's ledger total of Synchrony interest."""
    return tl.ytd_total(ledger, today)


def export_interest_to_sheets(accounts: list[dict]) -> None:
    """Merges the Synchrony interest in this response into the
    interest_ledger tab, with the summary above the table. Reads the live
    ledger even on a preview run, and writes to the suffixed tab
    (PORTFOLIO_TAB_SUFFIX). A failed read raises rather than reading as
    empty, so a transient error can't rewrite the ledger with only ~90 days
    of rows."""
    new = extract_interest(accounts)
    existing = read_from_sheets(
        INTEREST_LEDGER_SHEET_NAME, header_label=LEDGER_COLUMNS[0]
    )
    ledger = merge_ledger(existing, new)
    suffix = os.getenv(PORTFOLIO_TAB_SUFFIX_ENV_VAR, "")
    tl.write_ledger(
        ledger, INTEREST_LEDGER_SHEET_NAME + suffix, LEDGER_COLUMNS, "Interest"
    )

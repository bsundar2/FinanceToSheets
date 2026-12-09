"""TEMPORARY diagnostic: writes the SimpleFIN transactions of the accounts
matching DEBUG_TXN_MATCH (a case-insensitive substring of "<institution>
<account name>") to a private `txn_debug` tab, to see how an institution
words its transactions. Actions logs are public, so only counts are logged;
the descriptions and amounts go to the sheet. Remove once done."""

import logging
import os

import pandas as pd

from src.dividend_ledger import _iso_date
from src.external_services.google_sheets import write_to_sheets
from src.external_services.simplefin import to_float

logger = logging.getLogger(__name__)

TAB = "txn_debug"
MATCH_ENV_VAR = "DEBUG_TXN_MATCH"
COLUMNS = ["Institution", "Account Name", "Posted", "Description", "Amount", "Pending"]


def export_txn_debug(accounts: list[dict], writer=None) -> None:
    needle = os.getenv(MATCH_ENV_VAR, "").strip().lower()
    if not needle:
        return
    rows = []
    matched = 0
    for account in accounts:
        institution = (account.get("org") or {}).get("name", "")
        name = account.get("name", "")
        if needle not in f"{institution} {name}".lower():
            continue
        matched += 1
        for txn in account.get("transactions") or []:
            rows.append(
                {
                    "Institution": institution,
                    "Account Name": name,
                    "Posted": _iso_date(txn.get("posted")),
                    "Description": txn.get("description") or "",
                    "Amount": to_float(txn.get("amount")) or 0.0,
                    "Pending": bool(txn.get("pending")),
                }
            )
    df = pd.DataFrame(rows, columns=COLUMNS).sort_values("Posted", kind="stable")
    logger.info(f"txn_debug: {matched} matching account(s), {len(df)} transaction(s)")
    write_to_sheets(df, TAB, create_if_missing=True)

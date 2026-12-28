"""
Shared machinery for the persistent transaction ledger tabs (dividends,
interest): a table keyed by SimpleFIN transaction id, merged run over run,
with a per-account summary of totals above it.

Each ledger module supplies its own columns and its own matcher for which
transactions belong in the ledger; everything else - reading the tab back,
merging without rewriting existing rows, the summary formulas, and writing
the tab - lives here so the ledgers can't drift apart.
"""

import logging
import re
from datetime import date

import pandas as pd

from src.external_services.google_sheets import write_cells_to_sheets, write_to_sheets
from src.external_services.simplefin import to_float

logger = logging.getLogger(__name__)

# Every ledger tab has its summary in rows 2-4 and the table's header in
# HEADER_ROW, so the table starts at FIRST_ROW.
HEADER_ROW = 6
FIRST_ROW = HEADER_ROW + 1

# How both interest-bearing ledgers recognize interest: any description
# containing the word, case-insensitively. The per-ledger rules (which
# accounts, which sign, what to do with it) stay in each ledger.
INTEREST_DESCRIPTION_PATTERN = re.compile(r"interest", re.IGNORECASE)


def is_interest_description(description: str) -> bool:
    return bool(INTEREST_DESCRIPTION_PATTERN.search(description or ""))


_SHEETS_EPOCH = pd.Timestamp("1899-12-30")
_MAX_SHEETS_SERIAL = 100_000  # ~2173; anything larger is a unix timestamp


def iso_date(value) -> str:
    """ISO date from a SimpleFIN unix timestamp, or from a ledger cell read
    back from Sheets (a date string, or a day-count serial)."""
    if isinstance(value, (int, float)) and not pd.isna(value):
        if value < _MAX_SHEETS_SERIAL:
            parsed = _SHEETS_EPOCH + pd.Timedelta(days=value)
        else:
            parsed = pd.to_datetime(value, unit="s")
    else:
        parsed = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(parsed) else parsed.date().isoformat()


def money(value) -> float:
    return to_float(str(value).replace("$", "").replace(",", "")) or 0.0


def criterion(text: str) -> str:
    """text as a SUMIFS criterion string literal, matching exactly: Sheets
    treats * ? ~ as wildcards and doubles quotes inside a literal."""
    escaped = re.sub(r"([*?~])", r"~\1", str(text)).replace('"', '""')
    return f'"{escaped}"'


def merge(
    existing: pd.DataFrame, new: pd.DataFrame, columns: list[str]
) -> pd.DataFrame:
    """Existing ledger rows plus any new transaction ids, oldest first.
    Existing rows win on a repeated id, so a row is never rewritten."""
    if existing.empty:
        existing = pd.DataFrame(columns=columns)
    existing = existing.reindex(columns=columns).fillna("")
    existing["Transaction ID"] = existing["Transaction ID"].astype(str)
    existing["Posted"] = existing["Posted"].map(iso_date)
    existing["Amount"] = existing["Amount"].map(money)

    fresh = new[~new["Transaction ID"].isin(existing["Transaction ID"])]
    parts = [df for df in (existing, fresh) if len(df)]
    merged = pd.concat(parts, ignore_index=True) if parts else existing
    logger.info(f"Ledger: {len(fresh)} new, {len(merged)} total")
    return merged.sort_values(
        by=["Posted", "Transaction ID"], kind="stable"
    ).reset_index(drop=True)


def summary_cells(
    ledger: pd.DataFrame, columns: list[str], title: str
) -> dict[str, str]:
    """The summary above the table: a column per account (labels in row 2),
    with its total this year (row 3) and all time (row 4), then a Total
    column. `title` labels the row-2 header cell A2 and the rows A3/A4.
    Formulas over the table, so they stay current as the year turns over
    and when rows are added by hand."""
    col = {name: chr(ord("A") + i) for i, name in enumerate(columns)}

    def rng(name: str) -> str:
        return f"${col[name]}${FIRST_ROW}:${col[name]}"

    year_start = '">="&DATE(YEAR(TODAY()),1,1)'
    cells = {"A2": title, "A3": "YTD", "A4": "All time"}
    accounts = (
        ledger[["Institution", "Account Name"]]
        .astype(str)
        .drop_duplicates()
        .sort_values(["Institution", "Account Name"])
    )
    letter = "A"
    for institution, account in accounts.itertuples(index=False):
        letter = chr(ord(letter) + 1)
        cells[f"{letter}2"] = f"{institution} · {account}" if account else institution
        match = (
            f'{rng("Amount")},{rng("Institution")},{criterion(institution)},'
            f'{rng("Account Name")},{criterion(account)}'
        )
        cells[f"{letter}3"] = f'=SUMIFS({match},{rng("Posted")},{year_start})'
        cells[f"{letter}4"] = f"=SUMIFS({match})"
    letter = chr(ord(letter) + 1)
    cells[f"{letter}2"] = "Total"
    cells[f"{letter}3"] = f'=SUMIFS({rng("Amount")},{rng("Posted")},{year_start})'
    cells[f"{letter}4"] = f'=SUM({rng("Amount")})'
    return cells


def ytd_total(ledger: pd.DataFrame, today: date | None = None, **filters: str) -> float:
    """This year's ledger total, over rows whose columns equal `filters`
    (e.g. Institution="Fidelity")."""
    today = today or date.today()
    mask = ledger["Posted"].str.startswith(str(today.year))
    for column, value in filters.items():
        mask &= ledger[column] == value
    return float(ledger[mask]["Amount"].sum())


def write_ledger(
    ledger: pd.DataFrame, tab: str, columns: list[str], title: str
) -> None:
    """Writes the table under its summary to `tab`, creating it if needed."""
    logger.info(f"Writing to Google Sheets tab: '{tab}'")
    write_to_sheets(ledger, tab, create_if_missing=True, start=(HEADER_ROW, 1))
    write_cells_to_sheets(summary_cells(ledger, columns, title), tab)

"""
File containing the logic of exporting SimpleFIN-linked bank, credit card,
and retirement account balances - plus any per-security holdings those
accounts report - to Google Sheets. Also refreshes the Robinhood, Wells
Fargo and Fidelity tabs from those holdings (see simplefin_portfolios.py).
"""

import logging
import os
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from src.constants.gsheets import (
    BANK_ACCOUNTS_DUMP_SHEET_NAME,
    HOLDINGS_DUMP_SHEET_NAME,
    SIMPLEFIN_ACCESS_URL_ENV_VAR,
)
from src.external_services.google_sheets import write_to_sheets
from src import household_config
from src.export_selection import selected
from src.external_services.market_data import (
    format_sector_mix,
    get_quotes,
    get_sector_mix,
)
from src.simplefin_portfolios import export_portfolios_to_sheets
from src.external_services.simplefin import (
    get_bank_accounts,
    account_balance,
    to_float as _to_float,
    PREFER_AVAILABLE_BALANCE_ACCOUNT_IDS as _PREFER_AVAILABLE_BALANCE_ACCOUNT_IDS,
)

logger = logging.getLogger(__name__)

_OUTPUT_COLUMNS = ["Institution", "Account Name", "Balance", "Balance As Of"]

# Cost Basis is written exactly as SimpleFIN returns it. Purchase Price is
# per-share, as the protocol says, except for the institutions in
# _TOTAL_COST_INSTITUTIONS: their purchase_price is the position's total cost,
# so it's divided by shares here. Dashboards read Purchase Price as per-share
# and compute a holding's cost as shares x Purchase Price.
_TOTAL_COST_INSTITUTIONS = {"Wealthfront"}
_HOLDINGS_OUTPUT_COLUMNS = [
    "Institution",
    "Account Name",
    "Symbol",
    "Description",
    "Shares",
    "Market Value",
    "Cost Basis (raw)",
    "Purchase Price (raw)",
    "Currency",
    "As Of",
]

# Appended after the SimpleFIN columns, so formulas reading the tab by column
# letter keep working: yfinance's latest price and the close before it (the
# dashboards' Investments page turns them into 1-day changes), and the day
# of that price.
_QUOTE_OUTPUT_COLUMNS = ["Price", "Previous Close", "Quote Date"]
# After the quote columns: the sectors the security is in, as
# "Technology:0.31|Healthcare:0.12" (a stock is all one sector, a fund is
# spread by its sector weightings; blank where Yahoo has none), for the
# dashboards' diversification section.
_SECTOR_OUTPUT_COLUMN = "Sector Mix"
# A price is only kept if shares x price lands this close to the holding's
# market value; a symbol Yahoo knows as something else (a crypto ticker that
# is also a fund's, a 401(k) fund code) would otherwise show a wrong price.
_QUOTE_VALUE_TOLERANCE = 0.3


def _balance_as_of(balance_date) -> date | None:
    if not balance_date:
        return None
    return datetime.fromtimestamp(int(balance_date), tz=timezone.utc).date()


def get_bank_accounts_as_df(accounts: list[dict]) -> pd.DataFrame:
    """Maps SimpleFIN accounts to a DataFrame, sorted by institution then
    account name. Accounts with no balance (a refresh failure not severe
    enough to land in errlist) are skipped, since there's nothing meaningful
    to write for them."""
    rows = []
    for account in accounts:
        balance = account_balance(account)
        if balance is None:
            logger.warning(
                f"Skipping a {account.get('org', {}).get('name', '')} account - no balance returned"
            )
            continue

        rows.append(
            {
                "Institution": account.get("org", {}).get("name", ""),
                "Account Name": account.get("name", ""),
                "Balance": balance,
                "Balance As Of": _balance_as_of(account.get("balance-date")),
            }
        )

    if not rows:
        return pd.DataFrame(columns=_OUTPUT_COLUMNS)

    df = pd.DataFrame(rows, columns=_OUTPUT_COLUMNS)
    return df.sort_values(by=["Institution", "Account Name"]).reset_index(drop=True)


def get_holdings_as_df(accounts: list[dict]) -> pd.DataFrame:
    """Flattens each account's optional "holdings" list into one row per
    holding, sorted by institution, account name, then symbol. Logs a
    per-institution holdings count - deliberately without account names,
    symbols, or amounts, since Actions logs are a less private place than
    the sheet - so a run's logs alone show which institutions report
    holdings at all (no "holdings" field) vs. report an empty list."""
    rows = []
    for account in accounts:
        institution = account.get("org", {}).get("name", "")
        holdings = account.get("holdings")
        if holdings is None:
            logger.info(f"{institution}: account has no holdings field")
            continue
        logger.info(f"{institution}: account has {len(holdings)} holdings")

        as_of = _balance_as_of(account.get("balance-date"))
        for holding in holdings:
            shares = _to_float(holding.get("shares"))
            purchase_price = _to_float(holding.get("purchase_price"))
            if institution in _TOTAL_COST_INSTITUTIONS and purchase_price and shares:
                purchase_price = purchase_price / shares
            rows.append(
                {
                    "Institution": institution,
                    "Account Name": account.get("name", ""),
                    "Symbol": holding.get("symbol") or "",
                    "Description": holding.get("description") or "",
                    "Shares": shares,
                    "Market Value": _to_float(holding.get("market_value")),
                    "Cost Basis (raw)": _to_float(holding.get("cost_basis")),
                    "Purchase Price (raw)": purchase_price,
                    "Currency": holding.get("currency") or "",
                    "As Of": as_of,
                }
            )

    if not rows:
        return pd.DataFrame(columns=_HOLDINGS_OUTPUT_COLUMNS)

    df = pd.DataFrame(rows, columns=_HOLDINGS_OUTPUT_COLUMNS)
    return df.sort_values(by=["Institution", "Account Name", "Symbol"]).reset_index(
        drop=True
    )


def add_quotes(holdings: pd.DataFrame) -> pd.DataFrame:
    """The holdings with Price, Previous Close and Quote Date columns from
    yfinance (blank where there is no usable quote), for 1-day and total
    changes. A quote is dropped when shares x price is not within
    _QUOTE_VALUE_TOLERANCE of the holding's market value, so a symbol Yahoo
    means differently can't show a wrong price. Logs counts only."""
    result = holdings.copy()
    for column in _QUOTE_OUTPUT_COLUMNS:
        result[column] = None
    if result.empty:
        return result

    quotes = get_quotes(result["Symbol"])
    kept = 0
    for index, row in result.iterrows():
        if row["Symbol"] not in quotes.index:
            continue
        quote = quotes.loc[row["Symbol"]]
        value = row["Market Value"]
        implied = (row["Shares"] or 0) * quote["price"]
        if value and abs(implied / value - 1) > _QUOTE_VALUE_TOLERANCE:
            continue
        result.loc[index, _QUOTE_OUTPUT_COLUMNS] = [
            quote["price"],
            quote["previous_close"],
            quote["date"],
        ]
        kept += 1
    logger.info(f"Quotes for {kept} of {len(result)} holdings")
    # Empty cells, not the text "NaN" pygsheets writes for a missing value
    result[_QUOTE_OUTPUT_COLUMNS] = (
        result[_QUOTE_OUTPUT_COLUMNS].astype(object).where(lambda d: d.notna(), "")
    )
    return result


def _sheet_number(value) -> str:
    """A number as a formula literal, or "" (the empty text) when it's blank."""
    if value is None or value == "" or pd.isna(value):
        return '""'
    return repr(float(value))


def with_google_finance_prices(holdings: pd.DataFrame) -> pd.DataFrame:
    """The holdings with Price and Previous Close written as GOOGLEFINANCE
    formulas on the row's own Symbol cell, so Google keeps them fresh between
    runs (the dashboards read the tab live). Each formula falls back to the
    yfinance figure this run found, so a symbol Google doesn't know, or a
    formula still loading, shows the run's value instead of an error. Only
    rows with a kept quote get formulas; the rest stay blank. The table is
    written from cell A1, so row i of the frame is sheet row i + 2."""
    result = holdings.copy()
    if result.empty or "Symbol" not in result.columns:
        return result
    column = _column_letter(list(result.columns).index("Symbol"))
    quoted = result["Price"].astype(str).str.strip() != ""
    result["Price"] = result["Price"].astype(object)
    result["Previous Close"] = result["Previous Close"].astype(object)
    for position, (index, row) in enumerate(result.iterrows()):
        if not quoted[index]:
            continue
        cell = f"{column}{position + 2}"
        price, previous = _sheet_number(row["Price"]), _sheet_number(
            row["Previous Close"]
        )
        result.at[index, "Price"] = f'=IFERROR(GOOGLEFINANCE({cell},"price"),{price})'
        result.at[index, "Previous Close"] = (
            f'=IFERROR(GOOGLEFINANCE({cell},"closeyest"),{previous})'
        )
    return result


def _column_letter(position: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    letters = ""
    position += 1
    while position:
        position, remainder = divmod(position - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def sector_proxies() -> dict[str, str]:
    """The household config's `sector_proxies`: holding symbol -> a public
    ticker whose sectors stand in for it (e.g. a 401(k) index fund that
    Yahoo doesn't list, mapped to the ETF that tracks the same index). Keys
    and values are upper-cased; none configured is {}."""
    raw = household_config.load().get("sector_proxies") or {}
    return {str(k).strip().upper(): str(v).strip().upper() for k, v in raw.items()}


def add_sector_mix(holdings: pd.DataFrame) -> pd.DataFrame:
    """The holdings with a Sector Mix column from yfinance, one lookup per
    symbol. A holding is looked up if its quote was kept (add_quotes checks
    that Yahoo's symbol is the same security, so one Yahoo means differently
    can't be given the wrong sectors) or if the household config names a
    proxy ticker for it (sector_proxies), whose sectors it then gets. Blank
    where there is none. Logs counts only."""
    result = holdings.copy()
    result[_SECTOR_OUTPUT_COLUMN] = ""
    if result.empty:
        return result
    proxies = sector_proxies()
    quoted = result["Price"].astype(str).str.strip() != ""
    # What to look up for each symbol: its proxy if it has one, else itself
    lookup = {
        symbol: proxies.get(str(symbol).upper(), symbol)
        for symbol, ok in zip(result["Symbol"], quoted)
        if symbol and (ok or str(symbol).upper() in proxies)
    }
    mixes = {t: get_sector_mix(t) for t in sorted(set(lookup.values()))}
    result[_SECTOR_OUTPUT_COLUMN] = [
        format_sector_mix(mixes.get(lookup.get(symbol, ""), {}))
        for symbol in result["Symbol"]
    ]
    logger.info(
        f"Sectors for {sum(bool(m) for m in mixes.values())} of {len(mixes)} lookups"
        f" ({sum(1 for s in lookup if str(s).upper() in proxies)} via proxies)"
    )
    return result


_TRANSACTION_HISTORY_DAYS = 90


def export_bank_accounts_to_sheets() -> None:
    access_url = os.getenv(SIMPLEFIN_ACCESS_URL_ENV_VAR)
    if not access_url:
        logger.error(
            f"{SIMPLEFIN_ACCESS_URL_ENV_VAR} is not set - skipping SimpleFIN export."
        )
        return

    # The Bridge only returns ~90 days of transactions however far back
    # start-date goes; asking for that much keeps the dividend ledger's
    # overlap between runs as wide as possible.
    logger.info("Fetching linked accounts from SimpleFIN")
    accounts = get_bank_accounts(
        access_url, start_date=date.today() - timedelta(days=_TRANSACTION_HISTORY_DAYS)
    )

    # Balances go first so a holdings problem can't block the existing tab.
    if selected("bank_accounts"):
        logger.info(f"Writing to Google Sheets tab: '{BANK_ACCOUNTS_DUMP_SHEET_NAME}'")
        write_to_sheets(
            get_bank_accounts_as_df(accounts), BANK_ACCOUNTS_DUMP_SHEET_NAME
        )

    if selected("holdings"):
        logger.info(f"Writing to Google Sheets tab: '{HOLDINGS_DUMP_SHEET_NAME}'")
        write_to_sheets(
            with_google_finance_prices(
                add_sector_mix(add_quotes(get_holdings_as_df(accounts)))
            ),
            HOLDINGS_DUMP_SHEET_NAME,
            create_if_missing=True,
        )

    export_portfolios_to_sheets(accounts)

    logger.info("Done!")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    export_bank_accounts_to_sheets()

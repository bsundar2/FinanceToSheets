import contextlib
import logging

import pandas as pd

# Same source (and yf.download parameters) SwingTradeScreener already relies
# on in production for its SPY benchmark - see screener/screener.py there.
# yfinance handles Yahoo Finance's session/cookie dance internally, unlike
# Stooq's CSV endpoint (gated behind a JS proof-of-work bot check a plain
# HTTP client can't solve) or hand-rolled scraping.
BENCHMARK_TICKER = "SPY"
PRICE_HISTORY_PERIOD = "2y"

try:
    # yfinance depends on curl_cffi, which has compiled native code and
    # can't load under Pyodide (e.g. pnl_tracker.py exported via marimo's
    # html-wasm and run in-browser) - guard the import itself, not just the
    # network call, so the rest of this module still loads there.
    import yfinance as yf
except Exception:
    yf = None


def get_sp500_weekly_returns(
    ticker=BENCHMARK_TICKER, period=PRICE_HISTORY_PERIOD
) -> pd.DataFrame:
    """Fetches SPY weekly closes via yfinance (native weekly bars, indexed by
    each week's Monday) and returns week-over-week % returns, keyed by the
    same Friday-anchored weekly period used for the realized P&L aggregation
    so the two can be merged directly. Returns an empty DataFrame (rather
    than raising) on any fetch/parse failure, or if yfinance itself couldn't
    be imported, so the dashboard can degrade gracefully."""
    if yf is None:
        return pd.DataFrame(columns=["week", "pct_return"])

    try:
        raw = yf.download(
            ticker, period=period, interval="1wk", auto_adjust=True, progress=False
        )
    except Exception:
        return pd.DataFrame(columns=["week", "pct_return"])

    if raw.empty:
        return pd.DataFrame(columns=["week", "pct_return"])

    close = (
        raw[("Close", ticker)]
        if isinstance(raw.columns, pd.MultiIndex)
        else raw["Close"]
    )
    close = close.dropna()

    weekly = (close.pct_change() * 100).rename("pct_return").reset_index()
    date_column = weekly.columns[0]
    weekly["week"] = pd.to_datetime(weekly[date_column]).dt.to_period("W-FRI")
    return weekly[["week", "pct_return"]].dropna().reset_index(drop=True)


def get_security_info(symbol: str) -> dict:
    """Fetches yfinance's quote summary for one symbol (quoteType, sector,
    industry, longBusinessSummary, dividendRate, ...). Used to fill in the
    columns SimpleFIN holdings don't carry, including whether a symbol is an
    ETF. Returns {} on any failure so a lookup problem degrades to blank
    columns rather than failing the export."""
    if yf is None:
        return {}
    try:
        return yf.Ticker(symbol).info or {}
    except Exception:
        return {}


def get_dividend_history(symbol: str) -> pd.Series:
    """Per-share dividends keyed by ex-dividend date (timezone-naive), via
    yfinance. Empty on any failure, same rationale as get_security_info."""
    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    if yf is None:
        return empty
    try:
        dividends = yf.Ticker(symbol).dividends
    except Exception:
        return empty
    if dividends is None or dividends.empty:
        return empty
    if getattr(dividends.index, "tz", None) is not None:
        dividends = dividends.tz_localize(None)
    return dividends.astype(float)


QUOTE_COLUMNS = ["price", "previous_close", "date"]
_QUOTE_LOOKBACK = "7d"


def quotes_from_closes(close: pd.DataFrame) -> pd.DataFrame:
    """Latest price and the close before it for each symbol, from daily
    closes (one column per symbol, one row per trading day): `price` is the
    last close with a value, `previous_close` the one before it, `date` the
    day of `price` (while the market is open that is today's latest trade, so
    price - previous_close is today's move; outside market hours it is the
    last session's). A symbol with fewer than two closes is dropped. Index
    is the symbol."""
    rows = {}
    for symbol in close.columns:
        series = close[symbol].dropna()
        if len(series) < 2:
            continue
        rows[symbol] = {
            "price": float(series.iloc[-1]),
            "previous_close": float(series.iloc[-2]),
            "date": pd.Timestamp(series.index[-1]).date(),
        }
    return pd.DataFrame.from_dict(rows, orient="index", columns=QUOTE_COLUMNS)


@contextlib.contextmanager
def _silenced_yfinance():
    """yfinance logs every symbol it can't find ("No data found, symbol may
    be delisted"), and Actions logs are public, so a lookup of the holdings
    would print them. Silenced for the duration of a download only."""
    yf_logger = logging.getLogger("yfinance")
    previous = yf_logger.level
    yf_logger.setLevel(logging.CRITICAL + 1)
    try:
        yield
    finally:
        yf_logger.setLevel(previous)


def get_quotes(symbols) -> pd.DataFrame:
    """One batched yfinance download of the last few daily closes for
    `symbols`, as quotes_from_closes() lays them out. Empty (rather than
    raising) on any failure or if yfinance couldn't be imported, so a lookup
    problem degrades to blank price columns instead of failing the export."""
    empty = pd.DataFrame(columns=QUOTE_COLUMNS)
    symbols = sorted({s for s in symbols if s})
    if yf is None or not symbols:
        return empty
    try:
        with _silenced_yfinance():
            raw = yf.download(
                symbols,
                period=_QUOTE_LOOKBACK,
                interval="1d",
                auto_adjust=False,
                progress=False,
            )
    except Exception:
        return empty
    if raw is None or raw.empty:
        return empty
    close = raw["Close"]
    if isinstance(close, pd.Series):  # a single symbol comes back flat
        close = close.to_frame(symbols[0])
    return quotes_from_closes(close)

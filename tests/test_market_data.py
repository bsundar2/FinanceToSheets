import logging

import pandas as pd
from unittest.mock import patch

from src.external_services.market_data import (
    get_dividend_history,
    format_sector_mix,
    get_quotes,
    get_sector_mix,
    get_security_info,
    quotes_from_closes,
    get_sp500_weekly_returns,
)


def _fake_yf_download(closes, start="2026-01-26"):
    # Mirrors yfinance's yf.download(interval="1wk") shape: rows indexed by
    # each week's Monday, MultiIndex (Price, Ticker) columns even for a
    # single ticker (confirmed against a real GitHub Actions run).
    idx = pd.date_range(start, periods=len(closes), freq="W-MON")
    idx.name = "Date"
    columns = pd.MultiIndex.from_product(
        [["Close", "High", "Low", "Open", "Volume"], ["SPY"]], names=["Price", "Ticker"]
    )
    data = [[c, c + 1, c - 1, c, 1000] for c in closes]
    return pd.DataFrame(data, index=idx, columns=columns)


class TestGetSp500WeeklyReturns:
    def test_returns_pct_return_and_week_columns(self):
        with patch(
            "src.external_services.market_data.yf.download",
            return_value=_fake_yf_download([100, 101, 99, 102]),
        ):
            result = get_sp500_weekly_returns()
        assert list(result.columns) == ["week", "pct_return"]

    def test_computes_week_over_week_pct_change(self):
        with patch(
            "src.external_services.market_data.yf.download",
            return_value=_fake_yf_download([100, 101, 99, 102]),
        ):
            result = get_sp500_weekly_returns()
        # 100 -> 101 is a 1% gain; 101 -> 99 is a ~1.98% drop
        assert round(result["pct_return"].iloc[0], 2) == 1.0
        assert round(result["pct_return"].iloc[1], 2) == -1.98

    def test_drops_first_row_with_no_prior_week(self):
        with patch(
            "src.external_services.market_data.yf.download",
            return_value=_fake_yf_download([100, 101, 99, 102]),
        ):
            result = get_sp500_weekly_returns()
        # 4 input rows -> 3 pct_change rows (first has no prior close)
        assert len(result) == 3

    def test_returns_empty_df_on_fetch_failure(self):
        with patch(
            "src.external_services.market_data.yf.download",
            side_effect=Exception("network down"),
        ):
            result = get_sp500_weekly_returns()
        assert result.empty
        assert list(result.columns) == ["week", "pct_return"]

    def test_returns_empty_df_when_download_returns_empty(self):
        with patch(
            "src.external_services.market_data.yf.download", return_value=pd.DataFrame()
        ):
            result = get_sp500_weekly_returns()
        assert result.empty
        assert list(result.columns) == ["week", "pct_return"]

    def test_week_column_is_period_dtype(self):
        with patch(
            "src.external_services.market_data.yf.download",
            return_value=_fake_yf_download([100, 101, 99, 102]),
        ):
            result = get_sp500_weekly_returns()
        assert isinstance(result["week"].dtype, pd.PeriodDtype)

    def test_monday_indexed_bar_buckets_into_its_own_trading_week(self):
        # yfinance indexes weekly bars by that week's Monday; the W-FRI
        # period it lands in should be the same week (Mon-Fri), not a
        # neighboring one.
        with patch(
            "src.external_services.market_data.yf.download",
            return_value=_fake_yf_download([100, 101], start="2026-02-02"),
        ):
            result = get_sp500_weekly_returns()
        assert str(result["week"].iloc[0]) == "2026-02-07/2026-02-13"

    def test_returns_empty_df_when_yfinance_unavailable(self):
        # e.g. running under Pyodide (marimo html-wasm export), where
        # yfinance's compiled curl_cffi dependency can't load at all.
        with patch("src.external_services.market_data.yf", None):
            result = get_sp500_weekly_returns()
        assert result.empty
        assert list(result.columns) == ["week", "pct_return"]


class TestGetSecurityInfo:
    def test_returns_ticker_info(self):
        with patch("src.external_services.market_data.yf.Ticker") as mock_ticker:
            mock_ticker.return_value.info = {"quoteType": "ETF"}
            assert get_security_info("SPYD") == {"quoteType": "ETF"}

    def test_returns_empty_dict_on_failure(self):
        with patch(
            "src.external_services.market_data.yf.Ticker",
            side_effect=Exception("network down"),
        ):
            assert get_security_info("SPYD") == {}

    def test_returns_empty_dict_when_yfinance_unavailable(self):
        with patch("src.external_services.market_data.yf", None):
            assert get_security_info("SPYD") == {}


class TestGetDividendHistory:
    def test_strips_timezone(self):
        index = pd.DatetimeIndex(["2026-01-02", "2026-04-01"]).tz_localize(
            "America/New_York"
        )
        with patch("src.external_services.market_data.yf.Ticker") as mock_ticker:
            mock_ticker.return_value.dividends = pd.Series([0.5, 0.6], index=index)
            dividends = get_dividend_history("DELL")
        assert dividends.index.tz is None
        assert list(dividends) == [0.5, 0.6]

    def test_failure_returns_empty_series_with_datetime_index(self):
        with patch(
            "src.external_services.market_data.yf.Ticker",
            side_effect=Exception("network down"),
        ):
            dividends = get_dividend_history("DELL")
        assert dividends.empty
        assert isinstance(dividends.index, pd.DatetimeIndex)


class TestQuotesFromCloses:
    def _closes(self):
        idx = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"])
        return pd.DataFrame(
            {
                "AAA": [10.0, 11.0, 12.5],
                "BBB": [20.0, None, 19.0],
                "CCC": [None, None, 5.0],
            },
            index=idx,
        )

    def test_last_close_and_the_one_before_it(self):
        quotes = quotes_from_closes(self._closes())

        assert quotes.loc["AAA", "price"] == 12.5
        assert quotes.loc["AAA", "previous_close"] == 11.0
        assert quotes.loc["AAA", "date"] == pd.Timestamp("2026-01-07").date()

    def test_skips_a_missing_day_instead_of_using_it(self):
        quotes = quotes_from_closes(self._closes())

        assert quotes.loc["BBB", "price"] == 19.0
        assert quotes.loc["BBB", "previous_close"] == 20.0

    def test_drops_a_symbol_with_fewer_than_two_closes(self):
        quotes = quotes_from_closes(self._closes())

        assert "CCC" not in quotes.index


class TestGetQuotes:
    def _download(self):
        idx = pd.to_datetime(["2026-01-06", "2026-01-07"])
        idx.name = "Date"
        columns = pd.MultiIndex.from_product(
            [["Close", "Volume"], ["AAA", "BBB"]], names=["Price", "Ticker"]
        )
        return pd.DataFrame(
            [[1, 2, 9, 9], [1.5, 2.5, 9, 9]], index=idx, columns=columns
        )

    def test_one_batched_download_for_every_distinct_symbol(self):
        with patch("src.external_services.market_data.yf") as yf:
            yf.download.return_value = self._download()
            quotes = get_quotes(["BBB", "AAA", "AAA", ""])

        yf.download.assert_called_once()
        assert yf.download.call_args.args[0] == ["AAA", "BBB"]
        assert quotes.loc["BBB", "price"] == 2.5
        assert quotes.loc["BBB", "previous_close"] == 2.0

    def test_empty_when_the_download_fails(self):
        with patch("src.external_services.market_data.yf") as yf:
            yf.download.side_effect = RuntimeError("offline")
            quotes = get_quotes(["AAA"])

        assert quotes.empty

    def test_empty_without_yfinance_or_symbols(self):
        with patch("src.external_services.market_data.yf", None):
            assert get_quotes(["AAA"]).empty
        with patch("src.external_services.market_data.yf") as yf:
            assert get_quotes([]).empty
            yf.download.assert_not_called()


class TestQuotesStayOutOfTheLogs:
    def test_yfinances_missing_symbol_errors_are_not_logged(self, caplog):
        def noisy_download(*args, **kwargs):
            logging.getLogger("yfinance").error("$SECRETFUND: symbol may be delisted")
            return pd.DataFrame()

        with caplog.at_level(logging.DEBUG):
            with patch("src.external_services.market_data.yf") as yf:
                yf.download.side_effect = noisy_download
                get_quotes(["SECRETFUND"])

        assert "SECRETFUND" not in caplog.text

    def test_the_logger_is_restored_afterwards(self):
        before = logging.getLogger("yfinance").level
        with patch("src.external_services.market_data.yf") as yf:
            yf.download.side_effect = RuntimeError("offline")
            get_quotes(["AAA"])

        assert logging.getLogger("yfinance").level == before


class TestGetSectorMix:
    def _ticker(self, info, weights=None):
        ticker = patch("src.external_services.market_data.yf").start()
        ticker.Ticker.return_value.info = info
        if weights is not None:
            ticker.Ticker.return_value.funds_data.sector_weightings = weights
        return ticker

    def teardown_method(self):
        patch.stopall()

    def test_a_stock_is_all_in_its_sector(self):
        self._ticker({"quoteType": "EQUITY", "sector": "Technology"})

        assert get_sector_mix("AAA") == {"Technology": 1.0}

    def test_a_fund_is_spread_by_its_weightings(self):
        self._ticker(
            {"quoteType": "ETF"},
            {
                "technology": 0.3,
                "financial_services": 0.2,
                "realestate": 0.05,
                "energy": 0,
            },
        )

        assert get_sector_mix("FUND") == {
            "Technology": 0.3,
            "Financial Services": 0.2,
            "Real Estate": 0.05,
        }

    def test_percent_weights_are_scaled_to_fractions(self):
        self._ticker({"quoteType": "MUTUALFUND"}, {"technology": 60, "energy": 40})

        assert get_sector_mix("FUND") == {"Technology": 0.6, "Energy": 0.4}

    def test_no_sectors_for_crypto_unknown_names_or_failures(self):
        self._ticker({"quoteType": "CRYPTOCURRENCY"})
        assert get_sector_mix("BTC-USD") == {}
        self._ticker({"quoteType": "ETF"}, {"mystery": 1.0})
        assert get_sector_mix("FUND") == {}
        yf = self._ticker({})
        yf.Ticker.side_effect = RuntimeError("offline")
        assert get_sector_mix("AAA") == {}

    def test_empty_without_yfinance(self):
        with patch("src.external_services.market_data.yf", None):
            assert get_sector_mix("AAA") == {}


class TestFormatSectorMix:
    def test_largest_first(self):
        assert format_sector_mix({"Energy": 0.1, "Technology": 0.3}) == (
            "Technology:0.3000|Energy:0.1000"
        )

    def test_empty(self):
        assert format_sector_mix({}) == ""

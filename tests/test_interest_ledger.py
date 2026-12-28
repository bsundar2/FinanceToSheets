from datetime import date

import pandas as pd
import pytest

from src import interest_ledger as il

_JUL_15 = 1784073600  # 2026-07-15 UTC
_AUG_31 = 1788134400  # 2026-08-31 UTC


def _txn(txn_id, posted, amount, description, **extra):
    return {
        "id": txn_id,
        "posted": posted,
        "amount": amount,
        "description": description,
        **extra,
    }


def _account(org, name, transactions):
    return {"org": {"name": org}, "name": name, "transactions": transactions}


SYNCHRONY = "Synchrony Bank"
HYS = "High Yield Savings  4.00% APY (5290)"


class TestExtractInterest:
    def test_keeps_positive_interest_at_synchrony(self):
        accounts = [
            _account(
                SYNCHRONY,
                HYS,
                [_txn("t1", _JUL_15, "12.34", "INTEREST PAID")],
            )
        ]
        rows = il.extract_interest(accounts)
        assert rows.to_dict("records") == [
            {
                "Transaction ID": "t1",
                "Posted": "2026-07-15",
                "Institution": SYNCHRONY,
                "Account Name": HYS,
                "Description": "INTEREST PAID",
                "Amount": 12.34,
            }
        ]

    @pytest.mark.parametrize(
        "institution, description, amount",
        [
            ("Wells Fargo", "INTEREST PAID", "5.00"),  # other institution
            (SYNCHRONY, "INTEREST REVERSAL", "-5.00"),  # not positive
            (SYNCHRONY, "TRANSFER FROM CHECKING", "500.00"),  # not interest
        ],
    )
    def test_skips_non_interest(self, institution, description, amount):
        accounts = [
            _account(institution, HYS, [_txn("t1", _JUL_15, amount, description)])
        ]
        assert il.extract_interest(accounts).empty

    def test_skips_pending_and_idless(self):
        accounts = [
            _account(
                SYNCHRONY,
                HYS,
                [
                    _txn("t1", _JUL_15, "1.00", "INTEREST", pending=True),
                    {"posted": _JUL_15, "amount": "1.00", "description": "INTEREST"},
                ],
            )
        ]
        assert il.extract_interest(accounts).empty

    def test_account_without_transactions(self):
        assert il.extract_interest([{"org": {"name": SYNCHRONY}, "name": HYS}]).empty


class TestMergeLedger:
    def test_new_rows_appended_and_existing_kept(self):
        existing = pd.DataFrame(
            [
                {
                    "Transaction ID": "t1",
                    "Posted": "2026-07-15",
                    "Institution": SYNCHRONY,
                    "Account Name": HYS,
                    "Description": "INTEREST",
                    "Amount": "$12.34",
                }
            ]
        )
        new = il.extract_interest(
            [
                _account(
                    SYNCHRONY,
                    HYS,
                    [
                        _txn("t1", _JUL_15, "99.00", "INTEREST PAID"),  # repeat id
                        _txn("t2", _AUG_31, "15.00", "INTEREST PAID"),
                    ],
                )
            ]
        )
        merged = il.merge_ledger(existing, new)
        assert list(merged["Transaction ID"]) == ["t1", "t2"]
        # The existing row wins on a repeated id, so it isn't rewritten
        assert merged.iloc[0]["Amount"] == pytest.approx(12.34)
        assert merged.iloc[0]["Description"] == "INTEREST"

    def test_empty_existing_ledger(self):
        new = il.extract_interest(
            [_account(SYNCHRONY, HYS, [_txn("t1", _JUL_15, "1.00", "INTEREST")])]
        )
        merged = il.merge_ledger(pd.DataFrame(), new)
        assert list(merged["Transaction ID"]) == ["t1"]


class TestYtdAndSummary:
    def _ledger(self):
        return pd.DataFrame(
            [
                {
                    "Transaction ID": "old",
                    "Posted": "2025-12-31",
                    "Institution": SYNCHRONY,
                    "Account Name": HYS,
                    "Description": "INTEREST",
                    "Amount": 10.0,
                },
                {
                    "Transaction ID": "t1",
                    "Posted": "2026-07-15",
                    "Institution": SYNCHRONY,
                    "Account Name": HYS,
                    "Description": "INTEREST",
                    "Amount": 12.5,
                },
            ],
            columns=il.LEDGER_COLUMNS,
        )

    def test_ytd_counts_only_this_year(self):
        assert il.ytd_interest(self._ledger(), today=date(2026, 12, 28)) == 12.5

    def test_ytd_empty_ledger(self):
        empty = pd.DataFrame(columns=il.LEDGER_COLUMNS)
        assert il.ytd_interest(empty, today=date(2026, 12, 28)) == 0.0

    def test_summary_has_account_column_and_total(self):
        cells = il.summary_cells(self._ledger())
        assert cells["A2"] == "Interest"
        assert cells["B2"] == f"{SYNCHRONY} · {HYS}"
        assert cells["C2"] == "Total"
        assert "SUMIFS" in cells["B4"]
        assert cells["C4"].startswith("=SUM(")

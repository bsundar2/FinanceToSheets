from unittest.mock import patch

import pandas as pd
import pytest

from src import interest_ledger as il
from src import simplefin_portfolios as sp

_JUL_15 = 1784073600  # 2026-07-15 UTC


def _txn(txn_id, amount, description, posted=_JUL_15, **extra):
    return {
        "id": txn_id,
        "posted": posted,
        "amount": amount,
        "description": description,
        **extra,
    }


def _account(org, name, transactions, balance="1000.00", holdings=None):
    account = {
        "org": {"name": org},
        "name": name,
        "balance": balance,
        "transactions": transactions,
    }
    if holdings is not None:
        account["holdings"] = holdings
    return account


class TestInterestEarned:
    @pytest.mark.parametrize(
        "description",
        ["INTEREST PAYMENT", "Interest Paid", "Monthly interest credit", "INT PMT"],
    )
    def test_bank_interest(self, description):
        account = _account("Acme Bank", "Savings", [])
        assert il.interest_earned(account, description, 3.5) == 3.5

    @pytest.mark.parametrize(
        "description, amount",
        [
            ("INTEREST CHARGED ON PURCHASES", 25.0),
            ("MORTGAGE PRINCIPAL AND INTEREST", 100.0),
            ("LOAN INTEREST PAYMENT", 100.0),
            ("INTEREST PAYMENT", -5.0),  # money out is never earned
            ("PAYROLL", 2000.0),
            ("Interesting Books LLC", 9.0),
        ],
    )
    def test_not_earned(self, description, amount):
        account = _account("Acme Bank", "Savings", [])
        assert il.interest_earned(account, description, amount) is None

    def test_negative_balance_account_skipped(self):
        card = _account("Acme Card", "Visa", [], balance="-420.00")
        assert il.interest_earned(card, "INTEREST PAYMENT", 3.0) is None

    def test_fidelity_uses_absolute_value(self):
        account = _account("Fidelity Investments", "Roth", [])
        assert il.interest_earned(account, "INTEREST EARNED FDIC", -1.5) == 1.5
        assert il.interest_earned(account, "YOU BOUGHT SPY", 1.5) is None

    def test_wells_fargo_sweep_only_on_brokerage(self):
        brokerage = _account(
            "Wells Fargo", "WellsTrade", [], holdings=[{"symbol": "MSFT"}]
        )
        assert (
            il.interest_earned(brokerage, "BANK DEPOSIT SWEEP 093026          24", 0.4)
            == 0.4
        )
        # a dividend has the same shape but isn't interest
        assert il.interest_earned(brokerage, "MICROSOFT CORP 100126  100", 25.0) is None
        assert (
            il.interest_earned(brokerage, "BANK DEPOSIT SWEEP 093026          24", -1)
            is None
        )


class TestExtractInterest:
    def test_rows(self):
        accounts = [
            _account(
                "Acme Bank",
                "Savings",
                [
                    _txn("a1", "2.10", "INTEREST PAYMENT"),
                    _txn("a2", "50", "TRANSFER"),
                    _txn("a3", "1.00", "INTEREST PAYMENT", pending=True),
                    _txn(None, "1.00", "INTEREST PAYMENT"),
                ],
            )
        ]
        df = il.extract_interest(accounts)
        assert list(df.columns) == il.LEDGER_COLUMNS
        assert df.to_dict("records") == [
            {
                "Transaction ID": "a1",
                "Posted": "2026-07-15",
                "Institution": "Acme Bank",
                "Account Name": "Savings",
                "Description": "INTEREST PAYMENT",
                "Amount": 2.1,
            }
        ]

    def test_no_accounts(self):
        assert il.extract_interest([]).empty


class TestMerge:
    def test_existing_rows_win_and_history_grows(self):
        existing = pd.DataFrame(
            [
                {
                    "Transaction ID": "seed",
                    "Posted": "2026-01-31",
                    "Institution": "Acme Bank",
                    "Account Name": "Savings",
                    "Description": "by hand",
                    "Amount": "$12.50",
                }
            ]
        )
        new = il.extract_interest(
            [_account("Acme Bank", "Savings", [_txn("a1", "2.10", "INTEREST PAYMENT")])]
        )
        merged = il.merge_interest(existing, new)
        assert list(merged["Transaction ID"]) == ["seed", "a1"]
        assert merged.loc[0, "Amount"] == 12.5
        again = il.merge_interest(merged, new)
        assert len(again) == 2

    def test_empty_everything(self):
        merged = il.merge_interest(pd.DataFrame(), il.extract_interest([]))
        assert list(merged.columns) == il.LEDGER_COLUMNS and merged.empty


class TestSummary:
    def test_formulas_use_interest_columns(self):
        ledger = il.merge_interest(
            pd.DataFrame(),
            il.extract_interest(
                [
                    _account(
                        "Acme Bank", "Savings", [_txn("a1", "2", "INTEREST PAYMENT")]
                    )
                ]
            ),
        )
        cells = il.interest_summary_cells(ledger)
        assert cells["A2"] == "Interest"
        assert cells["B2"] == "Acme Bank · Savings"
        # Amount is column F, Posted B, Institution C, Account Name D
        assert "$F$7:$F" in cells["B3"] and "$B$7:$B" in cells["B3"]
        assert cells["C2"] == "Total"
        assert cells["C4"] == "=SUM($F$7:$F)"


class TestExport:
    def test_writes_ledger_and_summary(self):
        accounts = [
            _account("Acme Bank", "Savings", [_txn("a1", "2.10", "INTEREST PAYMENT")])
        ]
        writer = sp._Writer("_preview")
        with (
            patch.object(sp, "read_from_sheets", return_value=pd.DataFrame()) as read,
            patch.object(sp, "write_to_sheets") as write,
            patch.object(sp, "write_cells_to_sheets") as cells,
        ):
            sp._export_interest(accounts, writer)
        assert read.call_args.args[0] == "interest_ledger"
        assert write.call_args.args[1] == "interest_ledger_preview"
        assert write.call_args.kwargs["start"] == (il.HEADER_ROW, 1)
        assert cells.call_args.args[1] == "interest_ledger_preview"
        assert len(write.call_args.args[0]) == 1

    def test_failed_read_raises_without_writing(self):
        with (
            patch.object(sp, "read_from_sheets", side_effect=ValueError("boom")),
            patch.object(sp, "write_to_sheets") as write,
        ):
            with pytest.raises(ValueError):
                sp._export_interest([], sp._Writer(""))
        write.assert_not_called()

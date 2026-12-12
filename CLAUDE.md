# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project does

Exports brokerage and bank account data to Google Sheets, plus the Swing Trading (P&L) marimo dashboard. The Yearly Overview and Net Worth dashboards over the yearly budget sheet, and the budget template, live in [FinanceDashboards](https://github.com/bsundar2/FinanceDashboards); they read the tabs this project writes (`bank_accounts_dump`, `holdings_dump`) through Google Sheets, with no shared code.

**SimpleFIN → Sheets** (`src/simplefin_to_sheets.py`) is the main pipeline, run on a schedule by GitHub Actions. It fetches balances for every account linked in a [SimpleFIN Bridge](https://beta-bridge.simplefin.org/) (checking, savings, credit cards, brokerages, 401k/IRA) and writes them all to a single `bank_accounts_dump` worksheet, plus any per-security holdings those accounts report to `holdings_dump`. It also rebuilds the Robinhood, Wells Fargo and Fidelity tabs from those holdings (`src/simplefin_portfolios.py`), so they refresh with no logins or file uploads. Which accounts show up is controlled entirely by what's linked in the Bridge, not by any code here. The one input that isn't from SimpleFIN is Fidelity's account-history CSV, fetched from Google Drive for YTD realized P&L (`src/fidelity_parser.py`). (The original Robinhood login + AWS Lambda pipeline and the local Fidelity positions CSV and Wells Fargo `.xls` parsers were removed once SimpleFIN covered those accounts; they're in the history of the archived private repo this one was moved from.)

`src/joint_account_ledger.py` is a second, related pipeline: it tracks each spouse's share of joint SimpleFIN-linked accounts at the transaction level, so the combined balance isn't attributed entirely to one person once both are contributing. See "Joint Account Ledger" below for the classification rules and known limitations.

`src/pnl_tracker.py` is a marimo app that computes YTD realized P&L from an uploaded Fidelity account-history CSV using FIFO cost-basis accounting, rendered as an interactive dashboard (best/worst trades, monthly view, per-ticker drill-down, weekly P&L vs. S&P 500 chart). Its FIFO matching and CSV parsing live in `src/pnl_calculator.py`, a shared, unit-tested module. Its S&P 500 benchmark fetch lives in `src/external_services/market_data.py`, also unit-tested.

## Commands

```bash
# Install runtime dependencies
pip install -r requirements.txt

# Install dev dependencies (linting + formatting)
pip install -r requirements-dev.txt

# Run tests
pytest tests/ -v

# Lint
pylint src/

# Format
black src/

# Standalone: export SimpleFIN-linked account balances to Google Sheets
python -m src.simplefin_to_sheets

# Standalone: export the joint account contribution ledger to Google Sheets
python -m src.joint_account_ledger

# Standalone: interactive PnL dashboard (upload a Fidelity account-history CSV in the UI)
marimo run src/pnl_tracker.py

# P&L dashboard behind a password, as on Render (served at /)
FINANCE_TOKEN=<password> uvicorn --factory src.dashboard_server:create_app --port 2718
```

## Required environment variables (SimpleFIN pipeline)

| Variable | Description |
|---|---|
| `SIMPLEFIN_ACCESS_URL` | SimpleFIN Bridge Access URL, with Basic Auth credentials embedded in it — see "SimpleFIN Bank & Savings Accounts" in `README.md` for how to obtain it. Long-lived; there's no refresh flow. |
| `HOUSEHOLD_CONFIG` | The household config JSON (see "Joint Account Ledger"). Locally, `config/household.json` works instead. |

## Required files (not committed)

| File | Description |
|---|---|
| `data/gsheets_authentication.json` | Google service account credentials for `pygsheets` and the Drive API |
| `data/fidelity_statements/account_history.csv` | Fidelity account-history export, for YTD realized P&L — fetched from Drive when `FIDELITY_DRIVE_FOLDER_ID` is set, otherwise placed here manually |

`data/fidelity_statements/` is gitignored.

## Fidelity account history via Google Drive

The account-history CSV only grows, past what fits in a GitHub Actions secret (~48-64 KB), so `src/external_services/google_drive.py` fetches it from a Drive folder shared with the same service account used for Sheets:

- **Setup**: create a Drive folder, share it with the service account's `client_email` (found in `data/gsheets_authentication.json`) with at least Viewer access, and set the `FIDELITY_DRIVE_FOLDER_ID` env var (or repo secret, for the GitHub Action) to that folder's ID (the segment after `/folders/` in its URL).
- **File naming**: anything containing `history` (case-insensitive), e.g. Fidelity's default `Accounts_History_2026.csv`. `sync_fidelity_account_history_from_drive()` downloads the most recently modified match, so old drops don't need to be deleted.
- **Fallback**: if `FIDELITY_DRIVE_FOLDER_ID` is unset, Drive fetching is skipped and `write_ytd_realized_pnl_to_sheets()` reads whatever's already at the local path. The file is optional, so a Drive failure is logged and skipped.

## Fidelity YTD realized P&L and dividends

The scheduled SimpleFIN run writes `fidelity_dump` (see "SimpleFIN → Sheets pipeline" below).

`write_ytd_realized_pnl_to_sheets()` runs after the position table is written: if `account_history.csv` was fetched, it computes YTD realized P&L with the same `src/pnl_calculator.py` engine the marimo dashboard uses, and writes it to fixed cells `fidelity_dump!L1` (label) and `fidelity_dump!M1` (value) — outside the position table's columns (A-J) so the cells stay put regardless of how many positions you hold. Reference `='fidelity_dump'!M1` from another tab to pull the figure in. No-op if the file isn't present. SimpleFIN's transactions can't replace this CSV for P&L: the Bridge returns only ~90 days of history, and trades carry a symbol and dollar amount but no quantity or price, so FIFO matching isn't possible. The CSV only needs re-uploading when you want this figure refreshed.

YTD dividends go in `fidelity_dump!L2`/`M2` - see the dividend ledger step under "SimpleFIN → Sheets pipeline".

## GitHub Actions: SimpleFIN export

`.github/workflows/simplefin_export.yml` runs on a schedule (every 5 hours: 00, 05, 10, 15 and 20 UTC, so the gap before midnight UTC is 4 hours) as well as `workflow_dispatch`, with the same `GSHEETS_AUTH_JSON` secret restore/fail-fast step, and `SIMPLEFIN_ACCESS_URL` (required) and `HOUSEHOLD_CONFIG` passed through as env vars to `python -m src.simplefin_to_sheets`. `FIDELITY_DRIVE_FOLDER_ID` (optional) is passed too, only so `fidelity_dump`'s YTD realized P&L can still be computed from the account-history CSV. A manual run can tick the `preview` input, which sets `PORTFOLIO_TAB_SUFFIX=_preview` so the brokerage tabs are written as `<tab>_preview` (created automatically) for side-by-side comparison instead of replacing the live tabs; scheduled runs leave it empty. A second step then runs `python -m src.joint_account_ledger` with the same `SIMPLEFIN_ACCESS_URL` and `HOUSEHOLD_CONFIG` (joint account contribution ledger → `joint_account_ledger` - see "Joint Account Ledger" below). On a preview run it gets the same `PORTFOLIO_TAB_SUFFIX`, so it writes `joint_account_ledger_preview` (created automatically) and leaves the live tab, which the Budget sheet imports, alone. It still reads the live tab, since that's where the seed rows and overrides are.

A manual run can also fill the `only` input (comma-separated: `bank_accounts`, `holdings`, `robinhood`, `wells_fargo`, `fidelity`, `dividends`, `interest`, `joint_ledger`), passed as `EXPORT_ONLY`; `src/export_selection.py` reads it and each step checks `selected()` before it writes, so only the named steps' tabs are touched and no other `_preview` tab is created. Blank (and every scheduled run) runs all steps; an unknown name raises. `bank_accounts` and `holdings` have no preview suffix and always write the live tabs, so leave them out of a preview run that shouldn't touch them. A preview tab is reused and overwritten on the next preview run, so it can stay (hidden in Sheets, if you like) rather than be deleted.

It and `keepalive.yml` are the only scheduled workflows: `keepalive.yml` re-enables both once a month, since GitHub pauses a public repo's scheduled workflows after 60 days without activity (add any new scheduled workflow to its list). `python-tests.yml` runs `pytest` on pushes and pull requests.

## Joint Account Ledger

`src/joint_account_ledger.py` solves a specific problem: joint SimpleFIN-linked accounts (`JOINT_ACCOUNT_IDS`) were funded solely by one spouse so far, and the rest of this project's sheets have been treating their whole balance as that spouse's money. Once the other spouse starts contributing too, that stops being true - this pipeline computes each spouse's actual share from SimpleFIN transaction history instead of just splitting the current balance.

**Household config** (`src/household_config.py`): the accounts, matchers, start date and mortgage split identify the household, so they aren't in the code. They're read from the `HOUSEHOLD_CONFIG` env var (the JSON itself; a repo secret in Actions) or, locally, the gitignored `config/household.json`. `config/household.example.json` shows the keys, with made-up values, and the tests run against it (`tests/conftest.py`). The module reads it at import. Without accounts configured the export raises rather than writing an empty ledger. `prefer_available_balance_account_ids` in the same file is for `src/external_services/simplefin.py` (see `account_balance()`).

**Classification** (`classify_transaction()`): every transaction's SimpleFIN description is matched, in order, against:
1. `mortgage_matchers` (the mortgage's digits, or wording like "mortgage") → `"Mortgage"`: extra principal payments from a joint account are paid with your money, so the sheet counts them like `"Mine"` (they come out of your share), and also totals them in the summary's `My Extra Mortgage Principal Paid`. If the house is owned, say, 60/40, a Net Worth row of `-0.6 × mortgage balance` credits you only 60% of each extra payment; adding 0.4 × that total there credits the full amount. Checked before interest so "principal and interest" wording isn't split 50/50. The regular monthly autopay (`mortgage_autopay_matchers`, e.g. "AUTO PAY", on a mortgage match) is `"Mortgage Payment"` instead: it's split like the house, so `mortgage_payment_my_share_percent` of it comes out of your share and it stays out of that total.
2. `shared_bill_prefixes` (the start of the description of a recurring bill split 50/50, e.g. a phone bill or HOA dues and the payment processor's fee) → `"Shared"`: half the amount counts toward your totals. Checked before interest so a payee with "interest" in its name isn't mistaken for interest earned.
3. `_INTEREST_DESCRIPTION_PATTERN` (the word "interest", case-insensitive) → `"Interest"`, split 50/50.
4. `joint_account_matchers` (bare account-number digits or institution name identifying the *other* tracked joint account) → `"Joint Internal"` - money moving between the two tracked accounts isn't new money and must not be double-counted as a contribution on the receiving leg.
5. `personal_account_matchers` (bare account-number digits of accounts solely owned by you) or `my_payroll_matchers` (your employer's name on a payroll deposit split straight into a joint account) → `"Mine"`.
6. `spouse_matchers` (your spouse's employer on their payroll deposits, or their accounts' digits) → `"Spouse"`: $0 toward your totals, like `"Unclassified"`, but not counted as needing review.
7. Anything else → `"Unclassified"` - deliberately fails closed (excluded from your totals) rather than guessing, since an unrecognized source is exactly as likely to be your spouse's future contributions as it is a one-off wire transfer.

Matchers are bare digit sequences (e.g. `"1234"`, not `"XXXXXX1234"`) because different institutions mask account numbers differently in their transaction descriptions - e.g. `"XXXXXX1234"` at one, `"****1234"` at another. They're matched case-insensitively.

`Override Classification` also accepts a plain number instead of a label (e.g. `60`) for a one-off transaction that's a partial split rather than entirely yours or entirely excluded - e.g. a jointly-owed expense split 60/40, where the `My Contribution` formula computes `Amount * Override / 100`. `ISNUMBER()` in the sheet formula distinguishes this from the text labels.

**Tracking start date** (`start_date`, `LEDGER_START_DATE` in the code): both joint accounts were solely yours right up to this date, so instead of reconstructing history from SimpleFIN's limited transaction retention (observed: roughly the last couple months for these accounts), each account's balance *as of the end of this date* is captured once with a manual `SEED-<account-id>` row (`Transaction ID` not starting with `TRN-`, `Override Classification` = `Mine`, `Amount` = that account's balance at seed time) added directly to the sheet - see the archived repo's history for the one-off script used to create them. Two things enforce the cutover on every run: `build_ledger_df()` drops any existing row dated before `LEDGER_START_DATE`, and transactions are only ever fetched starting the day *after* it (fetching the seed date itself would double-count a same-day transaction that's already baked into the seeded balance). Moving the start date later requires re-seeding both rows with fresh balances.

**Manual review**: the `Override Classification` column is the only thing preserved across reruns - everything else is recomputed from the stored `Description` each run, so edits to the matcher lists apply retroactively without a backfill script. Set it on any `"Unclassified"` row (or to correct a misclassification, or to apply a partial-split percentage) to override `Effective Classification` for that row.

**Sheet layout** (`joint_account_ledger` tab), like the Stocks tab: a summary row at the top (labels in row 2, values in row 3, columns A-H, from `summary_cells()`): `Joint Balance Total`, `My Current Balance (Contributions + Interest)`, `Spouse Current Balance`, `Owed by Spouse (record in Splitwise)`, `My Contributions Total`, `My Interest Share Total`, `My Extra Mortgage Principal Paid`, `Unclassified $ Needing Review`. The transactions table has its header in `HEADER_ROW` (5) and rows from `FIRST_ROW` (6): `Transaction ID`, `Date`, `Account`, `Description`, `Amount`, `Suggested Classification`, `Override Classification`, plus formula columns `Effective Classification`, `My Contribution`, `Interest (Total)`, `My Interest Share` (A-K), then `Spouse Share`, `My Running Balance`, `Spouse Running Balance`, `Spouse Share Covered`, `Owed by Spouse (Splitwise)` (L-P, from `build_balance_columns_df()`, written by a second `write_to_sheets(..., start=(5, 12), clear=False)` call). The run reads the tab back with `read_from_sheets(..., header_label="Transaction ID")`, which finds the header row wherever it is (so a tab in the older layout, table from row 1, reads the same) and raises if the tab has content but no header, rather than rebuilding it from SimpleFIN's ~90 days and losing the seed rows and overrides. The Budget sheet's Net Worth tab reads the table by position, `IMPORTRANGE(..., "joint_account_ledger!C6:K")` for each joint account's `I`+`K` (your balance in it) and `B6:H` for extra principal, so moving the table means updating those formulas. Spouse Share is the part of each amount that isn't yours. The spouse's running balance never goes below zero: on a bill, their share is paid from their balance as far as it goes (`Spouse Share Covered`), and the rest, which your money paid, is `Owed by Spouse` - the one amount to record in Splitwise for that bill. Once it's in Splitwise it's a debt there rather than a negative balance here, so their later deposits stay theirs instead of paying it back a second time. My Running Balance is your contributions and interest less what they owe, so the two running balances add up to the joint balance; the summary's `My Current Balance` (which the Net Worth tab's per-account `I`+`K` sums match) still includes what they owe, and it minus `Owed by Spouse` is your money in the accounts. **Where their balance sits** (optional, `balance_accounts` in the household config: a list of `{"label", "match", "mortgage"}`, `match` being a piece of the account's SimpleFIN name, e.g. its last four digits): the combined Spouse Current Balance hides that the accounts are for different things (say household savings and the mortgage account). Each configured account gets a column after P (`Spouse Balance - <label>`, from `build_balance_columns_df()`): their running balance in that account alone, with the same never-below-zero rule, and a transfer between the joint accounts moves their balance with it (override a transfer that was your own money). The summary row then continues past H with each account's current spouse balance and, for the account marked `mortgage`, their share of its bills per month (the last 90 days of negative Spouse Share rows in that account, transfers left out, over 3), the months of those bills their balance covers, and `Mortgage Account Status`: `AT RISK` under `mortgage_cushion_months` (default 2), else `OK` (`no bills yet` with none). The per-account balances needn't add up to Spouse Current Balance once one account is short while another isn't. Without `balance_accounts` none of this is written. A bill the matchers don't know, like a property tax paid from a joint account, is Unclassified until its Override Classification is set, e.g. `60` for a 60/40 split. Unclassified rows count for neither of you until overridden. Runs automatically as the second step of `.github/workflows/simplefin_export.yml` (see "GitHub Actions: SimpleFIN export" above); can also be run manually with `python -m src.joint_account_ledger`.

## Architecture

### SimpleFIN → Sheets pipeline

```
src/simplefin_to_sheets.py
  ├── src/external_services/simplefin.py       # get_bank_accounts - raw SimpleFIN Bridge client
  ├── src/external_services/google_sheets.py   # write_to_sheets
  └── src/simplefin_portfolios.py              # brokerage tabs (column labels in src/constants/portfolio_columns.py)
```

**Data flow:**
1. `export_bank_accounts_to_sheets()` reads the `SIMPLEFIN_ACCESS_URL` env var; if unset, it logs an error and returns without writing anything (there's nothing to fetch without it). Otherwise it fetches the accounts once and builds both output tabs from that one response.
2. `get_bank_accounts()` in `src/external_services/simplefin.py` splits the Basic Auth credentials out of the Access URL (SimpleFIN embeds them as `https://user:pass@host/...` — `requests` won't send credentials left in the URL itself) and calls `GET {access_url}/accounts`. Any entries in the response's `errlist` (a per-account refresh failure, part of the SimpleFIN protocol) are logged as warnings rather than raised, since the rest of the account set is still usable.
3. `get_bank_accounts_as_df(accounts)` maps each account to `Institution` (`org.name`), `Account Name` (`name`), `Balance`, and `Balance As Of` (the `balance-date` unix timestamp converted to a date), skipping any account with no balance, sorted by Institution then Account Name.
4. Writes the result to a single `bank_accounts_dump` worksheet, covering every linked account regardless of type (checking, savings, credit card, 401k, IRA) — which accounts appear is controlled entirely by what's linked in the Bridge itself, not by anything in this codebase. Credit card balances come back negative (amount owed); any sign conversion needed to match a liabilities section elsewhere happens in the consuming spreadsheet formula, not here.
5. `get_holdings_as_df(accounts)` flattens each account's optional `holdings` list (a SimpleFIN field populated by some brokerages) into one row per security: Institution, Account Name, Symbol, Description, Shares, Market Value, `Cost Basis (raw)`, `Purchase Price (raw)`, Currency, As Of. Cost basis and purchase price are written unmodified because the protocol says `cost_basis` is per-share but some brokerages (reportedly Fidelity, Vanguard, Schwab, E*Trade) send total cost, and which convention each linked institution uses hasn't been confirmed. It logs one line per account with its institution and holdings count (or "no holdings field"), deliberately without account names, symbols or amounts, so a workflow run's logs show which institutions report holdings without exposing positions. `add_quotes()` then appends `Price`, `Previous Close` and `Quote Date` (after `As Of`, so formulas reading the tab by column letter keep working) from one batched yfinance download of each symbol's last few daily closes (`get_quotes()` in `market_data.py`: the last close with a value and the one before it, so price minus previous close is today's move while the market is open and the last session's otherwise). The dashboards' Investments page turns them into 1-day changes. `with_google_finance_prices()` then rewrites Price and Previous Close, for the rows whose quote was kept, as `=IFERROR(GOOGLEFINANCE(<the row's Symbol cell>,"price"),<yfinance value>)` (and `"closeyest"`), so Google keeps them fresh between runs and the dashboards, which read the tab live, aren't limited to the run's age (Yahoo refuses lookups from Render's servers); the yfinance figure is the fallback for a symbol Google doesn't know. Quote Date stays the run's plain date, and Sector Mix is still gated on the yfinance quote. Rows without a kept quote stay blank. A quote is dropped (blank) when shares x price isn't within 30% of the holding's market value, so a symbol Yahoo knows as another security (a crypto ticker, a 401(k) fund code) can't show a wrong price; a failed lookup leaves the three columns blank rather than failing the export, and the log only counts quotes. Written to `holdings_dump` *after* `bank_accounts_dump`, so a holdings failure can't block the balances tab. `holdings_dump` is written with `write_to_sheets(..., create_if_missing=True)`, so unlike the other dump tabs it doesn't need to be created by hand; every other caller keeps the default of failing on a missing tab, so a typo'd tab name doesn't silently create a stray one.

   `add_sector_mix()` then appends `Sector Mix` (after `Quote Date`): per symbol, `get_sector_mix()` asks yfinance for the security's sectors, written as `Technology:0.31|Healthcare:0.12` largest first. A stock is all in its own sector; an ETF or mutual fund is spread by its sector weightings (which can add up to under 1 when part of the fund isn't equities). Only a holding whose quote was kept is looked up, so a symbol Yahoo means differently (a 401(k) fund code) gets no sectors; crypto, bond funds and unknown symbols are blank, and so is everything on a failed lookup. The dashboards' diversification section reads the column and leaves blanks out. A holding can also be given a proxy: the household config's `sector_proxies` maps a symbol to a public ticker whose sectors stand in for it (`{"ACMEIDX": "SPY"}`), for what Yahoo doesn't list, like the funds in a 401(k) plan; it's looked up even with no quote, and the proxy's sectors are written on every row of that symbol. Logs counts only (lookups and how many were via proxies).

6. `export_portfolios_to_sheets(accounts)` in `src/simplefin_portfolios.py` runs last and rebuilds the brokerage tabs in the same column layout as their original pipelines (`src/constants/portfolio_columns.py`). Accounts are routed by case-insensitive substring of org name and account name, not hard-coded account ids:
   - **Robinhood** (org contains "robinhood"): the account whose name contains "crypto" goes to `RH_crypto_dump`. The other Robinhood accounts' holdings are split into `RH_stock_dump`/`RH_etf_dump` by yfinance `quoteType`, and their balance minus holdings market value goes to `RH_cash_dump`.
   - **Wells Fargo** (org contains "wells fargo"): the account(s) reporting holdings are split into `WF_stock_dump`/`WF_etf_dump`, and the brokerage cash sweep account (`PREFER_AVAILABLE_BALANCE_ACCOUNT_IDS`) goes to `WF_cash_dump`. Both tabs add a `Dividend Portfolio` column (I) after the WellsTrade columns, for picking a dividend portfolio out of the brokerage: you tick it (a checkbox, or TRUE/yes/x typed in), and since the tabs are rewritten every run, `_ticked_symbols()` reads the ticked symbols back from the live tabs first and `build_wf_df()` writes TRUE for them again (blank for the rest). A failed read stops the Wells Fargo export instead of writing the tabs without the ticks. A ticked symbol that's sold drops off with its row.
   - **Fidelity** (org contains "fidelity"): only the account whose name contains "roth" goes to `fidelity_dump`, through `write_fidelity_positions_to_sheets()`, which re-applies the hand-entered stop prices (read back from the live tab by Symbol) and injects the R-multiple formulas (`R Value` = F-B, `Current R Multiple` = ((J/I)-F)/C, `Stop R Multiple` = (A-F)/C). YTD realized P&L is then fetched with `sync_fidelity_account_history_from_drive()` and written by `write_ytd_realized_pnl_to_sheets()`.

   **Dividend ledger** (`src/dividend_ledger.py`, run by `_export_dividends()` as the last step of `export_portfolios_to_sheets()`, after the brokerage tabs whose YTD cells it writes): SimpleFIN only returns ~90 days of transactions, so the main fetch asks for 90 days (`start-date`), and each run merges the dividends it finds into the persistent `dividends_ledger` tab (Transaction ID, Posted, Institution, Account Name, Security, Description, Amount, Symbol), keyed by transaction id. The table's header is in row 6 (`HEADER_ROW`), under a summary from `summary_cells()`: a column per account plus Total, with SUMIFS formulas for this year's dividends (row 3) and all time (row 4). The run reads the tab back with `read_from_sheets(..., header_label="Transaction ID")`, which finds the header wherever it is and drops blank rows. Symbol is the ticker, for totalling by ticker elsewhere (e.g. `SUMIFS(dividends_ledger!$G$7:$G, dividends_ledger!$H$7:$H, <ticker>, ...)`): Fidelity's Security already is one, and a Wells Fargo row is matched to the brokerage's current holdings by `match_symbol()`, word by word from the start of the name until one holding is left (WellsTrade abbreviates, e.g. `ACME WHSL CORP NEW COM` for `Acme Wholesale Corp`). A Symbol already in the tab is kept, so one typed by hand for a position since sold stays. Existing rows are never rewritten, and the history grows run over run. That also means a hand-added row survives, e.g. a one-off seed for dividends received before the ledger started (any unique Transaction ID, an Institution of `Wells Fargo` or `Fidelity`, and an Amount). Each institution describes dividends differently, so each has its own matcher:
   - **Wells Fargo** (`wells_fargo_dividend()`, only accounts with holdings, so checking/savings are never scanned): WellsTrade never says "dividend". A dividend is a positive amount whose description is `<SECURITY NAME> <MMDDYY pay date> <shares>` (e.g. `MICROSOFT CORP 100126 100` for +$25.00; the date is sometimes partly masked, as in `XXX426`), usually followed by an equal negative entry when it's reinvested. Cash sweep interest has the same shape (`BANK DEPOSIT SWEEP 093026 24`) and is excluded.
   - **Fidelity** (`fidelity_dividend()`, all Fidelity accounts): `DIVIDEND RECEIVED <name> (<SYMBOL>) (Cash)`. Amounts are stored as absolute values because SimpleFIN's signs for Fidelity flip partway through the history.

   **Interest ledger** (`src/interest_ledger.py`, run by `_export_interest()` as the step after dividends): the same persistent-ledger design for interest earned, in the `interest_ledger` tab (Transaction ID, Posted, Institution, Account Name, Description, Amount; header in row 6 under a by-account YTD / all-time summary), reusing `merge_ledger()` and `summary_cells()` from `dividend_ledger.py` with this tab's columns. Unlike dividends it scans every linked account, with `interest_earned()` deciding per account: the Wells Fargo brokerage's `BANK DEPOSIT SWEEP` rows (the cash sweep the dividend matcher excludes), Fidelity's `INTEREST EARNED ...` (absolute value, since its signs flip), and elsewhere a positive amount whose description has the word "interest" or "INT PMT" (Synchrony). Accounts with a negative balance and descriptions with charge, mortgage, loan or principal are skipped, so interest paid is never counted as earned. Joint accounts are recorded at their full amount (the joint ledger does the 50/50 split). Runs as `interest` in `EXPORT_ONLY`; reads the live ledger on a preview run, and a failed read raises rather than rewriting from ~90 days.

   Each institution's YTD total (this year's ledger rows) goes next to its positions: `WF_stock_dump!J1`/`K1` (outside the A-I table) and `fidelity_dump!L2`/`M2`. The ledger is read from the live tab even on preview runs. A failed read raises rather than reading as empty, so a transient error can't rewrite the ledger with only 90 days of rows.

   **Cost basis**: SimpleFIN's `cost_basis` comes back as 0 for these institutions, so `purchase_price` (per share) is used for every "Avg Price"/"Average Cost Basis" column. Robinhood crypto reports no `purchase_price` either, so any holding without one keeps the last known cost per share from the live tab (`_known_costs()`/`_with_known_costs()`; always the live tab, even on a preview run). Dead holdings are dropped (`_is_dead()`): $0 market value plus either 0 shares (a closed position SimpleFIN still reports) or no cost (e.g. an escrow placeholder like `ACME CORP ESC`, with shares but no value or cost). A real position missing a quote still has a cost, and Robinhood crypto has a value, so both are kept.

   **yfinance fills in what SimpleFIN doesn't carry** (`get_security_info()`/`get_dividend_history()` in `market_data.py`): ETF vs. stock, sector/industry/description, and `dividendRate`, falling back to the trailing 12 months of per-share dividends for ETFs, which don't report one. Wells Fargo's DVD Rate is the annual per-share dividend, and Est. Annual Yield is a fraction (0.0266 for 2.66%, as in the WellsTrade export) of the price implied by market value / shares. Robinhood's DVD Rate is annual / 4, the same quarterly normalization as before. The Robinhood received-dividend columns (Last Quarterly Dividend, Last Year's DVD, YTD DVD) are estimates: per-share dividends by ex-date times the *current* share count. Total DVD Paid (all-time) can't be derived and is left blank.

   **Failure handling**: a missing source account (e.g. a refresh failure dropped it) skips that tab rather than wiping it, and Wells Fargo's brokerage is identified by having holdings, so the same applies to a holdings-less glitch. If yfinance can't look up *any* symbol (Yahoo unreachable), the stock/ETF split raises instead of filing every ETF under stocks. Crypto and cash tabs are written first, since they don't depend on yfinance. Each institution runs independently; failures are logged and re-raised together at the end, so the workflow run shows red.

### Shared FIFO P&L engine (`src/pnl_calculator.py`)

- `parse_history()`: parses a Fidelity `Accounts_History_YYYY.csv` (path or raw bytes) into a clean DataFrame. Locates the "Run Date" header row dynamically (Fidelity prepends a variable number of preamble lines), cleans currency columns, and sorts chronologically — same-day ties sort buys before sells so same-day buy+sell pairs match correctly.
- `calculate_ytd_pnl()`: FIFO-matches `"YOU BOUGHT"`/`"YOU SOLD"` rows per symbol. Returns one entry per matched lot (a sale spanning multiple buy lots produces multiple entries), each with `symbol`, `buy_date`, `sell_date`, `qty`, `buy_price`, `sell_price`, `proceeds`, `cost`, `gain_loss`, `pct_gain`. Unmatched sells (bought before the history window) are returned separately as `missing_cost_basis`.
- Covered by `tests/test_pnl_calculator.py`. Not wired into the main pipeline.

### Interactive P&L dashboard (`src/pnl_tracker.py`)

A marimo app built on `src/pnl_calculator.py`: upload a Fidelity `Accounts_History_YYYY.csv` through the UI, and it renders realized P&L by ticker, best/worst trades by % gain, longest/shortest holds, a monthly breakdown, a per-ticker drill-down, and — as the final section — a weekly realized P&L chart benchmarked against the S&P 500. Excludes a fixed set of index-fund/cash-sweep tickers and non-standard symbols before matching. Run with `marimo run src/pnl_tracker.py`. The dashboard cells (upload parsing, tables) are not covered by the test suite; the weekly chart's data pipeline is covered indirectly via `tests/test_market_data.py`.

**Weekly P&L vs. S&P 500 chart**: realized P&L is bucketed into Friday-anchored weekly periods (`dt.to_period("W-FRI")`) and reindexed across every week of the trade year (~52-53 points), so weeks with no closed trades show as a zero bar rather than being omitted — this keeps the x-axis continuous and comparable week-to-week. `src/external_services/market_data.py`'s `get_sp500_weekly_returns()` fetches SPY weekly closes via `yfinance` (native `interval="1wk"` bars, indexed by each week's Monday) and computes week-over-week % returns keyed by the same `W-FRI` period, so it merges directly onto the realized-P&L series. This mirrors the approach the sibling `SwingTradeScreener` repo already relies on in production for its own SPY benchmark (`screener/screener.py`'s `download_histories()`), which handles Yahoo Finance's session/cookie requirements internally. Two alternatives were tried and rejected first: Stooq's CSV endpoint is gated behind a JS proof-of-work bot check a plain HTTP client can't solve (confirmed with and without a browser User-Agent), and FRED's daily SP500 series works but needed manual daily-to-weekly resampling that yfinance's native weekly bars avoid. On any fetch failure (e.g. no network access) it returns an empty DataFrame and the chart silently drops the S&P 500 overlay rather than failing the whole dashboard. The chart itself is hand-rolled inline SVG (bars for weekly $ P&L, a line for weekly S&P 500 % return on a shared zero-centered scale) rather than a charting library, consistent with the rest of the dashboard's hand-rolled HTML/CSS.

**Replay the year**: below the main dashboard, a Months/Weeks toggle and a slider step through the year, and two tiles show realized P&L and win rate (closed lots with a gain / all closed lots) *through* the chosen period, with that period's own change and the lots counted. `pnl_calculator.replay_periods()` builds the table (one row per month, or per `W-FRI` week, from January 1 to today or December 31, empty periods included; cumulative columns carry the state), covered by `tests/test_pnl_calculator.py`. The slider is a plain `mo.ui.slider` over row positions, re-rendering the tiles cell, so it needs no anywidget.

### P&L tracker server (`src/dashboard_server.py`, `src/dashboard_nav.py`)

Render's `pnl-tracker` service runs `uvicorn --factory src.dashboard_server:create_app`, which serves `src/pnl_tracker.py` at `/` with `marimo.create_asgi_app()`, wrapped in `PasswordGate`. The gate is used instead of marimo's own token login so it matches the Yearly Overview / Net Worth site in FinanceDashboards, which keeps a copy of this file. The gate: a `/login` page (password = `FINANCE_TOKEN`, compared with `hmac.compare_digest`, a 1s delay on a wrong guess), then one `itsdangerous`-signed, HttpOnly, SameSite=Lax cookie valid for every path for 1 day (the expiry is also enforced when the cookie is checked, not just by the browser). It's `Secure` when Render forwards `x-forwarded-proto: https`, and it's signed with a key derived from the password, so changing the password logs everyone out. Websockets without the cookie are closed with 1008. The `next` redirect only accepts same-site paths. `create_app()` refuses to start without a password. Covered by `tests/test_dashboard_server.py`. The service's credentials on Render are a secret file, found through the `GSHEETS_AUTH_FILE` env var (defaults to `data/gsheets_authentication.json`, so every other pipeline is unaffected).

The Swing Trading page has no menu bar: its links were same-tab navigations that cluttered the browser's back history, so the page is just the dashboard. `src/dashboard_nav.py` (`nav_html()`, covered by `tests/test_dashboard_nav.py`) is still there, but the notebook doesn't call it.

`.marimo.toml` at the repo root (`[display] theme = "dark"`) makes marimo's own frame and widgets dark, to match the dashboard's styling. marimo finds it by searching up from the working directory, so start the server from the repo root (Render does). The P&L tracker's tables sit in a `<details class="t-collapsible">` fold under each section title, closed by default, with a count and a headline figure in the summary line; charts and the drill-down stay open.

The P&L tracker loads the newest `Accounts_History` CSV from the Fidelity Drive folder (`FIDELITY_DRIVE_FOLDER_ID`) through `fidelity_parser.latest_account_history_from_drive()` (`find_latest_matching_file()` + `download_file()` in `google_drive.py`). It shows the file's name and modified date, and an uploaded CSV takes priority. A Drive error is shown next to the upload widget instead of failing the page. In the html-wasm build the import fails and upload is the only source.

## Constants layer (`src/constants/`)

- `gsheets.py`: spreadsheet and worksheet names, and the env var names the pipelines read.
- `paths.py`: local path of the Fidelity account-history CSV.
- `portfolio_columns.py`: the Robinhood and Wells Fargo tabs' column labels, in the order the sheet's formulas expect. Change a label or the order only together with those formulas.

## Google Sheets layout

All data lands in a single spreadsheet named `RH_Sheets` (configured in `src/constants/gsheets.py`):

| Worksheet | Source | Content |
|---|---|---|
| `RH_stock_dump` | SimpleFIN (Robinhood) | Stocks |
| `RH_etf_dump` | SimpleFIN (Robinhood) | ETFs (yfinance `quoteType`) |
| `RH_crypto_dump` | SimpleFIN (Robinhood) | Crypto positions |
| `RH_cash_dump` | SimpleFIN (Robinhood) | Available cash |
| `fidelity_dump` | SimpleFIN (Fidelity) | Fidelity Roth positions + stop-price columns, YTD realized P&L from the history CSV |
| `WF_stock_dump` | SimpleFIN (Wells Fargo) | Wells Fargo stocks |
| `WF_etf_dump` | SimpleFIN (Wells Fargo) | Wells Fargo ETFs |
| `WF_cash_dump` | SimpleFIN (Wells Fargo) | Wells Fargo uninvested cash |
| `bank_accounts_dump` | SimpleFIN Bridge | Every linked account's balance (checking, savings, credit cards, 401k/IRA) |
| `holdings_dump` | SimpleFIN Bridge, yfinance | One row per security in any linked account whose institution reports holdings, plus its latest price, previous close and quote date |
| `dividends_ledger` | SimpleFIN Bridge | Persistent ledger of Wells Fargo and Fidelity dividends (grows run over run) |
| `interest_ledger` | SimpleFIN Bridge | Persistent ledger of interest earned across all linked accounts (grows run over run) |
| `joint_account_ledger` | SimpleFIN Bridge (transactions) | Per-spouse contribution/interest split for the two tracked joint accounts - see "Joint Account Ledger" above |

## Key conventions

- **Personal data stays out of the repo.** Account ids and digits, employer and payee names, and dates or splits that identify the household go in the household config, never in code, tests or docs. Test data is made up.
- **Logs**: Actions logs are public, so log counts and tab names, not account names, symbols, descriptions or amounts.

- **pandas `2.2.0`** is pinned in `requirements.txt`; upgrade it deliberately and run the tests.
- **Test suite**: `pytest tests/ -v` runs 205 tests across 11 files covering all major modules. Tests mock all external I/O (SimpleFIN, Google Sheets and Drive, yfinance). The spreadsheet formula tests recalculate in LibreOffice and are skipped without `libreoffice-calc`; `openpyxl` is in `requirements-dev.txt` for them, and their helpers are in `tests/_libreoffice.py`. Add `cffi` if `cryptography` raises a `PanicException` at import time in a new environment. To check a change end to end, run the SimpleFIN workflow manually with **preview** ticked.

"""Which export steps a run does. The EXPORT_ONLY env var is a comma-separated
list of step names; unset or empty runs every step, as scheduled runs do. A
manual run can name just the steps (and so the tabs) it wants to check, e.g.
EXPORT_ONLY=holdings,wells_fargo with a preview suffix writes only
holdings_dump and WF_*_preview, leaving every other tab untouched and no
other preview tab created."""

import os

from src.constants.gsheets import EXPORT_ONLY_ENV_VAR

# Step name -> the tabs it writes
STEPS = {
    "bank_accounts": "bank_accounts_dump",
    "holdings": "holdings_dump",
    "robinhood": "RH_stock_dump, RH_etf_dump, RH_crypto_dump, RH_cash_dump",
    "wells_fargo": "WF_stock_dump, WF_etf_dump, WF_cash_dump",
    "fidelity": "fidelity_dump",
    "dividends": "dividends_ledger and the YTD dividend cells in the WF and Fidelity tabs",
    "interest": "interest_ledger",
    "txn_debug": "txn_debug (temporary diagnostic, see DEBUG_TXN_MATCH)",
    "joint_ledger": "joint_account_ledger",
}


def selected_steps() -> set[str] | None:
    """The steps named in EXPORT_ONLY, or None for all of them. An unknown
    name raises, so a typo doesn't quietly run nothing."""
    raw = os.getenv(EXPORT_ONLY_ENV_VAR, "")
    names = {n.strip().lower() for n in raw.split(",") if n.strip()}
    if not names:
        return None
    unknown = names - set(STEPS)
    if unknown:
        raise ValueError(
            f"Unknown {EXPORT_ONLY_ENV_VAR} step(s): {', '.join(sorted(unknown))}. "
            f"Choose from: {', '.join(STEPS)}"
        )
    return names


def selected(step: str) -> bool:
    """Whether this run should do the step."""
    if step not in STEPS:
        raise KeyError(step)
    chosen = selected_steps()
    return chosen is None or step in chosen

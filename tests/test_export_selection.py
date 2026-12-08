import pytest

from src import export_selection as sel


class TestSelected:
    def test_every_step_runs_when_unset_or_blank(self, monkeypatch):
        monkeypatch.delenv("EXPORT_ONLY", raising=False)
        assert all(sel.selected(s) for s in sel.STEPS)
        monkeypatch.setenv("EXPORT_ONLY", " , ")
        assert all(sel.selected(s) for s in sel.STEPS)

    def test_only_the_named_steps_run(self, monkeypatch):
        monkeypatch.setenv("EXPORT_ONLY", "Holdings, wells_fargo")

        assert sel.selected("holdings") and sel.selected("wells_fargo")
        assert not sel.selected("robinhood")
        assert not sel.selected("joint_ledger")

    def test_a_typo_raises_instead_of_running_nothing(self, monkeypatch):
        monkeypatch.setenv("EXPORT_ONLY", "holdings,wellsfargo")

        with pytest.raises(ValueError, match="wellsfargo"):
            sel.selected("holdings")

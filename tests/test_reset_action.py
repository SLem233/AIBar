from PySide6.QtWidgets import QApplication, QMessageBox

from aibar.providers.base import ResetTickets
from aibar.ui import reset_action


def test_cancel_never_starts_spend(monkeypatch):
    app = QApplication.instance() or QApplication([])
    ctl = reset_action.ResetAction(app)
    runs = []
    monkeypatch.setattr(reset_action, "_busy", True)
    monkeypatch.setattr(ctl, "_run", lambda *args: runs.append(args))
    monkeypatch.setattr(reset_action, "_message", lambda *args, **kwargs: QMessageBox.No)
    ctl._confirm(ResetTickets(1, "Аккаунт 2", "pool-2"), (("ocx",), "receipt"), "Codex Пул")
    assert not runs
    assert not reset_action._busy


def test_confirmation_dispatches_only_original_account(monkeypatch):
    app = QApplication.instance() or QApplication([])
    ctl = reset_action.ResetAction(app)
    runs = []
    monkeypatch.setattr(reset_action, "_busy", True)
    monkeypatch.setattr(ctl, "_run", lambda *args: runs.append(args))
    monkeypatch.setattr(reset_action, "_message", lambda *args, **kwargs: QMessageBox.Yes)
    prepared = (("ocx",), "coupon-1")
    ctl._confirm(ResetTickets(1, "", "grok-2"), prepared, "Grok")
    assert len(runs) == 1
    assert runs[0][0] == reset_action.opencodex.spend_grok_reset
    assert runs[0][2:] == (prepared, "grok-2")
    # Nested clicks while wait/confirmation/spending cannot dispatch new jobs.
    ctl.choose([ResetTickets(1, "", "grok-any")], "Grok")
    assert len(runs) == 1


def test_uncertain_result_blocks_another_attempt_in_other_panel(monkeypatch):
    app = QApplication.instance() or QApplication([])
    first = reset_action.ResetAction(app)
    second = reset_action.ResetAction(app)
    runs = []
    monkeypatch.setattr(reset_action, "_busy", True)
    monkeypatch.setattr(reset_action, "_BLOCKED", set())
    monkeypatch.setattr(reset_action, "_message", lambda *args, **kwargs: QMessageBox.Ok)
    monkeypatch.setattr(second, "_run", lambda *args: runs.append(args))
    ticket = ResetTickets(1, "Аккаунт 2", "pool-2")
    first._report(ticket, {}, "Codex Пул")
    second.choose([ticket], "Codex Пул")
    assert not runs
    assert ("Codex Пул", "pool-2") in reset_action._BLOCKED

"""User-confirmed reset via the installed, documented OpenCodex CLI."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from ..providers import opencodex

_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="reset-ticket")
_BLOCKED = set()
_busy = False
_controller = None


def controller():
    # The hover panel can close or recreate its cards while a dialog is open.
    global _controller
    if _controller is None:
        _controller = ResetAction(QApplication.instance())
    return _controller


def _message(icon, text, buttons=QMessageBox.Ok, *, name="Codex"):
    box = QMessageBox(icon, f"Сброс {name}", text, buttons)
    box.setTextFormat(Qt.PlainText)
    box.setWindowFlag(Qt.WindowStaysOnTopHint)
    box.setWindowModality(Qt.ApplicationModal)
    if buttons & QMessageBox.No:
        box.setDefaultButton(QMessageBox.No)
    return box.exec()


class ResetAction(QObject):
    refresh_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self._job = None

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._finish)

    def _run(self, function, callback, *args):
        self._job = (_WORKER.submit(function, *args), callback)
        self._timer.start()

    def _finish(self):
        if not self._job or not self._job[0].done():
            return
        future, callback = self._job
        self._job = None
        self._timer.stop()
        try:
            result = future.result()
        except Exception:
            result = None
        callback(result)

    def choose(self, tickets, provider):
        global _busy
        if _busy or provider not in ("Codex Пул", "Grok"):
            return
        available = [ticket for ticket in tickets if ticket.account_ref and ticket.count]
        options = [t for t in available if (provider, t.account_ref) not in _BLOCKED]
        if not options:
            if available:
                _busy = True
                _message(QMessageBox.Warning,
                         "Проверьте результат предыдущего сброса в OpenCodex.",
                         name="Grok" if provider == "Grok" else "Codex")
                _busy = False
            return
        _busy = True
        ticket = options[0]
        if len(options) > 1:
            labels = [f"{t.label} ({t.count})" for t in options]
            dialog = QInputDialog()
            dialog.setWindowTitle("Сброс Grok" if provider == "Grok" else "Сброс Codex")
            dialog.setLabelText("Аккаунт:")
            dialog.setComboBoxItems(labels)
            dialog.setComboBoxEditable(False)
            dialog.setWindowFlag(Qt.WindowStaysOnTopHint)
            dialog.setWindowModality(Qt.ApplicationModal)
            if not dialog.exec():
                _busy = False
                return
            ticket = options[labels.index(dialog.textValue())]
        prepare = opencodex.prepare_grok_reset if provider == "Grok" else opencodex.prepare_reset
        self._run(prepare, lambda prepared: self._confirm(ticket, prepared, provider), ticket.account_ref)

    def _confirm(self, ticket, prepared, provider):
        global _busy
        name = "Grok" if provider == "Grok" else "Codex"
        if not prepared or (ticket.target_digest and
                            opencodex.target_digest(prepared[1]) != ticket.target_digest):
            self.refresh_requested.emit()
            _message(QMessageBox.Information,
                "Аккаунт или билет не удалось подтвердить. Сброс не выполнялся. Проверьте обновлённый баланс.", name=name)
            _busy = False
            return
        answer = _message(
            QMessageBox.Question,
            f"Потратить один билет ({ticket.label or name})? Это действие нельзя отменить.",
            QMessageBox.Yes | QMessageBox.No, name=name,
        )
        if answer == QMessageBox.Yes:
            spend = opencodex.spend_grok_reset if provider == "Grok" else opencodex.spend_reset
            self._run(spend, lambda reply: self._report(ticket, reply, provider),
                      prepared, ticket.account_ref)
        else:
            _busy = False

    def _report(self, ticket, reply, provider):
        global _busy
        self.refresh_requested.emit()
        name = "Grok" if provider == "Grok" else "Codex"
        code = reply.get("code") if isinstance(reply, dict) else None
        if code in ("reset", "already_redeemed"):
            _message(QMessageBox.Information, "OpenCodex подтвердил сброс.", name=name)
        elif code in ("nothing_to_reset", "no_credit"):
            _message(QMessageBox.Information, "Сброс не выполнен: нет подходящего лимита или билета.", name=name)
        else:
            _BLOCKED.add((provider, ticket.account_ref))
            operation = reply.get("operationId") if isinstance(reply, dict) else None
            detail = f"\nID операции для проверки: {operation}" if operation else ""
            _message(QMessageBox.Warning,
                "Результат не подтверждён. Не повторяйте сброс до проверки в OpenCodex." + detail, name=name)
        _busy = False

"""Вкладка продлений Codex Пул и общие поля даты и периода."""

import threading
from html import escape

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .. import theme
from ..providers import codex_pool
from ..providers.base import PoolAccount, parse_user_date


def renewal_fields(raw: str, cycle: str) -> tuple[QLineEdit, QComboBox]:
    date_edit = QLineEdit(raw)
    date_edit.setPlaceholderText("дд.мм.гггг")
    date_edit.setToolTip("Дата ближайшего продления. Прошедшая дата сдвигается на период автоматически.")
    period = QComboBox()
    for value, label in (("month", "месяц"), ("quarter", "квартал"), ("year", "год")):
        period.addItem(label, value)
    period.setCurrentIndex(max(0, period.findData(cycle)))
    return date_edit, period


class _Discovery(QObject):
    finished = Signal(list)

    def run(self):
        try:
            result = codex_pool.discover()
        except (OSError, ValueError, RuntimeError):
            result = []
        self.finished.emit(result)


class PoolBillingTab(QWidget):
    def __init__(self, cfg: dict, accounts: list[PoolAccount], enabled: QCheckBox):
        super().__init__()
        self.fields = {}
        self._edits = {}
        saved = cfg.get("codex_pool_renewals")
        self._saved = saved if isinstance(saved, dict) else {}
        self._discovery = _Discovery()
        self._discovery.finished.connect(self._show_accounts)
        self._requested = False
        self.refresh = QPushButton("Обновить список")
        self.refresh.clicked.connect(self._load)
        check = QCheckBox("Показывать Codex Пул")
        check.setChecked(enabled.isChecked())
        enabled.toggled.connect(check.setChecked)
        check.toggled.connect(enabled.setChecked)
        top = QHBoxLayout()
        top.addWidget(check)
        top.addStretch()
        top.addWidget(self.refresh)

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet(f"QScrollArea, #accounts {{ background: {theme.PAGE}; }}")
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.message)
        layout.addWidget(self.scroll, 1)
        self._show_accounts(accounts)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.fields and not self._requested:
            self._load()

    def _load(self):
        self._requested = True
        self.refresh.setEnabled(False)
        self.message.setText("Получаем список аккаунтов OpenCodex…")
        threading.Thread(target=self._discovery.run, daemon=True).start()

    def _remember(self):
        for key, (edit, period) in self.fields.items():
            self._edits[key] = {"date": edit.text().strip(), "period": period.currentData()}

    def _show_accounts(self, accounts):
        self.refresh.setEnabled(True)
        self.message.setStyleSheet(f"color: {theme.TEXT_SECONDARY};")
        if not accounts:
            self.message.setText(
                "Список не получен. Сохранены предыдущие настройки." if self.fields else
                "Нет дополнительных аккаунтов. Добавьте их в OpenCodex и обновите список."
            )
            return
        self._remember()
        self.fields.clear()
        self.message.setText(
            "Укажите дату ближайшего продления для каждого аккаунта. "
            "Очистите дату, чтобы скрыть её на карточке."
        )
        host = QWidget()
        host.setObjectName("accounts")
        grid = QGridLayout(host)
        grid.setAlignment(Qt.AlignTop)
        grid.setContentsMargins(0, 6, 6, 0)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)
        for col, text in enumerate(("Аккаунт", "Продление", "Период")):
            header = QLabel(text)
            header.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
            grid.addWidget(header, 0, col)
        for i, account in enumerate(accounts, 1):
            entry = self._edits.get(account.key, self._saved.get(account.key))
            if not isinstance(entry, dict):
                entry = {}
            date_edit, period = renewal_fields(str(entry.get("date") or ""), entry.get("period"))
            date_edit.setAccessibleName(f"{account.label}, дата продления")
            period.setAccessibleName(f"{account.label}, период")
            date_edit.setClearButtonEnabled(True)
            date_edit.setFixedWidth(128)
            self.fields[account.key] = date_edit, period
            identity = QVBoxLayout()
            identity.setSpacing(1)
            identity.addWidget(QLabel(account.label))
            hint = QLabel()
            hint.setTextFormat(Qt.PlainText)
            hint.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
            caption = account.hint or f"ID · {account.key[:8]}"
            hint.setText(hint.fontMetrics().elidedText(caption, Qt.ElideMiddle, 175))
            hint.setToolTip(f"{escape(caption)} · {account.key[:8]}")
            identity.addWidget(hint)
            grid.addLayout(identity, i, 0)
            grid.addWidget(date_edit, i, 1)
            grid.addWidget(period, i, 2)
        self.scroll.setWidget(host)

    def valid(self) -> bool:
        for edit, _ in self.fields.values():
            text = edit.text().strip()
            if text and not parse_user_date(text):
                self.message.setText("Проверьте дату продления. Введите дату в формате дд.мм.гггг.")
                self.message.setStyleSheet(f"color: {theme.WARNING};")
                self.scroll.ensureWidgetVisible(edit)
                edit.setFocus()
                edit.selectAll()
                return False
        return True

    def apply_to(self, cfg: dict):
        self._remember()
        result = dict(self._saved)
        for key, entry in self._edits.items():
            if not entry["date"]:
                result.pop(key, None)
            elif parse_user_date(entry["date"]):
                result[key] = entry
        cfg["codex_pool_renewals"] = result

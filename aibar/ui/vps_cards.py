"""Компактные карточки серверов для обеих всплывающих панелей."""

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import theme
from ..vps import VpsStatus

RED = "#ff585e"
GREEN = "#55d693"
GAP = 6
HINTS = {
    "…": "Ожидаем первый ответ SSH",
    "OK": "SSH доступен",
    "Down": "SSH недоступен или истекло время ожидания",
    "Вход": "SSH отвечает, но нет доступа для чтения метрик",
    "Ключ": "Ключ сервера неизвестен или изменился",
    "SSH": "Не удалось выполнить проверку SSH",
}


def payment_dot(parent: QWidget) -> QFrame:
    dot = QFrame(parent)
    dot.setFixedSize(9, 9)
    dot.setStyleSheet(f"background: {RED}; border-radius: 4px; border: none;")
    dot.setToolTip("Срок оплаты VPS наступит в течение 10 дней или уже прошёл")
    dot.setAccessibleName(dot.toolTip())
    dot.hide()
    return dot


def title_font():
    font = QFont(theme.FONT_FAMILY)
    font.setPixelSize(13)
    font.setWeight(QFont.DemiBold)
    return font


def percent(value: int | None) -> str:
    return "—" if value is None else f"{value}%"


class VpsCard(QFrame):
    def __init__(self, item: VpsStatus | None, title_width: int):
        super().__init__()
        self.setObjectName("vpsCard")
        self.setFixedHeight(86)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 5, 7, 5)
        layout.setSpacing(1)
        self.title = QLabel()
        self.title.setTextFormat(Qt.PlainText)
        if item is None:
            self.title.setText("Free")
            self.title.setAlignment(Qt.AlignCenter)
            self.setObjectName("freeCard")
            layout.addWidget(self.title)
            return

        name = item.server.name
        self.title.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-size: 13px; font-weight: 600;")
        self.title.setText(QFontMetrics(title_font()).elidedText(name, Qt.ElideRight, title_width))
        self.title.setToolTip(escape(name))
        self.dot = payment_dot(self)
        self._row(self.title, self.dot)
        self.status = QLabel()
        self.paid = QLabel()
        self.paid.setStyleSheet("font-size: 11px;")
        self._row(self.status, self.paid)
        self.cpu, self.ram = QLabel(), QLabel()
        self.disk = QLabel()
        self.disk_bar = QProgressBar()
        # Полоса занимает остаток строки, без стандартного резерва под текст Qt.
        self.disk_bar.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.disk_bar.setRange(0, 100)
        self.disk_bar.setTextVisible(False)
        self.disk_bar.setFixedHeight(4)
        self.disk_bar.setAccessibleName("Заполнение системного раздела /")
        for label in (self.cpu, self.ram, self.disk):
            label.setStyleSheet(f"color: {theme.TEXT_SECONDARY}; font-size: 10px;")
        self._row(self.cpu, self.ram)
        disk_row = QHBoxLayout()
        disk_row.setSpacing(7)
        disk_row.addWidget(self.disk)
        disk_row.addWidget(self.disk_bar, 1)
        layout.addLayout(disk_row)
        self.update_status(item)

    def update_status(self, item: VpsStatus):
        self.dot.setVisible(item.due)
        reading = item.reading
        status = reading.status if reading else "…"
        color = {"OK": GREEN, "Down": RED, "…": theme.TEXT_MUTED}.get(status, theme.WARNING)
        self.status.setText(status)
        self.status.setStyleSheet(f"color: {color}; font-weight: 600; font-size: 11px;")
        self.status.setToolTip(HINTS[status])
        self.paid.setText(item.server.paid_until.strftime("%d.%m.%Y"))
        self.paid.setToolTip("Оплачено до " + self.paid.text())
        self.cpu.setText("CPU " + percent(reading.cpu if reading else None))
        self.ram.setText("RAM " + percent(reading.ram if reading else None))
        disk = reading.disk if reading else None
        self.disk.setText("HDD " + percent(disk))
        hint = "Заполнение системного раздела /" if disk is not None else "Нет данных о разделе /"
        self.disk.setToolTip(hint)
        self.disk_bar.setToolTip(hint)
        self.disk_bar.setVisible(disk is not None)
        if disk is not None:
            self.disk_bar.setValue(disk)
            color = RED if disk >= 90 else theme.WARNING if disk >= 80 else theme.SESSION
            self.disk_bar.setStyleSheet(
                f"QProgressBar {{ background: {theme.TRACK}; border: none; border-radius: 2px; }}"
                f"QProgressBar::chunk {{ background: {color}; border-radius: 2px; }}"
            )

    def _row(self, left, right):
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(left)
        row.addStretch()
        row.addWidget(right)
        self.layout().addLayout(row)


class VpsGrid(QWidget):
    def __init__(self):
        super().__init__()
        self.setStyleSheet(f"""
            #vpsCard {{ background: {theme.SURFACE}; border: 1px solid {theme.BORDER}; border-radius: 9px; }}
            #freeCard {{ border: 1px dashed {theme.TRACK}; border-radius: 9px; }}
            #freeCard QLabel {{ color: {theme.TEXT_MUTED}; font-size: 12px; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(GAP)
        header = QLabel("VPS")
        header.setObjectName("header")
        layout.addWidget(header)
        self.grid = QGridLayout()
        self.grid.setSpacing(GAP)
        layout.addLayout(self.grid)
        self.cards = []
        self._names = []
        self.hide()

    def set_items(self, items: list[VpsStatus], width: int) -> None:
        names = [item.server.name for item in items]
        if names == self._names:
            for card, item in zip(self.cards, items):
                card.update_status(item)
            return
        self._names = names
        for card in self.cards:
            self.grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards.clear()
        self.setVisible(bool(items))
        if not items:
            return
        # Место под поля, рамку и точку резервируем даже до наступления срока.
        metrics = QFontMetrics(title_font())
        longest = max(metrics.horizontalAdvance(s.server.name) for s in items)
        columns = 3 if longest + 29 <= (width - 2 * GAP) // 3 else 2
        title_width = (width - (columns - 1) * GAP) // columns - 29
        for col in range(3):
            self.grid.setColumnStretch(col, int(col < columns))
        for index, item in enumerate(items + [None] * (-len(items) % columns)):
            card = VpsCard(item, title_width)
            self.cards.append(card)
            self.grid.addWidget(card, index // columns, index % columns)
            card.show()  # учитываем новую ячейку до синхронного расчёта высоты окна

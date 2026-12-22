"""Панель с полной разбивкой по провайдерам — всплывает при наведении на виджет.

Живёт отдельным безрамочным окном рядом с виджетом: показывает те же карточки,
что и дашборд, но по всем провайдерам сразу, независимо от режима виджета.
Позицию панели и её жизненный цикл ведёт сам виджет (см. widget.py).
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter

from .. import theme
from .dashboard import DashboardWindow

WIDGET_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool


class HoverPanel(DashboardWindow):
    """Общий с дашбордом список карточек, но без захвата фокуса."""

    hover_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(WIDGET_FLAGS)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(self.styleSheet() + """
            #cardTitle { font-size: 15px; }
            #cardPlan { font-size: 12px; }
        """)

    # Keep the panel open while the mouse is over it
    def enterEvent(self, event) -> None:
        self.hover_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.hover_changed.emit(False)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        # Translucent frameless window: paint the rounded surface manually.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(255, 255, 255, 26))
        painter.setBrush(QColor(theme.PAGE))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)
        painter.end()

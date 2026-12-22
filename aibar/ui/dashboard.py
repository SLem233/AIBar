"""Popup dashboard window: one card per provider with gauge and window rows."""

from datetime import datetime
from html import escape

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, theme
from ..geoblock import PAUSED_MESSAGE
from ..providers.base import ProviderSnapshot, ResetTickets
from ..vps import VpsStatus
from .gauge import RadialGauge
from .renewals import (
    is_renewal_key, ordered_by_renewal, renewal_color, row_renewal_color, soonest_renewal,
)
from .reset_action import controller as reset_controller
from .vps_cards import VpsGrid

CHIP = '<span style="color:{color}; font-size:13px;">●</span>'

# Плотность карточки. Провайдеров уже одиннадцать, и высота окна упирается в
# экран, поэтому кольцо и поля ужаты до предела, за которым кольцо перестаёт
# читаться: три дорожки по 6 px плюс проценты в центре.
GAUGE_SIZE = 72

# Отступ от края экрана, который окно оставляет себе сверху и снизу.
SCREEN_MARGIN = 16
# Ниже этого списка карточек прокручивать уже нечего — окно просто маленькое.
MIN_CARDS_HEIGHT = 120

# Дата продления / конца подписки — в подвале карточки, у нижнего края рамки.
# Остальные extra (кредиты, расход) остаются со строками окон.


def cards_viewport_height(content: int, chrome: int, screen: int) -> int:
    """Высота видимой части списка карточек.

    Столько, сколько просит содержимое, но не выше остатка экрана после шапки,
    подвала и полей. Экран меньше минимума (или неизвестен) — отдаём минимум:
    лучше окно с прокруткой, чем окно нулевой высоты.
    """
    ceiling = screen - 2 * SCREEN_MARGIN - chrome
    return max(MIN_CARDS_HEIGHT, min(content, ceiling))


class ProviderCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")

        self.gauge = RadialGauge(size=GAUGE_SIZE)
        self.title = QLabel()
        self.title.setObjectName("cardTitle")
        self.title.setTextFormat(Qt.PlainText)
        self.plan = QLabel()
        self.plan.setObjectName("cardPlan")
        self.plan.setTextFormat(Qt.PlainText)
        self.plan.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.plan.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.tickets = QLabel()
        self.tickets.setObjectName("resetTickets")
        self.tickets.setTextFormat(Qt.PlainText)
        self.tickets.hide()
        self.ticket_button = QPushButton()
        self.ticket_button.setObjectName("resetTickets")
        self.ticket_button.hide()
        self.ticket_button.clicked.connect(self._ticket_clicked)
        self._ticket_rows = []
        self.ticket_actions = False
        self._ticket_source = ""

        self.rows = QGridLayout()
        self.footer_rows = QGridLayout()
        for grid in (self.rows, self.footer_rows):
            grid.setContentsMargins(0, 2, 0, 0)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(1)
            grid.setColumnStretch(0, 1)  # label column absorbs width changes

        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self.title)
        head.addWidget(self.tickets)
        head.addWidget(self.ticket_button)
        head.addWidget(self.plan, 1)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addLayout(head)
        right.addLayout(self.rows)
        right.addStretch()
        right.addLayout(self.footer_rows)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)
        layout.addWidget(self.gauge, alignment=Qt.AlignTop)
        layout.addLayout(right, stretch=1)

    def _clear_grid(self, grid: QGridLayout) -> None:
        while grid.count():
            item = grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

    def _clear_rows(self) -> None:
        self._clear_grid(self.rows)
        self._clear_grid(self.footer_rows)

    def _add_row(
        self,
        col0: str,
        col1: str = "",
        col2: str = "",
        tooltip: str = "",
        *,
        grid: QGridLayout | None = None,
    ) -> None:
        target = self.rows if grid is None else grid
        # QGridLayout.rowCount() never shrinks after takeAt(). Reuse the
        # emptied rows rather than extending the grid on every refresh.
        row = target.getItemPosition(target.count() - 1)[0] + 1 if target.count() else 0
        for col, text in enumerate((col0, col1, col2)):
            if not text:
                continue
            label = QLabel(text)
            label.setTextFormat(Qt.RichText)
            if tooltip and col == (2 if col2 else 1):
                label.setToolTip(tooltip)
            align = Qt.AlignLeft if col == 0 else Qt.AlignRight
            span = 2 if col == 1 and not col2 else 1
            target.addWidget(label, row, col, 1, span, alignment=align | Qt.AlignVCenter)
            label.show()

    def update_snapshot(self, snap: ProviderSnapshot, *, renewal_priority: bool = False) -> None:
        self.title.setText(snap.display_name)
        self.gauge.setEnabled(not snap.dimmed)
        self.plan.setText(snap.plan)
        self.plan.setToolTip(escape(snap.plan or ""))
        self.title.setToolTip(f"Источник: {snap.source}" if snap.source else "")
        self._update_tickets(snap)
        self._clear_rows()
        self.gauge.set_percents([w.used_percent for w in snap.windows])
        self.gauge.set_renewal_color(renewal_color(soonest_renewal(snap)) if renewal_priority else None)

        if snap.paused:
            notice = QLabel(f"⏸ {PAUSED_MESSAGE}")
            notice.setWordWrap(True)
            notice.setStyleSheet(f"color: {theme.WARNING};")
            self.rows.addWidget(notice, 0, 0, 1, 3)
            notice.show()
            # fall through: stale windows below stay visible

        if snap.error:
            error = QLabel(f"⚠ {snap.error}")
            error.setTextFormat(Qt.PlainText)
            error.setWordWrap(True)
            error.setStyleSheet(f"color: {theme.WARNING};")
            self.rows.addWidget(error, 0, 0, 1, 3)
            error.show()
        # A failed first quota fetch must not hide dates from local settings.
        quota_visible = not snap.error or snap.stale
        for i, window in enumerate(snap.windows if quota_visible else []):
            chip = CHIP.format(color=theme.RING_COLORS[i]) if i < 3 else "·"
            countdown = window.reset_countdown()
            self._add_row(
                f'{chip} <span style="color:{theme.TEXT_SECONDARY};">{escape(window.label)}</span>',
                f'<b style="color:{theme.TEXT_PRIMARY};">{window.used_percent:.0f}%</b>',
                f'<span style="color:{theme.TEXT_MUTED};">↺ {countdown}</span>'
                if countdown
                else "",
                tooltip=f"Сброс лимита через {countdown}" if countdown else "",
            )
        for key, value in snap.extra.items():
            if not quota_visible and not is_renewal_key(key):
                continue
            # Длинное пояснение к балансу не должно раздвигать весь список.
            text = str(value)
            metrics = self.fontMetrics()
            short = metrics.elidedText(text, Qt.ElideRight, 138)
            if short != text and " (" in text:
                short = metrics.elidedText(text.split(" (", 1)[0] + " ⚠", Qt.ElideRight, 138)
            warning = row_renewal_color(key, text) if renewal_priority else None
            self._add_row(
                f'<span style="color:{warning or theme.TEXT_MUTED};">{escape(str(key))}</span>',
                f'<span style="color:{warning or theme.TEXT_SECONDARY};">{escape(short)}</span>',
                grid=self.footer_rows if is_renewal_key(key) else self.rows,
                tooltip=escape(text) if short != text else "",
            )

    def _ticket_clicked(self):
        if self.ticket_button.isHidden():
            return
        if self._ticket_source == "Z.ai":
            QDesktopServices.openUrl(QUrl("https://zcode.z.ai/en/docs/usage-stats"))
        elif self.ticket_actions:
            reset_controller().choose(self._ticket_rows, self._ticket_source)

    def _update_tickets(self, snap: ProviderSnapshot) -> None:
        tickets = snap.reset_tickets if not (snap.paused or snap.stale or snap.error) else []
        self.tickets.hide()
        self.ticket_button.hide()
        if snap.provider == "Z.ai" and not tickets and not (snap.paused or snap.stale or snap.error):
            tickets = [ResetTickets(None, "5 часов"), ResetTickets(None, "Неделя")]
        self._ticket_rows = tickets
        self._ticket_source = snap.provider
        if not tickets:
            return
        counts = [str(t.count) if t.count is not None else "?" for t in tickets]
        lines = [f"{t.label}: {c}" if t.label else c for t, c in zip(tickets, counts)]
        description = "Доступно ручных сбросов · " + " · ".join(lines)
        if snap.source:
            description += f" · {snap.source}"
        active = self.ticket_actions and any(t.account_ref and t.count for t in tickets)
        if snap.provider == "Z.ai":
            if snap.source:
                description += " · Источник не передаёт баланс билетов ZCode."
            else:
                description += " · Только личный план, ответ по API-ключу. Баланс ZCode может отличаться."
            description += " Открыть инструкцию ZCode."
            active = True
        elif active:
            description += " · Выбрать аккаунт и подтвердить сброс"
        badge = self.ticket_button if active else self.tickets
        badge.setText("🎟 " + " / ".join(counts))
        badge.setToolTip(escape(description))
        badge.setAccessibleName(description)
        badge.show()


class DashboardWindow(QWidget):
    refresh_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.renewal_priority = False
        self.ticket_actions = False
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
        self.setFixedWidth(400)
        self.setStyleSheet(
            f"""
            DashboardWindow {{
                background: {theme.PAGE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
            }}
            QLabel {{
                color: {theme.TEXT_SECONDARY};
                font-family: "{theme.FONT_FAMILY}";
                font-size: 12px;
            }}
            #card {{
                background: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
            }}
            #cardTitle {{ color: {theme.TEXT_PRIMARY}; font-size: 14px; font-weight: 600; }}
            #cardPlan {{ color: {theme.TEXT_MUTED}; font-size: 11px; }}
            #resetTickets {{
                color: {theme.TEXT_PRIMARY};
                background: {theme.PAGE};
                border: 1px solid {theme.BORDER};
                border-radius: 6px;
                padding: 1px 5px;
                font-size: 11px;
            }}
            #header {{ color: {theme.TEXT_PRIMARY}; font-size: 14px; font-weight: 600; }}
            #footer {{ color: {theme.TEXT_MUTED}; font-size: 11px; }}
            QPushButton {{
                background: {theme.SURFACE};
                color: {theme.TEXT_SECONDARY};
                border: 1px solid {theme.BORDER};
                border-radius: 6px;
                padding: 4px 10px;
            }}
            QPushButton:hover {{ color: {theme.TEXT_PRIMARY}; border-color: {theme.TEXT_MUTED}; }}
            #cards {{ background: transparent; }}
            QScrollArea {{ background: transparent; border: none; }}
            QScrollBar:vertical {{
                background: transparent;
                width: 8px;
                margin: 0;
            }}
            QScrollBar::handle:vertical {{
                background: {theme.TEXT_MUTED};
                border-radius: 4px;
                min-height: 32px;
            }}
            QScrollBar::handle:vertical:hover {{ background: {theme.TEXT_SECONDARY}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            """
        )

        self.header = QLabel("Лимиты AI-провайдеров")
        self.header.setObjectName("header")
        self.refresh_btn = QPushButton("Обновить")
        self.refresh_btn.clicked.connect(self.refresh_requested)

        top = QHBoxLayout()
        top.addWidget(self.header)
        top.addStretch()
        top.addWidget(self.refresh_btn)

        # Карточки живут в прокручиваемой области: их высота ограничена экраном,
        # а шапка с кнопкой «Обновить» и подвал остаются на виду.
        cards_host = QWidget()
        cards_host.setObjectName("cards")
        self.cards_layout = QVBoxLayout(cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(6)
        self._cards: dict[str, ProviderCard] = {}
        self.vps = VpsGrid()
        self.cards_layout.addWidget(self.vps)

        self.scroll = QScrollArea()
        self.scroll.setWidget(cards_host)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        self._cards_host = cards_host

        self.footer = QLabel("")
        self.footer.setObjectName("footer")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(8)
        layout.addLayout(top)
        layout.addWidget(self.scroll)
        layout.addWidget(self.footer)

    def _chrome_height(self) -> int:
        """Высота всего, кроме списка карточек: поля, шапка, подвал."""
        margins = self.layout().contentsMargins()
        head = max(self.header.sizeHint().height(), self.refresh_btn.sizeHint().height())
        return (
            margins.top()
            + margins.bottom()
            + 2 * self.layout().spacing()
            + head
            + self.footer.sizeHint().height()
        )

    def _screen_height(self) -> int:
        screen = self.screen()
        return screen.availableGeometry().height() if screen else 0

    def fit_to_screen(self) -> None:
        """Подогнать окно: список карточек не выше того, что даёт экран."""
        self.cards_layout.activate()
        # Шириной управляет QScrollArea. adjustSize у скрытого контейнера
        # оставляет дочерним карточкам минимальную ширину при новом показе.
        height = cards_viewport_height(
            self.cards_layout.sizeHint().height(), self._chrome_height(), self._screen_height()
        )
        self.scroll.setFixedHeight(height)
        self.adjustSize()

    def update_vps(self, items: list[VpsStatus]) -> None:
        self.vps.set_items(items, self.width() - 28)  # поля и место под прокрутку
        self.fit_to_screen()
        if self.isVisible():
            bottom = self.screen().availableGeometry().bottom() - 8
            if self.geometry().bottom() > bottom:
                self.move(self.x(), bottom - self.height())

    def update_snapshots(self, snapshots: list[ProviderSnapshot]) -> None:
        ordered = ordered_by_renewal(snapshots) if self.renewal_priority else snapshots
        for index, snap in enumerate(ordered):
            card = self._cards.get(snap.provider)
            if card is None:
                card = ProviderCard()
                self._cards[snap.provider] = card
                self.cards_layout.insertWidget(self.cards_layout.indexOf(self.vps), card)
                card.show()
            if self.cards_layout.indexOf(card) != index:
                self.cards_layout.removeWidget(card)
                self.cards_layout.insertWidget(index, card)
            card.ticket_actions = self.ticket_actions
            card.update_snapshot(snap, renewal_priority=self.renewal_priority)
            # При первом показе Qt ещё хранит размеры пустой карточки.
            card.ensurePolished()
            card.layout().invalidate()
            card.layout().activate()
        self.cards_layout.invalidate()
        self.footer.setText(
            f"AIBar v{__version__} · Обновлено {datetime.now().strftime('%H:%M:%S')}"
        )
        self.fit_to_screen()

    def clear_cards(self) -> None:
        for card in self._cards.values():
            self.cards_layout.removeWidget(card)
            card.deleteLater()
        self._cards.clear()

    def show_at(self, x: int, y: int) -> None:
        self.fit_to_screen()
        screen = self.screen().availableGeometry()
        x = min(max(x - self.width() // 2, screen.left() + 8), screen.right() - self.width() - 8)
        y = min(y, screen.bottom() - self.height() - 8)
        if y < screen.top() + 8:
            y = screen.top() + 8
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

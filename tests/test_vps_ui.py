"""Оба всплывающих окна, заполнение сетки и перенос точки в мини-режиме."""

from datetime import date
from pathlib import Path

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QLabel

from aibar.providers.base import ProviderSnapshot, RateWindow
from aibar.ui.dashboard import DashboardWindow
from aibar.ui.widget import DesktopWidget, HoverPanel
from aibar.vps import Server, VpsStatus
from aibar.vps_ssh import Reading


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    # У Qt offscreen на Windows без загруженных шрифтов ширина любого знака равна кеглю.
    fonts = []
    if not QFontDatabase.families():
        for name in ("segoeui", "seguisb", "segoeuib"):
            path = Path("C:/Windows/Fonts") / f"{name}.ttf"
            if path.exists():
                fonts.append(QFontDatabase.addApplicationFont(str(path)))
    yield instance
    for font in fonts:
        QFontDatabase.removeApplicationFont(font)


def row(name="alpha", due=False, reading=Reading("OK", 100, 64)):
    return VpsStatus(Server(name, "192.0.2.1", date(2027, 1, 2)), reading, due)


def snap(name, value):
    return ProviderSnapshot(provider=name, windows=[RateWindow("Неделя", value)])


@pytest.mark.parametrize("window", [HoverPanel, DashboardWindow])
def test_long_openai_balance_does_not_push_values_and_third_vps_outside(app, window):
    panel = window()
    balance = "≈ $-0.05 (обновите якорь в настройках)"
    value = ProviderSnapshot("OpenAI API", windows=[RateWindow("Бюджет (месяц)", 4)],
                             extra={"Остаток на счету": balance, "Бюджет": "$25.00"})
    panel.update_vps([row(str(i)) for i in range(5)])
    panel.update_snapshots([snap("Codex", 24), value, snap("Tavily", 3)])
    panel.show()
    for _ in range(4):
        app.processEvents()
    viewport = panel.scroll.viewport()
    assert panel._cards_host.width() == viewport.width()
    assert panel.scroll.horizontalScrollBar().maximum() == 0
    assert panel.scroll.verticalScrollBar().maximum() == 0
    assert panel.vps.cards[2].mapTo(viewport, panel.vps.cards[2].rect().topRight()).x() < viewport.width()
    labels = panel._cards["OpenAI API"].findChildren(QLabel)
    assert any("≈ $-0.05" in l.text() and (balance in l.text() or balance in l.toolTip()) for l in labels)
    for label in labels:
        if label.isVisible():
            assert label.mapTo(viewport, label.rect().topRight()).x() < viewport.width()
    panel.close()


@pytest.mark.parametrize("window", [HoverPanel, DashboardWindow])
def test_cards_after_subscriptions_and_free_cell(app, window):
    panel = window()
    assert panel.vps.isHidden()
    panel.update_vps([row("demo.local"), row("Edge-02", True, Reading("Down")),
                      row("Cloud-03", reading=None), row("EU-proxy"), row("AI_Sandbox")])
    panel.update_snapshots([snap("A", 10)])
    panel.show()
    app.processEvents()
    try:
        assert panel.vps.isVisible()
        assert panel.vps.y() > panel._cards["A"].geometry().bottom()
        cells = panel.vps.cards
        assert len(cells) == 6 and cells[-1].title.text() == "Free"
        assert cells[0].y() == cells[2].y() < cells[3].y()
        assert cells[0].status.text() == "OK" and cells[1].status.text() == "Down"
        assert cells[2].status.text() == "…"
        assert cells[0].paid.text() == "02.01.2027"
        assert cells[0].cpu.text() == "CPU 100%" and cells[0].ram.text() == "RAM 64%"
        for label in (cells[0].cpu, cells[0].ram, cells[0].paid):
            assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
        assert cells[1].dot.isVisible() and not cells[0].dot.isVisible()
        assert cells[1].dot.x() > cells[1].width() // 2
        assert cells[1].dot.y() < cells[1].height() // 2
        assert panel.scroll.horizontalScrollBar().maximum() == 0
        panel.clear_cards()
        assert panel.vps.isVisible()
        panel.update_vps([])
        assert panel.vps.isHidden()
    finally:
        panel.close()
        panel.deleteLater()


def test_two_column_fallback_and_scroll_for_long_list(app):
    panel = HoverPanel()
    panel.update_vps([row("Очень длинное название сервера для испытаний"), row("B"), row("C")])
    panel.show()
    app.processEvents()
    cells = panel.vps.cards
    assert len(cells) == 4 and cells[2].y() > cells[1].y()
    assert "…" in cells[0].title.text()
    assert "испытаний" in cells[0].title.toolTip()
    panel.update_snapshots([snap(str(i), 15) for i in range(14)])
    app.processEvents()
    assert panel.height() <= panel.screen().availableGeometry().height()
    assert panel.scroll.verticalScrollBar().maximum() > 0
    panel.close()
    panel.deleteLater()


def test_live_import_resizes_open_panel_without_clipping_or_stale_cells(app):
    panel = HoverPanel()
    panel.update_snapshots([snap("Test", 20)])
    panel.show()
    app.processEvents()
    for count in (5, 8, 1, 0):
        panel.update_vps([row(str(i), True, Reading("OK", 100, 100)) for i in range(count)])
        for _ in range(4):
            app.processEvents()
        assert panel.scroll.verticalScrollBar().maximum() == 0
        assert panel.scroll.horizontalScrollBar().maximum() == 0
        if count:
            assert panel.vps.cards[-1].isVisible()
            last = panel.vps.cards[-1]
            assert last.mapTo(panel, last.rect().bottomLeft()).y() < panel.footer.y()
            for label in (panel.vps.cards[0].ram, panel.vps.cards[0].cpu):
                assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
    panel.close()


def test_open_panel_retains_height_when_ssh_readings_arrive(app):
    panel = HoverPanel()
    panel.update_snapshots([snap("Test", 20)])
    panel.update_vps([row(str(i), reading=None) for i in range(5)])
    panel.show()
    app.processEvents()
    original_height = panel.height()
    original_cells = panel.vps.cards.copy()
    for cpu in (7, 45, 0):
        panel.update_vps([row(str(i), reading=Reading("OK", cpu, 25)) for i in range(5)])
        for _ in range(4):
            app.processEvents()
        last = panel.vps.cards[-1]
        assert panel.vps.cards == original_cells
        assert panel.vps.cards[0].cpu.text() == f"CPU {cpu}%"
        assert panel.height() == original_height
        assert last.mapTo(panel, last.rect().bottomLeft()).y() < panel.footer.y()
        assert panel.scroll.verticalScrollBar().maximum() == 0
    panel.close()


def test_mini_dot_follows_first_visible_and_clears_after_renewal(app):
    widget = DesktopWidget()
    widget.update_vps([row(due=True)])
    widget.set_mode("mini")
    widget.update_snapshots([snap("A", 10), snap("B", 80), snap("C", 95)])
    a, b, c = widget._tiles.values()
    assert a.payment_dot.isHidden() and not b.payment_dot.isHidden() and c.payment_dot.isHidden()
    widget.update_snapshots([snap("A", 90), snap("B", 80), snap("C", 95)])
    assert not a.payment_dot.isHidden() and b.payment_dot.isHidden()
    widget.set_mode("full")
    assert a.payment_dot.isHidden()
    widget.set_mode("mini")
    widget.set_orientation(True)
    assert not a.payment_dot.isHidden()
    widget.update_vps([row(due=False)])
    assert a.payment_dot.isHidden()
    widget.update_vps([row(due=True)])
    widget.update_vps([])
    assert a.payment_dot.isHidden() and widget.panel.vps.isHidden()
    widget.panel.deleteLater()
    widget.deleteLater()

from datetime import date, timedelta

from PySide6.QtWidgets import QApplication

from aibar.providers.base import ProviderSnapshot, RateWindow, next_renewal, subscription_renewal
from aibar.ui.renewals import COLORS, ordered_by_renewal, renewal_color, row_renewal_color
from aibar.ui.widget import DesktopWidget


def snap(name, **extra):
    return ProviderSnapshot(provider=name, extra=extra, windows=[RateWindow("weekly", 0)])


def test_bill_order_retains_unknown_and_ties():
    no_date = snap("no date", **{"Следующий сброс": "2026-03-01"})
    pool = snap("pool", **{"Продление · Аккаунт 1": "2026-03-05",
                        "Продление · Аккаунт 2": "01.03.2026"})
    same = snap("same", **{"Подписка до": "01.03.2026"})
    bad = snap("bad", Продление="not a date")
    past = snap("past", **{"Подписка до": "28.02.2026"})
    assert ordered_by_renewal([no_date, past, pool, same, bad], date(2026, 3, 1)) == [
        pool, same, no_date, past, bad
    ]


def test_day_thresholds_and_today_does_not_roll_forward():
    today = date.today()
    assert subscription_renewal({"p_renewal_date": today.isoformat()}, "p") == today.strftime("%d.%m.%Y")
    assert renewal_color(today - timedelta(days=1), today) is None
    for days in range(5):
        due = today + timedelta(days=days)
        assert row_renewal_color("Продление · Аккаунт 2", due.isoformat(), today) == COLORS.get(days)
    assert row_renewal_color("Сброс лимита", today.isoformat(), today) is None


def test_short_month_does_not_shift_the_original_billing_day():
    assert next_renewal("31.01.2026", "month", date(2026, 2, 28)) == "28.02.2026"
    assert next_renewal("31.01.2026", "month", date(2026, 3, 1)) == "31.03.2026"


def test_live_widget_and_panel_reorder_both_orientations():
    app = QApplication.instance() or QApplication([])
    widget = DesktopWidget()
    today = date.today()
    a = snap("a", Продление=(today + timedelta(days=4)).isoformat())
    b = snap("b", Продление=today.isoformat())
    try:
        widget.update_snapshots([a, b])
        assert widget._tiles_layout().itemAt(0).widget() is widget._tiles["a"]
        assert widget.panel.cards_layout.itemAt(0).widget() is widget.panel._cards["a"]
        assert widget._tiles["b"].gauge._renewal_color is None
        assert widget.panel._cards["b"].gauge._renewal_color is None
        widget.renewal_priority = True
        widget.update_snapshots([a, b])
        assert widget._tiles_layout().itemAt(0).widget() is widget._tiles["b"]
        assert widget.panel.cards_layout.itemAt(0).widget() is widget.panel._cards["b"]
        assert widget._tiles["b"].gauge._renewal_color == COLORS[0]
        assert widget.panel._cards["b"].gauge._renewal_color == COLORS[0]
        card = widget.panel._cards["b"]
        labels = [card.footer_rows.itemAt(i).widget().text()
                  for i in range(card.footer_rows.count())]
        assert sum(COLORS[0] in label for label in labels) == 2
        widget.set_orientation(True)
        assert widget._tiles_layout().itemAt(0).widget() is widget._tiles["b"]
        b.extra["Продление"] = (today + timedelta(days=5)).isoformat()
        widget.update_snapshots([b, a])
        assert widget._tiles_layout().itemAt(0).widget() is widget._tiles["a"]
        assert widget.panel.cards_layout.itemAt(0).widget() is widget.panel._cards["a"]
        assert widget._tiles["b"].gauge._renewal_color is None
        widget.renewal_priority = False
        b.extra["Продление"] = today.isoformat()
        widget.update_snapshots([a, b])
        assert widget._tiles_layout().itemAt(0).widget() is widget._tiles["a"]
        assert widget.panel.cards_layout.itemAt(0).widget() is widget.panel._cards["a"]
        assert widget._tiles["b"].gauge._renewal_color is None
    finally:
        widget.panel.close()
        widget.close()
        app.processEvents()


def test_option_defaults_off_and_persists_in_dialog():
    from aibar.config import DEFAULTS
    from aibar.ui.settings import SettingsDialog
    assert DEFAULTS["renewal_priority"] is False
    cfg = {}
    dialog = SettingsDialog(cfg)
    assert not dialog.renewal_priority.isChecked()
    dialog.renewal_priority.setChecked(True)
    dialog.apply_to(cfg)
    assert cfg["renewal_priority"] is True
    reopened = SettingsDialog(cfg)
    assert reopened.renewal_priority.isChecked()

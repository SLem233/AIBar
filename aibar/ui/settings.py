"""Settings dialog: tabbed (fits laptop screens) — providers, keys, billing."""

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import theme
from ..codex_login import start_login
from ..providers import PROVIDER_HINTS, PROVIDERS
from ..providers.base import parse_user_date
from .pool_billing import PoolBillingTab, renewal_fields

ZAI_REGIONS = [("global", "Global (api.z.ai)"), ("bigmodel-cn", "BigModel CN")]


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, *, pool_accounts=None):
        super().__init__(parent)
        self.setWindowTitle("AIBar — настройки")
        self.setMinimumWidth(440)
        self.setStyleSheet(
            f"""
            QDialog {{ background: {theme.PAGE}; }}
            QLabel, QCheckBox {{
                color: {theme.TEXT_SECONDARY};
                font-family: "{theme.FONT_FAMILY}";
            }}
            QTabWidget::pane {{
                border: 1px solid {theme.BORDER};
                border-radius: 8px;
                top: -1px;
            }}
            QTabBar::tab {{
                background: {theme.PAGE};
                color: {theme.TEXT_SECONDARY};
                border: 1px solid {theme.BORDER};
                border-bottom: none;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                padding: 5px 12px;
                margin-right: 2px;
            }}
            QTabBar::tab:selected {{
                background: {theme.SURFACE};
                color: {theme.TEXT_PRIMARY};
            }}
            QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
                background: {theme.SURFACE};
                color: {theme.TEXT_PRIMARY};
                border: 1px solid {theme.BORDER};
                border-radius: 6px;
                padding: 4px 8px;
            }}
            QPushButton {{
                background: {theme.SURFACE};
                color: {theme.TEXT_PRIMARY};
                border: 1px solid {theme.BORDER};
                border-radius: 6px;
                padding: 5px 14px;
            }}
            QPushButton:hover {{ border-color: {theme.TEXT_MUTED}; }}
            """
        )

        self.tabs = tabs = QTabWidget()
        tabs.addTab(self._providers_tab(cfg), "Провайдеры")
        tabs.addTab(self._codex_tab(cfg), "Codex")
        self.pool = PoolBillingTab(cfg, pool_accounts or [], self._checks["Codex Пул"])
        tabs.addTab(self.pool, "Codex Пул")
        tabs.addTab(self._keys_tab(cfg), "Ключи")
        tabs.addTab(self._billing_tab(cfg), "Подписки и бюджет")
        tabs.addTab(self._appearance_tab(cfg), "Вид")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)
        # Qt по умолчанию оставляет крайние вкладки за стрелками прокрутки.
        tabs.ensurePolished()
        tabs.setMinimumWidth(tabs.tabBar().sizeHint().width() + 4)

    # ---- tabs -----------------------------------------------------------
    def _appearance_tab(self, cfg: dict) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.renewal_priority = QCheckBox("Сортировать и выделять ближайшие продления")
        self.renewal_priority.setChecked(cfg.get("renewal_priority") is True)
        layout.addWidget(self.renewal_priority)
        hint = QLabel(
            "Ближайшее продление будет первым в виджете и на панели. "
            "Жёлтый цвет за 3 дня, оранжевый за 2, красный за день и в день продления."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.TEXT_MUTED};")
        layout.addWidget(hint)
        self.ticket_actions = QCheckBox("Разрешить ручной сброс лимитов через OpenCodex")
        self.ticket_actions.setChecked(cfg.get("ticket_actions") is True)
        layout.addWidget(self.ticket_actions)
        ticket_hint = QLabel(
            "В «Codex Пул» и Grok нажмите на билет и подтвердите расход. "
            "Требуется совместимая версия OpenCodex. Если опция выключена, "
            "значок только показывает количество билетов."
        )
        ticket_hint.setWordWrap(True)
        ticket_hint.setStyleSheet(f"color: {theme.TEXT_MUTED};")
        layout.addWidget(ticket_hint)
        layout.addStretch()
        return page

    def _providers_tab(self, cfg: dict) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        enabled = set(cfg.get("providers") or [])
        self._checks: dict[str, QCheckBox] = {}
        for name in PROVIDERS:
            label = {"Codex": "Codex_1", "Codex 2": "Codex_2"}.get(name, name)
            check = QCheckBox(f"{label} — {PROVIDER_HINTS.get(name, '')}")
            check.setChecked(name in enabled)
            self._checks[name] = check
            layout.addWidget(check)
        note = QLabel(
            "Запущенный OpenCodex передаёт AIBar готовые квоты для Claude, Codex, "
            "Grok и Z.ai. Войдите в нужные аккаунты в OpenCodex."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        layout.addStretch()
        layout.addWidget(note)
        return page

    def _codex_tab(self, cfg: dict) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        note = QLabel(
            "Отметьте нужные карточки. Введите email подписки и войдите "
            "с этим адресом в браузере. Для каждого входа AIBar создаст отдельный профиль."
        )
        note.setWordWrap(True)
        form.addRow(note)
        self.codex_email = QLineEdit(cfg.get("codex_email") or "")
        self.codex_second_email = QLineEdit(cfg.get("codex_second_email") or "")
        self.login_buttons = []
        self.login_status = QLabel()
        self.login_status.setWordWrap(True)
        for i, (name, field) in enumerate((("Codex", self.codex_email), ("Codex 2", self.codex_second_email))):
            check = QCheckBox(f"Codex_{i+1}")
            provider = self._checks[name]
            check.setChecked(provider.isChecked())
            check.toggled.connect(provider.setChecked)
            provider.toggled.connect(check.setChecked)
            field.setPlaceholderText("Email подписки")
            button = QPushButton("Войти")
            self.login_buttons.append(button)
            button.clicked.connect(lambda _, second=bool(i): self._login(second))
            button.setEnabled(check.isChecked())
            check.toggled.connect(button.setEnabled)
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(button)
            form.addRow(check, row)
        form.addRow(self.login_status)
        hint = QLabel(
            "Если вы переключаете аккаунты вручную, AIBar также проверит "
            "входы в папках ниже. Для обычного входа менять их не нужно."
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        self.codex_home = QLineEdit(cfg.get("codex_home") or "")
        self.codex_home.setPlaceholderText("CODEX_HOME или ~/.codex")
        self.codex_second_home = QLineEdit(cfg.get("codex_second_home") or "")
        self.codex_second_home.setPlaceholderText("~/.codex-2")
        form.addRow("Папка 1", self.codex_home)
        form.addRow("Папка 2", self.codex_second_home)
        return page

    def _login(self, second):
        email = (self.codex_second_email if second else self.codex_email).text().strip()
        if "@" not in email:
            self.login_status.setText("Сначала укажите email подписки.")
            return
        try:
            start_login(second)
            self.login_status.setText("Завершите вход в браузере, затем нажмите OK для обновления квот.")
        except OSError:
            self.login_status.setText("Не удалось запустить Codex CLI. Проверьте установку и PATH.")

    def _keys_tab(self, cfg: dict) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.zai_key = QLineEdit(cfg.get("zai_api_key") or "")
        self.zai_key.setEchoMode(QLineEdit.Password)
        self.zai_key.setPlaceholderText("ключ с z.ai / bigmodel.cn (coding plan)")
        self.zai_region = QComboBox()
        for value, label in ZAI_REGIONS:
            self.zai_region.addItem(label, value)
        self.zai_region.setCurrentIndex(max(0, self.zai_region.findData(cfg.get("zai_region", "global"))))
        self.opencode_cookie = QLineEdit(cfg.get("opencode_cookie") or "")
        self.opencode_cookie.setEchoMode(QLineEdit.Password)
        self.opencode_cookie.setPlaceholderText("Cookie: auth=… (DevTools на opencode.ai)")
        self.opencode_workspace = QLineEdit(cfg.get("opencode_workspace") or "")
        self.opencode_workspace.setPlaceholderText("wrk_… (пусто = автоматически)")
        self.openai_key = QLineEdit(cfg.get("openai_admin_key") or "")
        self.openai_key.setEchoMode(QLineEdit.Password)
        self.openai_key.setPlaceholderText("sk-admin-… (Settings → Admin keys)")
        self.tavily_key = QLineEdit(cfg.get("tavily_api_key") or "")
        self.tavily_key.setEchoMode(QLineEdit.Password)
        self.tavily_key.setPlaceholderText("tvly-…")
        self.kimi_key = QLineEdit(cfg.get("kimi_api_key") or "")
        self.kimi_key.setEchoMode(QLineEdit.Password)
        self.kimi_key.setPlaceholderText("ключ coding-плана с platform.moonshot.ai")
        self.copilot_token = QLineEdit(cfg.get("copilot_token") or "")
        self.copilot_token.setEchoMode(QLineEdit.Password)
        self.copilot_token.setPlaceholderText("пусто = из gh CLI или GITHUB_TOKEN")
        self.copilot_token.setToolTip(
            "Токен GitHub. Если оставить пустым, приложение возьмёт его из "
            "переменных GITHUB_TOKEN/GH_TOKEN, а затем из gh CLI (gh auth token)."
        )
        self.claude_auto_refresh = QCheckBox(
            "Claude: обновлять протухший токен самостоятельно"
        )
        self.claude_auto_refresh.setChecked(bool(cfg.get("claude_auto_refresh", True)))
        self.claude_auto_refresh.setToolTip(
            "Нужно тем, кто пользуется только Claude Desktop и не запускает CLI: "
            "приложение меняет токен по refresh-токену и записывает новый в "
            "~/.claude/.credentials.json. Выключено — файл только читается."
        )
        self.grok_auto_refresh = QCheckBox(
            "Grok: обновлять протухший токен самостоятельно"
        )
        self.grok_auto_refresh.setChecked(bool(cfg.get("grok_auto_refresh", True)))
        self.grok_auto_refresh.setToolTip(
            "То же для ~/.grok/auth.json: без обмена лимиты Grok пропадут, "
            "как только токен истечёт, и придётся заново запускать grok CLI."
        )
        form.addRow("Z.ai API-ключ:", self.zai_key)
        form.addRow("Z.ai регион:", self.zai_region)
        form.addRow("Kimi API-ключ:", self.kimi_key)
        form.addRow("GitHub токен (Copilot):", self.copilot_token)
        form.addRow("OpenCode cookie:", self.opencode_cookie)
        form.addRow("OpenCode workspace:", self.opencode_workspace)
        form.addRow("OpenAI Admin-ключ:", self.openai_key)
        form.addRow("Tavily API-ключ:", self.tavily_key)
        form.addRow("", self.claude_auto_refresh)
        form.addRow("", self.grok_auto_refresh)
        return page

    def _billing_tab(self, cfg: dict) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self._billing_page = page
        self._billing_dates = []

        def renewal_row(prefix: str) -> QWidget:
            date_edit, period = renewal_fields(
                cfg.get(f"{prefix}_renewal_date") or "", cfg.get(f"{prefix}_renewal_period") or "month"
            )
            self._billing_dates.append(date_edit)
            setattr(self, f"{prefix}_renewal_date", date_edit)
            setattr(self, f"{prefix}_renewal_period", period)
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(date_edit, stretch=1)
            row.addWidget(period)
            return box

        form.addRow("Claude: продление:", renewal_row("claude"))
        form.addRow("Cursor: продление:", renewal_row("cursor"))
        form.addRow("Z.ai: продление:", renewal_row("zai"))
        form.addRow("Kimi: продление:", renewal_row("kimi"))
        form.addRow("Grok: продление:", renewal_row("grok"))
        form.addRow("Copilot: продление:", renewal_row("copilot"))
        form.addRow("Tavily: продление:", renewal_row("tavily"))

        self.openai_budget = QSpinBox()
        self.openai_budget.setRange(0, 100000)
        self.openai_budget.setPrefix("$ ")
        self.openai_budget.setSpecialValueText("не задан (только расход)")
        self.openai_budget.setValue(int(cfg.get("openai_budget_usd") or 0))
        form.addRow("OpenAI бюджет/мес:", self.openai_budget)

        self.openai_balance = QDoubleSpinBox()
        self.openai_balance.setRange(0, 1000000)
        self.openai_balance.setDecimals(2)
        self.openai_balance.setPrefix("$ ")
        self.openai_balance.setSpecialValueText("не задан")
        self.openai_balance.setValue(float(cfg.get("openai_balance_usd") or 0))
        self.openai_balance_date_edit = QLineEdit(cfg.get("openai_balance_date") or "")
        self.openai_balance_date_edit.setPlaceholderText("дд.мм.гггг")
        balance_box = QWidget()
        balance_row = QHBoxLayout(balance_box)
        balance_row.setContentsMargins(0, 0, 0, 0)
        balance_row.addWidget(self.openai_balance, stretch=1)
        balance_row.addWidget(QLabel("на дату:"))
        balance_row.addWidget(self.openai_balance_date_edit)
        balance_box.setToolTip(
            "Остаток со страницы platform.openai.com/settings/organization/billing "
            "на указанную дату; дальше приложение само вычитает расходы Costs API."
        )
        form.addRow("OpenAI остаток:", balance_box)

        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setSuffix(" мин")
        self.interval.setValue(max(1, int(cfg.get("refresh_seconds", 300)) // 60))
        form.addRow("Интервал опроса:", self.interval)
        self._billing_error = QLabel("Проверьте дату. Введите дату в формате дд.мм.гггг.")
        self._billing_error.setStyleSheet(f"color: {theme.WARNING};")
        self._billing_error.hide()
        form.addRow(self._billing_error)
        return page

    # ---- result ---------------------------------------------------------
    def accept(self) -> None:
        if not self.pool.valid():
            self.tabs.setCurrentWidget(self.pool)
            return
        for edit in self._billing_dates:
            text = edit.text().strip()
            if text and not parse_user_date(text):
                self.tabs.setCurrentWidget(self._billing_page)
                self._billing_error.show()
                edit.setFocus()
                edit.selectAll()
                return
        super().accept()

    def apply_to(self, cfg: dict) -> dict:
        self.pool.apply_to(cfg)
        cfg["codex_email"] = self.codex_email.text().strip().casefold()
        cfg["codex_second_email"] = self.codex_second_email.text().strip().casefold()
        cfg["codex_home"] = self.codex_home.text().strip()
        cfg["codex_second_home"] = self.codex_second_home.text().strip()
        cfg["providers"] = [n for n, c in self._checks.items() if c.isChecked()]
        cfg["zai_api_key"] = self.zai_key.text().strip()
        cfg["zai_region"] = self.zai_region.currentData()
        cfg["opencode_cookie"] = self.opencode_cookie.text().strip()
        cfg["opencode_workspace"] = self.opencode_workspace.text().strip()
        cfg["openai_admin_key"] = self.openai_key.text().strip()
        cfg["openai_budget_usd"] = self.openai_budget.value()
        cfg["openai_balance_usd"] = self.openai_balance.value()
        cfg["openai_balance_date"] = self.openai_balance_date_edit.text().strip()
        cfg["tavily_api_key"] = self.tavily_key.text().strip()
        cfg["kimi_api_key"] = self.kimi_key.text().strip()
        cfg["copilot_token"] = self.copilot_token.text().strip()
        cfg["claude_auto_refresh"] = self.claude_auto_refresh.isChecked()
        cfg["grok_auto_refresh"] = self.grok_auto_refresh.isChecked()
        for prefix in ("claude", "cursor", "zai", "kimi", "grok", "copilot", "tavily"):
            cfg[f"{prefix}_renewal_date"] = getattr(self, f"{prefix}_renewal_date").text().strip()
            cfg[f"{prefix}_renewal_period"] = getattr(self, f"{prefix}_renewal_period").currentData()
        cfg["refresh_seconds"] = self.interval.value() * 60
        cfg["renewal_priority"] = self.renewal_priority.isChecked()
        cfg["ticket_actions"] = self.ticket_actions.isChecked()
        return cfg

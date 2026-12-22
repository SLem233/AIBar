from playwright.sync_api import sync_playwright

from aibar.agentstats import render_page


def test_exclude_automation(tmp_path):
    data = dict(sessions=[], daily=[], daily_models=[], daily_tools=[])
    batch = "Работай без вопросов, последовательно, без субагентов и фоновых команд. Не выполняй --mark"
    for sid, title, project in [
        ("night", batch, "AgentPulse"),
        ("night:agent-1", "", "AgentPulse"),
        ("cards", "Обнови описания хуков для карточки _sl-hooks.", "AgentPulse"),
        ("manual", "Посмотри карточки", "AgentPulse"),
        ("other", batch, "Other"),
    ]:
        key = dict(agent="claude-code", session_id=sid)
        ts = "2026-12-21T10:00:00Z"
        data["sessions"].append(dict(key, project=project, title=title, first_ts=ts, last_ts=ts))
        row = dict(key, date=ts[:10])
        data["daily"].append(dict(row, output_tokens=10, compactions=1))
        data["daily_models"].append(dict(row, model="glm-5.3", output_tokens=10))
        data["daily_tools"].append(dict(row, tool="Read", category="read", count=1))
    path = tmp_path / "stats.html"
    path.write_text(render_page(data), encoding="utf8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_default_timeout(3000)
        page.route("https://**", lambda route: route.abort())
        page.set_content(path.read_text(encoding="utf8"), wait_until="domcontentloaded", timeout=15000)
        check = page.get_by_role("checkbox", name="Исключить автоматизацию")
        assert not check.is_checked()
        assert page.evaluate("compute().tOut") == 50
        check.check()
        page.get_by_text("7 дней", exact=True).click()
        page.evaluate("render()")
        assert check.is_checked()
        result = page.evaluate("compute()")
        assert [s["session_id"] for s in result["sess"]] == ["manual", "other"]
        assert result["byModel"] == {"glm-5.3": 20}
        assert result["tOut"] == 20
        assert result["tCalls"] == result["tCompact"] == 2
        page.evaluate("state.sessions = state.sessions.slice(0,3); render()")
        assert "Нет сессий" in page.inner_text("#body")
        check.uncheck()
        assert page.evaluate("compute().tOut") == 30
        browser.close()


def test_filter_survives_reopening_and_storage_denial():
    html = render_page({"sessions": []})
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        context = browser.new_context()
        context.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html)
                      if r.request.is_navigation_request() else r.abort())

        def reopen():
            page = context.new_page()
            page.goto("http://127.0.0.1:51234/stats.html")
            return page, page.get_by_role("checkbox", name="Исключить автоматизацию")

        for expected in (False, True, False):
            page, check = reopen()
            assert check.is_checked() == expected
            assert page.evaluate("state.excludeAutomation") == expected
            check.set_checked(not expected)
            page.close()
        context.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw Error()}})")
        page, check = reopen()
        assert not check.is_checked()
        check.check()
        assert page.evaluate("state.excludeAutomation")
        browser.close()

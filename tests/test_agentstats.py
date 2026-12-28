"""AgentPulse stats page: data export from ledger.db and HTML generation."""

import json
import sqlite3

import pytest

from aibar import agentstats

SESSIONS_DDL = """
CREATE TABLE sessions (
  agent TEXT NOT NULL, session_id TEXT NOT NULL, project TEXT, cwd TEXT,
  git_branch TEXT, first_ts TEXT, last_ts TEXT,
  active_seconds INTEGER NOT NULL DEFAULT 0,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens INTEGER NOT NULL DEFAULT 0,
  cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
  models_json TEXT NOT NULL DEFAULT '{}',
  source_file TEXT, source_size INTEGER, source_mtime REAL,
  time_reliable INTEGER NOT NULL DEFAULT 1,
  closed INTEGER NOT NULL DEFAULT 0,
  parse_errors INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT, title TEXT, task_type TEXT, task_type_manual TEXT,
  PRIMARY KEY (agent, session_id))
"""

DAILY_DDL = """
CREATE TABLE daily_activity (
  agent TEXT NOT NULL, session_id TEXT NOT NULL, date TEXT NOT NULL,
  project TEXT,
  active_seconds INTEGER NOT NULL DEFAULT 0,
  messages INTEGER NOT NULL DEFAULT 0,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens INTEGER NOT NULL DEFAULT 0,
  cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
  time_reliable INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (agent, session_id, date))
"""


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "ledger.db"
    db = sqlite3.connect(path)
    db.execute(SESSIONS_DDL)
    db.execute(DAILY_DDL)
    db.execute(
        "INSERT INTO sessions (agent, session_id, project, first_ts, last_ts,"
        " active_seconds, input_tokens, output_tokens, models_json, title, task_type)"
        " VALUES ('claude-code', 's1', 'AIBar', '2026-07-20T10:00:00+00:00',"
        " '2026-07-20T11:00:00+00:00', 3600, 100, 200, '{\"claude-opus\": 200}',"
        " 'Правка виджета', 'фича')"
    )
    db.execute(
        "INSERT INTO sessions (agent, session_id, project, first_ts, last_ts,"
        " active_seconds, output_tokens, task_type, task_type_manual, title)"
        " VALUES ('codex', 's2', NULL, '2026-07-21T09:00:00+00:00',"
        " '2026-07-21T09:30:00+00:00', 1800, 50, 'авто', 'ручной',"
        " '</script><b>инъекция</b>')"
    )
    db.execute(
        "INSERT INTO sessions (agent, session_id, first_ts, last_ts, output_tokens)"
        " VALUES ('claude-code', 's1:agent-a1', '2026-07-20T10:05:00+00:00',"
        " '2026-07-20T10:15:00+00:00', 500)"
    )
    db.execute(
        "INSERT INTO daily_activity (agent, session_id, date, active_seconds,"
        " output_tokens) VALUES ('claude-code', 's1', '2026-07-20', 3600, 200)"
    )
    db.commit()
    db.close()
    return path


CARD_MD = """---
project: AIBar
active_time: "4 ч 12 мин"
---

# AIBar

<!-- AUTO-BEGIN: обновляется AgentPulse, не править вручную -->
| Метрика | Значение |
|---|---|
| Период разработки | 15.07.2026 |
<!-- AUTO-END -->

## Описание

Виджет лимитов, см. [[release-process]] и проект [[AgentPulse|пульс]].

| Метрика | Значение |
|---|---|
| Сессий | 5 |
"""


@pytest.fixture
def vault(tmp_path):
    cards = tmp_path / "SL_Wiki" / "sl_projects"
    cards.mkdir(parents=True)
    (cards / "AIBar.md").write_text(CARD_MD, encoding="utf-8")
    return cards


def test_load_data_links_projects_to_existing_cards(ledger, vault):
    data = agentstats.load_data(ledger, cards_dir=vault)
    assert data["cards"] == {"AIBar": "cards/AIBar.html"}


def test_load_data_skips_projects_without_cards(ledger, vault):
    (vault / "AIBar.md").unlink()
    data = agentstats.load_data(ledger, cards_dir=vault)
    assert data["cards"] == {}


def test_load_data_without_cards_dir(ledger, tmp_path):
    data = agentstats.load_data(ledger, cards_dir=tmp_path / "no_vault")
    assert data["cards"] == {}


def test_stats_page_uses_card_links(ledger, vault, tmp_path):
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out, cards_dir=vault)
    text = out.read_text(encoding="utf-8")
    assert "cards\\/AIBar.html" in text or "cards/AIBar.html" in text
    assert "RAW.cards" in text  # template uses the mapping
    assert "obsidian" not in text


def test_generate_renders_card_pages(ledger, vault, tmp_path):
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out, cards_dir=vault)
    card = tmp_path / "cards" / "AIBar.html"
    assert card.is_file()
    html = card.read_text(encoding="utf-8")
    assert "<h2" in html and "Описание" in html  # markdown rendered
    assert "<table" in html  # tables extension on
    assert "4 ч 12 мин" in html  # frontmatter shown as meta
    assert "---" not in html.split("<body")[1].split("</body")[0][:200]
    # wiki-links degrade to plain text (alias wins)
    assert "release-process" in html and "[[" not in html
    assert "пульс" in html and "AgentPulse|" not in html
    # back to the dashboard, same-window navigation
    assert 'href="../stats.html"' in html
    # the AUTO block duplicates the frontmatter meta — it must be dropped
    assert "Период разработки" not in html
    assert "AUTO-BEGIN" not in html
    assert "Сессий" in html  # while regular tables stay


def test_card_pages_removed_for_deleted_cards(ledger, vault, tmp_path):
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out, cards_dir=vault)
    (vault / "AIBar.md").unlink()
    agentstats.generate(ledger, out, cards_dir=vault)
    assert not (tmp_path / "cards" / "AIBar.html").exists()


def add_retro_marks(db_path, marks):
    """Отметки о проведённой ретроспективе, как их пишет AgentPulse."""
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.executemany(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
        [(f"retro_done:{name}", ts) for name, ts in marks.items()],
    )
    db.commit()
    db.close()


def test_retro_lists_projects_with_newer_sessions(ledger):
    add_retro_marks(ledger, {"AIBar": "2026-07-19T00:00:00+00:00"})
    data = agentstats.load_data(ledger)
    assert [r["project"] for r in data["retro"]] == ["AIBar"]
    assert data["retro"][0]["since"] == "2026-07-19T00:00:00+00:00"


def test_retro_skips_projects_already_covered(ledger):
    add_retro_marks(ledger, {"AIBar": "2026-07-21T00:00:00+00:00"})
    data = agentstats.load_data(ledger)
    assert data["retro"] == []


def test_retro_includes_projects_never_reviewed(ledger):
    data = agentstats.load_data(ledger)  # таблицы meta нет вовсе
    assert [r["project"] for r in data["retro"]] == ["AIBar"]
    assert data["retro"][0]["since"] == ""


def test_stats_page_renders_retro_block(ledger, tmp_path):
    add_retro_marks(ledger, {"AIBar": "2026-07-19T00:00:00+00:00"})
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    text = out.read_text(encoding="utf-8")
    assert "RAW.retro" in text
    assert "/session-retrospective" in text


def test_load_data_exports_sessions_and_daily(ledger):
    data = agentstats.load_data(ledger)
    assert len(data["sessions"]) == 3
    assert len(data["daily"]) == 1
    assert data["source"].endswith("ledger.db")
    s1 = next(s for s in data["sessions"] if s["session_id"] == "s1")
    assert s1["task_type"] == "фича"
    assert s1["models_json"] == '{"claude-opus": 200}'


def test_load_data_prefers_manual_task_type(ledger):
    data = agentstats.load_data(ledger)
    s2 = next(s for s in data["sessions"] if s["session_id"] == "s2")
    assert s2["task_type"] == "ручной"


def test_load_data_missing_db_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        agentstats.load_data(tmp_path / "nope.db")


def test_template_has_no_hardcoded_agent_matrix(ledger, tmp_path):
    """«Проект × агент» строится из данных: новые агенты (Cursor) подтягиваются сами."""
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    text = out.read_text(encoding="utf-8")
    assert 'text-align:right;">Codex</th>' not in text  # колонки не захардкожены
    assert "'cursor' ? 'Cursor'" in text  # человекочитаемое имя для Cursor
    assert "'grok' ? 'Grok'" in text


def test_outliers_since_is_embedded_and_filter_used(ledger, tmp_path):
    """«Вне реестра»: сессии до отметки скрываются, новые — появляются."""
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out, outliers_since="2026-07-22T00:00:00+00:00")
    text = out.read_text(encoding="utf-8")
    assert '"outliers_since": "2026-07-22T00:00:00+00:00"' in text
    assert "RAW.outliers_since" in text  # шаблон применяет фильтр


def test_outliers_since_defaults_to_empty(ledger, tmp_path):
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    assert '"outliers_since": ""' in out.read_text(encoding="utf-8")


def test_recent_sessions_roll_up_subagent_tokens(ledger, tmp_path):
    """Строка сессии включает токены её субагентов (иначе не сходится с «Проектами»)."""
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    text = out.read_text(encoding="utf-8")
    assert "subTok" in text and ":agent-')[0]" in text


def test_chart_gap_adapts_to_bucket_count(ledger, tmp_path):
    """Баг приёмки 23.07: «всё время» по дням — сотни столбиков с зазором 3px
    шире страницы, график уезжал за край с горизонтальным скроллом."""
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    text = out.read_text(encoding="utf-8")
    assert "buckets.length > 200 ? 0" in text  # адаптивный зазор
    assert "gap:${gap}px" in text  # применяется и к столбикам, и к подписям


def test_generate_writes_self_contained_page(ledger, tmp_path):
    out = tmp_path / "stats.html"
    result = agentstats.generate(ledger, out)
    assert result == out
    text = out.read_text(encoding="utf-8")
    assert "__AGENTPULSE_DATA__" not in text  # placeholder replaced
    assert '"sessions"' in text
    # fully offline: no CDN scripts, no runtime data fetching
    assert "cdnjs" not in text and "sql-wasm" not in text
    assert "fetch(" not in text
    # new controls requested for AIBar
    assert "12 месяцев" in text
    assert "по неделям" in text and "по месяцам" in text


def test_generate_escapes_script_breakers(ledger, tmp_path):
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    text = out.read_text(encoding="utf-8")
    # a </script> inside a session title must not terminate the data script
    assert "</script><b>" not in text


def test_generated_data_roundtrips(ledger, tmp_path):
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out)
    text = out.read_text(encoding="utf-8")
    start = text.index("const RAW = ") + len("const RAW = ")
    end = text.index(";\n", start)
    data = json.loads(text[start:end].replace("<\\/", "</"))
    assert {s["session_id"] for s in data["sessions"]} == {"s1", "s2", "s1:agent-a1"}


CARD_WITH_SECTIONS = """---
project: Alpha
---

# Alpha

<!-- AUTO-BEGIN: обновляется AgentPulse, не править вручную -->
| Активное время | {act} |
<!-- AUTO-END -->

## Инсайты

{ins}

## Паттерны для скиллов/хуков

- паттерн → скилл
"""


def write_card(cards, name, *, ins="- инсайт", act="1 ч"):
    (cards / f"{name}.md").write_text(
        CARD_WITH_SECTIONS.format(ins=ins, act=act), encoding="utf-8"
    )


def add_review_mark(db_path, state):
    """Отметка о проведённом обзоре карточек, как её пишет AgentPulse."""
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('cards_review_done', ?)",
        (json.dumps(state, ensure_ascii=False, sort_keys=True),),
    )
    db.commit()
    db.close()


def test_review_lists_cards_never_reviewed(ledger, vault):
    write_card(vault, "Alpha")
    data = agentstats.load_data(ledger, cards_dir=vault)
    assert data["review"] == ["Alpha"]


def test_review_empty_when_mark_matches(ledger, vault):
    write_card(vault, "Alpha")
    add_review_mark(ledger, agentstats.cards_state(vault))
    data = agentstats.load_data(ledger, cards_dir=vault)
    assert data["review"] == []


def test_review_reacts_to_sections_not_metrics(ledger, vault):
    write_card(vault, "Alpha")
    add_review_mark(ledger, agentstats.cards_state(vault))
    write_card(vault, "Alpha", act="99 ч")  # метрики переписывает update — не повод
    assert agentstats.load_data(ledger, cards_dir=vault)["review"] == []
    write_card(vault, "Alpha", ins="- инсайт\n- новый инсайт")
    assert agentstats.load_data(ledger, cards_dir=vault)["review"] == ["Alpha"]


def test_review_skips_cards_without_sections(ledger, vault):
    # фикстурная AIBar.md накопительных секций не имеет — обзору её нечего дать
    assert agentstats.load_data(ledger, cards_dir=vault)["review"] == []


def test_review_without_cards_dir(ledger):
    assert agentstats.load_data(ledger)["review"] == []


def test_stats_page_renders_review_block(ledger, vault, tmp_path):
    write_card(vault, "Alpha")
    out = tmp_path / "stats.html"
    agentstats.generate(ledger, out, cards_dir=vault)
    text = out.read_text(encoding="utf-8")
    assert "RAW.review" in text
    assert "/cards-review" in text

def test_retro_only_registered_interactive_sessions(ledger):
    (ledger.parent / "data").mkdir()
    ledger = ledger.rename(ledger.parent / "data" / ledger.name)
    config = ledger.parent.parent / "config" / "projects.yaml"
    config.parent.mkdir(exist_ok=True)
    config.write_text("projects: [{name: AIBar}]", encoding="utf8")
    with sqlite3.connect(ledger) as db:
        db.execute("alter table sessions add column is_automated integer default 0")
        db.execute("insert into sessions(agent,session_id,project,last_ts,is_automated) values('codex','extra','AIBar','2030',1)")
        db.execute("insert into sessions(agent,session_id,project,last_ts) values('claude-bali','other','Bali/unmapped','2029')")
    pending = agentstats.load_data(ledger)["retro"]
    assert [x["project"] for x in pending] == ["AIBar"]
    assert pending[0]["last_ts"] < "2030"

def test_bali_project_fragments_add_time_once_without_extra_session():
    import subprocess
    from pathlib import Path
    program = Path(agentstats.__file__).with_name("resources").joinpath("stats_compute.js").read_text(encoding="utf8")
    script = """
const mskDay = () => '2026-12-01';
const sessions = ['a', 'a:agent-project-xyz'].map((session_id,i)=>({
    session_id, agent:'claude-bali', project:'P'+i, time_reliable:1,
    active_seconds:60, first_ts:'2026-12-01', last_ts:'2026-12-01'
}));
const state = {sessions, daily:sessions.map(r=>({...r,date:'2026-12-01'})),
               dailyModels:[],dailyTools:[],period:0};
const c=compute();
console.log(JSON.stringify([c.nSess,c.tAct,c.byDayMap['2026-12-01'].act,c.byProj.P1.act]));
"""
    assert json.loads(subprocess.check_output(["node", "-"],input=(program+script).encode())) == [1,120,120,60]

def test_remote_review_never_advances_local_boundary(ledger):
    with sqlite3.connect(ledger) as db:
        db.execute("insert into sessions(agent,session_id,project,last_ts) values('claude-bali','remote','AIBar','2029')")
    data = agentstats.load_data(ledger)
    assert data["retro"][0]["last_ts"].startswith("2026")
    assert data["remote_retro"][0]["last_ts"] == "2029"


def test_codex_child_counts_tokens_once_but_not_session_or_time():
    import subprocess
    from pathlib import Path
    program = Path(agentstats.__file__).with_name("resources").joinpath("stats_compute.js").read_text(encoding="utf8")
    script = """
const mskDay = () => '2026-12-28';
const sessions = ['parent', 'parent:child','child:nested'].map((session_id,i)=>({
    session_id, agent:'codex', project:'P', time_reliable:1,
    active_seconds:i?0:420, output_tokens:100,first_ts:'2026-12-28', last_ts:'2026-12-28'
}));
const state = {sessions, daily:sessions.map(r=>({...r,date:'2026-12-28'})),
               dailyModels:[],dailyTools:[],period:0};
const c=compute();
console.log(JSON.stringify([c.nSess,c.nSub,c.tAct,c.tOut,c.byDayMap['2026-12-28'].sess,c.subTok.parent?.out]));
"""
    assert json.loads(subprocess.check_output(["node", "-"],input=(program+script).encode())) == [1,2,420,300,1,200]

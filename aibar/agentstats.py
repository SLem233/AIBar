"""AgentPulse statistics page (личная фича ветки slem).

Reads the AgentPulse ledger (SQLite) with the stdlib and renders a fully
self-contained HTML dashboard: the data is embedded into the page at
generation time, so the browser needs no server, no CDN and no network.
Aggregation formulas live in the template's JS and mirror AgentPulse 1:1.
"""

import hashlib
import html
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import markdown
import yaml

from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

from .config import CONFIG_DIR

DEFAULT_DB = r"C:\SL\CursosWorkspace\AgentPulse\data\ledger.db"
# Карточки проектов, которые AgentPulse ведёт в vault (<vault>/sl_projects/<Имя>.md)
DEFAULT_CARDS_DIR = r"C:\SL\Vaults\SL_Wiki\sl_projects"

# Effective task type follows AgentPulse itself: manual override wins.
_SESSIONS_SQL = """
SELECT agent, session_id, project, cwd, first_ts, last_ts, active_seconds,
       input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
       models_json, time_reliable, title,
       COALESCE(task_type_manual, task_type) AS task_type
FROM sessions
"""

# Посуточные срезы: по ним считается вклад сессии в выбранный период
_DAILY_SQL = """
SELECT agent, session_id, date, active_seconds, input_tokens, output_tokens,
       cache_read_tokens, cache_creation_tokens, time_reliable
FROM daily_activity
"""

_DAILY_MODELS_SQL = """
SELECT agent, session_id, date, model, output_tokens
FROM daily_models
"""

# Активность сессии (AgentPulse ≥ 29.07.2026): чем агент занимался, сколько раз
# упирался в контекст, с каким effort и режимом одобрения. На ledger, собранном
# до миграции, этих колонок нет — читаем их только если они реально есть.
_SESSION_ACTIVITY_COLS = ("compactions", "tool_calls", "effort", "approval_mode", "is_automated")
_DAILY_ACTIVITY_COLS = ("compactions", "tool_calls")

_DAILY_TOOLS_SQL = """
SELECT agent, session_id, date, tool, category, count
FROM daily_tools
"""


def _existing_cols(con: sqlite3.Connection, table: str, wanted: tuple) -> list[str]:
    """Те из `wanted`, что реально есть в таблице (старый ledger — без них)."""
    try:
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return []
    return [c for c in wanted if c in have]


def _with_cols(sql: str, cols: list[str]) -> str:
    """Дописать колонки в SELECT перед FROM."""
    if not cols:
        return sql
    head, sep, tail = sql.partition("FROM")
    return f"{head.rstrip().rstrip(',')}, {', '.join(cols)}\n{sep}{tail}"

# Отметки о проведённых ретроспективах: retro_done:<проект> -> last_ts на тот момент
_RETRO_SQL = "SELECT key, value FROM meta WHERE key LIKE 'retro_done:%'"


def _resource(name: str) -> Path:
    if getattr(sys, "frozen", False):  # PyInstaller: unpacked next to the module tree
        return Path(sys._MEIPASS) / "aibar" / "resources" / name
    return Path(__file__).parent / "resources" / name


def _card_links(projects: set[str], cards_dir: Path | None) -> dict[str, str]:
    """Относительные ссылки на HTML-карточки проектов (кладём рядом в cards/)."""
    if cards_dir is None or not cards_dir.is_dir():
        return {}
    return {
        name: f"cards/{quote(name, safe='')}.html"
        for name in projects
        if name and (cards_dir / f"{name}.md").is_file()
    }


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """Плоский YAML-frontmatter карточки -> (метаданные, тело)."""
    if not text.startswith("---"):
        return {}, text
    parts = text.split("\n---", 2)
    if len(parts) < 2:
        return {}, text
    meta = {}
    for line in parts[0].splitlines()[1:]:
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip().strip('"')
    return meta, parts[1].lstrip("\n")


_WIKILINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
# AUTO-блок AgentPulse дублирует метаданные frontmatter — на карточке не нужен
_AUTO_BLOCK = re.compile(r"<!--\s*AUTO-BEGIN.*?AUTO-END\s*-->", re.DOTALL)


def _render_card(name: str, md_path: Path, back: str, generated_at: str) -> str:
    """HTML-страница карточки проекта в стиле дашборда."""
    meta, body = _split_frontmatter(md_path.read_text(encoding="utf-8-sig"))
    body = _AUTO_BLOCK.sub("", body)
    # Obsidian-ссылки [[цель|алиас]] в вебе некликабельны — оставляем текст
    body = _WIKILINK.sub(lambda m: m.group(2) or m.group(1), body)
    doc = markdown.markdown(body, extensions=["tables", "fenced_code"])
    meta_html = ""
    if meta:
        rows = "".join(
            f'<div class="k">{html.escape(k)}</div><div class="v">{html.escape(v)}</div>'
            for k, v in meta.items()
            if v and v != "—"
        )
        meta_html = f'<div class="meta">{rows}</div>'
    template = _resource("card_template.html").read_text(encoding="utf-8")
    return (
        template.replace("__TITLE__", html.escape(name))
        .replace("__BACK__", html.escape(back))
        .replace("__META__", meta_html)
        .replace("__BODY__", doc)
        .replace("__SOURCE__", html.escape(str(md_path)))
        .replace("__GENERATED__", html.escape(generated_at))
    )


def _write_cards(data: dict, out_path: Path, cards_dir: Path | None) -> None:
    """Перегенерировать cards/ рядом со страницей статистики (старые — удалить)."""
    cards_out = out_path.parent / "cards"
    if cards_out.is_dir():
        for stale in cards_out.glob("*.html"):
            stale.unlink()
    if not data["cards"]:
        return
    cards_out.mkdir(parents=True, exist_ok=True)
    back = f"../{out_path.name}"
    for name in data["cards"]:
        page = _render_card(
            name, Path(cards_dir) / f"{name}.md", back, data["generated_at"]
        )
        (cards_out / f"{name}.html").write_text(page, encoding="utf-8")


def _retro_pending(sessions: list[dict], marks: dict[str, str]) -> list[dict]:
    """Проекты, у которых есть сессии новее последней ретроспективы.

    Повторяет правило AgentPulse (`projects_needing_retro`): смысловые секции
    карточек пишутся руками, поэтому дашборд напоминает, где накопился
    материал для `/session-retrospective`.
    """
    last_by: dict[str, str] = {}
    for s in sessions:
        name, ts = s.get("project"), s.get("last_ts") or ""
        if name and not s.get("is_automated") and ts > last_by.get(name, ""):
            last_by[name] = ts
    pending = [
        {"project": name, "last_ts": last, "since": marks.get(name) or ""}
        for name, last in last_by.items()
        if name not in marks or last > marks[name]
    ]
    return sorted(pending, key=lambda r: r["last_ts"], reverse=True)


# Отметка обзора карточек: одним JSON {карточка: хеш накопительных секций}.
_REVIEW_SQL = "SELECT value FROM meta WHERE key='cards_review_done'"
#: Секции, которые сводит /cards-review. Держать в согласии с `agentpulse.cards_review`.
_REVIEW_SECTIONS = ("Инсайты", "Паттерны для скиллов/хуков")


def _sections_hash(text: str) -> str:
    """Хеш накопительных секций карточки.

    Повторяет правило AgentPulse: метрики и frontmatter не участвуют, иначе
    напоминание срабатывало бы после каждого `agentpulse update`.
    """
    parts = []
    for name in _REVIEW_SECTIONS:
        m = re.search(rf"^## {re.escape(name)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
        parts.append((m.group(1) if m else "").strip())
    return hashlib.sha1("\n\n".join(parts).encode("utf-8")).hexdigest()[:16]


_EMPTY_SECTIONS = _sections_hash("")


def cards_state(cards_dir: Path | str | None) -> dict[str, str]:
    """{карточка: хеш секций} — то же состояние, что пишет `agentpulse cards-review --mark`."""
    cards_dir = Path(cards_dir) if cards_dir else None
    if cards_dir is None or not cards_dir.is_dir():
        return {}
    return {
        p.stem: _sections_hash(p.read_text(encoding="utf-8", errors="replace"))
        for p in sorted(cards_dir.glob("*.md"))
        if not p.name.startswith("_")
    }


def _review_pending(cards_dir: Path | str | None, mark: str) -> list[str]:
    """Карточки, чьи накопительные секции изменились после последнего обзора."""
    try:
        marks = json.loads(mark) if mark else {}
    except ValueError:
        marks = {}  # битая отметка — считаем, что обзора не было
    if not isinstance(marks, dict):
        marks = {}
    return sorted(
        name
        for name, h in cards_state(cards_dir).items()
        if h != _EMPTY_SECTIONS and marks.get(name) != h
    )


def load_data(
    db_path: Path | str,
    cards_dir: Path | str | None = None,
    outliers_since: str = "",
) -> dict:
    """Sessions and daily slices from ledger.db as plain JSON-ready dicts."""
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(db_path)
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        con.execute("BEGIN")  # все таблицы из одного снимка при фоновом collect
        sessions = [
            dict(r)
            for r in con.execute(
                _with_cols(_SESSIONS_SQL, _existing_cols(con, "sessions", _SESSION_ACTIVITY_COLS))
            )
        ]
        daily = [
            dict(r)
            for r in con.execute(
                _with_cols(_DAILY_SQL, _existing_cols(con, "daily_activity", _DAILY_ACTIVITY_COLS))
            )
        ]
        try:
            daily_models = [dict(r) for r in con.execute(_DAILY_MODELS_SQL)]
        except sqlite3.Error:
            daily_models = []  # ledger старой версии — модели возьмём из сессий
        try:
            daily_tools = [dict(r) for r in con.execute(_DAILY_TOOLS_SQL)]
        except sqlite3.Error:
            daily_tools = []  # ledger до миграции активности
        try:
            marks = {
                r["key"].split(":", 1)[1]: r["value"] for r in con.execute(_RETRO_SQL)
            }
        except sqlite3.Error:
            marks = {}  # ретроспектив ещё не было — напомним про все проекты
        try:
            row = con.execute(_REVIEW_SQL).fetchone()
            review_mark = row["value"] if row else ""
        except sqlite3.Error:
            review_mark = ""  # обзора карточек ещё не было
    finally:
        con.close()
    eligible = sessions
    registry = db_path.parent.parent / "config" / "projects.yaml"
    if registry.is_file():
        config = yaml.safe_load(registry.read_text(encoding="utf-8"))
        registered = {p["name"] for p in config["projects"]}
        eligible = [s for s in sessions if s["project"] in registered]
    projects = {s["project"] for s in sessions if s["project"]}
    return {
        "sessions": sessions,
        "daily": daily,
        "daily_models": daily_models,
        "daily_tools": daily_tools,
        "retro": _retro_pending([s for s in eligible if s["agent"] != "claude-bali"], marks),
        "remote_retro": _retro_pending([s for s in sessions if s["agent"] == "claude-bali"], {}),
        "review": _review_pending(cards_dir, review_mark),
        "cards": _card_links(projects, Path(cards_dir) if cards_dir else None),
        # Сессии «вне реестра» старше этой отметки помечены как «не для
        # анализа» и в одноимённый список не попадают (обнуление 23.07.2026)
        "outliers_since": outliers_since or "",
        "source": str(db_path),
        "generated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
    }


def generate(
    db_path: Path | str,
    out_path: Path | str,
    cards_dir: Path | str | None = None,
    outliers_since: str = "",
) -> Path:
    """Render the standalone stats page; returns the written path."""
    data = load_data(db_path, cards_dir=cards_dir, outliers_since=outliers_since)
    return write_snapshot(data, out_path, cards_dir)


def render_page(data: dict) -> str:
    """Один снимок данных для статического экспорта и живой страницы."""
    template = _resource("stats_template.html").read_text(encoding="utf-8")
    compute = _resource("stats_compute.js").read_text(encoding="utf-8")
    template = template.replace("__STATS_COMPUTE__", compute)
    # "</" must not appear raw inside the inline <script> (a session title
    # containing </script> would terminate it); JSON stays equivalent.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return template.replace("__AGENTPULSE_DATA__", payload)


def write_snapshot(data: dict, out_path: Path | str, cards_dir=None) -> Path:
    """Записать готовый снимок, публикуя HTML целиком после рендера."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = out_path.with_suffix(".tmp")
    temporary.write_text(render_page(data), encoding="utf-8")
    temporary.replace(out_path)
    _write_cards(data, out_path, Path(cards_dir) if cards_dir else None)
    return out_path

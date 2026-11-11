"""Сбор AgentPulse вне Qt, один процесс за раз; публикация после полного чтения."""

import logging
import os
import subprocess
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal

from . import agentstats
from .stats_server import StatsServer

COLLECT_TIMEOUT = 120
LOG = logging.getLogger(__name__)


class StatsController(QObject):
    finished = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self._cfg = dict(cfg)
        self._lock = threading.Lock()
        self._busy = False
        self._closed = False
        self._process = None
        self._worker = None
        self._open_pending = False
        self._rerun = False
        self.server = StatsServer(agentstats.CONFIG_DIR / "stats_endpoint.json")
        self.finished.connect(self._complete)

    @property
    def busy(self):
        with self._lock:
            return self._busy

    def set_config(self, cfg):
        self._cfg = dict(cfg)
        self._rerun = self.busy

    def refresh(self):
        with self._lock:
            if self._closed or self._busy:
                return
            self._busy = True
        self.server.status(refreshing=True)
        self._worker = threading.Thread(target=self._refresh, args=(dict(self._cfg),), daemon=True)
        self._worker.start()

    def open(self):
        self._open_pending = True
        self.refresh()

    def _collect(self, cfg, db):
        default_python = db.parent.parent / ".venv" / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        python = Path(cfg.get("agentpulse_python") or default_python)
        if not python.is_file():
            raise RuntimeError("Не найден Python AgentPulse. Проверьте agentpulse_python в config.json.")
        command = [str(python), str(agentstats._resource("collect_agentpulse.py")),
                   str(db), cfg.get("agentpulse_config") or ""]
        with self._lock:
            if self._closed:
                return ""
            self._process = subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                env={**os.environ, "PYTHONUTF8": "1"},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            process = self._process
        try:
            _, stderr = process.communicate(timeout=COLLECT_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise RuntimeError("Сбор AgentPulse превысил 120 секунд. Повтор — в следующем цикле.") from None
        finally:
            with self._lock:
                self._process = None
        if process.returncode:
            raise RuntimeError(f"Сбор AgentPulse завершился с кодом {process.returncode}. Проверьте AgentPulse.")
        return "Сбор сообщил об ошибках телеметрии. Проверьте AgentPulse." if b"[error]" in stderr else ""

    def _refresh(self, cfg):
        error = ""
        db = Path(cfg.get("agentpulse_db") or agentstats.DEFAULT_DB)
        try:
            try:
                error = self._collect(cfg, db)
            except (OSError, RuntimeError) as exc:
                error = str(exc) if isinstance(exc, RuntimeError) else "Не удалось запустить сбор AgentPulse."
                if self.server.has_data:
                    return  # последний успешный снимок остаётся целым
            data = agentstats.load_data(
                db, cards_dir=cfg.get("agentpulse_cards") or agentstats.DEFAULT_CARDS_DIR,
                outliers_since=cfg.get("agentpulse_outliers_since") or "",
            )
            cards = cfg.get("agentpulse_cards") or agentstats.DEFAULT_CARDS_DIR
            out = agentstats.write_snapshot(data, agentstats.CONFIG_DIR / "agentpulse_stats.html", cards)
            if not self._closed:
                self.server.publish(data, out)
        except Exception:
            error = error or "Не удалось прочитать или сохранить статистику AgentPulse."
        finally:
            if error:
                LOG.warning("%s", error)  # ни stderr коллектора, ни конфиг в журнал не попадают
            self.server.status(error=error)
            if not self._closed:
                self.finished.emit(error)

    def _complete(self, error):
        with self._lock:
            self._busy = False
        if self._rerun and not self._closed:
            self._rerun = False
            self.refresh()
            return
        if not self._open_pending or self._closed:
            return
        self._open_pending = False
        if self.server.has_data:
            agentstats.QDesktopServices.openUrl(QUrl(self.server.url))
        else:
            agentstats.QMessageBox.warning(None, "AIBar — статистика", error)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            process = self._process
        if process is not None:
            process.kill()
        if self._worker is not None:
            self._worker.join(timeout=3)
        self.server.close()

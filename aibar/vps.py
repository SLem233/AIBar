"""Локальный реестр VPS и независимый от опроса подписок фоновый монитор."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime
from ipaddress import ip_address
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import config
from .vps_ssh import Reading, probe

SECTION = re.compile(r"(?im)^##[ \t]+Серверы[ \t]*$")
HEADING = re.compile(r"(?m)^##[ \t]+(.+?)\s*$")
IP = re.compile(r"(?im)^[-*]\s+\*\*IP-адрес:\*\*[ \t]*(\S+)")
PAID = re.compile(r"(?im)^[-*]\s+\*\*Оплаченн?о до:(?:\*\*)?[ \t]*(\d{4}-\d{2}-\d{2})(?:\*\*)?[ \t]*$")


@dataclass(frozen=True)
class Server:
    name: str
    ip: str
    paid_until: date

    def payment_due(self, today: date) -> bool:
        return (self.paid_until - today).days <= 10

    def as_dict(self) -> dict:
        return {"name": self.name, "ip": self.ip, "paid_until": self.paid_until.isoformat()}


@dataclass(frozen=True)
class VpsStatus:
    server: Server
    reading: Reading | None
    due: bool


def _server(name, ip, paid_until) -> Server | None:
    if not isinstance(name, str) or not name.strip() or not isinstance(ip, str):
        return None
    try:
        return Server(name.strip(), str(ip_address(ip)), date.fromisoformat(paid_until))
    except (TypeError, ValueError):
        return None


def load_servers(rows) -> list[Server]:
    if not isinstance(rows, list):
        return []
    return [
        server for row in rows if isinstance(row, dict)
        if (server := _server(row.get("name"), row.get("ip"), row.get("paid_until")))
    ]


def parse_registry(text: str) -> dict[str, Server | None] | None:
    section = SECTION.search(text)
    if not section:
        return None
    parts = HEADING.split(text[section.end():])
    servers = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        if name.casefold() == "см. также":
            break
        address, paid = IP.search(body), PAID.search(body)
        servers[name] = _server(name, address[1], paid[1]) if address and paid else None
    return servers


def read_registry(path: Path) -> dict[str, Server | None] | None:
    try:
        return parse_registry(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError):
        return None


class VpsMonitor(QObject):
    changed = Signal(list)
    _imported = Signal(list)
    _measured = Signal(object, object)
    _finished = Signal()

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.servers = load_servers(cfg.get("vps_servers"))
        self._online = {}
        self.busy = self._pending_sync = False
        self._today = date.today()
        self._last_sync = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._imported.connect(self._save)
        self._measured.connect(self._update_reading)
        self._finished.connect(self._finish)

    def start(self, now: datetime | None = None) -> None:
        if not self.servers and not self.cfg.get("vps_registry_path"):
            return
        now = now or datetime.now()
        self._today = now.date()
        self._last_sync = self._today if now.hour >= 16 else None
        self._publish()
        self._timer.start(15000)
        self.sync()

    def tick(self, now: datetime | None = None) -> None:
        # По местным часам, включая пробуждение компьютера после 16:00.
        now = now or datetime.now()
        if now.date() != self._today:
            self._today = now.date()
            self._publish()
        if now.hour >= 16 and self._last_sync != self._today:
            self._last_sync = self._today
            self.sync()

    def sync(self) -> None:
        self._pending_sync = True
        self.poll()

    def poll(self) -> None:
        if self.busy or not (self.servers or self._pending_sync):
            return
        self.busy = True
        path = self.cfg.get("vps_registry_path") if self._pending_sync else None
        self._pending_sync = False
        threading.Thread(target=self._fetch, args=(path, self.servers), daemon=True).start()

    def _fetch(self, path, servers):
        try:
            records = read_registry(Path(path)) if path else None
            if records is not None:
                # Пока блок правят, оставляем последнюю корректную запись с этим именем.
                cached = {s.name: s for s in servers}
                updated = [s for name, entry in records.items() if (s := entry or cached.get(name))]
                if updated != servers:
                    servers = updated
                    self._imported.emit(servers)
            profiles = self.cfg.get("vps_ssh", {})
            default = profiles.get("default", {})

            def measure(server):
                return probe(server.ip, profiles.get(server.name, default))

            with ThreadPoolExecutor(max_workers=5) as pool:
                pending = {pool.submit(measure, server): server for server in servers}
                for future in as_completed(pending):
                    try:
                        reading = future.result()
                    except (OSError, RuntimeError, TypeError, ValueError):
                        reading = Reading("SSH")
                    self._measured.emit(pending[future], reading)
        finally:
            self._finished.emit()

    def _save(self, servers: list[Server]) -> None:
        # Любые изменения настроек и запись конфига выполняются в потоке Qt.
        self.servers = servers
        self._online = {s: self._online[s] for s in servers if s in self._online}
        self.cfg["vps_servers"] = [server.as_dict() for server in servers]
        config.save(self.cfg)
        self._publish()

    def _update_reading(self, server: Server, reading: Reading) -> None:
        self._online[server] = reading
        self._publish()

    def _finish(self) -> None:
        self.busy = False
        if self._pending_sync:
            self.poll()

    def _publish(self) -> None:
        self.changed.emit([
            VpsStatus(s, self._online.get(s), s.payment_due(self._today))
            for s in self.servers
        ])

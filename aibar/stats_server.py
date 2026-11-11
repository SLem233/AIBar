"""Локальная публикация целых снимков статистики, без доступа к прочим файлам."""

import json
import logging
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .agentstats import _resource


class StatsServer:
    def __init__(self, endpoint_path=None):
        self._lock = threading.Lock()
        self._data = None
        self._pages = {}
        self._revision = secrets.token_hex(16)
        self._error = ""
        self._refreshing = False
        endpoint_path = Path(endpoint_path) if endpoint_path else None
        port, token = self._saved_endpoint(endpoint_path)
        self._prefix = "/" + token + "/"
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("Host") != owner._host:
                    self.send_error(403)
                    return
                path = urlsplit(self.path).path
                if not path.startswith(owner._prefix):
                    self.send_error(404)
                    return
                route = path[len(owner._prefix):]
                with owner._lock:
                    if route == "data.json":
                        body = json.dumps({
                            "data": owner._data, "revision": owner._revision,
                            "error": owner._error, "refreshing": owner._refreshing,
                        }, ensure_ascii=False).encode("utf-8")
                        kind = "application/json"
                    elif route == "live.js":
                        body = _resource("stats_live.js").read_bytes()
                        kind = "text/javascript"
                    else:
                        body = owner._pages.get(route)
                        kind = "text/html"
                if body is None:
                    self.send_error(503 if route == "agentpulse_stats.html" else 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", kind + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass  # URL содержит случайный идентификатор доступа

        try:
            self._http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError:
            self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self._host = f"127.0.0.1:{self._http.server_port}"
        self.url = f"http://{self._host}{self._prefix}agentpulse_stats.html"
        self._thread = threading.Thread(target=self._http.serve_forever, daemon=True)
        self._thread.start()
        if endpoint_path:
            try:
                endpoint_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = endpoint_path.with_suffix(".tmp")
                temporary.write_text(json.dumps({"port": self._http.server_port, "token": token}), encoding="utf-8")
                temporary.replace(endpoint_path)
            except OSError:
                logging.getLogger(__name__).warning("Не удалось сохранить локальный адрес статистики.")

    @staticmethod
    def _saved_endpoint(path):
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path else {}
            port, token = saved.get("port"), saved.get("token")
            if isinstance(port, int) and 0 < port < 65536 and isinstance(token, str) and re.fullmatch(r"[\w-]{32}", token, re.ASCII):
                return port, token
        except (OSError, ValueError, AttributeError):
            pass
        return 0, secrets.token_urlsafe(24)

    @property
    def has_data(self):
        with self._lock:
            return self._data is not None

    def status(self, error="", refreshing=False):
        with self._lock:
            self._error = error
            self._refreshing = refreshing

    def publish(self, data, out_path):
        page = out_path.read_text(encoding="utf-8").replace(
            "</body>", '<script src="live.js"></script></body>'
        )
        pages = {"agentpulse_stats.html": page.encode("utf-8")}
        for name, route in data["cards"].items():
            pages[route] = (out_path.parent / "cards" / f"{name}.html").read_bytes()
        with self._lock:
            self._data = data
            self._pages = pages
            self._revision = secrets.token_hex(16)  # уникальна и между перезапусками

    def close(self):
        self._http.shutdown()
        self._http.server_close()
        self._thread.join(timeout=2)

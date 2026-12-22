"""Product-neutral, owned loopback workload for matched memory trials.

The server owns trial tokens and all synchronization.  Pages contain no token
or product-specific bytes; the token is read only from the request query.
"""
from __future__ import annotations

from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import urllib.parse


ROOT = Path(__file__).resolve().parent / "fixtures"
VERSION = "matched-ram/1"
PAGES = ("article", "app")
PAGE_FILES = {page: ROOT / f"matched-{page}.html" for page in PAGES}
def _action_checksum():
    value = 0
    for index in range(200):
        text = f"{value}:" + str(index) + ":Open " + str(index)
        value = 2166136261
        for character in text:
            value ^= ord(character)
            value = (value * 16777619) & 0xFFFFFFFF
    return value


EXPECTED_ACTION_COUNT = 200
EXPECTED_CHECKSUM = _action_checksum()
EXPECTED = {
    "article": {"cards": 300, "buttons": 300, "tableRows": 0, "retained": 0, "canvas": 0,
                 "actionCount": EXPECTED_ACTION_COUNT, "checksum": EXPECTED_CHECKSUM},
    "app": {"cards": 0, "buttons": 1000, "tableRows": 1000, "retained": 20000, "canvas": 1,
            "actionCount": EXPECTED_ACTION_COUNT, "checksum": EXPECTED_CHECKSUM},
}


class FixtureServer:
    """Owned deterministic fixture with bounded long-poll control."""

    def __init__(self):
        self.rows_by_token = defaultdict(list)
        self.trials = {}
        self.condition = threading.Condition()
        self.closed = False
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self.httpd is None:
            raise RuntimeError("FixtureServer has not started")
        return self.httpd.server_port

    def start(self) -> "FixtureServer":
        if self.httpd is not None:
            return self
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "MatchedFixture/1"
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _send(self, status, body=b"", content_type="text/plain; charset=utf-8"):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _query(self):
                try:
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,strict_parsing=True,keep_blank_values=True,max_num_fields=4)
                    if any(len(values)!=1 for values in query.values()):raise ValueError('duplicate query key')
                    return query
                except ValueError:
                    self._send(400)
                    return None

            def _owned(self, query, page_required=True):
                if query is None:return None
                token = query.get("token", [""])[0]
                page = query.get("page", [""])[0]
                with owner.condition:
                    trial = owner.trials.get(token)
                if trial is None or (page_required and page not in PAGES):
                    self._send(404)
                    return None
                return token, page, trial

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                query = self._query()
                if query is None:return
                if parsed.path == "/favicon.ico":
                    self._send(204)
                    return
                if parsed.path.startswith("/page/") and parsed.path.endswith(".html"):
                    page = parsed.path[6:-5]
                    query["page"] = [page]
                    owned = self._owned(query)
                    if owned is None:
                        return
                    self._send(200, PAGE_FILES[page].read_bytes(), "text/html; charset=utf-8")
                    return
                if parsed.path == "/control":
                    owned = self._owned(query)
                    if owned is None:
                        return
                    token, page, trial = owned
                    with owner.condition:
                        end = time.monotonic() + 30
                        while not owner.closed and not trial["commands"][page]:
                            remaining = end - time.monotonic()
                            if remaining <= 0:
                                break
                            owner.condition.wait(remaining)
                        command = trial["commands"][page].popleft() if trial["commands"][page] else None
                    if command is None:
                        self._send(204)
                        return
                    body = json.dumps(command, separators=(",", ":")).encode()
                    self._send(200, body, "application/json; charset=utf-8")
                    return
                self._send(404)

            def do_POST(self):
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != "/beacon":
                    self._send(404)
                    return
                query = self._query()
                owned = self._owned(query)
                if owned is None:
                    return
                token, page, _trial = owned
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 8192:
                        raise ValueError("beacon size")
                    value = json.loads(self.rfile.read(length))
                    if not isinstance(value, dict) or value.get("version") != VERSION or value.get("page") != page:
                        raise ValueError("beacon identity")
                    value["serverMonotonic"] = time.monotonic()
                except (ValueError, TypeError, json.JSONDecodeError):
                    self._send(400)
                    return
                with owner.condition:
                    owner.rows_by_token[token].append(value)
                    owner.condition.notify_all()
                self._send(204)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="matched-fixture", daemon=True)
        self.thread.start()
        return self

    def new_trial(self, token: str):
        if not token or not isinstance(token, str) or len(token) > 128:
            raise ValueError("invalid trial token")
        with self.condition:
            if token in self.trials:
                raise ValueError("duplicate trial token")
            self.trials[token] = {"commands": {page: deque() for page in PAGES}}
            self.rows_by_token[token] = []

    def url(self, token: str, page: str) -> str:
        if page not in PAGES:
            raise ValueError("unknown page")
        with self.condition:
            if token not in self.trials:
                raise KeyError(token)
        return f"http://127.0.0.1:{self.port}/page/{page}.html?token={urllib.parse.quote(token, safe='')}"

    def rows(self, token: str):
        with self.condition:
            return [dict(row) for row in self.rows_by_token.get(token, ())]

    def wait(self, token: str, event: str, page: str, deadline: float):
        while True:
            with self.condition:
                for row in self.rows_by_token.get(token, ()):
                    if row.get("event") == event and row.get("page") == page:
                        return dict(row)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"fixture beacon deadline: {token}/{page}/{event}")
                if self.closed:
                    raise RuntimeError("fixture server closed")
                self.condition.wait(remaining)

    def _command(self, token: str, page: str, command: dict):
        with self.condition:
            trial = self.trials.get(token)
            if trial is None or page not in PAGES:
                raise KeyError(token, page)
            trial["commands"][page].append(command)
            self.condition.notify_all()

    def go(self, token: str, page: str):
        self._command(token, page, {"op": "run"})

    def advance(self, token: str, page: str, next_page: str):
        if next_page not in PAGES:
            raise ValueError("unknown next page")
        self._command(token, page, {"op": "advance", "page": next_page})

    def finish(self, token: str):
        with self.condition:
            trial = self.trials.get(token)
            if trial is None:
                raise KeyError(token)
            for queue in trial["commands"].values():
                queue.clear()
                queue.append({"op": "finish"})
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None

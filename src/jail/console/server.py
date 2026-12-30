"""Loopback HTTP server for the jail console.

Serves the static UI and a JSON/SSE API. Every API route requires a token that
reaches the browser only in the fragment of the URL `jail console` opens and
prints; no route serves it, because any jail sandbox can reach the Mac's
loopback through host.docker.internal. Requests must also target a loopback
Host and, when an Origin is present, a loopback console origin. The server
binds 127.0.0.1 only.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import secrets
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any

from jail import ops
from jail.config import ConfigError
from jail.console import actions, state
from jail.console.jobs import Job, JobError, JobManager
from jail.console.terminal import (
    Terminal,
    TerminalError,
    TerminalManager,
    decode_input,
    encode_output,
)
from jail.ops.runs import resolve_run, run_log_text, running_containers
from jail.paths import Environment

BODY_LIMIT = 1024 * 1024
LOG_LIMIT = 200_000
POLL_SECONDS = 0.75
HEARTBEAT_SECONDS = 15.0
DOMAIN_ERRORS = (*ops.DOMAIN_ERRORS, TerminalError, JobError, ValueError)
STATIC_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".map": "application/json",
}


class Console:
    def __init__(self, env: Environment) -> None:
        self.env = env
        self.token = secrets.token_urlsafe(24)
        self.terminals = TerminalManager(env)
        self.jobs = JobManager(env)
        self.action_lock = threading.Lock()


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    console: Console


def _assets() -> Any:
    return files("jail.console").joinpath("assets")


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode()


class Handler(BaseHTTPRequestHandler):
    server: ConsoleServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep the console's own output quiet; real errors go to stderr.
        return

    # --- request plumbing ----------------------------------------------------

    @property
    def console(self) -> Console:
        return self.server.console

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    def _loopback_hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _origins(self) -> set[str]:
        return {f"http://{host}" for host in self._loopback_hosts()}

    def _guard(self) -> bool:
        host = (self.headers.get("Host") or "").strip()
        if host not in self._loopback_hosts():
            self._json(HTTPStatus.FORBIDDEN, {"error": "non-loopback Host header"})
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self._origins():
            self._json(HTTPStatus.FORBIDDEN, {"error": "cross-origin request refused"})
            return False
        return True

    def _authorized(self) -> bool:
        token = self.headers.get("X-Jail-Token") or ""
        if not hmac.compare_digest(token, self.console.token):
            self._json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "missing or invalid console token; open the link `jail console` printed"},
            )
            return False
        return True

    def _send(
        self,
        status: HTTPStatus | int,
        body: bytes,
        content_type: str,
        cache: str = "no-store",
        extra: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus | int, payload: Any) -> None:
        self._send(status, _json_bytes(payload), "application/json; charset=utf-8")

    def _text(self, status: HTTPStatus | int, text: str) -> None:
        self._send(status, text.encode("utf-8", errors="replace"), "text/plain; charset=utf-8")

    def _start_sse(self) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

    def _sse(self, event: str, data: Any, event_id: str | None = None) -> bool:
        try:
            if event_id is not None:
                self.wfile.write(f"id: {event_id}\n".encode())
            payload = data if isinstance(data, str) else json.dumps(data, separators=(",", ":"))
            self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode())
            self.wfile.flush()
            return True
        except BrokenPipeError, ConnectionResetError, OSError:
            return False

    def _heartbeat(self) -> bool:
        try:
            self.wfile.write(b": keep-alive\n\n")
            self.wfile.flush()
            return True
        except BrokenPipeError, ConnectionResetError, OSError:
            return False

    def _body(self) -> Any:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("invalid Content-Length") from None
        if length < 0 or length > BODY_LIMIT:
            raise ValueError("request body is too large")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw)
        except ValueError:
            raise ValueError("request body is not valid JSON") from None
        if not isinstance(value, dict):
            raise ValueError("request body must be a JSON object")
        return value

    def _query(self, query: str) -> dict[str, str]:
        parsed = urllib.parse.parse_qs(query, keep_blank_values=True)
        return {key: values[-1] if values else "" for key, values in parsed.items()}

    # --- static --------------------------------------------------------------

    def _index(self) -> None:
        try:
            body = _assets().joinpath("index.html").read_bytes()
        except OSError:
            self._text(HTTPStatus.INTERNAL_SERVER_ERROR, "console assets are missing")
            return
        csp = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'"
        )
        self._send(
            HTTPStatus.OK,
            body,
            "text/html; charset=utf-8",
            extra=(
                ("Content-Security-Policy", csp),
                ("X-Frame-Options", "DENY"),
                ("Referrer-Policy", "no-referrer"),
            ),
        )

    def _static(self, rel: str) -> None:
        parts = [part for part in rel.split("/") if part]
        if not parts or any(part in {"..", "."} for part in parts):
            self._text(HTTPStatus.NOT_FOUND, "not found")
            return
        resource = _assets()
        try:
            for part in parts:
                resource = resource.joinpath(part)
            if not resource.is_file():
                self._text(HTTPStatus.NOT_FOUND, "not found")
                return
            body = resource.read_bytes()
        except OSError:
            self._text(HTTPStatus.NOT_FOUND, "not found")
            return
        suffix = "." + parts[-1].rsplit(".", 1)[-1] if "." in parts[-1] else ""
        content_type = (
            STATIC_TYPES.get(suffix)
            or mimetypes.guess_type(parts[-1])[0]
            or "application/octet-stream"
        )
        self._send(HTTPStatus.OK, body, content_type, cache="no-cache")

    # --- GET -----------------------------------------------------------------

    def _api(self, route: Callable[[str, dict[str, str]], None]) -> None:
        """Answer an /api/ request with route, once authorized; its errors become JSON."""
        parsed = urllib.parse.urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            self._text(HTTPStatus.NOT_FOUND, "not found")
            return
        if not self._authorized():
            return
        try:
            route(parsed.path, self._query(parsed.query))
        except BrokenPipeError, ConnectionResetError:
            return
        except DOMAIN_ERRORS as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"internal error: {exc}"})

    def do_GET(self) -> None:
        if not self._guard():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path in {"/", "/index.html"}:
            self._index()
            return
        if path.startswith("/assets/"):
            self._static(urllib.parse.unquote(path.removeprefix("/assets/")))
            return
        if path == "/favicon.ico":
            self._static("favicon.svg")
            return
        self._api(self._get_api)

    def _get_api(self, path: str, query: dict[str, str]) -> None:
        if path == "/api/state":
            self._get_state()
        elif path == "/api/events":
            self._events()
        elif path.startswith("/api/terminals/") and path.endswith("/output"):
            terminal_id = self._path_id(path, "/api/terminals/", "/output")
            try:
                terminal = self.console.terminals.get(terminal_id)
            except TerminalError as exc:
                self._text(HTTPStatus.NOT_FOUND, str(exc))
                return
            self._stream_output(terminal, query)
        elif path.startswith("/api/jobs/") and path.endswith("/output"):
            try:
                job = self.console.jobs.get(self._path_id(path, "/api/jobs/", "/output"))
            except JobError as exc:
                self._text(HTTPStatus.NOT_FOUND, str(exc))
                return
            self._stream_output(job, query)
        elif path.startswith("/api/runs/") and path.endswith("/log"):
            self._run_log(self._path_id(path, "/api/runs/", "/log"))
        elif path == "/api/containers":
            self._json(HTTPStatus.OK, {"containers": running_containers()})
        elif path == "/api/sessions/search":
            self._session_search(query)
        else:
            self._text(HTTPStatus.NOT_FOUND, "not found")

    @staticmethod
    def _path_id(path: str, prefix: str, suffix: str) -> str:
        return urllib.parse.unquote(path.removeprefix(prefix).removesuffix(suffix)).strip("/")

    def _get_state(self) -> None:
        env = self.console.env
        try:
            payload = state.snapshot(env, self.console.terminals.list(), self.console.jobs.list())
        except ConfigError as exc:
            self._json(
                HTTPStatus.OK,
                {
                    "revision": state.revision(env),
                    "error": str(exc),
                    "config": {"path": str(env.paths.config_file)},
                    # `jail init` writes a starter config; the console offers the same.
                    "config_missing": not env.paths.config_file.exists(),
                },
            )
            return
        self._json(HTTPStatus.OK, payload)

    def _events(self) -> None:
        env = self.console.env
        current = state.revision(env)
        self._start_sse()
        if not self._sse("state", {"revision": current}, current):
            return
        last_heartbeat = time.monotonic()
        while True:
            time.sleep(POLL_SECONDS)
            now = state.revision(env)
            if now != current:
                current = now
                if not self._sse("state", {"revision": current}, current):
                    return
                last_heartbeat = time.monotonic()
            elif time.monotonic() - last_heartbeat >= HEARTBEAT_SECONDS:
                if not self._heartbeat():
                    return
                last_heartbeat = time.monotonic()

    def _stream_output(self, source: Terminal | Job, query: dict[str, str]) -> None:
        """Stream a terminal's or job's output from the query's offset until it ends."""
        try:
            offset = int(query.get("offset") or "0")
        except ValueError:
            offset = 0
        self._start_sse()
        while True:
            output = source.output(offset)
            if output.reset and not self._sse("reset", {"offset": output.start}):
                return
            if output.data:
                if not self._sse(
                    "output",
                    {"data": encode_output(output.data), "offset": output.offset},
                    str(output.offset),
                ):
                    return
            elif not output.alive:
                info = source.info()
                self._sse("exit", {"exit_code": info["exit_code"], "state": info["state"]})
                return
            else:
                if not self._heartbeat():
                    return
            offset = output.offset

    def _run_log(self, run_id: str) -> None:
        env = self.console.env
        text = run_log_text(env, resolve_run(env, run_id))
        if len(text) > LOG_LIMIT:
            text = text[-LOG_LIMIT:]
        self._text(HTTPStatus.OK, text)

    def _session_search(self, query: dict[str, str]) -> None:
        project = query.get("project", "")
        text = query.get("q", "").strip()
        agent = query.get("agent") or None
        if not project or not text:
            raise ValueError("project and q are required")
        try:
            limit = max(1, min(50, int(query.get("limit") or "5")))
        except ValueError:
            limit = 5
        results = actions.session_matches(self.console.env, project, text, agent, limit)
        self._json(HTTPStatus.OK, {"results": results})

    # --- POST ----------------------------------------------------------------

    def do_POST(self) -> None:
        if self._guard():
            self._api(self._post_api)

    def _post_api(self, path: str, query: dict[str, str]) -> None:
        body = self._body()
        if path.startswith("/api/actions/"):
            self._action(urllib.parse.unquote(path.removeprefix("/api/actions/")), body)
        elif path == "/api/terminals":
            info = self.console.terminals.create(body)
            self._json(HTTPStatus.OK, {"terminal": info})
        elif path.startswith("/api/terminals/") and path.endswith("/input"):
            terminal = self.console.terminals.get(self._path_id(path, "/api/terminals/", "/input"))
            terminal.write(decode_input(body.get("data")))
            self._json(HTTPStatus.OK, {"ok": True})
        elif path.startswith("/api/terminals/") and path.endswith("/resize"):
            terminal = self.console.terminals.get(self._path_id(path, "/api/terminals/", "/resize"))
            cols, rows = body.get("cols"), body.get("rows")
            if not isinstance(cols, int) or not isinstance(rows, int):
                raise ValueError("cols and rows must be integers")
            terminal.resize(cols, rows)
            self._json(HTTPStatus.OK, {"ok": True})
        elif path == "/api/jobs":
            info = self.console.jobs.start(body)
            self._json(HTTPStatus.OK, {"job": info})
        else:
            self._text(HTTPStatus.NOT_FOUND, "not found")

    def _action(self, verb: str, body: dict[str, Any]) -> None:
        func = actions.ACTIONS.get(verb)
        if func is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": f"unknown action {verb!r}"})
            return
        env = self.console.env
        with self.console.action_lock:
            current = state.revision(env)
            if body.get("revision") != current:
                self._json(
                    HTTPStatus.CONFLICT,
                    {
                        "error": "state changed on disk since this form was loaded; reloaded",
                        "revision": current,
                    },
                )
                return
            result = func(env, body)
            updated = state.revision(env)
        self._json(HTTPStatus.OK, {"ok": True, "result": result, "revision": updated})

    # --- DELETE --------------------------------------------------------------

    def do_DELETE(self) -> None:
        if self._guard():
            self._api(self._delete_api)

    def _delete_api(self, path: str, query: dict[str, str]) -> None:
        if path.startswith("/api/terminals/"):
            info = self.console.terminals.close(self._path_id(path, "/api/terminals/", ""))
            self._json(HTTPStatus.OK, {"terminal": info})
        else:
            self._text(HTTPStatus.NOT_FOUND, "not found")


def create_server(env: Environment, port: int = 8765) -> ConsoleServer:
    console = Console(env)
    server = ConsoleServer(("127.0.0.1", port), Handler)
    server.console = console
    return server


def serve(env: Environment, port: int = 8765, open_browser: bool = True) -> None:
    server = create_server(env, port)
    actual_port = int(server.server_address[1])
    url = f"http://127.0.0.1:{actual_port}/#token={server.console.token}"
    print(f"jail console: {url}")
    print("loopback only; press Ctrl+C to stop")
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.console.terminals.close_all()
        server.server_close()

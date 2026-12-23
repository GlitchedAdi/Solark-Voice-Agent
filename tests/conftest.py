import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def private_data(tmp_path, monkeypatch):
    """Keep tests away from the user's real memories, keys, reminders and logs."""
    from solark import config, safety
    from solark.tools import personal
    monkeypatch.setattr(personal, "DATA", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setattr(config, "FILE", tmp_path / "config.toml")
    monkeypatch.setattr(safety, "LOGS", tmp_path)
    monkeypatch.setattr(personal, "open_setup", lambda service: None)
    from solark import app, brain
    from solark.tools import myself
    monkeypatch.setattr(brain.Brain, "warm_up", lambda self: None)
    monkeypatch.setattr(brain, "LEARN_AFTER", 3600)
    monkeypatch.setattr(app.Assistant, "_get_ready", lambda self: None)
    # No test may ever open something, turn off, lock or change this PC.
    from solark.tools import system
    monkeypatch.setattr(system, "_apps", {"Nothing": "nothing"})
    monkeypatch.setattr(system.os, "startfile", lambda target: pytest.fail(f"a test tried to open {target}"))
    popen = system.subprocess.Popen
    monkeypatch.setattr(system.subprocess, "Popen", lambda args, *a, **k: pytest.fail(f"a test tried to run {args}")
                        if "explorer" in str(args[0]).lower() or "shutdown" in str(args[0]).lower() else popen(args, *a, **k))
    monkeypatch.setattr(myself, "SHUTDOWN", "nothing-like-this.exe")
    monkeypatch.setattr(myself, "_run_power", lambda ctx, action: ctx.powered.append(action))
    # Nor may one talk to anything but this PC.
    connect = socket.socket.connect

    def local_only(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise OSError(f"a test tried to reach {address[0]}")
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", local_only)
    from solark import __main__ as main
    monkeypatch.setattr(main, "set_autostart", lambda on: None)
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def serve():
    """Start a local web server. handler(method, path, query, body, headers) returns (status, type, text)."""
    servers = []

    def start(handler):
        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                url = urlsplit(self.path)
                form = "form" in (self.headers.get("Content-Type") or "")
                body = {k: v[0] for k, v in parse_qs(raw).items()} if form else json.loads(raw or "{}")
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                status, kind, text = handler(self.command, url.path, query, body, dict(self.headers))
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())
            do_GET = do_POST = answer

            def log_message(self, *a):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}"
    yield start
    for s in servers:
        s.shutdown()

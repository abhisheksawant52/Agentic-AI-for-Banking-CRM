"""Live architecture view.

`serve()` runs a tiny stdlib HTTP server:
    /            the animated diagram
    /events      Server-Sent Events: every line appended to the agent's trace JSONL, as it happens
    /last_turn   the events of the most recent turn (for the "Replay" button)
The agent and the viewer are decoupled processes that share only the trace file, so the same
setup works in a terminal, in docker-compose (shared volume) or against a log shipper.
"""
from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import layout

_HTML = Path(__file__).with_name("live.html")


def render_html(mode: str) -> str:
    html = _HTML.read_text(encoding="utf-8")
    return html.replace("/*__LAYOUT__*/null", json.dumps(layout.as_dict())).replace("__MODE__", mode)


def write_standalone(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html("standalone"), encoding="utf-8")
    return path


def last_turn(trace_path: Path) -> list[dict]:
    if not trace_path.exists():
        return []
    events = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    starts = [i for i, e in enumerate(events) if e.get("kind") == "turn_start"]
    return events[starts[-1]:] if starts else []


def make_handler(trace_path: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):          # keep the console quiet
            pass

        def _send(self, body: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                self._send(render_html("server").encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/last_turn":
                self._send(json.dumps(last_turn(trace_path)).encode("utf-8"), "application/json")
            elif path == "/events":
                self._stream()
            else:
                self.send_error(404)

        def _stream(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                while not trace_path.exists():
                    self.wfile.write(b": waiting for trace file\n\n")
                    self.wfile.flush()
                    time.sleep(1)
                with trace_path.open(encoding="utf-8") as fh:
                    fh.seek(0, 2)                                 # tail: only events from now on
                    idle = 0.0
                    while True:
                        line = fh.readline()
                        if line.endswith("\n"):
                            self.wfile.write(f"data: {line.strip()}\n\n".encode())
                            self.wfile.flush()
                            idle = 0.0
                        else:
                            if line:                              # partial line: wait for the rest
                                fh.seek(fh.tell() - len(line.encode("utf-8")))
                            time.sleep(0.1)
                            idle += 0.1
                            if idle >= 15:
                                self.wfile.write(b": keep-alive\n\n")
                                self.wfile.flush()
                                idle = 0.0
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    return Handler


def serve(host: str, port: int, trace_path: Path) -> None:
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer((host, port), make_handler(trace_path))
    print(f"Live architecture view: http://{host}:{port}/   (tailing {trace_path})")
    print("Run the agent in another terminal (python -m crm_agent) and watch the diagram react. Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()

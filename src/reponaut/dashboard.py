"""Read-only local loopback web dashboard for inspecting audited RepoNaut state."""

from __future__ import annotations

import html
import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from .reporting import metrics
from .security import redact_secrets
from .store import Store

_CSS = """
body{font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;background:#0d1117;color:#e6edf3;margin:0;padding:24px;line-height:1.5}
h1,h2{margin:0 0 12px;font-weight:600}
a{color:#58a6ff;text-decoration:none}a:hover{text-decoration:underline}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:16px 0 24px}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:14px}
.label{color:#8b949e;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.val{font-size:24px;font-weight:700;margin-top:4px}
table{width:100%;border-collapse:collapse;background:#161b22;border:1px solid #30363d;border-radius:8px;overflow:hidden}
th,td{padding:10px 12px;border-bottom:1px solid #21262d;text-align:left;font-size:13px}
th{color:#8b949e;font-weight:600;background:#1c2128}
pre{background:#0b0f14;border:1px solid #30363d;border-radius:8px;padding:12px;overflow:auto;font-size:12px}
.badge{padding:2px 8px;border-radius:12px;font-size:11px;font-weight:600;background:#21262d}
.ok{background:#1f6f3b;color:#fff}.warn{background:#9e6a03;color:#fff}.bad{background:#8e1f1f;color:#fff}
"""


def _badge(state: str) -> str:
    cls = (
        "ok"
        if state in {"PATCH_VERIFIED", "INDEXED", "CHECKS_COMPLETE"}
        else ("bad" if state in {"BLOCKED", "FAILED", "CANCELLED"} else "warn")
    )
    return f'<span class="badge {cls}">{html.escape(state)}</span>'


def _page(title: str, body: str) -> bytes:
    doc = (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{_CSS}</style></head>"
        f"<body><h1>{html.escape(title)}</h1>{body}</body></html>"
    )
    return doc.encode("utf-8")


def _status_payload(store: Store) -> dict[str, Any]:
    audit = store.audit()
    runs: dict[str, list[str]] = {}
    latest_ref: dict[str, str] = {}
    for event in audit["events"]:
        rid = event["run"]
        runs.setdefault(rid, []).append(event["state"])
        latest_ref[rid] = event["ref"]
    summaries = []
    for rid in reversed(list(runs)):
        rec = json.loads(store.get(latest_ref[rid]))
        summaries.append(
            {
                "run": rid,
                "operation": rec.get("operation", "unknown"),
                "state": rec.get("state", runs[rid][-1]),
                "root": rec.get("root", ""),
                "file": rec.get("file", ""),
                "elapsed_seconds": rec.get("elapsed_seconds"),
            }
        )
    return {
        "audit_head": audit["head"],
        "event_count": len(audit["events"]),
        "metrics": metrics(store),
        "runs": summaries[:100],
    }


def render_index(store: Store) -> bytes:
    data = _status_payload(store)
    m = data["metrics"]
    repro = "-" if m["reproduction_rate"] is None else f"{m['reproduction_rate'] * 100:.0f}%"
    ver = "-" if m["verification_rate"] is None else f"{m['verification_rate'] * 100:.0f}%"
    cards = (
        f'<div class="grid">'
        f'<div class="card"><div class="label">Workflows</div><div class="val">{m["workflows"]}</div></div>'
        f'<div class="card"><div class="label">Verified</div><div class="val">{m["verified"]}</div></div>'
        f'<div class="card"><div class="label">Reproduction Rate</div><div class="val">{repro}</div></div>'
        f'<div class="card"><div class="label">Verification Rate</div><div class="val">{ver}</div></div>'
        f'<div class="card"><div class="label">Audit Events</div><div class="val">{data["event_count"]}</div></div>'
        f"</div>"
    )
    rows = []
    for item in data["runs"]:
        rid = html.escape(str(item["run"]))
        rows.append(
            f'<tr><td><a href="/run/{rid}">{rid}</a></td>'
            f"<td>{html.escape(str(item['operation']))}</td>"
            f"<td>{_badge(str(item['state']))}</td>"
            f"<td>{html.escape(str(item['root']))}</td>"
            f"<td>{html.escape(str(item['file']))}</td>"
            f"<td>{html.escape(str(item['elapsed_seconds'] if item['elapsed_seconds'] is not None else '-'))}</td></tr>"
        )
    head = html.escape(data["audit_head"][:16] or "(empty)")
    body = (
        f'<p class="label">Read-only local state · Audit head: <code>{head}</code> · '
        f'<a href="/api/status">JSON API</a></p>{cards}<h2>Recent Runs</h2>'
        f"<table><thead><tr><th>Run</th><th>Operation</th><th>State</th><th>Target</th>"
        f"<th>File</th><th>Seconds</th></tr></thead><tbody>"
        + ("".join(rows) or '<tr><td colspan="6">No runs recorded yet.</td></tr>')
        + "</tbody></table>"
    )
    return _page("RepoNaut Dashboard", body)


def render_run(store: Store, run_id: str) -> bytes | None:
    if not re.fullmatch(r"[0-9a-f]{1,32}", run_id):
        return None
    try:
        events = store.audit(run_id)["events"]
        rec = json.loads(store.get(events[-1]["ref"]))
    except ValueError:
        return None
    timeline = " → ".join(html.escape(e["state"]) for e in events)
    parts = [
        '<p><a href="/">← Back to overview</a></p>',
        (
            f'<div class="card"><div class="label">State</div><p>{_badge(str(rec.get("state", "unknown")))}</p>'
            f'<div class="label">Timeline</div><p>{timeline}</p></div>'
        ),
    ]
    if isinstance(rec.get("root_cause"), dict):
        rc = html.escape(json.dumps(rec["root_cause"], indent=2))
        parts.append(f"<h2>Root Cause</h2><pre>{redact_secrets(rc)}</pre>")
    if rec.get("diff"):
        parts.append(
            f"<h2>Patch Diff</h2><pre>{html.escape(redact_secrets(str(rec['diff'])))}</pre>"
        )
    return _page(f"Run {run_id}", "".join(parts))


def make_server(store: Store, port: int = 8765) -> HTTPServer:
    """Create a read-only HTTP server strictly bound to loopback 127.0.0.1."""
    if not 0 <= port <= 65535:
        raise ValueError("Port must be between 0 and 65535")
    home = store.home
    settings = store.settings

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, content_type: str, payload: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header(
                "Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'"
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            local = Store(home, settings=settings)
            try:
                if path == "/":
                    self._send(200, "text/html; charset=utf-8", render_index(local))
                elif path == "/api/status":
                    raw = json.dumps(_status_payload(local), indent=2).encode("utf-8")
                    self._send(200, "application/json", raw)
                elif path.startswith("/run/"):
                    rendered = render_run(local, path.removeprefix("/run/"))
                    if rendered is None:
                        self._send(404, "text/plain; charset=utf-8", b"Unknown run")
                    else:
                        self._send(200, "text/html; charset=utf-8", rendered)
                else:
                    self._send(404, "text/plain; charset=utf-8", b"Not found")
            finally:
                local.db.close()

        def do_HEAD(self) -> None:
            self.do_GET()

        def _method_not_allowed(self) -> None:
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_PUT = do_PATCH = do_DELETE = _method_not_allowed

        def log_message(self, format: str, *args: object) -> None:
            return

    return HTTPServer(("127.0.0.1", port), Handler)

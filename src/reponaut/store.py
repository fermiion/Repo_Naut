"""Local index, immutable artifact names and chained workflow events."""

import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from .config import Settings

Record = dict[str, Any]


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Store:
    def __init__(
        self, directory: str | Path, root: Path | None = None, settings: Settings | None = None
    ) -> None:
        self.settings = settings or Settings()
        self.home = Path(directory).expanduser().resolve()
        if root and self.home.is_relative_to(root):
            raise ValueError("Keep the state directory outside the target")
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.home / "state.db")
        if self.db.execute("PRAGMA user_version").fetchone()[0] > 1:
            self.db.close()
            raise ValueError("State requires a newer RepoNaut")
        self.db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, data TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS symbols USING fts5(root UNINDEXED,path,name,kind,line UNINDEXED);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,run TEXT,body TEXT,hash TEXT);
        CREATE TRIGGER IF NOT EXISTS immutable BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TRIGGER IF NOT EXISTS permanent BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TABLE IF NOT EXISTS attempts(day TEXT PRIMARY KEY, count INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS usage(provider TEXT,model TEXT,created INTEGER,input_tokens INTEGER,output_tokens INTEGER);
        CREATE TABLE IF NOT EXISTS discoveries(run TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS active(run TEXT PRIMARY KEY, cancelled INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS run_events ON events(run, id);
        CREATE TABLE IF NOT EXISTS used(token TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS budget(day TEXT PRIMARY KEY, reserved INTEGER NOT NULL);
        PRAGMA user_version = 1;
        COMMIT;
        """)

    def budget(self) -> Record:
        day, used, reserved = self.db.execute("""
            SELECT date('now'), COALESCE((SELECT count FROM attempts WHERE day=date('now')),0),
            COALESCE((SELECT reserved FROM budget WHERE day=date('now')),0)
        """).fetchone()
        return {
            "day_utc": day,
            "attempts": used,
            "reserved_microusd": reserved,
            "daily_budget_microusd": self.settings.daily_budget_microusd,
        }

    def reserve_request(self, *, hosted: bool = False) -> None:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if hosted:
                cap = self.settings.daily_budget_microusd
                reserve = self.settings.hosted_request_microusd
                if cap >= 0 and (not reserve or self.budget()["reserved_microusd"] + reserve > cap):
                    raise ValueError("Hosted budget exceeded or per-request reservation missing")
                self.db.execute(
                    "INSERT INTO budget VALUES(date('now'),?) ON CONFLICT(day) DO UPDATE SET reserved=reserved+excluded.reserved",
                    (reserve,),
                )
            self.db.execute("INSERT OR IGNORE INTO attempts VALUES (date('now'),0)")
            updated = self.db.execute(
                "UPDATE attempts SET count=count+1 WHERE day=date('now') AND count<?",
                (self.settings.daily_requests,),
            )
            if updated.rowcount != 1:
                raise ValueError("Daily AI request limit reached")

    def put(self, data: bytes) -> str:
        key = digest(data)
        path = self.home / key
        if not path.exists():
            temp = self.home / uuid.uuid4().hex
            temp.write_bytes(data)
            temp.replace(path)
        self.get(key)
        return key

    def get(self, key: str) -> bytes:
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("Invalid artifact identifier")
        data = (self.home / key).read_bytes()
        if digest(data) != key:
            raise ValueError("Artifact integrity failure")
        return data

    def cancel(self, run: str) -> None:
        with self.db:
            changed = self.db.execute("UPDATE active SET cancelled=1 WHERE run=?", (run,))
            if changed.rowcount != 1:
                raise ValueError("No pending workflow for this run")

    def cancel_requested(self, run: str) -> bool:
        return bool(
            self.db.execute("SELECT 1 FROM active WHERE run=? AND cancelled=1", (run,)).fetchone()
        )

    def record(self, run: str, state: str, payload: Record, *, finished: bool = False) -> None:
        ref = self.put(encode(payload))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if state == "STARTED":
                self.db.execute("INSERT INTO active(run) VALUES (?)", (run,))
            if state != "CANCELLED" and self.cancel_requested(run):
                raise KeyboardInterrupt("Cancelled by operator")
            if finished:
                self.db.execute("DELETE FROM active WHERE run=?", (run,))
                if "contract_candidates" in payload:
                    self.db.execute("INSERT INTO discoveries VALUES (?)", (run,))
            row = self.db.execute("SELECT hash FROM events ORDER BY id DESC LIMIT 1").fetchone()
            body = encode(
                {
                    "run": run,
                    "state": state,
                    "ref": ref,
                    "time": time.time_ns(),
                    "previous": row[0] if row else "",
                }
            ).decode()
            self.db.execute(
                "INSERT INTO events(run,body,hash) VALUES (?,?,?)",
                (run, body, digest(body.encode())),
            )

    def audit(self, run: str | None = None) -> Record:
        previous = ""
        history = []
        for name, body, key in self.db.execute("SELECT run,body,hash FROM events ORDER BY id"):
            event = json.loads(body)
            if (
                digest(body.encode()) != key
                or event["previous"] != previous
                or name != event["run"]
            ):
                raise ValueError("Audit chain damaged")
            previous = key
            data = json.loads(self.get(event["ref"]))
            if data.get("preview"):
                self.get(data["preview"])
            for ref in data.get("artifacts", {}).values():
                self.get(ref)
            if run is None or run == name:
                history.append(dict(event, hash=key))
        if run and not history:
            raise ValueError("Unknown run")
        return {"events": history, "head": previous}

    def usage(self) -> list[Record]:
        rows = self.db.execute("""
            SELECT provider,model,count(*),sum(input_tokens),sum(output_tokens),
                   count(*)-count(input_tokens+output_tokens)
            FROM usage GROUP BY provider,model ORDER BY provider,model
        """)
        keys = ("provider", "model", "responses", "input_tokens", "output_tokens", "unknown_usage")
        return [dict(zip(keys, row)) for row in rows]

    def latest(self, run: str) -> Record:
        event = self.audit(run)["events"][-1]
        payload: Record = json.loads(self.get(event["ref"]))
        return payload

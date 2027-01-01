"""SQLite storage: turns with their traces, jobs, proposals and synced documents."""
import json
import sqlite3
import threading
import time
import uuid

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns(
  id TEXT PRIMARY KEY, conversation TEXT NOT NULL, question TEXT NOT NULL, context TEXT NOT NULL,
  status TEXT NOT NULL, answer TEXT, checkpoint TEXT, citations TEXT, trace TEXT, error TEXT,
  created REAL NOT NULL, finished REAL);
CREATE INDEX IF NOT EXISTS turns_conversation ON turns(conversation, created);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, stage TEXT, result TEXT, error TEXT,
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(
  id TEXT PRIMARY KEY, turn TEXT NOT NULL, correction TEXT NOT NULL, status TEXT NOT NULL, stage TEXT,
  diagnosis TEXT, edits TEXT, base_hash TEXT, diff TEXT, lint TEXT, replay TEXT, error TEXT, backup TEXT,
  created REAL NOT NULL, decided REAL);
CREATE TABLE IF NOT EXISTS docs(
  box_id TEXT PRIMARY KEY, name TEXT NOT NULL, sha1 TEXT, status TEXT NOT NULL, reason TEXT,
  position TEXT, chunks INTEGER NOT NULL DEFAULT 0, synced REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
JSON_COLUMNS = {"context", "checkpoint", "citations", "trace", "result", "diagnosis", "edits", "diff", "lint",
                "replay", "backup"}

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        config.DATA.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(config.DATA / "karen.db", check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
    return _conn


def close() -> None:
    global _conn
    if _conn is not None:
        _conn.close()
        _conn = None


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def _encode(key, value):
    return json.dumps(value) if key in JSON_COLUMNS and value is not None else value


def _decode(row) -> dict:
    return {k: json.loads(row[k]) if k in JSON_COLUMNS and row[k] is not None else row[k] for k in row.keys()}


def rows(sql: str, *args) -> list[dict]:
    with _lock:
        return [_decode(r) for r in connect().execute(sql, args).fetchall()]


def row(sql: str, *args) -> dict | None:
    found = rows(sql, *args)
    return found[0] if found else None


def execute(sql: str, *args) -> None:
    with _lock:
        connect().execute(sql, args)


def insert(table: str, **values) -> None:
    cols = ", ".join(values)
    marks = ", ".join("?" * len(values))
    execute(f"INSERT OR REPLACE INTO {table}({cols}) VALUES({marks})", *(_encode(k, v) for k, v in values.items()))


def update(table: str, id_: str, **values) -> None:
    sets = ", ".join(f"{k}=?" for k in values)
    execute(f"UPDATE {table} SET {sets} WHERE id=?", *(_encode(k, v) for k, v in values.items()), id_)


def get_meta(key: str, default=None):
    found = row("SELECT value FROM meta WHERE key=?", key)
    return json.loads(found["value"]) if found else default


def set_meta(key: str, value) -> None:
    insert("meta", key=key, value=json.dumps(value))


def mark_interrupted() -> None:
    """Work that was running when the process stopped cannot resume; say so instead of spinning forever."""
    now = time.time()
    message = "I was restarted in the middle of this. Please try again."
    execute("UPDATE turns SET status='failed', error=?, finished=? WHERE status='running'", message, now)
    execute("UPDATE jobs SET status='failed', error=?, updated=? WHERE status='running'", message, now)
    execute("UPDATE proposals SET status='failed', error=? WHERE status='working'", message)

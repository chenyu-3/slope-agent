from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config


TZ = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    short_title TEXT NOT NULL,
    filename TEXT NOT NULL,
    figure TEXT,
    pdf_page INTEGER,
    source_url TEXT,
    paper_url TEXT,
    license TEXT,
    target_system TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    analysis_json TEXT,
    analysis_mode TEXT,
    analyzed_at TEXT,
    sha256 TEXT
);

CREATE TABLE IF NOT EXISTS points (
    point_id TEXT PRIMARY KEY,
    point_name TEXT NOT NULL,
    zone TEXT NOT NULL,
    sensor_type TEXT NOT NULL,
    metric TEXT NOT NULL,
    unit TEXT NOT NULL,
    role TEXT,
    description TEXT
);

CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    point_id TEXT NOT NULL,
    point_name TEXT,
    zone TEXT,
    sensor_type TEXT,
    metric TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT,
    observed_at TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    evidence_id TEXT,
    confidence REAL,
    quality_flag TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL,
    UNIQUE(point_id, metric, observed_at, source_kind)
);

CREATE INDEX IF NOT EXISTS idx_obs_series
ON observations(point_id, metric, observed_at);

CREATE TABLE IF NOT EXISTS rule_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    rules_json TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL,
    activated_at TEXT
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT,
    as_of TEXT,
    zone TEXT,
    goal TEXT,
    provider TEXT,
    rule_version TEXT,
    risk_level TEXT,
    status TEXT NOT NULL,
    result_json TEXT,
    trace_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    risk_level TEXT,
    status TEXT NOT NULL,
    actions_json TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    approved_at TEXT,
    closed_at TEXT,
    FOREIGN KEY(run_id) REFERENCES agent_runs(id)
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    cause TEXT,
    comment TEXT,
    actor TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(work_order_id) REFERENCES work_orders(id)
);

CREATE TABLE IF NOT EXISTS rule_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_code TEXT NOT NULL UNIQUE,
    base_version TEXT NOT NULL,
    candidate_version TEXT NOT NULL,
    rules_json TEXT NOT NULL,
    rationale TEXT,
    trigger_feedback_id INTEGER,
    metrics_json TEXT,
    status TEXT NOT NULL DEFAULT 'proposed',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    FOREIGN KEY(trigger_feedback_id) REFERENCES feedback(id)
);

CREATE TABLE IF NOT EXISTS live_analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    original_filename TEXT,
    stored_filename TEXT NOT NULL,
    mime_type TEXT,
    sha256 TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    engine TEXT,
    elapsed_ms REAL,
    token_count INTEGER,
    avg_confidence REAL,
    result_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'needs_review',
    confirmed_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    confirmed_at TEXT
);

CREATE TABLE IF NOT EXISTS local_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL,
    point_id TEXT NOT NULL,
    point_name TEXT,
    metric TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT,
    observed_at TEXT NOT NULL,
    confidence REAL,
    raw_text TEXT,
    unit_assumed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY(analysis_id) REFERENCES live_analyses(id)
);

CREATE TABLE IF NOT EXISTS chat_conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta_json TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(conversation_id) REFERENCES chat_conversations(id)
);
"""


class Database:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or config.DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(str(self.path), timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.connect() as conn:
            cur = conn.execute(sql, tuple(params))
            return cur.lastrowid

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        with self.connect() as conn:
            row = conn.execute(sql, tuple(params)).fetchone()
        return row[0] if row else None

    def insert(self, table: str, data: dict) -> int:
        cols = ", ".join(data.keys())
        marks = ", ".join("?" for _ in data)
        return self.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(data.values()))


def loads(value: str | None, default: Any = None) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

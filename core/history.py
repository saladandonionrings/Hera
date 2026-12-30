"""Local persistence for past scans - every completed scan (/scan and
/scan-stream) is recorded here automatically, giving the UI a "History"
list to revisit without re-running the scan. A scan can also be marked
"saved", which is just a flag the UI uses to pin/highlight it - every
scan's raw_logs are kept either way, nothing is deleted automatically.

SQLite rather than anything heavier: this is a single-user local tool,
scan logs are plain text, and sqlite3 is stdlib - no new dependency.
"""
import os
import sqlite3
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "hera_history.db")


def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target TEXT NOT NULL,
                target_type TEXT,
                raw_logs TEXT NOT NULL,
                created_at TEXT NOT NULL,
                saved INTEGER NOT NULL DEFAULT 0,
                label TEXT
            )
        """)


def record_scan(target, target_type, raw_logs):
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO scans (target, target_type, raw_logs, created_at, saved) VALUES (?, ?, ?, ?, 0)",
            (target, target_type, raw_logs, datetime.now(timezone.utc).isoformat()),
        )
        return cur.lastrowid


def list_scans(saved_only=False, limit=200):
    query = "SELECT id, target, target_type, created_at, saved, label FROM scans"
    if saved_only:
        query += " WHERE saved = 1"
    query += " ORDER BY id DESC LIMIT ?"
    with _connect() as conn:
        rows = conn.execute(query, (limit,)).fetchall()
        return [dict(row) for row in rows]


def get_scan(scan_id):
    with _connect() as conn:
        row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
        return dict(row) if row else None


def set_saved(scan_id, saved, label=None):
    with _connect() as conn:
        if label is not None:
            conn.execute("UPDATE scans SET saved = ?, label = ? WHERE id = ?", (1 if saved else 0, label, scan_id))
        else:
            conn.execute("UPDATE scans SET saved = ? WHERE id = ?", (1 if saved else 0, scan_id))
        return conn.total_changes > 0


def delete_scan(scan_id):
    with _connect() as conn:
        conn.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
        return conn.total_changes > 0

"""
Job store backed by SQLite.

Keeps a single `jobs` table tracking the lifecycle:
UPLOADED -> QUEUED -> PROCESSING -> COMPLETED / FAILED.

Uses a threading write lock so gunicorn threads and the worker thread
never collide or corrupt the database.
"""

import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Optional, List, Dict, Any

import config

_write_lock = threading.Lock()


@contextmanager
def _conn():
    """Open a short-lived SQLite connection, auto-commit on success, and close."""
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Initialize the jobs table if it does not exist."""
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id            TEXT PRIMARY KEY,
                original_name TEXT,
                input_key     TEXT,
                output_key    TEXT,
                operation     TEXT,
                format        TEXT,
                quality       TEXT,
                page_size     TEXT,
                input_size    INTEGER DEFAULT 0,
                output_size   INTEGER DEFAULT 0,
                status        TEXT,
                progress      INTEGER DEFAULT 0,
                error         TEXT,
                log           TEXT,
                created_at    REAL,
                started_at    REAL,
                finished_at   REAL
            )
            """
        )


def create_job(job_id: str, original_name: str, input_key: str, input_size: int = 0) -> None:
    """Create a new job row in UPLOADED state."""
    with _write_lock, _conn() as c:
        c.execute(
            """
            INSERT INTO jobs (id, original_name, input_key, input_size, status, progress, created_at)
            VALUES (?, ?, ?, ?, 'UPLOADED', 0, ?)
            """,
            (job_id, original_name, input_key, input_size, time.time()),
        )


def update_job(job_id: str, **fields: Any) -> None:
    """Update arbitrary columns for a given job ID."""
    if not fields:
        return
    assignments = ", ".join(f"{col} = ?" for col in fields)
    values = list(fields.values()) + [job_id]
    with _write_lock, _conn() as c:
        c.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", values)


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    """Fetch a single job as a dictionary, or None if not found."""
    with _conn() as c:
        row = c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None


def recent_jobs(limit: int = config.RECENT_JOBS_LIMIT) -> List[Dict[str, Any]]:
    """Fetch recent jobs ordered by creation timestamp descending."""
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def clear_jobs() -> int:
    """
    Delete completed and failed jobs from the database.
    Fixes the reference flaw: Never deletes active jobs (UPLOADED, QUEUED, PROCESSING).
    """
    with _write_lock, _conn() as c:
        cur = c.execute("DELETE FROM jobs WHERE status IN ('COMPLETED', 'FAILED')")
        return cur.rowcount

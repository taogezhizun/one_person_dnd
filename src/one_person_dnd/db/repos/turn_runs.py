from __future__ import annotations

import json
import sqlite3


def get(conn: sqlite3.Connection, *, session_id: int, attempt_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM turn_runs WHERE session_id = ? AND attempt_id = ?",
        (session_id, attempt_id),
    ).fetchone()
    return dict(row) if row else None


def list_unpublished(conn: sqlite3.Connection, *, session_id: int, limit: int = 5) -> list[dict]:
    rows = conn.execute(
        """SELECT attempt_id, phase, state_json, updated_at FROM turn_runs
        WHERE session_id = ? AND turn_index IS NULL AND state_json != '{}'
        ORDER BY updated_at DESC, rowid DESC LIMIT ?""", (session_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def reserve(conn: sqlite3.Connection, *, session_id: int, attempt_id: str, fingerprint: str, snapshot: dict) -> dict:
    conn.execute(
        """INSERT OR IGNORE INTO turn_runs(session_id, attempt_id, fingerprint, snapshot_json)
        VALUES (?, ?, ?, ?)""",
        (session_id, attempt_id, fingerprint, json.dumps(snapshot, ensure_ascii=False)),
    )
    return get(conn, session_id=session_id, attempt_id=attempt_id)


def claim(conn: sqlite3.Connection, *, session_id: int, attempt_id: str, token: str, lease: int) -> bool:
    result = conn.execute(
        """UPDATE turn_runs SET claim_token = ?, claim_expires_at = unixepoch() + ?
        WHERE session_id = ? AND attempt_id = ? AND turn_index IS NULL
        AND (claim_token IS NULL OR claim_expires_at <= unixepoch() OR claim_token = ?)
        AND NOT EXISTS (
          SELECT 1 FROM turn_runs other WHERE other.session_id = turn_runs.session_id
          AND other.attempt_id != turn_runs.attempt_id AND other.turn_index IS NULL
          AND other.claim_token IS NOT NULL AND other.claim_expires_at > unixepoch()
        )""",
        (token, lease, session_id, attempt_id, token),
    )
    return result.rowcount == 1


def checkpoint(conn: sqlite3.Connection, *, session_id: int, attempt_id: str, token: str,
               phase: str, state: dict, lease: int, turn_index: int | None = None) -> None:
    result = conn.execute(
        """UPDATE turn_runs SET phase = ?, state_json = ?, claim_expires_at = unixepoch() + ?,
        turn_index = ?, updated_at = CURRENT_TIMESTAMP
        WHERE session_id = ? AND attempt_id = ? AND claim_token = ? AND turn_index IS NULL""",
        (phase, json.dumps(state, ensure_ascii=False), lease, turn_index, session_id, attempt_id, token),
    )
    if result.rowcount != 1:
        raise RuntimeError("turn generation ownership changed")


def release(conn: sqlite3.Connection, *, session_id: int, attempt_id: str, token: str) -> None:
    conn.execute(
        """UPDATE turn_runs SET claim_token = NULL, claim_expires_at = NULL
        WHERE session_id = ? AND attempt_id = ? AND claim_token = ?""",
        (session_id, attempt_id, token),
    )


def discard_unstarted(conn: sqlite3.Connection, *, session_id: int, attempt_id: str, fingerprint: str) -> None:
    """A denied reservation has neither model work nor dice to preserve."""
    conn.execute(
        """DELETE FROM turn_runs WHERE session_id = ? AND attempt_id = ? AND fingerprint = ?
        AND phase = 'reserved' AND state_json = '{}' AND claim_token IS NULL AND turn_index IS NULL""",
        (session_id, attempt_id, fingerprint),
    )


def delete_all_for_session(conn: sqlite3.Connection, *, session_id: int) -> None:
    conn.execute("DELETE FROM turn_runs WHERE session_id = ?", (session_id,))

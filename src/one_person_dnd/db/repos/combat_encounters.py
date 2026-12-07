from __future__ import annotations

import json
import sqlite3
from typing import Any


class CombatEncounterConflictError(ValueError):
    """Raised when compare_and_swap observes a concurrent encounter change."""


def _serialize_state(state: dict[str, Any] | str) -> str:
    if isinstance(state, str):
        return state
    return json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def get(conn: sqlite3.Connection, *, session_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT state_json FROM combat_encounters WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    if not row:
        return None
    data = json.loads(row[0])
    if not isinstance(data, dict):
        raise ValueError("Stored combat encounter state must be a JSON object")
    return data


def compare_and_swap(
    conn: sqlite3.Connection,
    *,
    session_id: int,
    expected: dict[str, Any] | str | None,
    updated: dict[str, Any] | str | None,
) -> None:
    """Caller owns the transaction; a competing transition cannot overwrite it."""
    if expected is None:
        if updated is None:
            return
        result = conn.execute(
            "INSERT OR IGNORE INTO combat_encounters(session_id,state_json) VALUES (?,?)",
            (session_id, _serialize_state(updated)),
        )
    elif updated is None:
        result = conn.execute(
            "DELETE FROM combat_encounters WHERE session_id=? AND state_json=?",
            (session_id, _serialize_state(expected)),
        )
    else:
        result = conn.execute(
            "UPDATE combat_encounters SET state_json=?,updated_at=datetime('now') WHERE session_id=? AND state_json=?",
            (_serialize_state(updated), session_id, _serialize_state(expected)),
        )
    if result.rowcount != 1:
        raise CombatEncounterConflictError("Encounter changed; refresh before submitting")

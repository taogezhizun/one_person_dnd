from __future__ import annotations

import json
import sqlite3

from one_person_dnd.combat import CombatError, CombatState


def _json(state: CombatState) -> str:
    return json.dumps(state.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def get(conn: sqlite3.Connection, *, session_id: int) -> CombatState | None:
    row = conn.execute("SELECT state_json FROM combat_encounters WHERE session_id = ?", (session_id,)).fetchone()
    return CombatState.from_dict(json.loads(row[0])) if row else None


def compare_and_swap(conn: sqlite3.Connection, *, session_id: int, expected: CombatState | None, updated: CombatState | None) -> None:
    """Caller owns the transaction; a competing transition cannot overwrite it."""
    if expected is None:
        if updated is None:
            return
        result = conn.execute(
            "INSERT OR IGNORE INTO combat_encounters(session_id,state_json) VALUES (?,?)",
            (session_id, _json(updated)),
        )
    elif updated is None:
        result = conn.execute("DELETE FROM combat_encounters WHERE session_id=? AND state_json=?", (session_id, _json(expected)))
    else:
        result = conn.execute(
            "UPDATE combat_encounters SET state_json=?,updated_at=datetime('now') WHERE session_id=? AND state_json=?",
            (_json(updated), session_id, _json(expected)),
        )
    if result.rowcount != 1:
        raise CombatError("Encounter changed; refresh before submitting")

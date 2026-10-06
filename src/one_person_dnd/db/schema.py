from __future__ import annotations

import sqlite3
from pathlib import Path

from one_person_dnd.db.conn import get_connection


SCHEMA_VERSION = 15


def _apply_schema_v1(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS campaigns (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          last_opened_at TEXT
        );

        CREATE TABLE IF NOT EXISTS sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          campaign_id INTEGER NOT NULL,
          title TEXT NOT NULL,
          current_scene TEXT,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_campaign_id ON sessions(campaign_id);

        CREATE TABLE IF NOT EXISTS world_bible_entries (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          campaign_id INTEGER NOT NULL,
          type TEXT NOT NULL,
          title TEXT NOT NULL,
          content TEXT NOT NULL,
          tags TEXT,
          related_locations TEXT,
          related_npcs TEXT,
          updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_world_bible_campaign_id ON world_bible_entries(campaign_id);
        CREATE INDEX IF NOT EXISTS idx_world_bible_type ON world_bible_entries(type);

        CREATE TABLE IF NOT EXISTS story_journal_entries (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          scene_id TEXT,
          summary TEXT NOT NULL,
          open_threads TEXT,
          key_facts TEXT,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_story_journal_session_id ON story_journal_entries(session_id);

        CREATE TABLE IF NOT EXISTS turn_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          turn_index INTEGER NOT NULL,
          player_text TEXT NOT NULL,
          dm_text TEXT NOT NULL,
          dice_events TEXT,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_turn_logs_unique_turn ON turn_logs(session_id, turn_index);
        """
    )


def _apply_schema_v2(conn: sqlite3.Connection) -> None:
    """
    Add session-level persistent info blocks for the game sidebar.
    """
    # SQLite doesn't support IF NOT EXISTS for ADD COLUMN, so we check table_info first.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions);").fetchall()}
    if "session_state" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN session_state TEXT;")
    if "pinned_world_notes" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN pinned_world_notes TEXT;")


def _apply_schema_v3(conn: sqlite3.Connection) -> None:
    """
    Plot threads (Quest/Thread Tracker) for long-term continuity.
    """
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS plot_threads (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          title TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'open', -- open | closed
          priority INTEGER NOT NULL DEFAULT 0,
          summary TEXT,
          next_step TEXT,
          tags TEXT,
          updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_plot_threads_session_id ON plot_threads(session_id);
        CREATE INDEX IF NOT EXISTS idx_plot_threads_status ON plot_threads(status);
        """
    )


def _apply_schema_v4(conn: sqlite3.Connection) -> None:
    """
    Memory pyramid: turn-indexed journal + session-level summaries.
    """
    # story_journal_entries.turn_index (optional but enables rollup ranges)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(story_journal_entries);").fetchall()}
    if "turn_index" not in cols:
        conn.execute("ALTER TABLE story_journal_entries ADD COLUMN turn_index INTEGER;")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_story_journal_turn_index ON story_journal_entries(session_id, turn_index);")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS session_summaries (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          level TEXT NOT NULL, -- chapter | campaign
          start_turn INTEGER NOT NULL,
          end_turn INTEGER NOT NULL,
          summary TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_session_summaries_session_level ON session_summaries(session_id, level);
        """
    )


def _apply_schema_v5(conn: sqlite3.Connection) -> None:
    """
    Structured character sheet + change requests workflow.
    """
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS character_sheets (
          session_id INTEGER PRIMARY KEY,
          json_text TEXT NOT NULL,
          updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS state_change_requests (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          turn_index INTEGER NOT NULL,
          kind TEXT NOT NULL DEFAULT 'state_delta', -- state_delta | thread_updates
          delta_json_text TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', -- pending | applied | rejected
          error_text TEXT,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_state_change_requests_session_status ON state_change_requests(session_id, status);
        """
    )


def _apply_schema_v6(conn: sqlite3.Connection) -> None:
    """
    Persist multiple LLM profiles (model configs) and small app settings.
    """
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS llm_profiles (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL UNIQUE,
          provider TEXT NOT NULL DEFAULT 'openai_compat',
          base_url TEXT NOT NULL,
          api_key TEXT,
          model TEXT NOT NULL,
          timeout_seconds REAL NOT NULL DEFAULT 60.0,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS app_settings (
          key TEXT PRIMARY KEY,
          value TEXT
        );
        """
    )


def _apply_schema_v7(conn: sqlite3.Connection) -> None:
    """
    Session process metadata + snapshot storage.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions);").fetchall()}
    if "status" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN status TEXT NOT NULL DEFAULT 'active';")
    if "parent_session_id" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN parent_session_id INTEGER;")
    if "last_played_at" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN last_played_at TEXT;")

    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
        CREATE INDEX IF NOT EXISTS idx_sessions_parent_session_id ON sessions(parent_session_id);

        CREATE TABLE IF NOT EXISTS session_snapshots (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          snapshot_name TEXT NOT NULL,
          turn_index INTEGER NOT NULL DEFAULT 0,
          current_scene TEXT,
          session_state TEXT,
          pinned_world_notes TEXT,
          character_sheet_json TEXT,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_session_snapshots_session_id ON session_snapshots(session_id);
        CREATE INDEX IF NOT EXISTS idx_session_snapshots_session_turn ON session_snapshots(session_id, turn_index);
        """
    )


def _apply_schema_v8(conn: sqlite3.Connection) -> None:
    """
    Cheat directives + manual change audit logs.
    """
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS session_cheats (
          session_id INTEGER PRIMARY KEY,
          enabled INTEGER NOT NULL DEFAULT 0,
          cheat_prompt TEXT,
          updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS manual_change_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          actor TEXT NOT NULL DEFAULT 'player',
          change_type TEXT NOT NULL,
          detail_json_text TEXT,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_manual_change_logs_session_id ON manual_change_logs(session_id);
        """
    )


def _apply_schema_v9(conn: sqlite3.Connection) -> None:
    """
    Session snapshots capture the session's full narrative (turn_logs,
    story_journal_entries, plot_threads, session_summaries) as JSON so that
    restore can be a faithful, reversible rewind of the whole session instead
    of only scene/state/character fields. Nullable so existing snapshot rows
    (captured before this feature) are detectable as narrative_json IS NULL
    and fall back to the previous state-only restore behavior.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(session_snapshots);").fetchall()}
    if "narrative_json" not in cols:
        conn.execute("ALTER TABLE session_snapshots ADD COLUMN narrative_json TEXT;")


def _apply_schema_v10(conn: sqlite3.Connection) -> None:
    """
    Persist deterministic adjudication attempts before the LLM call and link
    completed attempts to their final turn logs.

    adjudication_records.turn_index is nullable because the mechanical result
    is committed before a DM response (and therefore before a turn log) exists.
    turn_logs keeps a denormalized adjudication JSON copy so narrative snapshots
    remain self-contained. The partial unique index leaves legacy/old-snapshot
    rows with a NULL attempt_id unrestricted.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(turn_logs);").fetchall()}
    if "attempt_id" not in cols:
        conn.execute("ALTER TABLE turn_logs ADD COLUMN attempt_id TEXT;")
    if "adjudication_json" not in cols:
        conn.execute("ALTER TABLE turn_logs ADD COLUMN adjudication_json TEXT;")

    conn.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_turn_logs_unique_attempt
        ON turn_logs(session_id, attempt_id)
        WHERE attempt_id IS NOT NULL;

        CREATE TABLE IF NOT EXISTS adjudication_records (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id INTEGER NOT NULL,
          attempt_id TEXT NOT NULL,
          fingerprint TEXT NOT NULL,
          record_json TEXT NOT NULL,
          turn_index INTEGER,
          created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
          completed_at TEXT,
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
          UNIQUE (session_id, attempt_id)
        );
        CREATE INDEX IF NOT EXISTS idx_adjudication_records_session_turn
        ON adjudication_records(session_id, turn_index)
        WHERE turn_index IS NOT NULL;
        """
    )


def _apply_schema_v11(conn: sqlite3.Connection) -> None:
    """Lease unfinished adjudications so only one request generates the turn."""
    cols = {
        r["name"]
        for r in conn.execute("PRAGMA table_info(adjudication_records);").fetchall()
    }
    if "claim_token" not in cols:
        conn.execute("ALTER TABLE adjudication_records ADD COLUMN claim_token TEXT;")
    if "claim_expires_at" not in cols:
        conn.execute(
            "ALTER TABLE adjudication_records ADD COLUMN claim_expires_at INTEGER;"
        )


def _apply_schema_v12(conn: sqlite3.Connection) -> None:
    """Keep proposal-guard decisions frozen with the raw turn and its snapshots."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(turn_logs);").fetchall()}
    if "review_guard_json" not in cols:
        conn.execute("ALTER TABLE turn_logs ADD COLUMN review_guard_json TEXT;")


def _apply_schema_v13(conn: sqlite3.Connection) -> None:
    """Checkpoint semantic roles before publishing a reviewed turn."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(turn_logs)").fetchall()}
    if "semantic_audit_json" not in cols:
        conn.execute("ALTER TABLE turn_logs ADD COLUMN semantic_audit_json TEXT")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS turn_runs (
          session_id INTEGER NOT NULL,
          attempt_id TEXT NOT NULL,
          fingerprint TEXT NOT NULL,
          snapshot_json TEXT NOT NULL,
          state_json TEXT NOT NULL DEFAULT '{}',
          phase TEXT NOT NULL DEFAULT 'reserved',
          claim_token TEXT,
          claim_expires_at INTEGER,
          turn_index INTEGER,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (session_id, attempt_id),
          FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        """
    )


def _apply_schema_v14(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS combat_encounters (
          session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
          state_json TEXT NOT NULL,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )


def _apply_schema_v15(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(state_change_requests)").fetchall()}
    if "context_active" not in cols:
        conn.execute("ALTER TABLE state_change_requests ADD COLUMN context_active INTEGER NOT NULL DEFAULT 1")


def init_db(db_path: Path) -> None:
    """
    Initialize (and lightly migrate) the SQLite database using PRAGMA user_version.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = get_connection(db_path)
    try:
        current_version = int(conn.execute("PRAGMA user_version;").fetchone()[0])
        if current_version == 0:
            _apply_schema_v1(conn)
            current_version = 1

        # Sequential migrations
        if current_version < 2:
            _apply_schema_v2(conn)
            current_version = 2
        if current_version < 3:
            _apply_schema_v3(conn)
            current_version = 3
        if current_version < 4:
            _apply_schema_v4(conn)
            current_version = 4
        if current_version < 5:
            _apply_schema_v5(conn)
            current_version = 5
        if current_version < 6:
            _apply_schema_v6(conn)
            current_version = 6
        if current_version < 7:
            _apply_schema_v7(conn)
            current_version = 7
        if current_version < 8:
            _apply_schema_v8(conn)
            current_version = 8
        if current_version < 9:
            _apply_schema_v9(conn)
            current_version = 9
        if current_version < 10:
            _apply_schema_v10(conn)
            current_version = 10
        if current_version < 11:
            _apply_schema_v11(conn)
            current_version = 11
        if current_version < 12:
            _apply_schema_v12(conn)
            current_version = 12
        if current_version < 13:
            _apply_schema_v13(conn)
            current_version = 13
        if current_version < 14:
            _apply_schema_v14(conn)
            current_version = 14
        if current_version < 15:
            _apply_schema_v15(conn)
            current_version = 15

        conn.execute(f"PRAGMA user_version = {current_version};")
        conn.commit()
        if current_version > SCHEMA_VERSION:
            raise RuntimeError(
                f"DB schema version {current_version} is newer than app supports ({SCHEMA_VERSION})."
            )
    finally:
        conn.close()

from __future__ import annotations

import hashlib
import json
import sqlite3

from one_person_dnd.adjudication import InvalidAdjudicationInput
from one_person_dnd.context.selection import select_story_blocks
from one_person_dnd.db.repos import character_sheets, plot_threads, sessions, state_change_requests, turn_logs, world_bible
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.domain.characters import describe_character_delta_contract
from one_person_dnd.engine.parser import parse_dm_text
from one_person_dnd.combat import service as combat_service


def stable_hash(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def authoritative_state(conn: sqlite3.Connection, action: PlayerAction) -> dict:
    if not sessions.session_exists_under_campaign(conn, session_id=action.session_id, campaign_id=action.campaign_id):
        raise InvalidAdjudicationInput("session does not belong to campaign")
    row = sessions.get_session_sidebar(conn, action.session_id)
    return {
        "session": {key: row[key] or "" for key in ("title", "current_scene", "session_state", "pinned_world_notes")},
        "character": character_sheets.get_character_sheet(conn, session_id=action.session_id) or "{}",
        "world": world_bible.list_full_entries(conn, campaign_id=action.campaign_id),
        "threads": plot_threads.list_all_for_session(conn, session_id=action.session_id),
        "proposals": state_change_requests.list_recent(conn, session_id=action.session_id),
        "last_turn": turn_logs.get_next_turn_index(conn, action.session_id) - 1,
        "combat": combat_service.context(conn, action.session_id),
    }


def capture_facts(conn: sqlite3.Connection, action: PlayerAction, *, cheat_prompt: str = "", history_limit: int = 8) -> dict:
    state = authoritative_state(conn, action)
    facts: list[dict] = []

    def add(identifier: str, kind: str, content: object, status: str = "confirmed") -> None:
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if text.strip():
            facts.append({"id": identifier, "kind": kind, "status": status, "content": text})

    add("action:player", "player_intent", action.text, "intent_only")
    add("scene:current", "scene", state["session"])
    add("character:current", "character", state["character"])
    add("contract:character", "proposal_contract", describe_character_delta_contract(state["character"]))
    confirmed_combat = combat_service.snapshot(conn, action.session_id)
    if confirmed_combat:
        add("combat:confirmed", "combat_state", confirmed_combat)
    for row in state["world"]:
        add(f"world:{row['id']}", "world_rule", row)
    for row in state["threads"]:
        add(f"thread:{row['id']}", "plot_thread", row)
    for row in state["proposals"]:
        add(f"proposal:{row['id']}", "state_proposal", row,
            "pending" if row["status"] == "pending" else "approval_audit")
    for row in reversed(turn_logs.list_turn_logs(conn, session_id=action.session_id, limit=max(1, history_limit))):
        dm = parse_dm_text(row["dm_text"])
        add(f"turn:{row['turn_index']}", "accepted_narrative", {
            "player_intent": row["player_text"], "narration": dm.narration,
            "choices": dm.choices,
            "epistemic_note": "NPC dialogue is a claim, not proof. Proposals are not ownership; consult proposal status and current character.",
        }, "accepted_narrative")
    for index, block in enumerate(select_story_blocks(conn, session_id=action.session_id, limit=8)):
        add(f"memory:{index}", "derived_summary", block.content, "summary_not_authority")
    if cheat_prompt:
        add("rules:player_override", "explicit_rule_override", cheat_prompt)
    return {"version": stable_hash(state), "facts": facts,
            "proposals": [row for row in state["proposals"] if row["status"] == "pending"],
            "combat_context": state["combat"]}

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import replace

from one_person_dnd.advancement import AdvancementError, AdvancementProposal, proficiency_bonus
from one_person_dnd.combat import CombatError, combatant_from_sheet
from one_person_dnd.combat.service import character_fingerprint
from one_person_dnd.db.repos import character_sheets, combat_encounters, manual_change_logs, plot_threads, state_change_requests
from one_person_dnd.domain.characters import summarize_character_sheet
from one_person_dnd.domain.state_changes import merge_state_delta


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _identity(session_id: int, thread: dict) -> str:
    return _hash({"session_id": session_id, "thread_id": thread["id"], "created_at": thread["created_at"]})


def _primary(raw: str):
    try:
        obj = json.loads(raw)
        primary = obj["party"][0] if isinstance(obj.get("party"), list) else obj
        if not isinstance(primary, dict):
            raise ValueError()
        return obj, primary
    except (ValueError, AttributeError, IndexError, TypeError, KeyError) as exc:
        raise AdvancementError("Primary character is missing or invalid") from exc


def context(conn: sqlite3.Connection, session_id: int) -> dict:
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    summary = summarize_character_sheet(raw)
    try:
        _, primary = _primary(raw)
        claims = primary.get("advancement", {}).get("claimed_milestones", [])
        claimed = {claim["thread_key"] for claim in claims}
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        claimed = set()
    eligible = [thread for thread in plot_threads.list_threads(conn, session_id=session_id, status="closed") if _identity(session_id, thread) not in claimed]
    at_cap = summary.level == 20
    return {"level": summary.level, "pb": proficiency_bonus(summary.level) if summary.level else None, "eligible": [] if at_cap else eligible, "claimed_count": len(claimed), "at_cap": at_cap}


def prepare(conn: sqlite3.Connection, session_id: int, thread_id: int, *, exclude_request_id: int | None = None) -> AdvancementProposal:
    if any(r["id"] != exclude_request_id and r["kind"] in ("combat", "state_delta", "advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
        raise AdvancementError("Resolve pending character/combat/advancement changes first", "advancement_pending")
    encounter = combat_encounters.get(conn, session_id=session_id)
    if encounter and (encounter.status == "active" or encounter.pending_attempt_id):
        raise AdvancementError("Finish and approve combat before advancing", "advancement_active_combat")
    thread = plot_threads.get_thread(conn, session_id=session_id, thread_id=thread_id)
    if not thread or thread["status"] != "closed":
        raise AdvancementError("Select a confirmed closed plot thread", "advancement_milestone_unavailable")
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    obj, primary = _primary(raw)
    summary = summarize_character_sheet(raw)
    if summary.level == 20:
        raise AdvancementError("Level 20 cap reached", "advancement_at_cap")
    if summary.level is None or summary.level_invalid:
        raise AdvancementError("A valid level below 20 is required")
    if "CON" not in summary.ability_scores or summary.invalid_ability_scores:
        raise AdvancementError("A confirmed valid Constitution score is required", "advancement_attributes_required")
    try:
        player = combatant_from_sheet(raw)
    except CombatError as exc:
        raise AdvancementError("Confirm equipment and Hit Point Die configuration first", "advancement_configuration_required") from exc
    constitution = (summary.ability_scores["CON"] - 10) // 2
    if player.constitution_modifier != constitution or player.hit_die_sides not in (6, 8, 10, 12) or player.hit_dice_max != summary.level:
        raise AdvancementError("Confirmed Hit Point Dice/Constitution must match character level and abilities", "advancement_configuration_mismatch")
    ledger = primary.get("advancement", {})
    if not isinstance(ledger, dict) or not isinstance(ledger.get("claimed_milestones", []), list):
        raise AdvancementError("Invalid advancement ledger")
    claims = ledger.get("claimed_milestones", [])
    key = _identity(session_id, thread)
    if any(not isinstance(claim, dict) for claim in claims):
        raise AdvancementError("Invalid advancement claim")
    if any(claim.get("thread_key") == key for claim in claims):
        raise AdvancementError("This milestone has already been claimed", "advancement_already_claimed")
    level = summary.level + 1
    gain = max(1, player.hit_die_sides // 2 + 1 + constitution)
    config = json.loads(json.dumps(primary["combat"]))
    config["hit_dice_max"] = player.hit_dice_max + 1
    config["hit_dice_remaining"] = player.hit_dice_remaining + 1
    claim = {"thread_key": key, "session_id": session_id, "thread_id": thread_id, "created_at": thread["created_at"], "title": thread["title"], "from_level": summary.level, "to_level": level, "hp_gain": gain}
    delta = {"level": level, "max_hp": player.max_hp + gain, "combat": config, "advancement": {**ledger, "claimed_milestones": [*claims, claim]}}
    if "hp_max" in primary:
        delta["hp_max"] = player.max_hp + gain
    if isinstance(obj.get("party"), list):
        delta = {"party": [delta]}
    combat_before = json.loads(json.dumps(encounter.to_dict())) if encounter else None
    return AdvancementProposal(character_fingerprint(raw), _hash(thread), key, thread_id, thread["title"], summary.level, level, gain, player.max_hp, player.max_hp + gain, player.hp, proficiency_bonus(summary.level), proficiency_bonus(level), player.hit_die_sides, delta, combat_before)


def _begin(conn, savepoint):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute(f"SAVEPOINT {savepoint}")


def publish(conn: sqlite3.Connection, session_id: int, proposal: AdvancementProposal, turn_index: int = 0) -> int:
    _begin(conn, "advancement_publish")
    try:
        if prepare(conn, session_id, proposal.thread_id) != proposal:
            raise AdvancementError("Milestone or character changed while preparing advancement", "advancement_state_changed")
        request_id = state_change_requests.create_request(conn, session_id=session_id, turn_index=turn_index, kind="advancement", delta_json_text=proposal.to_json())
        conn.execute("RELEASE advancement_publish")
        return request_id
    except Exception:
        conn.execute("ROLLBACK TO advancement_publish")
        conn.execute("RELEASE advancement_publish")
        raise


def apply_request(conn: sqlite3.Connection, session_id: int, request_id: int):
    _begin(conn, "advancement_apply")
    try:
        request = state_change_requests.get_request(conn, request_id=request_id, session_id=session_id)
        if not request or request["kind"] != "advancement" or request["status"] not in ("pending", "applied"):
            raise AdvancementError("Advancement request is no longer pending", "advancement_state_changed")
        if request["status"] == "applied":
            conn.execute("RELEASE advancement_apply")
            return
        proposal = AdvancementProposal.from_json(request["delta_json_text"])
        if prepare(conn, session_id, proposal.thread_id, exclude_request_id=request_id) != proposal:
            raise AdvancementError("Milestone or character changed; reject and prepare again", "advancement_state_changed")
        raw = character_sheets.get_character_sheet(conn, session_id=session_id)
        merged = merge_state_delta(json.loads(raw), proposal.delta)
        primary = merged["party"][0] if isinstance(merged.get("party"), list) else merged
        source = proposal.delta["party"][0] if "party" in proposal.delta else proposal.delta
        primary["advancement"] = source["advancement"]
        primary["combat"] = source["combat"]
        updated = json.dumps(merged, ensure_ascii=False, indent=2)
        encounter = combat_encounters.get(conn, session_id=session_id)
        if encounter:
            approved_player = combatant_from_sheet(updated)
            combat_encounters.compare_and_swap(conn, session_id=session_id, expected=encounter, updated=replace(encounter, player=approved_player, revision=encounter.revision + 1))
        character_sheets.upsert_character_sheet(conn, session_id=session_id, json_text=updated)
        state_change_requests.set_status(conn, session_id=session_id, request_id=request_id, status="applied")
        manual_change_logs.insert_log(conn, session_id=session_id, actor="player", change_type="apply_milestone_advancement", detail_json_text=json.dumps({"request_id": request_id, "thread_key": proposal.thread_key, "from_level": proposal.from_level, "to_level": proposal.to_level, "hp_gain": proposal.hp_gain, "hp_unchanged": proposal.hp_unchanged}))
        conn.execute("RELEASE advancement_apply")
    except Exception:
        conn.execute("ROLLBACK TO advancement_apply")
        conn.execute("RELEASE advancement_apply")
        raise


def reject_request(conn: sqlite3.Connection, session_id: int, request_id: int):
    request = state_change_requests.get_request(conn, request_id=request_id, session_id=session_id)
    if not request or request["kind"] != "advancement" or request["status"] != "pending":
        raise AdvancementError("Advancement request is no longer pending", "advancement_state_changed")
    state_change_requests.set_status(conn, session_id=session_id, request_id=request_id, status="rejected")

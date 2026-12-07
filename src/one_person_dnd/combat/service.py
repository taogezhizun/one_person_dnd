"""Transactional adapter; rolls are prepared once, approved absolute snapshots.

All write functions leave commit ownership with the caller. Their savepoints
ensure errors cannot leave HP changed without the corresponding encounter.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import replace
from typing import Any

from one_person_dnd.combat import (
    CombatAction, CombatEngine, CombatError, CombatState, CombatTransition, Combatant,
    PendingCombatTransition, approve_transition, combatant_from_sheet,
    default_configuration, reject_transition,
)
from one_person_dnd.db.repos import character_sheets, combat_encounters, manual_change_logs, state_change_requests
from one_person_dnd.domain.characters import (
    CharacterSheetValidationError,
    parse_character_sheet,
    primary_character_member,
)
from one_person_dnd.domain.state_changes import merge_state_delta
from one_person_dnd.combat.rest import CharacterRestTransition


def get_encounter(conn: sqlite3.Connection, session_id: int) -> CombatState | None:
    raw = combat_encounters.get(conn, session_id=session_id)
    return CombatState.from_dict(raw) if raw is not None else None


def compare_and_swap_encounter(
    conn: sqlite3.Connection,
    session_id: int,
    *,
    expected: CombatState | None,
    updated: CombatState | None,
) -> None:
    try:
        combat_encounters.compare_and_swap(
            conn,
            session_id=session_id,
            expected=expected.to_dict() if expected is not None else None,
            updated=updated.to_dict() if updated is not None else None,
        )
    except combat_encounters.CombatEncounterConflictError as exc:
        raise CombatError(str(exc), "combat_state_changed") from exc


def character_fingerprint(raw: str) -> str:
    try:
        canonical = json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (ValueError, TypeError) as exc:
        raise CombatError("Invalid character sheet") from exc
    return hashlib.sha256(canonical.encode()).hexdigest()


def context(conn: sqlite3.Connection, session_id: int) -> dict[str, Any]:
    state = get_encounter(conn, session_id)
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    try:
        config = combatant_from_sheet(raw).configuration()
        configured = True
    except CombatError:
        configured = False
        try:
            config = default_configuration(raw)
        except CombatError:
            config = {}
    last = next((r for r in state_change_requests.list_recent(conn, session_id=session_id, limit=50) if r["kind"] in ("combat", "rest")), None)
    events = []
    request_id = None
    if last:
        try:
            transition = CombatTransition.from_json(last["delta_json_text"]) if last["kind"] == "combat" else CharacterRestTransition.from_json(last["delta_json_text"])
            from dataclasses import asdict

            events = asdict(transition)["events"]
            request_id = last["id"] if last["status"] == "pending" else None
        except (ValueError, TypeError, KeyError):
            pass
    return {
        "state": state.to_dict() if state else None,
        "active": bool(state and state.status == "active"),
        "pending": bool(state and state.pending_attempt_id) or bool(last and last["status"] == "pending"),
        "configured": configured, "configuration": config,
        "request_id": request_id, "events": events,
    }


def prepare(conn: sqlite3.Connection, session_id: int, action: CombatAction, attempt_id: str, *, engine: CombatEngine | None = None) -> CombatTransition:
    state = get_encounter(conn, session_id)
    if state is None:
        raise CombatError("Confirm an encounter before taking a combat action", "combat_missing_encounter")
    if any(r["kind"] in ("advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
        raise PendingCombatTransition("Resolve pending advancement before combat")
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    if not state.pending_attempt_id and combatant_from_sheet(raw) != state.player:
        raise CombatError("Character changed since encounter confirmation; end or reconfigure encounter", "combat_state_changed")
    transition = (engine or CombatEngine()).resolve_action(state, action, attempt_id)
    return replace(transition, character_fingerprint=character_fingerprint(raw))


def prepare_start(conn: sqlite3.Connection, session_id: int, player: Combatant, enemies: list[Combatant], encounter_id: str, attempt_id: str, *, distance_ft: int = 5, escape_distance_ft: int = 60, engine: CombatEngine | None = None) -> CombatTransition:
    current = get_encounter(conn, session_id)
    if current and (current.pending_attempt_id or current.status == "active"):
        raise CombatError("Finish or explicitly end the current encounter first", "combat_encounter_active")
    if any(r["kind"] in ("combat", "state_delta", "advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
        raise PendingCombatTransition("Resolve pending character/combat changes first")
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    _, primary = _primary_sheet(raw)
    hours = _rest_hours(primary, current)
    transition = (engine or CombatEngine()).start_encounter(player, enemies, encounter_id, attempt_id, distance_ft=distance_ft, escape_distance_ft=escape_distance_ft)
    transition = replace(transition, after=replace(transition.after, hours_since_long_rest=hours))
    return replace(transition, before=current, character_fingerprint=character_fingerprint(raw))


def publish(conn: sqlite3.Connection, session_id: int, transition: CombatTransition, turn_index: int = 0) -> int:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT combat_publish")
    try:
        if any(r["kind"] in ("combat", "state_delta", "advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
            raise PendingCombatTransition("Resolve pending character/combat changes first")
        raw = character_sheets.get_character_sheet(conn, session_id=session_id)
        if not transition.character_fingerprint or character_fingerprint(raw) != transition.character_fingerprint:
            raise CombatError("Character changed while the round was being prepared", "combat_state_changed")
        compare_and_swap_encounter(conn, session_id, expected=transition.before, updated=transition.after)
        request_id = state_change_requests.create_request(conn, session_id=session_id, turn_index=turn_index, kind="combat", delta_json_text=transition.to_json())
        conn.execute("RELEASE combat_publish")
        return request_id
    except Exception:
        conn.execute("ROLLBACK TO combat_publish")
        conn.execute("RELEASE combat_publish")
        raise


def apply_request(conn: sqlite3.Connection, session_id: int, request_id: int):
    existing = state_change_requests.get_request(conn, request_id=request_id, session_id=session_id)
    if existing and existing["kind"] == "rest":
        return apply_rest_request(conn, session_id, request_id)
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT combat_apply")
    try:
        request = state_change_requests.get_request(conn, request_id=request_id, session_id=session_id)
        if request is None or request["kind"] != "combat":
            raise CombatError("Combat request is missing", "combat_state_changed")
        if request["status"] == "applied":
            conn.execute("RELEASE combat_apply")
            return get_encounter(conn, session_id)
        if request["status"] != "pending":
            raise CombatError("Combat request is no longer pending", "combat_state_changed")
        transition = CombatTransition.from_json(request["delta_json_text"])
        raw = character_sheets.get_character_sheet(conn, session_id=session_id)
        if character_fingerprint(raw) != transition.character_fingerprint:
            raise CombatError("Character changed; reject this result and prepare again", "combat_state_changed")
        current = get_encounter(conn, session_id)
        if current != transition.after:
            raise CombatError("Stale combat result", "combat_state_changed")
        approved = approve_transition(transition, current)
        obj = parse_character_sheet(raw)
        party = isinstance(obj.get("party"), list)
        merged = merge_state_delta(obj, transition.character_delta(party))
        primary = primary_character_member(merged)
        # Weapon lists are full configuration, not party-style index patches.
        primary["combat"] = approved.player.configuration()
        if transition.action and transition.action.kind in ("short_rest", "long_rest"):
            primary["rest"] = {"hours_since_long_rest": approved.hours_since_long_rest}
        compare_and_swap_encounter(conn, session_id, expected=current, updated=approved)
        character_sheets.upsert_character_sheet(conn, session_id=session_id, json_text=json.dumps(merged, ensure_ascii=False, indent=2))
        state_change_requests.set_status(conn, session_id=session_id, request_id=request_id, status="applied")
        manual_change_logs.insert_log(conn, session_id=session_id, actor="player", change_type="apply_combat", detail_json_text=json.dumps({"request_id": request_id, "attempt_id": transition.attempt_id, "status": approved.status}))
        conn.execute("RELEASE combat_apply")
        return approved
    except Exception:
        conn.execute("ROLLBACK TO combat_apply")
        conn.execute("RELEASE combat_apply")
        raise


def reject_request(conn: sqlite3.Connection, session_id: int, request_id: int) -> None:
    existing = state_change_requests.get_request(conn, request_id=request_id, session_id=session_id)
    if existing and existing["kind"] == "rest":
        if existing["status"] != "pending":
            raise CombatError("Rest request is no longer pending", "combat_state_changed")
        state_change_requests.set_status(conn, session_id=session_id, request_id=request_id, status="rejected")
        return
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT combat_reject")
    try:
        request = state_change_requests.get_request(conn, request_id=request_id, session_id=session_id)
        if request is None or request["kind"] != "combat" or request["status"] != "pending":
            raise CombatError("Combat result is no longer pending", "combat_state_changed")
        transition = CombatTransition.from_json(request["delta_json_text"])
        current = get_encounter(conn, session_id)
        restored = reject_transition(transition, current)
        compare_and_swap_encounter(conn, session_id, expected=current, updated=restored)
        state_change_requests.set_status(conn, session_id=session_id, request_id=request_id, status="rejected")
        conn.execute("RELEASE combat_reject")
    except Exception:
        conn.execute("ROLLBACK TO combat_reject")
        conn.execute("RELEASE combat_reject")
        raise


def end_encounter(conn: sqlite3.Connection, session_id: int) -> None:
    current = get_encounter(conn, session_id)
    if current and current.pending_attempt_id:
        raise PendingCombatTransition("Resolve pending round before ending encounter")
    compare_and_swap_encounter(conn, session_id, expected=current, updated=None)
    if current:
        manual_change_logs.insert_log(conn, session_id=session_id, actor="player", change_type="end_combat_record", detail_json_text=json.dumps({"encounter_id": current.encounter_id, "status": current.status, "hp_unchanged": current.player.hp}))


def snapshot(conn: sqlite3.Connection, session_id: int) -> dict[str, Any] | None:
    state = get_encounter(conn, session_id)
    if state and state.pending_attempt_id:
        request = next((r for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000) if r["kind"] == "combat"), None)
        if request is None:
            raise CombatError("Pending encounter has no matching transition")
        transition = CombatTransition.from_json(request["delta_json_text"])
        if transition.after != state:
            raise CombatError("Pending encounter and transition disagree")
        state = transition.before
    return state.to_dict() if state else None


def restore(conn: sqlite3.Connection, session_id: int, saved: dict[str, Any] | None) -> None:
    if saved is None:
        restored = None
    else:
        if not isinstance(saved, dict) or not saved:
            raise CombatError("Invalid combat snapshot payload")
        try:
            restored = CombatState.from_dict(saved)
        except CombatError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise CombatError("Invalid combat snapshot payload") from exc
    if restored and restored.pending_attempt_id:
        raise CombatError("Cannot restore an unapproved combat snapshot")
    current = get_encounter(conn, session_id)
    compare_and_swap_encounter(conn, session_id, expected=current, updated=restored)


def _primary_sheet(raw: str) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        obj = parse_character_sheet(raw)
        return obj, primary_character_member(obj)
    except CharacterSheetValidationError as exc:
        raise CombatError("Invalid character sheet") from exc


def _rest_hours(primary, encounter):
    rest = primary.get("rest", {})
    if not isinstance(rest, dict):
        raise CombatError("Invalid rest configuration")
    hours = rest.get("hours_since_long_rest", encounter.hours_since_long_rest if encounter else 24)
    if isinstance(hours, bool) or not isinstance(hours, int) or hours < 0:
        raise CombatError("Invalid rest interval")
    return hours


def save_configuration(conn, session_id, player: Combatant):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    encounter = get_encounter(conn, session_id)
    if encounter and (encounter.status == "active" or encounter.pending_attempt_id):
        raise CombatError("Current encounter is active", "combat_encounter_active")
    if any(r["kind"] in ("combat", "state_delta", "advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
        raise PendingCombatTransition("Resolve pending state first")
    obj, primary = _primary_sheet(character_sheets.get_character_sheet(conn, session_id=session_id))
    primary.update({"hp": player.hp, "max_hp": player.max_hp, "combat": player.configuration()})
    if "hp_max" in primary:
        primary["hp_max"] = player.max_hp
    character_sheets.upsert_character_sheet(conn, session_id=session_id, json_text=json.dumps(obj, ensure_ascii=False, indent=2))
    if encounter:
        compare_and_swap_encounter(conn, session_id, expected=encounter, updated=replace(encounter, player=player, revision=encounter.revision + 1))
    manual_change_logs.insert_log(conn, session_id=session_id, actor="player", change_type="confirm_character_combat_configuration", detail_json_text=json.dumps({"hp": player.hp, "max_hp": player.max_hp, "hit_die_sides": player.hit_die_sides}))


def prepare_rest(conn, session_id, action: CombatAction, attempt_id: str, *, engine=None):
    if any(r["kind"] in ("combat", "state_delta", "advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
        raise PendingCombatTransition("Resolve pending state before rest")
    encounter = get_encounter(conn, session_id)
    if encounter and (encounter.status == "active" or encounter.pending_attempt_id):
        raise CombatError("Cannot rest in active combat", "combat_unsafe_rest")
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    _, primary = _primary_sheet(raw)
    player = combatant_from_sheet(raw)
    hours = _rest_hours(primary, encounter)
    after, events, elapsed = (engine or CombatEngine()).rest_character(player, action, hours)
    saved_encounter = json.loads(json.dumps(encounter.to_dict())) if encounter else None
    return CharacterRestTransition(attempt_id, character_fingerprint(raw), player, after, action, events, elapsed, saved_encounter)


def publish_rest(conn, session_id, transition: CharacterRestTransition):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    if any(r["kind"] in ("combat", "state_delta", "advancement", "rest") for r in state_change_requests.list_pending(conn, session_id=session_id, limit=1000)):
        raise PendingCombatTransition("Resolve pending state before rest")
    if character_fingerprint(character_sheets.get_character_sheet(conn, session_id=session_id)) != transition.character_fingerprint:
        raise CombatError("Character changed", "combat_state_changed")
    encounter = get_encounter(conn, session_id)
    if (json.loads(json.dumps(encounter.to_dict())) if encounter else None) != transition.encounter_before:
        raise CombatError("Encounter changed", "combat_state_changed")
    return state_change_requests.create_request(conn, session_id=session_id, turn_index=0, kind="rest", delta_json_text=transition.to_json())


def apply_rest_request(conn, session_id, request_id):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT character_rest_apply")
    try:
        request = state_change_requests.get_request(conn, session_id=session_id, request_id=request_id)
        if not request or request["kind"] != "rest" or request["status"] not in ("pending", "applied"):
            raise CombatError("Rest request unavailable", "combat_state_changed")
        if request["status"] == "applied":
            conn.execute("RELEASE character_rest_apply")
            return
        transition = CharacterRestTransition.from_json(request["delta_json_text"])
        raw = character_sheets.get_character_sheet(conn, session_id=session_id)
        encounter = get_encounter(conn, session_id)
        if character_fingerprint(raw) != transition.character_fingerprint or (json.loads(json.dumps(encounter.to_dict())) if encounter else None) != transition.encounter_before:
            raise CombatError("State changed before rest approval", "combat_state_changed")
        obj, primary = _primary_sheet(raw)
        primary.update({"hp": transition.after.hp, "combat": transition.after.configuration(), "rest": {"hours_since_long_rest": transition.hours_since_long_rest}})
        if encounter:
            compare_and_swap_encounter(conn, session_id, expected=encounter, updated=replace(encounter, player=transition.after, hours_since_long_rest=transition.hours_since_long_rest, revision=encounter.revision + 1))
        character_sheets.upsert_character_sheet(conn, session_id=session_id, json_text=json.dumps(obj, ensure_ascii=False, indent=2))
        state_change_requests.set_status(conn, session_id=session_id, request_id=request_id, status="applied")
        manual_change_logs.insert_log(conn, session_id=session_id, actor="player", change_type="apply_character_rest", detail_json_text=json.dumps({"request_id": request_id, "kind": transition.action.kind, "safe_rest_confirmed": True, "hours": transition.action.rest_hours}))
        conn.execute("RELEASE character_rest_apply")
    except Exception:
        conn.execute("ROLLBACK TO character_rest_apply")
        conn.execute("RELEASE character_rest_apply")
        raise

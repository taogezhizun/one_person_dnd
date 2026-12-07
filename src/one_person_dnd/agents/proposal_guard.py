from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from typing import Any

from one_person_dnd.agents.base import AgentResult
from one_person_dnd.db.repos import character_sheets, plot_threads
from one_person_dnd.domain.characters import (
    PROTECTED_STATE_DELTA_FIELDS,
    CharacterSheetValidationError,
    canonical_ability_name,
    parse_character_sheet,
    summarize_character_sheet,
)
from one_person_dnd.domain.state_changes import merge_state_delta
from one_person_dnd.domain.thread_updates import validate_thread_updates_json
from one_person_dnd.engine.guardrails import GuardrailError, validate_state_delta_json
from one_person_dnd.engine.parser import DMStructuredResponse


_TEXT_FIELDS = {
    "name", "race", "ancestry", "species", "class", "role", "job", "profession",
    "background", "goal", "notes",
}
_LIST_FIELDS = {"inventory", "conditions", "skill_proficiencies", "skills"}
_NUMBER_FIELDS = {"hp", "max_hp", "hp_max", "gold", "level"}
_ABILITY_FIELDS = {"abilities", "ability_scores"}
_CHARACTER_FIELDS = _TEXT_FIELDS | _LIST_FIELDS | _NUMBER_FIELDS | _ABILITY_FIELDS
_RESERVED_FIELDS = {
    "world", "world_bible", "worldbible", "world_notes", "campaign_id", "session_id",
    "config", "api_key", "check_advantages", "check_disadvantages",
} | set(PROTECTED_STATE_DELTA_FIELDS)
_GUARD_WARNINGS = frozenset(
    {"unsupported_state_field", "invalid_character_state", "unknown_thread_reference", "proposal_guard_unavailable"}
)


def _matches_existing_shape(base: Any, delta: Any) -> bool:
    if type(base) is not type(delta):
        return False
    if isinstance(delta, dict):
        return all(key in base and _matches_existing_shape(base[key], value) for key, value in delta.items())
    if isinstance(delta, list):
        return not delta or bool(base) and all(
            any(_matches_existing_shape(item, value) for item in base) for value in delta
        )
    return True


def _validate_member(
    base: dict[str, Any], delta: dict[str, Any], *, fallback: dict[str, Any] | None = None,
) -> list[str]:
    warnings: list[str] = []
    if any(
        (key.casefold() in _RESERVED_FIELDS and value != base.get(key))
        or (key not in _CHARACTER_FIELDS and (key not in base or not _matches_existing_shape(base[key], value)))
        for key, value in delta.items()
    ):
        warnings.append("unsupported_state_field")
    invalid = False
    for key, value in delta.items():
        if key in _TEXT_FIELDS and not isinstance(value, str):
            invalid = True
        elif key in _LIST_FIELDS and (
            not isinstance(value, list) or any(not isinstance(item, str) for item in value)
        ):
            invalid = True
        elif key in _NUMBER_FIELDS:
            if type(value) is not int or value < 0:
                invalid = True
            elif key == "level" and not 1 <= value <= 20:
                invalid = True
            elif key in {"max_hp", "hp_max"} and value < 1:
                invalid = True
        elif key in _ABILITY_FIELDS:
            if not isinstance(value, dict):
                invalid = True
            else:
                seen: set[str] = set()
                for ability, score in value.items():
                    canonical = canonical_ability_name(ability)
                    if canonical is None:
                        old_values = base.get(key)
                        if (
                            not isinstance(old_values, dict) or ability not in old_values
                            or not _matches_existing_shape(old_values[ability], score)
                        ):
                            invalid = True
                    elif canonical in seen or type(score) is not int or not 1 <= score <= 30:
                        invalid = True
                    if canonical:
                        seen.add(canonical)
    merged = merge_state_delta(base, delta)
    if {"hp", "max_hp", "hp_max"} & delta.keys():
        summary = summarize_character_sheet(json.dumps({**(fallback or {}), "party": [merged]}))
        if summary.hp is not None and summary.max_hp is not None and summary.hp > summary.max_hp:
            invalid = True
        maxima = [merged[key] for key in ("max_hp", "hp_max") if key in merged]
        if len(maxima) == 2 and maxima[0] != maxima[1]:
            invalid = True
    if _ABILITY_FIELDS & delta.keys():
        # An alias must not silently shadow a second, conflicting ability value.
        for field in _ABILITY_FIELDS:
            base_values = base.get(field)
            delta_values = delta.get(field)
            if isinstance(base_values, dict) and isinstance(delta_values, dict):
                base_by_canonical: dict[str, list[tuple[str, Any]]] = {}
                for bkey, bval in base_values.items():
                    ability = canonical_ability_name(bkey)
                    if ability:
                        base_by_canonical.setdefault(ability, []).append((bkey, bval))
                for dkey, dval in delta_values.items():
                    ability = canonical_ability_name(dkey)
                    if not ability:
                        continue
                    for bkey, bval in base_by_canonical.get(ability, ()):
                        if bkey != dkey and bval != dval:
                            invalid = True
            values = merged.get(field)
            if not isinstance(values, dict):
                continue
            canonical_scores: dict[str, Any] = {}
            for key, value in values.items():
                ability = canonical_ability_name(key)
                if ability in canonical_scores and canonical_scores[ability] != value:
                    invalid = True
                if ability:
                    canonical_scores[ability] = value
        canonical_by_field = {}
        for field in _ABILITY_FIELDS:
            values = merged.get(field, (fallback or {}).get(field))
            if isinstance(values, dict):
                canonical_by_field[field] = {
                    canonical_ability_name(key): value for key, value in values.items()
                    if canonical_ability_name(key)
                }
        scores, abilities = canonical_by_field.get("ability_scores", {}), canonical_by_field.get("abilities", {})
        if any(scores[key] != abilities[key] for key in scores.keys() & abilities.keys()):
            invalid = True
    if invalid:
        warnings.append("invalid_character_state")
    return warnings


def validate_character_proposal(base_text: str, delta_text: str) -> list[str]:
    """Validate a DM proposal without changing the player's authoritative sheet."""
    delta = validate_state_delta_json(delta_text)
    try:
        base = parse_character_sheet(base_text, allow_empty=True)
    except CharacterSheetValidationError:
        return ["invalid_character_state"]
    party = base.get("party")
    if isinstance(party, list) and party:
        warnings = _validate_member(base, {k: v for k, v in delta.items() if k != "party"})
        if "party" in delta:
            proposed_party = delta["party"]
            if not isinstance(proposed_party, list) or not proposed_party or len(proposed_party) > len(party):
                warnings.append("invalid_character_state")
            else:
                for member, proposed in zip(party, proposed_party):
                    if not isinstance(member, dict) or not isinstance(proposed, dict):
                        warnings.append("invalid_character_state")
                    else:
                        warnings.extend(_validate_member(member, proposed, fallback=base))
        # Root character fields would create a competing, invisible character.
        if any(k in delta for k in _CHARACTER_FIELDS - {"notes"}):
            warnings.append("unsupported_state_field")
    elif "party" in delta:
        warnings = ["unsupported_state_field"]
    else:
        warnings = _validate_member(base, delta)
    return list(dict.fromkeys(warnings))


def suppress_guarded_proposals(dm: DMStructuredResponse, report: dict[str, Any]) -> DMStructuredResponse:
    return replace(
        dm,
        state_delta_json="" if report.get("state_delta_blocked") else dm.state_delta_json,
        thread_updates_json="" if report.get("thread_updates_blocked") else dm.thread_updates_json,
    )


def load_guard_report(raw: Any) -> dict[str, Any]:
    try:
        report = json.loads(raw or "{}")
    except (TypeError, ValueError):
        report = {}
    if not isinstance(report, dict):
        report = {}
    warnings = report.get("warnings")
    return {
        "warnings": [w for w in warnings if isinstance(w, str) and w in _GUARD_WARNINGS]
        if isinstance(warnings, list) else [],
        "state_delta_blocked": report.get("state_delta_blocked") is True,
        "thread_updates_blocked": report.get("thread_updates_blocked") is True,
    }


class ProposalGuardAgent:
    """Deterministic scope and character invariants before the review queue."""

    def run(self, conn: sqlite3.Connection, *, session_id: int, dm: DMStructuredResponse) -> AgentResult:
        warnings: list[str] = []
        state_blocked = thread_blocked = False
        if (dm.state_delta_json or "").strip():
            try:
                base_text = character_sheets.get_character_sheet(conn, session_id=session_id)
                state_warnings = validate_character_proposal(
                    base_text, dm.state_delta_json,
                )
                warnings.extend(state_warnings)
                state_blocked = bool(state_warnings)
                if not state_blocked:
                    base = parse_character_sheet(base_text, allow_empty=True)
                    delta = validate_state_delta_json(dm.state_delta_json)
                    state_blocked = merge_state_delta(base, delta) == base
            except GuardrailError:
                state_blocked = True  # The protocol critic owns malformed JSON diagnostics.
        if (dm.thread_updates_json or "").strip():
            try:
                updates = validate_thread_updates_json(dm.thread_updates_json)
                thread_blocked = not updates
                if any(
                    "id" in update and plot_threads.get_thread(
                        conn, session_id=session_id, thread_id=update["id"],
                    ) is None
                    for update in updates
                ):
                    warnings.append("unknown_thread_reference")
                    thread_blocked = True
            except GuardrailError:
                thread_blocked = True
        report = {
            "warnings": list(dict.fromkeys(warnings)),
            "state_delta_blocked": state_blocked,
            "thread_updates_blocked": thread_blocked,
        }
        return AgentResult(
            agent_name="proposal_guard", status="warn" if warnings else "ok",
            output=report, warnings=report["warnings"],
        )

    def should_repair(self, warnings: list[str]) -> bool:
        return any(w in _GUARD_WARNINGS - {"proposal_guard_unavailable"} for w in warnings)

    def build_repair_instruction(self, warnings: list[str]) -> str:
        return (
            "\n【提案安全审查】\n" + ", ".join(warnings) + "\n"
            "STATE_DELTA 只允许当前角色的 name/race/class/role/background/goal/notes、"
            "hp/max_hp/gold、abilities/ability_scores、inventory/conditions/skill_proficiencies/skills。"
            "既有世界专属字段可保持原有数据结构更新，不得添加未知字段。"
            "保持原有 party 或顶层角色结构，不得创建、删除或替换角色。"
            "HP/金币为非负整数，HP 不超过已知上限；属性 1-30；物品和状态为字符串数组。"
            "level、combat、advancement、rest 由成长/战斗/休息面板管理，原值可保留但不得改写。"
            "不得通过角色提案改写世界、配置或授予系统级检定特权。"
            "已有 THREAD_UPDATES.id 必须属于当前章节；不确定 id 时省略更新，新增线索用 title。"
            "保留原有叙事事实，移除不确定或越界的结构化提案；所有有效提案仍须玩家确认。\n"
        )

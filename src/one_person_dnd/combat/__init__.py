"""Replayable, player-confirmed basic solo combat, not a complete 5E engine.

Rules: https://media.dndbeyond.com/compendium-images/srd/5.2/SRD_CC_v5.2.1.pdf
Dice parser: https://github.com/avrae/d20 (MIT).
The explicit single-lane encounter model has no cover, spells, death saves,
weapon mastery, multiattack, or grid. HP zero ends this solo encounter as defeat,
not canonical death. Encounter stats and its escape route must be confirmed by
the player before start; this module never invents enemies from narration.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from typing import Any, Protocol

from one_person_dnd.domain.characters import summarize_character_sheet

POLICY_VERSION = "srd_5_2_1_basic_solo_combat_v1"


class CombatError(ValueError):
    def __init__(self, message: str, code: str = "combat_invalid_input"):
        self.code = code
        super().__init__(message)


class PendingCombatTransition(CombatError):
    def __init__(self, message: str):
        super().__init__(message, "combat_pending")


class CombatConfigurationRequired(CombatError):
    def __init__(self, suggestion: dict[str, Any]):
        self.suggestion = suggestion
        super().__init__("Confirm editable combat configuration before rolling", "combat_configuration_required")


def _integer(value: Any, name: str, low: int, high: int = 10000) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CombatError(f"{name} must be an integer from {low} to {high}")
    return value


class Roller(Protocol):
    def roll(self, sides: int = 20) -> int: ...


class D20LibraryRoller:
    def roll(self, sides: int = 20) -> int:
        import d20

        return int(d20.roll(f"1d{sides}").total)


@dataclass(frozen=True)
class Weapon:
    id: str
    name: str
    attack_bonus: int
    damage_sides: int
    damage_count: int = 1
    damage_bonus: int = 0
    kind: str = "melee"
    reach_ft: int = 5
    normal_range_ft: int = 0
    long_range_ft: int = 0
    ammo_resource: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.name or self.kind not in ("melee", "ranged"):
            raise CombatError("Weapon needs id/name and melee or ranged kind")
        _integer(self.attack_bonus, "attack_bonus", -20, 50)
        _integer(self.damage_count, "damage_count", 0, 20)
        _integer(self.damage_sides, "damage_sides", 1, 100)
        _integer(self.damage_bonus, "damage_bonus", -20, 100)
        _integer(self.reach_ft, "reach_ft", 0, 100)
        _integer(self.normal_range_ft, "normal_range_ft", 0, 2000)
        _integer(self.long_range_ft, "long_range_ft", 0, 2000)
        if self.kind == "ranged" and not 0 < self.normal_range_ft <= self.long_range_ft:
            raise CombatError("Ranged weapons need explicit normal/long range")


@dataclass(frozen=True)
class Combatant:
    id: str
    name: str
    hp: int
    max_hp: int
    ac: int
    dex_modifier: int
    weapons: tuple[Weapon, ...]
    speed_ft: int = 30
    constitution_modifier: int = 0
    hit_die_sides: int = 8
    hit_dice_remaining: int = 1
    hit_dice_max: int = 1
    resources: tuple[tuple[str, int], ...] = ()

    def __post_init__(self) -> None:
        if not self.id or not self.name or not self.weapons:
            raise CombatError("Combatant requires id/name and an explicit weapon")
        _integer(self.max_hp, "max_hp", 1)
        _integer(self.hp, "hp", 0, self.max_hp)
        _integer(self.ac, "ac", 1, 50)
        _integer(self.dex_modifier, "dex_modifier", -10, 20)
        _integer(self.constitution_modifier, "constitution_modifier", -10, 20)
        _integer(self.speed_ft, "speed_ft", 0, 300)
        _integer(self.hit_die_sides, "hit_die_sides", 1, 100)
        _integer(self.hit_dice_max, "hit_dice_max", 0, 20)
        _integer(self.hit_dice_remaining, "hit_dice_remaining", 0, self.hit_dice_max)
        if len({w.id for w in self.weapons}) != len(self.weapons):
            raise CombatError("Weapon ids must be unique")
        if len({r[0] for r in self.resources}) != len(self.resources):
            raise CombatError("Resource ids must be unique")
        for name, count in self.resources:
            if not name:
                raise CombatError("Resource id is required")
            _integer(count, name, 0)

    def resource(self, name: str) -> int:
        return dict(self.resources).get(name, 0)

    def with_resource(self, name: str, count: int) -> Combatant:
        resources = dict(self.resources)
        resources[name] = count
        return replace(self, resources=tuple(sorted(resources.items())))

    def configuration(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("id", "name", "hp", "max_hp"):
            data.pop(key)
        data["weapons"] = [asdict(weapon) for weapon in self.weapons]
        data["resources"] = dict(self.resources)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Combatant:
        data = dict(data)
        data["weapons"] = tuple(Weapon(**weapon) for weapon in data["weapons"])
        resources = data.get("resources", ())
        data["resources"] = tuple(sorted(resources.items())) if isinstance(resources, dict) else tuple(tuple(r) for r in resources)
        return cls(**data)


@dataclass(frozen=True)
class FrozenRoll:
    purpose: str
    sides: int
    faces: tuple[int, ...]
    modifier: int = 0
    mode: str = "normal"

    def __post_init__(self) -> None:
        _integer(self.sides, "die sides", 1, 100)
        _integer(self.modifier, "roll modifier", -100, 100)
        if not self.faces or self.mode not in ("normal", "advantage", "disadvantage"):
            raise CombatError("Frozen roll requires faces and a valid mode")
        if self.mode != "normal" and len(self.faces) != 2:
            raise CombatError("Advantage/disadvantage requires exactly two faces")
        for face in self.faces:
            _integer(face, "die face", 1, self.sides)

    @property
    def selected(self) -> int:
        if self.mode == "advantage":
            return max(self.faces)
        if self.mode == "disadvantage":
            return min(self.faces)
        return sum(self.faces)

    @property
    def total(self) -> int:
        return self.selected + self.modifier


@dataclass(frozen=True)
class CombatEvent:
    kind: str
    actor_id: str
    target_id: str | None = None
    amount: int = 0
    detail: str = ""
    rolls: tuple[FrozenRoll, ...] = ()


@dataclass(frozen=True)
class CombatState:
    encounter_id: str
    revision: int
    player: Combatant
    enemies: tuple[Combatant, ...]
    order: tuple[str, ...]
    initiative: tuple[tuple[str, int], ...]
    distances_ft: tuple[int, ...]
    turn_index: int = 0
    round_number: int = 1
    escape_distance_ft: int = 60
    escape_progress_ft: int = 0
    status: str = "active"
    pending_attempt_id: str | None = None
    hours_since_long_rest: int = 24
    policy_version: str = POLICY_VERSION

    def __post_init__(self) -> None:
        ids = (self.player.id,) + tuple(e.id for e in self.enemies)
        if len(set(ids)) != len(ids) or set(self.order) != set(ids) or len(self.order) != len(ids):
            raise CombatError("Encounter ids/order must be unique and complete")
        if len(self.distances_ft) != len(self.enemies) or not self.enemies:
            raise CombatError("Each enemy needs an explicit distance")
        if self.status not in ("active", "victory", "defeat", "retreated"):
            raise CombatError("Invalid combat status")
        _integer(self.revision, "revision", 0)
        _integer(self.turn_index, "turn_index", 0, len(ids) - 1)
        _integer(self.round_number, "round_number", 1)
        _integer(self.escape_distance_ft, "escape_distance_ft", 5, 2000)
        _integer(self.escape_progress_ft, "escape_progress_ft", 0, 2000)
        _integer(self.hours_since_long_rest, "hours_since_long_rest", 0)
        for distance in self.distances_ft:
            _integer(distance, "distance_ft", 0, 2000)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> CombatState:
        data = dict(value)
        data["player"] = Combatant.from_dict(data["player"])
        data["enemies"] = tuple(Combatant.from_dict(e) for e in data["enemies"])
        data["order"] = tuple(data["order"])
        data["initiative"] = tuple(tuple(i) for i in data["initiative"])
        data["distances_ft"] = tuple(data["distances_ft"])
        return cls(**data)


@dataclass(frozen=True)
class CombatAction:
    kind: str
    target_id: str | None = None
    weapon_id: str | None = None
    move_ft: int = 0
    use_potion: bool = False
    hit_dice: int = 1
    rest_hours: int = 0
    safe_rest: bool = False


@dataclass(frozen=True)
class CombatTransition:
    attempt_id: str
    fingerprint: str
    before: CombatState | None
    after: CombatState
    events: tuple[CombatEvent, ...]
    action: CombatAction | None = None
    character_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, raw: str) -> CombatTransition:
        data = json.loads(raw)
        data["before"] = CombatState.from_dict(data["before"]) if data["before"] else None
        data["after"] = CombatState.from_dict(data["after"])
        events = []
        for item in data["events"]:
            item["rolls"] = tuple(FrozenRoll(**dict(r, faces=tuple(r["faces"]))) for r in item["rolls"])
            events.append(CombatEvent(**item))
        data["events"] = tuple(events)
        data["action"] = CombatAction(**data["action"]) if data["action"] else None
        return cls(**data)

    def character_delta(self, party: bool = True) -> dict[str, Any]:
        player = self.after.player
        primary = {"hp": player.hp, "max_hp": player.max_hp, "combat": player.configuration()}
        return {"party": [primary]} if party else primary


def approve_transition(transition: CombatTransition, current: CombatState | None = None) -> CombatState:
    """Return an absolute approved snapshot; never reroll or subtract HP again.

    Persistence must CAS this snapshot and the character delta together. A
    matching pending snapshot or already-approved snapshot may safely replay.
    """
    approved = replace(transition.after, pending_attempt_id=None)
    if current is not None and current not in (transition.before, transition.after, approved):
        raise CombatError("Stale combat transition; current encounter has advanced")
    return approved


def reject_transition(transition: CombatTransition, current: CombatState | None = None) -> CombatState | None:
    if current is not None and current not in (transition.before, transition.after):
        raise CombatError("Stale combat transition cannot be rejected")
    return transition.before


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def default_configuration(sheet_text: str) -> dict[str, Any]:
    """An editable proposal, not inferred armor or unknown equipment stats."""
    _primary(sheet_text)
    summary = summarize_character_sheet(sheet_text)
    if summary.invalid_ability_scores or summary.level_invalid:
        raise CombatError("Correct invalid character abilities/level before proposing combat configuration")
    dex = summary.ability_scores.get("DEX", 10)
    strength = summary.ability_scores.get("STR", 10)
    constitution = summary.ability_scores.get("CON", 10)
    dex_mod = (_integer(dex, "DEX", 1, 30) - 10) // 2
    str_mod = (_integer(strength, "STR", 1, 30) - 10) // 2
    con_mod = (_integer(constitution, "CON", 1, 30) - 10) // 2
    level = summary.level or 1
    weapon = Weapon("unarmed", "Unarmed strike", str_mod + 2 + (level - 1) // 4, 1, damage_count=0, damage_bonus=1 + str_mod)
    return {
        "ac": max(1, 10 + dex_mod), "dex_modifier": dex_mod, "speed_ft": 30,
        "constitution_modifier": con_mod, "hit_die_sides": 8,
        "hit_dice_remaining": 1, "hit_dice_max": 1,
        "resources": {"healing_potion": 0}, "weapons": [asdict(weapon)],
    }


def _primary(sheet_text: str) -> dict[str, Any]:
    try:
        data = json.loads(sheet_text)
        if isinstance(data, dict) and "party" in data:
            data = data["party"][0]
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        raise CombatError("Character sheet must contain a primary character object") from exc


def combatant_from_sheet(sheet_text: str, configuration: dict[str, Any] | None = None, *, confirmed: bool = False) -> Combatant:
    primary = _primary(sheet_text)
    stored = primary.get("combat")
    if configuration is None and not isinstance(stored, dict):
        raise CombatConfigurationRequired(default_configuration(sheet_text))
    if configuration is not None and not confirmed:
        raise CombatConfigurationRequired(configuration)
    config = dict(configuration if configuration is not None else stored)
    return Combatant.from_dict({
        **config, "id": "player", "name": str(primary.get("name", "Player")),
        "hp": primary.get("hp"), "max_hp": primary.get("max_hp", primary.get("hp_max")),
    })


class CombatEngine:
    def __init__(self, roller: Roller | None = None):
        self.roller = roller or D20LibraryRoller()

    def _roll(self, purpose: str, sides: int, count: int = 1, modifier: int = 0, mode: str = "normal") -> FrozenRoll:
        faces = tuple(self.roller.roll(sides) for _ in range(count))
        for face in faces:
            _integer(face, "die face", 1, sides)
        return FrozenRoll(purpose, sides, faces, modifier, mode)

    def start_encounter(self, player: Combatant, enemies: tuple[Combatant, ...] | list[Combatant], encounter_id: str, attempt_id: str, *, distance_ft: int = 5, escape_distance_ft: int = 60) -> CombatTransition:
        if not encounter_id or not attempt_id or player.hp <= 0 or not enemies or any(e.hp <= 0 for e in enemies):
            raise CombatError("An encounter needs ids and living confirmed participants")
        ids = [player.id] + [e.id for e in enemies]
        if len(set(ids)) != len(ids):
            raise CombatError("Participant ids must be unique")
        _integer(distance_ft, "distance_ft", 0, 2000)
        _integer(escape_distance_ft, "escape_distance_ft", 5, 2000)
        events: list[CombatEvent] = []
        initiative = []
        for actor in (player, *enemies):
            roll = self._roll("initiative", 20, modifier=actor.dex_modifier)
            initiative.append((actor.id, roll.total))
            events.append(CombatEvent("initiative", actor.id, amount=roll.total, rolls=(roll,)))
        # Equal initiative is a documented solo policy: player wins ties, then input order.
        order = tuple(i[0] for i in sorted(initiative, key=lambda i: -i[1]))
        state = CombatState(encounter_id, 0, player, tuple(enemies), order, tuple(initiative), tuple(distance_ft for _ in enemies), escape_distance_ft=escape_distance_ft)
        state = self._enemies_until_player(state, events, dodging=False)
        after = replace(state, pending_attempt_id=attempt_id)
        return CombatTransition(attempt_id, _fingerprint({"player": asdict(player), "enemies": [asdict(e) for e in enemies], "encounter_id": encounter_id, "distance_ft": distance_ft, "escape_distance_ft": escape_distance_ft}), None, after, tuple(events))

    def resolve_action(self, state: CombatState, action: CombatAction, attempt_id: str) -> CombatTransition:
        if state.pending_attempt_id:
            raise PendingCombatTransition("Approve or reject the pending round before another action")
        if not attempt_id:
            raise CombatError("attempt_id is required")
        kinds = {"attack", "ranged_attack", "dodge", "disengage", "retreat", "heal", "short_rest", "long_rest"}
        if action.kind not in kinds:
            raise CombatError("This basic combat action is unsupported")
        if action.kind in ("short_rest", "long_rest"):
            return self._rest(state, action, attempt_id)
        if state.status != "active" or state.order[state.turn_index] != state.player.id:
            raise CombatError("An active player turn is required")
        _integer(action.move_ft, "move_ft", 0, state.player.speed_ft * (2 if action.kind == "retreat" else 1))
        if action.move_ft and action.kind not in ("attack", "ranged_attack", "disengage", "retreat"):
            raise CombatError("This action does not support a movement declaration")
        if not isinstance(action.use_potion, bool):
            raise CombatError("use_potion must be boolean")
        # Validate the whole action before consuming any dice, including bonus-action potion.
        target_index = None
        weapon = None
        if action.kind in ("attack", "ranged_attack"):
            target_index = next((i for i, e in enumerate(state.enemies) if e.id == action.target_id and e.hp > 0), None)
            weapon = next((w for w in state.player.weapons if w.id == action.weapon_id), None)
            if target_index is None or weapon is None:
                raise CombatError("Select a living enemy and confirmed weapon")
            if (action.kind == "ranged_attack") != (weapon.kind == "ranged"):
                raise CombatError("Weapon kind does not match attack action")
            distance = max(0, state.distances_ft[target_index] - action.move_ft)
            limit = weapon.long_range_ft if weapon.kind == "ranged" else weapon.reach_ft
            if distance > limit:
                raise CombatError("Target is outside weapon range after movement", "combat_out_of_range")
            if weapon.ammo_resource and state.player.resource(weapon.ammo_resource) <= 0:
                raise CombatError("No ammunition remains", "combat_no_ammunition")
        potion = action.use_potion or action.kind == "heal"
        if potion and state.player.resource("healing_potion") <= 0:
            raise CombatError("No healing potion remains", "combat_no_potion")
        events: list[CombatEvent] = []
        working = state
        if potion:
            roll = self._roll("healing_potion", 4, 2, 2)
            player = working.player.with_resource("healing_potion", working.player.resource("healing_potion") - 1)
            amount = min(player.max_hp - player.hp, roll.total)
            working = replace(working, player=replace(player, hp=player.hp + amount))
            events.append(CombatEvent("healing", player.id, amount=amount, detail="Potion uses bonus action; consumable spent", rolls=(roll,)))
        if action.kind in ("attack", "ranged_attack"):
            if action.move_ft:
                distances = tuple(max(0, distance - action.move_ft) for distance in working.distances_ft)
                working = replace(working, distances_ft=distances, escape_progress_ft=max(0, working.escape_progress_ft - action.move_ft))
                events.append(CombatEvent("move", working.player.id, action.target_id, action.move_ft, "Approach selected enemy"))
            enemy = working.enemies[target_index]
            near_hostile = any(e.hp > 0 and d <= 5 for e, d in zip(working.enemies, working.distances_ft))
            disadvantage = weapon.kind == "ranged" and (near_hostile or working.distances_ft[target_index] > weapon.normal_range_ft)
            player, enemy = self._attack(working.player, enemy, weapon, events, disadvantage)
            enemies = list(working.enemies)
            enemies[target_index] = enemy
            working = replace(working, player=player, enemies=tuple(enemies))
        elif action.kind in ("disengage", "retreat"):
            move = action.move_ft or working.player.speed_ft * (2 if action.kind == "retreat" else 1)
            if action.kind == "retreat":
                for enemy, distance in zip(working.enemies, working.distances_ft):
                    melee = next((w for w in enemy.weapons if w.kind == "melee" and distance <= w.reach_ft < distance + move), None)
                    if enemy.hp > 0 and melee and working.player.hp > 0:
                        _, player = self._attack(enemy, working.player, melee, events, False, "opportunity_attack")
                        working = replace(working, player=player)
            if working.player.hp > 0:
                working = replace(working, distances_ft=tuple(min(2000, d + move) for d in working.distances_ft), escape_progress_ft=min(2000, working.escape_progress_ft + move))
                events.append(CombatEvent("move", working.player.id, amount=move, detail=action.kind))
                if working.escape_progress_ft >= working.escape_distance_ft:
                    working = replace(working, status="retreated")
                    events.append(CombatEvent("retreated", working.player.id, detail="Reached confirmed escape route"))
        else:
            # A potion-only turn preserves the unused action as Dodge in this UI subset.
            events.append(CombatEvent("dodge", working.player.id, detail="Until next player turn"))
        working = self._status(working, events)
        if working.status == "active":
            working = self._advance(working)
            working = self._enemies_until_player(working, events, dodging=action.kind in ("dodge", "heal") and working.player.speed_ft > 0)
        after = replace(working, revision=state.revision + 1, pending_attempt_id=attempt_id)
        return CombatTransition(attempt_id, _fingerprint({"state": state.to_dict(), "action": asdict(action)}), state, after, tuple(events), action)

    def _attack(self, actor: Combatant, target: Combatant, weapon: Weapon, events: list[CombatEvent], disadvantage: bool, kind: str = "attack") -> tuple[Combatant, Combatant]:
        if weapon.ammo_resource:
            actor = actor.with_resource(weapon.ammo_resource, actor.resource(weapon.ammo_resource) - 1)
        attack = self._roll("attack", 20, 2 if disadvantage else 1, weapon.attack_bonus, "disadvantage" if disadvantage else "normal")
        critical = attack.selected == 20
        hit = attack.selected != 1 and (critical or attack.total >= target.ac)
        rolls = [attack]
        amount = 0
        if hit:
            if weapon.damage_count:
                damage = self._roll("damage", weapon.damage_sides, weapon.damage_count * (2 if critical else 1), weapon.damage_bonus)
                rolls.append(damage)
                amount = max(0, damage.total)
            else:
                amount = max(0, weapon.damage_bonus)
            target = replace(target, hp=max(0, target.hp - amount))
        events.append(CombatEvent(kind, actor.id, target.id, amount, "critical" if critical else "hit" if hit else "miss", tuple(rolls)))
        return actor, target

    def _advance(self, state: CombatState) -> CombatState:
        index = (state.turn_index + 1) % len(state.order)
        return replace(state, turn_index=index, round_number=state.round_number + (1 if index == 0 else 0))

    def _enemies_until_player(self, state: CombatState, events: list[CombatEvent], dodging: bool) -> CombatState:
        while state.status == "active" and state.order[state.turn_index] != state.player.id:
            index = next(i for i, enemy in enumerate(state.enemies) if enemy.id == state.order[state.turn_index])
            enemy = state.enemies[index]
            if enemy.hp > 0:
                distance = state.distances_ft[index]
                available = [w for w in enemy.weapons if not w.ammo_resource or enemy.resource(w.ammo_resource) > 0]
                ranged = next((w for w in available if w.kind == "ranged" and distance <= w.long_range_ft), None)
                melee = next((w for w in available if w.kind == "melee"), None)
                weapon = ranged or melee
                if weapon and weapon.kind == "melee" and distance > weapon.reach_ft:
                    move = min(enemy.speed_ft, distance - weapon.reach_ft)
                    distance -= move
                    distances = list(state.distances_ft)
                    distances[index] = distance
                    state = replace(state, distances_ft=tuple(distances))
                    events.append(CombatEvent("move", enemy.id, state.player.id, move, "Approach player"))
                    if distance > weapon.reach_ft:
                        extra = min(enemy.speed_ft, distance - weapon.reach_ft)
                        distances[index] = distance - extra
                        state = replace(state, distances_ft=tuple(distances))
                        events.append(CombatEvent("dash", enemy.id, state.player.id, extra))
                        weapon = None
                if weapon:
                    disadvantage = dodging or (weapon.kind == "ranged" and (distance <= 5 or distance > weapon.normal_range_ft))
                    enemy, player = self._attack(enemy, state.player, weapon, events, disadvantage)
                    enemies = list(state.enemies)
                    enemies[index] = enemy
                    state = replace(state, player=player, enemies=tuple(enemies))
                elif not available:
                    events.append(CombatEvent("no_attack", enemy.id, detail="No usable weapon/ammunition"))
            state = self._status(state, events)
            if state.status == "active":
                state = self._advance(state)
        return state

    def _status(self, state: CombatState, events: list[CombatEvent]) -> CombatState:
        status = "defeat" if state.player.hp <= 0 else "victory" if all(e.hp <= 0 for e in state.enemies) else state.status
        if status != state.status:
            events.append(CombatEvent(status, state.player.id, detail="HP zero ends solo encounter; not a death-save result" if status == "defeat" else "All enemies defeated"))
        return replace(state, status=status)

    def _rest(self, state: CombatState, action: CombatAction, attempt_id: str) -> CombatTransition:
        if state.status == "active" or state.player.hp <= 0 or action.safe_rest is not True:
            raise CombatError("Rest requires a safe ended encounter and HP above zero", "combat_unsafe_rest")
        player, events, hours = self.rest_character(state.player, action, state.hours_since_long_rest)
        after = replace(state, player=player, hours_since_long_rest=hours, revision=state.revision + 1, pending_attempt_id=attempt_id)
        return CombatTransition(attempt_id, _fingerprint({"state": state.to_dict(), "action": asdict(action)}), state, after, events, action)

    def rest_character(self, player: Combatant, action: CombatAction, hours_since_long_rest: int = 24):
        if action.kind not in ("short_rest", "long_rest") or player.hp <= 0 or action.safe_rest is not True:
            raise CombatError("Rest requires confirmed safety and HP above zero", "combat_unsafe_rest")
        _integer(hours_since_long_rest, "hours_since_long_rest", 0)
        _integer(action.rest_hours, "rest_hours", 0, 10000)
        events: list[CombatEvent] = []
        hours = hours_since_long_rest + action.rest_hours
        if action.kind == "short_rest":
            _integer(action.hit_dice, "hit_dice", 1, player.hit_dice_remaining)
            if action.rest_hours < 1:
                raise CombatError("Short rest requires at least one hour", "combat_rest_too_short")
            rolls = tuple(self._roll("hit_die", player.hit_die_sides, modifier=player.constitution_modifier) for _ in range(action.hit_dice))
            amount = min(player.max_hp - player.hp, sum(max(1, r.total) for r in rolls))
            player = replace(player, hp=player.hp + amount, hit_dice_remaining=player.hit_dice_remaining - action.hit_dice)
            events.append(CombatEvent("short_rest", player.id, amount=amount, rolls=rolls))
        else:
            if action.rest_hours < 8 or hours < 24:
                raise CombatError("Long rest needs eight safe hours and at least 24 hours since previous long rest", "combat_rest_interval")
            amount = player.max_hp - player.hp
            player = replace(player, hp=player.max_hp, hit_dice_remaining=player.hit_dice_max)
            hours = 0
            events.append(CombatEvent("long_rest", player.id, amount=amount, detail="HP and Hit Dice restored; consumables unchanged"))
        return player, tuple(events), hours

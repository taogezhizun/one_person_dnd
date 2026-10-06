from __future__ import annotations

import json
import unittest
from dataclasses import replace

from one_person_dnd.adjudication.core import SequenceRoller
from one_person_dnd.combat import (
    CombatAction,
    CombatConfigurationRequired,
    CombatEngine,
    CombatError,
    CombatState,
    CombatTransition,
    Combatant,
    PendingCombatTransition,
    Weapon,
    approve_transition,
    combatant_from_sheet,
    default_configuration,
    reject_transition,
)


def fighter(id="player", hp=20, ac=12, dex=0, weapons=None, resources=()):
    return Combatant(id, id, hp, hp, ac, dex, weapons or (Weapon("sword", "Sword", 3, 6, damage_bonus=2),), resources=resources)


class CombatTests(unittest.TestCase):
    def start(self, rolls=(20, 1), player=None, enemy=None, **kwargs):
        roller = SequenceRoller(list(rolls))
        engine = CombatEngine(roller)
        transition = engine.start_encounter(player or fighter(), [enemy or fighter("enemy")], "encounter", "start", **kwargs)
        return engine, roller, transition

    def test_start_and_every_round_require_confirmation(self):
        engine, roller, pending = self.start((20, 1, 15, 4, 1))
        self.assertEqual(roller.calls, 2)
        with self.assertRaises(PendingCombatTransition):
            engine.resolve_action(pending.after, CombatAction("dodge"), "bad")
        state = approve_transition(pending, pending.after)
        attack = engine.resolve_action(state, CombatAction("attack", "enemy", "sword"), "round")
        self.assertEqual(attack.after.enemies[0].hp, 14)
        self.assertEqual(attack.after.player.hp, 20)
        self.assertEqual(attack.after.pending_attempt_id, "round")
        self.assertEqual(approve_transition(attack, approve_transition(attack)), approve_transition(attack))
        self.assertEqual(reject_transition(attack, attack.after), state)
        self.assertEqual(attack.character_delta()["party"][0]["hp"], 20)

    def test_enemy_initiative_first_is_in_same_pending_start(self):
        _, roller, transition = self.start((1, 20, 15, 6))
        self.assertEqual(transition.after.player.hp, 12)
        self.assertEqual(transition.after.order[transition.after.turn_index], "player")
        self.assertEqual(roller.calls, 4)
        self.assertEqual(transition.events[-1].kind, "attack")

    def test_victory_full_loop_crit_doubles_dice_not_modifier(self):
        engine, _, pending = self.start((20, 1, 20, 4, 5, 1, 15, 6), enemy=fighter("enemy", hp=19))
        first = engine.resolve_action(approve_transition(pending), CombatAction("attack", "enemy", "sword"), "one")
        hit = next(e for e in first.events if e.actor_id == "player" and e.kind == "attack")
        self.assertEqual(hit.amount, 11)
        self.assertEqual(hit.detail, "critical")
        self.assertEqual(hit.rolls[1].faces, (4, 5))
        final = engine.resolve_action(approve_transition(first), CombatAction("attack", "enemy", "sword"), "two")
        self.assertEqual(final.after.status, "victory")
        self.assertEqual(final.after.enemies[0].hp, 0)
        self.assertEqual(final.events[-1].kind, "victory")
        with self.assertRaises(CombatError):
            engine.resolve_action(approve_transition(final), CombatAction("attack", "enemy", "sword"), "three")

    def test_nat_one_misses_even_huge_bonus_and_nat_twenty_hits_high_ac(self):
        player = fighter(weapons=(Weapon("sword", "Sword", 50, 6),))
        enemy = fighter("enemy", ac=50)
        engine, _, start = self.start((20, 1, 1, 1, 20, 2, 3, 1), player, enemy)
        one = engine.resolve_action(approve_transition(start), CombatAction("attack", "enemy", "sword"), "one")
        self.assertEqual(one.events[0].detail, "miss")
        two = engine.resolve_action(approve_transition(one), CombatAction("attack", "enemy", "sword"), "two")
        self.assertEqual(two.events[0].detail, "critical")

    def test_dodge_disadvantage_selects_lower_face(self):
        engine, _, pending = self.start((20, 1, 20, 1))
        turn = engine.resolve_action(approve_transition(pending), CombatAction("dodge"), "dodge")
        hit = turn.events[-1]
        self.assertEqual(hit.rolls[0].mode, "disadvantage")
        self.assertEqual(hit.rolls[0].faces, (20, 1))
        self.assertEqual(hit.detail, "miss")

    def test_ranged_ammunition_long_range_and_close_range(self):
        bow = Weapon("bow", "Bow", 3, 8, kind="ranged", normal_range_ft=80, long_range_ft=320, ammo_resource="arrows")
        player = fighter(weapons=(bow,), resources=(("arrows", 1),))
        engine, roller, pending = self.start((20, 1, 20, 1), player, distance_ft=100)
        shot = engine.resolve_action(approve_transition(pending), CombatAction("ranged_attack", "enemy", "bow"), "shot")
        hit = shot.events[0]
        self.assertEqual(hit.rolls[0].mode, "disadvantage")
        self.assertEqual(hit.detail, "miss")
        self.assertEqual(shot.after.player.resource("arrows"), 0)
        calls = roller.calls
        with self.assertRaises(CombatError):
            engine.resolve_action(approve_transition(shot), CombatAction("ranged_attack", "enemy", "bow"), "empty")
        self.assertEqual(roller.calls, calls)
        close_engine, _, close = self.start((20, 1, 20, 1, 1), player)
        close_shot = close_engine.resolve_action(approve_transition(close), CombatAction("ranged_attack", "enemy", "bow"), "close")
        self.assertEqual(close_shot.events[0].rolls[0].mode, "disadvantage")

    def test_out_of_range_and_invalid_target_do_not_roll(self):
        engine, roller, pending = self.start(distance_ft=100)
        state = approve_transition(pending)
        for action in (CombatAction("attack", "missing", "sword"), CombatAction("attack", "enemy", "sword"), CombatAction("attack", "enemy", "sword", move_ft=100)):
            with self.assertRaises(CombatError):
                engine.resolve_action(state, action, "invalid")
        self.assertEqual(roller.calls, 2)

    def test_disengage_avoids_opportunity_but_not_pursuing_enemy_turn(self):
        engine, _, pending = self.start((20, 1, 1))
        turn = engine.resolve_action(approve_transition(pending), CombatAction("disengage"), "disengage")
        self.assertFalse(any(e.kind == "opportunity_attack" for e in turn.events))
        self.assertTrue(any(e.kind == "attack" for e in turn.events))
        self.assertEqual(turn.after.status, "active")
        self.assertEqual(turn.after.escape_progress_ft, 30)

    def test_retreat_can_escape_or_be_defeated_by_opportunity_attack(self):
        engine, _, pending = self.start((20, 1, 1))
        turn = engine.resolve_action(approve_transition(pending), CombatAction("retreat"), "retreat")
        self.assertEqual(turn.after.status, "retreated")
        self.assertEqual(turn.events[0].kind, "opportunity_attack")
        self.assertFalse(any(e.kind == "attack" for e in turn.events))
        engine, _, pending = self.start((20, 1, 15, 6), fighter(hp=5))
        defeat = engine.resolve_action(approve_transition(pending), CombatAction("retreat"), "defeat")
        self.assertEqual(defeat.after.status, "defeat")
        self.assertEqual(defeat.after.player.hp, 0)
        self.assertEqual(defeat.after.distances_ft, pending.after.distances_ft)
        self.assertEqual(defeat.after.escape_progress_ft, 0)
        self.assertFalse(any(e.kind == "retreated" for e in defeat.events))

    def test_enemy_attack_defeat_and_starting_defeat(self):
        engine, _, pending = self.start((20, 1, 15, 6), fighter(hp=5))
        turn = engine.resolve_action(approve_transition(pending), CombatAction("disengage"), "down")
        self.assertEqual(turn.after.status, "defeat")
        _, _, down = self.start((1, 20, 15, 6), fighter(hp=5))
        self.assertEqual(down.after.status, "defeat")

    def test_multiple_enemies_and_initiative_ties(self):
        roller = SequenceRoller([10, 10, 20, 1, 1, 1, 1, 1])
        engine = CombatEngine(roller)
        pending = engine.start_encounter(fighter(), [fighter("one"), fighter("two")], "e", "start")
        self.assertEqual(pending.after.order, ("two", "player", "one"))
        turn = engine.resolve_action(approve_transition(pending), CombatAction("dodge"), "round")
        self.assertEqual([e.actor_id for e in turn.events if e.kind == "attack"], ["one", "two"])
        self.assertEqual(turn.after.order[turn.after.turn_index], "player")

    def test_potion_bonus_action_and_attack_consume_only_existing_potion(self):
        player = replace(fighter(resources=(("healing_potion", 1),)), hp=10)
        engine, roller, pending = self.start((20, 1, 3, 4, 15, 2, 1), player)
        action = CombatAction("attack", "enemy", "sword", use_potion=True)
        healed = engine.resolve_action(approve_transition(pending), action, "heal_attack")
        self.assertEqual(healed.after.player.hp, 19)
        self.assertEqual(healed.after.player.resource("healing_potion"), 0)
        self.assertEqual(healed.events[0].rolls[0].faces, (3, 4))
        calls = roller.calls
        with self.assertRaises(CombatError):
            engine.resolve_action(approve_transition(healed), CombatAction("heal"), "again")
        self.assertEqual(roller.calls, calls)

    def test_short_rest_spends_hit_dice_long_rest_leaves_consumables_alone(self):
        player = replace(fighter(resources=(("arrows", 0), ("healing_potion", 0))), hp=10)
        engine, _, start = self.start((20, 1, 5), player)
        ended = replace(approve_transition(start), status="retreated")
        short = engine.resolve_action(ended, CombatAction("short_rest", rest_hours=1, safe_rest=True), "short")
        self.assertEqual(short.after.player.hp, 15)
        self.assertEqual(short.after.player.hit_dice_remaining, 0)
        with self.assertRaises(CombatError):
            engine.resolve_action(approve_transition(short), CombatAction("short_rest", rest_hours=1, safe_rest=True), "empty")
        long = engine.resolve_action(approve_transition(short), CombatAction("long_rest", rest_hours=8, safe_rest=True), "long")
        self.assertEqual(long.after.player.hp, 20)
        self.assertEqual(long.after.player.hit_dice_remaining, 1)
        self.assertEqual(long.after.player.resources, player.resources)
        with self.assertRaises(CombatError):
            engine.resolve_action(approve_transition(long), CombatAction("long_rest", rest_hours=8, safe_rest=True), "too_soon")

    def test_rest_requires_time_safety_living_hp_and_no_combat(self):
        engine, roller, start = self.start()
        active = approve_transition(start)
        with self.assertRaises(CombatError):
            engine.resolve_action(active, CombatAction("long_rest", rest_hours=8, safe_rest=True), "battle")
        for state, action in ((replace(active, status="victory"), CombatAction("long_rest", rest_hours=7, safe_rest=True)), (replace(active, status="retreated"), CombatAction("short_rest", rest_hours=1)), (replace(active, status="defeat", player=replace(active.player, hp=0)), CombatAction("long_rest", rest_hours=24, safe_rest=True))):
            with self.assertRaises(CombatError):
                engine.resolve_action(state, action, "invalid")
        self.assertEqual(roller.calls, 2)

    def test_serialization_replay_retains_all_dice_no_extra_rolls(self):
        engine, roller, start = self.start((20, 1, 15, 4, 1))
        turn = engine.resolve_action(approve_transition(start), CombatAction("attack", "enemy", "sword"), "one")
        self.assertEqual(CombatTransition.from_json(turn.to_json()), turn)
        self.assertEqual(CombatState.from_dict(turn.after.to_dict()), turn.after)
        before = roller.calls
        replay = CombatTransition.from_json(turn.to_json())
        self.assertEqual(approve_transition(replay), approve_transition(turn))
        self.assertEqual(roller.calls, before)
        with self.assertRaises(CombatError):
            approve_transition(turn, replace(turn.after, revision=99))

    def test_legacy_and_party_need_editable_confirmed_config(self):
        for data in ({"name": "Hero", "hp": 10, "max_hp": 12, "inventory": ["Unknown artifact"]}, {"party": [{"name": "Hero", "hp": 10, "hp_max": 12}]}):
            text = json.dumps(data)
            with self.assertRaises(CombatConfigurationRequired) as error:
                combatant_from_sheet(text)
            config = error.exception.suggestion
            self.assertEqual(config["weapons"][0]["id"], "unarmed")
            self.assertEqual(config["resources"]["healing_potion"], 0)
            with self.assertRaises(CombatConfigurationRequired):
                combatant_from_sheet(text, config)
            player = combatant_from_sheet(text, config, confirmed=True)
            self.assertEqual(player.hp, 10)
            self.assertEqual(player.max_hp, 12)
            primary = data["party"][0] if "party" in data else data
            primary["combat"] = config
            self.assertEqual(combatant_from_sheet(json.dumps(data)), player)

    def test_invalid_stats_and_resources_fail_before_rolling(self):
        with self.assertRaises(CombatError):
            fighter(hp=True)
        with self.assertRaises(CombatError):
            fighter(resources=(("arrows", -1),))
        with self.assertRaises(CombatError):
            Weapon("bow", "Bow", 1, 6, kind="ranged")
        with self.assertRaises(CombatError):
            default_configuration('{"abilities":{"DEX":"fast"}}')


if __name__ == "__main__":
    unittest.main()

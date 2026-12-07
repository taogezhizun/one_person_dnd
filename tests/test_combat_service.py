from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from one_person_dnd.adjudication.core import SequenceRoller
from one_person_dnd.combat import CombatAction, CombatEngine, CombatError, Combatant, PendingCombatTransition, Weapon
from one_person_dnd.combat import service
from one_person_dnd.db import get_connection, init_db
from one_person_dnd.db.repos import campaigns, character_sheets, combat_encounters, sessions, state_change_requests
from one_person_dnd.paths import AppPaths
from one_person_dnd.web.localization import LocaleMiddleware
from one_person_dnd.web.routes import character, combat


class CombatFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = AppPaths(root, root, root / "api_config.ini", root / "save.sqlite3")
        init_db(self.paths.db_path)
        self.conn = get_connection(self.paths.db_path)
        self.campaign = campaigns.create_campaign(self.conn, "Combat test")
        self.session = sessions.create_session(self.conn, campaign_id=self.campaign, title="Encounter", current_scene="Road")
        self.sheet = '{"party":[{"name":"Hero","hp":12,"max_hp":12,"inventory":["Map"],"gold":5}]}'
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session, json_text=self.sheet)
        self.conn.commit()
        self.player = Combatant("player", "Hero", 12, 12, 12, 0, (Weapon("sword", "Sword", 5, 6, damage_bonus=3),))
        self.enemy = Combatant("enemy", "Bandit", 8, 8, 12, 0, (Weapon("sword", "Sword", 3, 6),))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def start(self):
        transition = service.prepare_start(self.conn, self.session, self.player, [self.enemy], "encounter", "start", engine=CombatEngine(SequenceRoller([20, 1])))
        request = service.publish(self.conn, self.session, transition)
        self.conn.commit()
        return transition, request

    def approved(self):
        transition, request = self.start()
        service.apply_request(self.conn, self.session, request)
        self.conn.commit()
        return transition, request


class CombatServiceTests(CombatFixture):

    def test_legacy_encounter_rest_approval_updates_authoritative_interval(self):
        self.approved()
        current = service.get_encounter(self.conn, self.session)
        service.compare_and_swap_encounter(self.conn, self.session, expected=current, updated=replace(current, status="victory"))
        self.conn.commit()
        action = CombatAction("long_rest", safe_rest=True, rest_hours=8)
        transition = service.prepare(self.conn, self.session, action, "legacy-rest")
        request = service.publish(self.conn, self.session, transition)
        self.conn.commit()
        service.apply_request(self.conn, self.session, request)
        self.conn.commit()
        primary = json.loads(character_sheets.get_character_sheet(self.conn, session_id=self.session))["party"][0]
        self.assertEqual(primary["rest"]["hours_since_long_rest"], 0)
        with self.assertRaises(CombatError):
            service.prepare_rest(self.conn, self.session, action, "duplicate-rest")

    def test_rest_interval_survives_new_encounter_and_invalid_interval_does_not_roll(self):
        data = json.loads(self.sheet)
        data["party"][0]["rest"] = {"hours_since_long_rest": 3}
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session, json_text=json.dumps(data))
        self.conn.commit()
        transition, _ = self.start()
        self.assertEqual(transition.after.hours_since_long_rest, 3)
        self.conn.rollback()
        service.reject_request(self.conn, self.session, service.context(self.conn, self.session)["request_id"])
        self.conn.commit()
        data["party"][0]["rest"] = []
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session, json_text=json.dumps(data))
        self.conn.commit()
        engine = CombatEngine(SequenceRoller([]))
        with self.assertRaises(CombatError):
            service.prepare_start(self.conn, self.session, self.player, [self.enemy], "invalid", "invalid", engine=engine)

    def test_start_pending_snapshot_is_not_applied_and_rejection_cancels(self):
        transition, request = self.start()
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session), self.sheet)
        self.assertIsNone(service.snapshot(self.conn, self.session))
        self.assertEqual(service.context(self.conn, self.session)["request_id"], request)
        with self.assertRaises(PendingCombatTransition):
            service.prepare(self.conn, self.session, CombatAction("dodge"), "next")
        service.reject_request(self.conn, self.session, request)
        self.conn.commit()
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session), self.sheet)

    def test_real_loop_publish_does_not_apply_approve_once_preserves_inventory(self):
        self.approved()
        state = service.get_encounter(self.conn, self.session)
        transition = service.prepare(self.conn, self.session, CombatAction("attack", "enemy", "sword"), "round", engine=CombatEngine(SequenceRoller([15, 6])))
        self.assertEqual(service.get_encounter(self.conn, self.session), state)
        request = service.publish(self.conn, self.session, transition, turn_index=3)
        self.conn.commit()
        self.assertEqual(service.snapshot(self.conn, self.session), state.to_dict())
        final = service.apply_request(self.conn, self.session, request)
        self.conn.commit()
        self.assertEqual(final.status, "victory")
        data = json.loads(character_sheets.get_character_sheet(self.conn, session_id=self.session))
        self.assertEqual(data["party"][0]["inventory"], ["Map"])
        self.assertEqual(data["party"][0]["gold"], 5)
        self.assertEqual(data["party"][0]["combat"], final.player.configuration())
        service.apply_request(self.conn, self.session, request)
        self.conn.commit()
        self.assertEqual(service.get_encounter(self.conn, self.session), final)

    def test_apply_caller_rollback_rolls_back_all_three_records(self):
        transition, request = self.start()
        self.assertFalse(self.conn.in_transaction)
        service.apply_request(self.conn, self.session, request)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session), self.sheet)
        self.assertEqual(service.get_encounter(self.conn, self.session), transition.after)
        self.assertEqual(state_change_requests.get_request(self.conn, request_id=request, session_id=self.session)["status"], "pending")

    def test_publish_caller_rollback_is_not_implicitly_committed(self):
        transition = service.prepare_start(self.conn, self.session, self.player, [self.enemy], "encounter", "start", engine=CombatEngine(SequenceRoller([20, 1])))
        request = service.publish(self.conn, self.session, transition)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        self.assertIsNone(state_change_requests.get_request(self.conn, session_id=self.session, request_id=request))

    def test_character_edit_during_pending_does_not_get_overwritten(self):
        transition, request = self.start()
        edited = self.sheet.replace('"hp":12', '"hp":9')
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session, json_text=edited)
        self.conn.commit()
        with self.assertRaises(CombatError):
            service.apply_request(self.conn, self.session, request)
        self.conn.rollback()
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session), edited)
        self.assertEqual(service.get_encounter(self.conn, self.session), transition.after)

    def test_edit_of_confirmed_character_blocks_old_encounter(self):
        self.approved()
        raw = character_sheets.get_character_sheet(self.conn, session_id=self.session)
        obj = json.loads(raw)
        obj["party"][0]["hp"] = 8
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session, json_text=json.dumps(obj))
        self.conn.commit()
        roller = SequenceRoller([20])
        with self.assertRaises(CombatError):
            service.prepare(self.conn, self.session, CombatAction("attack", "enemy", "sword"), "stale", engine=CombatEngine(roller))
        self.assertEqual(roller.calls, 0)

    def test_restore_old_snapshot_clears_encounter_and_confirmed_snapshot_roundtrips(self):
        self.approved()
        saved = service.snapshot(self.conn, self.session)
        service.restore(self.conn, self.session, None)
        self.conn.commit()
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        service.restore(self.conn, self.session, saved)
        self.conn.commit()
        self.assertEqual(service.snapshot(self.conn, self.session), saved)
        with self.assertRaises(CombatError):
            service.restore(self.conn, self.session, dict(saved, pending_attempt_id="unapproved"))

    def test_restore_rejects_empty_and_non_dict_or_malformed_combat_payloads(self):
        self.approved()
        before = service.snapshot(self.conn, self.session)
        for bad_payload in ({}, [], "", 0, False, "corrupt", 123, {"encounter_id": "only"}):
            with self.subTest(bad_payload=bad_payload):
                with self.assertRaises(CombatError):
                    service.restore(self.conn, self.session, bad_payload)
                self.assertEqual(service.snapshot(self.conn, self.session), before)

    def test_start_with_pending_character_change_does_not_roll(self):
        state_change_requests.create_request(self.conn, session_id=self.session, turn_index=0, kind="state_delta", delta_json_text='{"party":[{"hp":11}]}')
        self.conn.commit()
        roller = SequenceRoller([20, 1])
        with self.assertRaises(PendingCombatTransition):
            service.prepare_start(self.conn, self.session, self.player, [self.enemy], "e", "a", engine=CombatEngine(roller))
        self.assertEqual(roller.calls, 0)


class CombatRouteTests(CombatFixture):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        app.add_middleware(LocaleMiddleware)
        app.include_router(combat.router)
        app.include_router(character.router)
        self.client = TestClient(app)
        self.patches = []
        for module in ("combat", "character"):
            for name, value in (("ensure_app_dirs", self.paths), ("get_current_campaign_session", (self.campaign, self.session))):
                patcher = patch(f"one_person_dnd.web.routes.{module}.{name}", return_value=value)
                patcher.start()
                self.patches.append(patcher)

    def tearDown(self):
        for patcher in self.patches:
            patcher.stop()
        self.client.close()
        super().tearDown()

    def test_http_start_confirmation_and_approval_render_playable_actions(self):
        data = {"confirmed": "yes", "player_hp": "12", "player_max_hp": "12", "player_weapon_name": "Sword", "player_attack_bonus": "5", "player_damage_count": "1", "player_damage_sides": "6", "player_damage_bonus": "3", "enemy_name": "Bandit"}
        denied = self.client.post("/combat/start", data={**data, "confirmed": "no"})
        self.assertEqual(denied.status_code, 200)
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        with patch("one_person_dnd.combat.D20LibraryRoller.roll", side_effect=[20, 1]):
            response = self.client.post("/combat/start", data=data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("本轮结果待确认", response.text)
        request = service.context(self.conn, self.session)["request_id"]
        approved = self.client.post("/character/change/apply", data={"request_id": request})
        self.assertEqual(approved.status_code, 200)
        self.assertIn('data-choice-action="用Sword攻击Bandit。"', approved.text)
        ended = self.client.post("/combat/end", data={"confirmed": "yes"})
        self.assertIn('name="player_damage_count"', ended.text)

    def test_http_reject_start_and_localized_panel(self):
        _, request = self.start()
        response = self.client.post("/character/change/reject", data={"request_id": request})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        self.client.cookies.set("opd_locale", "en")
        english = self.client.get("/combat/panel")
        self.assertEqual(english.status_code, 200)
        self.assertIn("Equipment and encounter setup", english.text)
        self.assertNotIn("MissingMessage", english.text)

    def test_exploration_configure_and_rest_need_no_enemy_or_initiative(self):
        config = {"confirmed": "yes", "player_hp": "6", "player_max_hp": "12", "player_weapon_name": "Sword", "player_con": "1", "player_hit_die": "10", "player_potions": "1", "enemy_hp": "not-a-number"}
        with patch("one_person_dnd.combat.D20LibraryRoller.roll", side_effect=AssertionError("Configuration must not roll")):
            saved = self.client.post("/combat/configure", data=config)
        self.assertEqual(saved.status_code, 200)
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        self.assertIn('hx-post="/combat/rest"', saved.text)
        before = character_sheets.get_character_sheet(self.conn, session_id=self.session)
        denied = self.client.post("/combat/rest", data={"kind": "short_rest", "rest_hours": "1"})
        self.assertIn("仅可在安全", denied.text)
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session), before)
        with patch("one_person_dnd.combat.D20LibraryRoller.roll", return_value=4):
            pending = self.client.post("/combat/rest", data={"kind": "short_rest", "rest_hours": "1", "safe_rest": "yes"})
        self.assertEqual(pending.status_code, 200)
        request = state_change_requests.list_pending(self.conn, session_id=self.session)[0]
        self.assertEqual(request["kind"], "rest")
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session), before)
        self.assertIsNone(combat_encounters.get(self.conn, session_id=self.session))
        applied = self.client.post("/character/change/apply", data={"request_id": request["id"]})
        self.assertEqual(applied.status_code, 200)
        primary = json.loads(character_sheets.get_character_sheet(self.conn, session_id=self.session))["party"][0]
        self.assertEqual(primary["hp"], 11)
        self.assertEqual(primary["combat"]["hit_dice_remaining"], 0)
        self.assertEqual(primary["combat"]["resources"]["healing_potion"], 1)
        self.client.post("/character/change/apply", data={"request_id": request["id"]})
        self.assertEqual(json.loads(character_sheets.get_character_sheet(self.conn, session_id=self.session))["party"][0], primary)

    def test_configuration_conflicts_with_pending_and_active_combat(self):
        _, request = self.start()
        response = self.client.post("/combat/configure", data={"confirmed": "yes"})
        self.assertIn("当前遭遇", response.text)
        self.client.post("/character/change/apply", data={"request_id": request})
        state = service.get_encounter(self.conn, self.session)
        response = self.client.post("/combat/configure", data={"confirmed": "yes"})
        self.assertIn("当前遭遇", response.text)
        self.assertEqual(service.get_encounter(self.conn, self.session), state)


if __name__ == "__main__":
    unittest.main()

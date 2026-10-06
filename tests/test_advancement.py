import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from one_person_dnd.advancement import AdvancementError, AdvancementProposal
from one_person_dnd.advancement import service
from one_person_dnd.combat import CombatAction, CombatState, PendingCombatTransition, combatant_from_sheet
from one_person_dnd.combat import service as combat_service
from one_person_dnd.db import get_connection, init_db
from one_person_dnd.db.repos import campaigns, character_sheets, combat_encounters, plot_threads, sessions, state_change_requests
from one_person_dnd.paths import AppPaths
from one_person_dnd.web.localization import LocaleMiddleware
from one_person_dnd.web.routes import character


class AdvancementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = AppPaths(root, root, root / "unused.ini", root / "game.sqlite3")
        init_db(self.paths.db_path)
        self.conn = get_connection(self.paths.db_path)
        self.addCleanup(self.conn.close)
        self.cid = campaigns.create_campaign(self.conn, "Milestone")
        self.sid = sessions.create_session(self.conn, campaign_id=self.cid, title="Chapter", current_scene="Port")
        self.primary = {
            "name": "Hero", "level": 1, "hp": 5, "max_hp": 11,
            "ability_scores": {"STR": 12, "DEX": 16, "CON": 12, "INT": 12, "WIS": 14, "CHA": 10},
            "inventory": ["Shortsword", "Rope"], "gold": 10,
            "combat": {"ac": 13, "dex_modifier": 3, "constitution_modifier": 1, "speed_ft": 30, "hit_die_sides": 10, "hit_dice_remaining": 0, "hit_dice_max": 1, "resources": {"ammunition": 4, "healing_potion": 1}, "weapons": [{"id": "sword", "name": "Shortsword", "attack_bonus": 5, "damage_sides": 6, "damage_bonus": 3}]},
        }
        self.save()
        self.thread = plot_threads.create_thread(self.conn, session_id=self.sid, title="Help the survivors", summary="Survivors reached the port medic")
        plot_threads.set_status(self.conn, session_id=self.sid, thread_id=self.thread, status="closed")
        self.conn.commit()

    def save(self, *, legacy=False):
        character_sheets.upsert_character_sheet(self.conn, session_id=self.sid, json_text=json.dumps(self.primary if legacy else {"party": [self.primary]}))
        self.conn.commit()

    def primary_now(self):
        obj = json.loads(character_sheets.get_character_sheet(self.conn, session_id=self.sid))
        return obj["party"][0] if "party" in obj else obj

    def pending(self):
        proposal = service.prepare(self.conn, self.sid, self.thread)
        request = service.publish(self.conn, self.sid, proposal)
        self.conn.commit()
        return proposal, request

    def test_fixed_hp_gain_pending_and_approved_ledger_without_healing(self):
        proposal, request = self.pending()
        self.assertEqual((proposal.hp_gain, proposal.after_max_hp, proposal.hp_unchanged), (7, 18, 5))
        self.assertEqual(self.primary_now()["level"], 1)
        self.assertEqual(AdvancementProposal.from_json(proposal.to_json()), proposal)
        service.apply_request(self.conn, self.sid, request)
        self.conn.commit()
        updated = self.primary_now()
        self.assertEqual((updated["level"], updated["max_hp"], updated["hp"]), (2, 18, 5))
        self.assertEqual((updated["combat"]["hit_dice_max"], updated["combat"]["hit_dice_remaining"]), (2, 1))
        self.assertEqual(updated["combat"]["resources"], self.primary["combat"]["resources"])
        self.assertEqual(updated["combat"]["weapons"], self.primary["combat"]["weapons"])
        self.assertEqual(len(updated["advancement"]["claimed_milestones"]), 1)
        self.assertEqual(service.context(self.conn, self.sid)["eligible"], [])
        service.apply_request(self.conn, self.sid, request)
        self.conn.commit()
        self.assertEqual(self.primary_now(), updated)
        with self.assertRaises(AdvancementError):
            service.prepare(self.conn, self.sid, self.thread)

    def test_legacy_layout_and_pb_transition_preserve_manual_weapon_bonus(self):
        self.primary["level"] = 4
        self.primary["hp_max"] = self.primary["max_hp"]
        self.primary["combat"]["hit_dice_max"] = 4
        self.save(legacy=True)
        proposal, request = self.pending()
        self.assertEqual((proposal.before_pb, proposal.after_pb), (2, 3))
        service.apply_request(self.conn, self.sid, request)
        self.conn.commit()
        raw = json.loads(character_sheets.get_character_sheet(self.conn, session_id=self.sid))
        self.assertNotIn("party", raw)
        self.assertEqual(raw["hp_max"], raw["max_hp"])
        self.assertEqual(raw["combat"]["weapons"][0]["attack_bonus"], 5)

    def test_reject_awards_nothing_and_can_request_again(self):
        _, request = self.pending()
        service.reject_request(self.conn, self.sid, request)
        self.conn.commit()
        self.assertEqual(self.primary_now(), self.primary)
        self.assertEqual(service.prepare(self.conn, self.sid, self.thread).to_level, 2)

    def test_caller_rollback_reverts_sheet_request_and_ended_combat(self):
        player = combatant_from_sheet(character_sheets.get_character_sheet(self.conn, session_id=self.sid))
        enemy = replace(player, id="enemy", hp=0)
        state = CombatState("ended", 0, player, (enemy,), ("player", "enemy"), (("player", 20), ("enemy", 1)), (5,), status="victory")
        combat_encounters.compare_and_swap(self.conn, session_id=self.sid, expected=None, updated=state)
        self.conn.commit()
        _, request = self.pending()
        service.apply_request(self.conn, self.sid, request)
        self.conn.rollback()
        self.assertEqual(self.primary_now(), self.primary)
        self.assertEqual(combat_encounters.get(self.conn, session_id=self.sid), state)
        self.assertEqual(state_change_requests.get_request(self.conn, request_id=request, session_id=self.sid)["status"], "pending")
        service.apply_request(self.conn, self.sid, request)
        self.conn.commit()
        ended = combat_encounters.get(self.conn, session_id=self.sid)
        self.assertEqual(ended.player.max_hp, 18)
        self.assertEqual(ended.player.hp, 5)
        rest = combat_service.prepare(self.conn, self.sid, CombatAction("long_rest", rest_hours=8, safe_rest=True), "rest")
        self.assertEqual(rest.after.player.hp, 18)

    def test_stale_character_or_reopened_thread_cannot_apply(self):
        _, request = self.pending()
        self.primary["gold"] = 11
        self.save()
        with self.assertRaises(AdvancementError):
            service.apply_request(self.conn, self.sid, request)
        self.conn.rollback()
        self.assertEqual(self.primary_now()["level"], 1)
        service.reject_request(self.conn, self.sid, request)
        self.conn.commit()
        _, request = self.pending()
        plot_threads.set_status(self.conn, session_id=self.sid, thread_id=self.thread, status="open")
        self.conn.commit()
        with self.assertRaises(AdvancementError):
            service.apply_request(self.conn, self.sid, request)

    def test_unknown_die_con_level_and_unclosed_thread_fail(self):
        for key, value in (("hit_die_sides", 4), ("constitution_modifier", 2), ("hit_dice_max", 5)):
            old = self.primary["combat"][key]
            self.primary["combat"][key] = value
            self.save()
            with self.assertRaises(AdvancementError):
                service.prepare(self.conn, self.sid, self.thread)
            self.primary["combat"][key] = old
        self.save()
        plot_threads.set_status(self.conn, session_id=self.sid, thread_id=self.thread, status="open")
        self.conn.commit()
        with self.assertRaises(AdvancementError):
            service.prepare(self.conn, self.sid, self.thread)

    def test_active_combat_and_pending_state_block_advancement(self):
        player = combatant_from_sheet(character_sheets.get_character_sheet(self.conn, session_id=self.sid))
        enemy = replace(player, id="enemy")
        state = CombatState("active", 0, player, (enemy,), ("player", "enemy"), (("player", 20), ("enemy", 1)), (5,))
        combat_encounters.compare_and_swap(self.conn, session_id=self.sid, expected=None, updated=state)
        self.conn.commit()
        with self.assertRaises(AdvancementError):
            service.prepare(self.conn, self.sid, self.thread)
        combat_encounters.compare_and_swap(self.conn, session_id=self.sid, expected=state, updated=None)
        state_change_requests.create_request(self.conn, session_id=self.sid, turn_index=0, kind="state_delta", delta_json_text='{"gold":20}')
        self.conn.commit()
        with self.assertRaises(AdvancementError):
            service.prepare(self.conn, self.sid, self.thread)

    def test_pending_upgrade_blocks_combat_and_snapshot_ledger_rollback(self):
        proposal, request = self.pending()
        player = combatant_from_sheet(character_sheets.get_character_sheet(self.conn, session_id=self.sid))
        with self.assertRaises(PendingCombatTransition):
            combat_service.prepare_start(self.conn, self.sid, player, [replace(player, id="enemy")], "e", "a")
        service.apply_request(self.conn, self.sid, request)
        self.conn.commit()
        self.save()
        self.assertEqual(service.prepare(self.conn, self.sid, self.thread).to_level, 2)

    def test_http_preview_apply_and_no_implicit_xp_or_healing(self):
        app = FastAPI()
        app.add_middleware(LocaleMiddleware)
        app.include_router(character.router)
        with patch.object(character, "ensure_app_dirs", return_value=self.paths), patch.object(character, "get_current_campaign_session", return_value=(self.cid, self.sid)), TestClient(app) as browser:
            rejected = browser.post("/character/advancement/request", data={"thread_id": self.thread})
            self.assertEqual(rejected.status_code, 200)
            self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.sid), [])
            preview = browser.post("/character/advancement/request", data={"thread_id": self.thread, "confirmed": "yes"})
            self.assertIn("当前 HP 保持 5", preview.text)
            request = state_change_requests.list_pending(self.conn, session_id=self.sid)[0]
            applied = browser.post("/character/change/apply", data={"request_id": request["id"]})
            self.assertEqual(applied.status_code, 200)
            self.assertEqual(self.primary_now()["level"], 2)
            self.assertEqual(self.primary_now()["hp"], 5)

    def test_level_twenty_hides_claim_and_explains_cap(self):
        self.primary["level"] = 20
        self.primary["combat"]["hit_dice_max"] = 20
        self.save()
        view = service.context(self.conn, self.sid)
        self.assertTrue(view["at_cap"])
        self.assertEqual(view["eligible"], [])
        with self.assertRaises(AdvancementError) as error:
            service.prepare(self.conn, self.sid, self.thread)
        self.assertEqual(error.exception.code, "advancement_at_cap")
        app = FastAPI()
        app.include_router(character.router)
        with patch.object(character, "ensure_app_dirs", return_value=self.paths), patch.object(character, "get_current_campaign_session", return_value=(self.cid, self.sid)), TestClient(app) as browser:
            page = browser.get("/character/advancement/panel")
            self.assertIn("已达到 20 级", page.text)
            self.assertNotIn('<form', page.text)

    def test_schema_errors_are_safe_and_common_errors_localized(self):
        request = state_change_requests.create_request(self.conn, session_id=self.sid, turn_index=0, kind="advancement", delta_json_text='{"private_internal_key":"not-for-ui"}')
        self.conn.commit()
        app = FastAPI()
        app.add_middleware(LocaleMiddleware)
        app.include_router(character.router)
        with patch.object(character, "ensure_app_dirs", return_value=self.paths), patch.object(character, "get_current_campaign_session", return_value=(self.cid, self.sid)), TestClient(app) as browser:
            page = browser.post("/character/change/apply", data={"request_id": request})
            self.assertEqual(page.status_code, 200)
            # Raw JSON remains available only in the existing explicit advanced
            # audit view; the public notice must not repeat Python schema errors.
            self.assertIn("状态数据无法使用", page.text)
            self.assertNotIn("unexpected keyword argument", page.text)
            browser.post("/character/change/reject", data={"request_id": request})
            self.primary.pop("combat")
            self.save()
            missing = browser.post("/character/advancement/request", data={"thread_id": self.thread, "confirmed": "yes"})
            self.assertIn("请先确认装备与生命骰配置", missing.text)
            self.assertNotIn("Confirm equipment", missing.text)


if __name__ == "__main__":
    unittest.main()

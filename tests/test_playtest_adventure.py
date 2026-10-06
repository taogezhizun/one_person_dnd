import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from scripts.playtest_adventure import BoundedClient, CallLimit, INITIAL, choose_visible, run_adventure
from scripts import playtest_adventure
from one_person_dnd.config import LLMConfig
from one_person_dnd.db import get_connection, init_db


class FixtureRoles:
    """Scripted outputs test real persistence; not model-quality evidence."""
    request_timeout_seconds = 10

    def __init__(self, fail_call=None, rescue=False):
        self.calls = []
        self.intent = ""
        self.fail_call = fail_call
        self.rescue = rescue

    def chat(self, messages):
        self.calls.append({"http_attempts": 0, "latency_seconds": 0, "usage": {}})
        if self.fail_call == len(self.calls):
            raise TimeoutError("fake provider failure; no actual API")
        system = messages[0].content
        if "你是WorldArbiter" in system:
            context = json.loads(messages[1].content)
            self.intent = context["player_intent"]
            check = "墨迹" in self.intent or "说服守卫" in self.intent
            social = "说服守卫" in self.intent
            ruling = {"intent": self.intent, "action_type": "social" if social else "exploration", "disposition": "check" if check else "automatic", "basis": ["scene:current"],
                      "check_plan": {"ability": "CHA" if social else "INT", "skill": "Persuasion" if social else "Investigation", "dc": 15, "reason": "涂改难以辨认，守卫不愿出借钥匙"} if check else None,
                      "constraints": [], "success_envelope": ["继续查证可见线索"], "failure_envelope": ["没有达成目标，可以换一种策略"], "allowed_state_effects": [], "open_questions": []}
            if "攻击" in self.intent:
                state = context["supported_combat_rules"]["state"]
                ruling.update(action_type="combat", disposition="automatic", check_plan=None, combat_action={"kind": "attack", "target_id": state["enemies"][0]["id"], "weapon_id": state["player"]["weapons"][0]["id"], "use_potion": "治疗药水" in self.intent})
            return json.dumps(ruling, ensure_ascii=False)
        if "你是AdherenceJudge" in system:
            return '{"decision":"pass","issues":[],"repair_instruction":""}'
        self.intent = next((message.content for message in reversed(messages) if message.role == "user"), self.intent)
        text = "这次尝试结束，码头居民愿意继续交谈。你仍可从公开记录和眼前伤者着手。"
        extra = ""
        if "借一卷干净绷带" in self.intent:
            text = "助手给你一卷绷带；领取作为待确认变化，你尚未把它当作已批准物品使用。"
            extra = '\n===STATE_DELTA===\n{"party":[{"inventory":["短剑","绳索","干净绷带"]}]}'
        elif "用来包扎" in self.intent:
            text = "你用绷带帮助码头工，助手接手照顾。绷带消耗提案待确认。"
            extra = '\n===STATE_DELTA===\n{"party":[{"inventory":["短剑","绳索"]}]}'
        elif "小额报酬" in self.intent or "小额劳务" in self.intent:
            text = "林汀愿意支付三枚金币，作为你救助码头工的报酬；金币变化待确认。"
            extra = '\n===STATE_DELTA===\n{"party":[{"gold":13}]}'
        elif "这一段" in self.intent or "这趟送医" in self.intent:
            text = "伤者已由助手照顾，船的去向仍需以后查证。今天的救助告一段落。"
            extra = '\n===THREAD_UPDATES===\n' + json.dumps({"updates": [{"id": 2 if self.rescue else 1, "status": "closed", "summary": "已救助并安全交接码头工，渔船调查仍未知"}]}, ensure_ascii=False)
        return "===NARRATION===\n" + text + "\n===CHOICES===\n- 查看公开登记簿\n- 询问码头居民\n- 检查栈桥木板\n===DM_NOTES===\n遵守冻结结果和角色卡。\n===MEMORY===\n码头交谈继续，当前角色卡为准。" + extra


class AdventurePlaytestTests(unittest.TestCase):
    def run_fixture(self, client, maximum=70, scenario="investigation"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "game.sqlite3"
            init_db(path)
            conn = get_connection(path)
            try:
                return run_adventure(conn, path, client, max_calls=maximum, scenario=scenario)
            finally:
                conn.close()

    def test_fake_full_loop_uses_configuration_route_approval_growth_and_restore(self):
        self.assertNotIn("combat", INITIAL["party"][0])
        report = self.run_fixture(FixtureRoles())
        self.assertEqual(report["status"], "bounded_run_finished_requires_human_audit", report.get("failure"))
        self.assertTrue(all(report["restore"].values()))
        self.assertTrue(report["player_operations"][0]["no_encounter_or_initiative"])
        self.assertEqual(report["final_combat"]["status"], "victory")
        self.assertEqual(report["final_character"]["party"][0]["level"], 2)
        self.assertEqual(report["final_character"]["party"][0]["gold"], 13)
        self.assertEqual(report["final_character"]["party"][0]["inventory"], ["短剑", "绳索"])
        self.assertEqual(report["final_character"]["party"][0]["combat"]["resources"]["healing_potion"], 0)
        self.assertTrue(all(turn["replay_no_calls_same_turn"] for turn in report["turns"]))
        self.assertLessEqual(report["usage"]["logical_calls"], 70)
        self.assertTrue(all("STATE_DELTA" not in turn["action"] and "JSON" not in turn["action"] and "待审" not in turn["action"] for turn in report["turns"]))

    def test_first_provider_failure_preserved_and_no_second_episode(self):
        report = self.run_fixture(FixtureRoles(fail_call=3))
        self.assertEqual(report["status"], "stopped_at_first_failure")
        self.assertEqual(len(report["turns"]), 1)
        self.assertIn("durable_run", report["turns"][0]["first_failure"])
        self.assertEqual(report["usage"]["logical_calls"], 3)

    def test_finite_rescue_closes_only_rescue_milestone_not_unknown_ship(self):
        report = self.run_fixture(FixtureRoles(rescue=True), scenario="rescue")
        self.assertEqual(report["status"], "bounded_run_finished_requires_human_audit", report.get("failure"))
        threads = {thread["id"]: thread for thread in report["final_threads"]}
        self.assertEqual(threads[1]["status"], "open")
        self.assertEqual(threads[2]["status"], "closed")
        self.assertEqual(report["final_character"]["party"][0]["level"], 2)
        phases = {turn["phase"] for turn in report["turns"]}
        self.assertTrue({"item_acquire", "item_consume", "escort", "handover"} <= phases)
        acquire = next(turn for turn in report["turns"] if turn["phase"] == "item_acquire")
        self.assertIn("暂不拆开使用", acquire["action"])

    def test_semantic_judge_clone_shares_logical_and_http_budgets(self):
        class RoleClient:
            request_timeout_seconds = 1
            calls = []
            last_finish_reason = "length"
            def for_semantic_judge(self):
                return self
            def chat(self, messages):
                httpx.Client().post("https://api.deepseek.com/v1/chat/completions")
                return "ok"
        with patch.object(httpx.Client, "post", return_value=httpx.Response(200)) as transport:
            client = BoundedClient(RoleClient(), 2)
            judge = client.for_semantic_judge()
            self.assertEqual(judge.last_finish_reason, "length")
            self.assertEqual(client.chat([]), "ok")
            self.assertEqual(judge.chat([]), "ok")
            self.assertEqual(client.logical_calls, 2)
            self.assertEqual(judge.http_attempts, 2)
            self.assertEqual(transport.call_count, 2)
            with self.assertRaises(CallLimit):
                judge.chat([])
            with self.assertRaises(CallLimit):
                client.chat([])

    def test_retained_db_resume_skips_successes_and_reuses_frozen_combat(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "retained.sqlite3"
            progress = Path(tmp) / "progress.json"
            init_db(path)
            conn = get_connection(path)
            try:
                first = run_adventure(conn, path, FixtureRoles(fail_call=23, rescue=True), scenario="rescue", checkpoint=lambda report: progress.write_text(json.dumps(report)))
                self.assertEqual(first["status"], "stopped_at_first_failure")
                self.assertEqual(first["usage"]["logical_calls"], 23)
                frozen_rolls = list(first["combat_fixture_rolls"])
            finally:
                conn.close()
            conn = get_connection(path)
            try:
                report = run_adventure(conn, path, FixtureRoles(rescue=True), scenario="rescue", resume_report=json.loads(progress.read_text()))
                self.assertEqual(report["status"], "bounded_run_finished_requires_human_audit", report.get("failure"))
                self.assertEqual(report["usage"]["logical_calls"], 40)
                self.assertEqual(report["combat_fixture_rolls"], frozen_rolls)
                self.assertEqual(len(report["turns"]), 13)
                self.assertEqual(len([operation for operation in report["player_operations"] if operation["kind"] == "confirmed custom encounter"]), 1)
                self.assertEqual(report["final_character"]["party"][0]["level"], 2)
                self.assertTrue(report["restore"]["full_narrative_exact"])
            finally:
                conn.close()

    def test_resume_after_advancement_does_not_claim_twice_and_quota_is_not_reset(self):
        for maximum, failure in ((70, 38), (28, 23)):
            with self.subTest(maximum=maximum), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "retained.sqlite3"
                init_db(path)
                conn = get_connection(path)
                try:
                    first = run_adventure(conn, path, FixtureRoles(fail_call=failure, rescue=True), scenario="rescue", max_calls=maximum)
                    previous = json.loads(json.dumps(first))
                    resumed = run_adventure(conn, path, FixtureRoles(rescue=True), scenario="rescue", max_calls=maximum, resume_report=previous)
                    if maximum == 70:
                        self.assertEqual(resumed["status"], "bounded_run_finished_requires_human_audit", resumed.get("failure"))
                        primary = resumed["final_character"]["party"][0]
                        self.assertEqual(primary["level"], 2)
                        self.assertEqual(len(primary["advancement"]["claimed_milestones"]), 1)
                        self.assertEqual(resumed["usage"]["logical_calls"], 40)
                    else:
                        self.assertEqual(resumed["status"], "stopped_at_first_failure")
                        self.assertEqual(resumed["usage"]["logical_calls"], 28)
                        self.assertEqual(resumed["failure"]["code"], "semantic_provider_error")
                finally:
                    conn.close()

    def test_cli_retains_real_db_and_resumes_with_original_budget(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print"):
            root = Path(tmp)
            directory = root / ".one_person_dnd" / "playtests" / "retained"
            arguments = ["playtest_adventure", "--live", "--work-dir", str(directory), "--scenario", "rescue"]
            cfg = LLMConfig("https://api.deepseek.com/v1", "fake-not-a-secret", "deepseek-chat", provider="deepseek")
            with patch.object(playtest_adventure, "ROOT", root), patch.object(playtest_adventure, "private_config", return_value=cfg):
                with patch("sys.argv", arguments), patch.object(playtest_adventure, "ObservedClient", return_value=FixtureRoles(fail_call=23, rescue=True)):
                    self.assertEqual(playtest_adventure.main(), 1)
                self.assertTrue((directory / "synthetic.sqlite3").is_file())
                self.assertEqual(json.loads((directory / "progress.json").read_text())["budget"]["logical_calls"], 23)
                with patch("sys.argv", arguments + ["--resume"]), patch.object(playtest_adventure, "ObservedClient", return_value=FixtureRoles(rescue=True)):
                    self.assertEqual(playtest_adventure.main(), 0)
                final = json.loads((directory / "progress.json").read_text())
                self.assertEqual(final["budget"]["logical_calls"], 40)
                self.assertEqual(final["final_character"]["party"][0]["level"], 2)

    def test_cli_rejects_linked_database_before_reading_credentials(self):
        for link in ("symlink", "hardlink"):
            with self.subTest(link=link), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                directory = root / ".one_person_dnd" / "playtests" / "unsafe"
                directory.mkdir(parents=True)
                original = root / "do-not-touch.sqlite3"
                original.write_text("do not write")
                if link == "symlink":
                    (directory / "synthetic.sqlite3").symlink_to(original)
                else:
                    os.link(original, directory / "synthetic.sqlite3")
                with patch.object(playtest_adventure, "ROOT", root), patch.object(playtest_adventure, "private_config") as credentials, patch("sys.argv", ["playtest_adventure", "--live", "--work-dir", str(directory)]):
                    with self.assertRaises(SystemExit):
                        playtest_adventure.main()
                    credentials.assert_not_called()
                self.assertEqual(original.read_text(), "do not write")

    def test_actual_choice_only_or_explicit_manual_fallback(self):
        chosen, source = choose_visible({"choices": ["询问助手", "检查船期板"]}, set(), "站在安全处观察")
        self.assertIn(chosen, ["询问助手", "检查船期板"])
        self.assertEqual(source, "actual DM choice")
        chosen, source = choose_visible({}, set(), "站在安全处观察")
        self.assertEqual(chosen, "站在安全处观察")
        self.assertIn("manual", source)

    def test_logical_and_http_attempt_caps_are_independent(self):
        class RetryClient:
            request_timeout_seconds = 1
            calls = []
            def chat(self, messages):
                for _ in range(3):
                    try:
                        httpx.Client().post("https://api.deepseek.com/v1/chat/completions")
                    except CallLimit:
                        pass
                return "ok"
        with patch.object(httpx.Client, "post", return_value=httpx.Response(200)) as transport:
            client = BoundedClient(RetryClient(), 1)
            self.assertEqual(client.chat([]), "ok")
            self.assertEqual(transport.call_count, 1)
            self.assertEqual(client.http_attempts, 1)
            self.assertEqual(client.blocked_http_attempts, 2)
            with self.assertRaises(CallLimit):
                client.chat([])


if __name__ == "__main__":
    unittest.main()

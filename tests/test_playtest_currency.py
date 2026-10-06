import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.playtest_currency import INITIAL, exact_copper_change, run_currency
from scripts import playtest_currency
from one_person_dnd.config import LLMConfig
from one_person_dnd.db import get_connection, init_db


class CurrencyRoles:
    request_timeout_seconds = 1

    def __init__(self, wrong_gold=False, fail=False):
        self.calls = []
        self.wrong_gold, self.fail = wrong_gold, fail

    def chat(self, messages):
        self.calls.append({"usage": {}, "http_attempts": 0})
        if self.fail:
            raise TimeoutError("Offline fake provider failure")
        system = messages[0].content
        if "你是WorldArbiter" in system:
            return json.dumps({"intent": "领取已明确赠予的一枚铜币", "action_type": "exploration", "disposition": "automatic", "basis": ["scene:current"], "check_plan": None,
                               "constraints": ["只有一枚铜币，不是金币"], "success_envelope": ["把一枚铜币加入背包作为待确认提案"], "failure_envelope": [], "allowed_state_effects": [{"target": "character", "effect": "新增一枚铜币", "status": "pending", "basis": ["scene:current"]}], "open_questions": []}, ensure_ascii=False)
        if "你是AdherenceJudge" in system:
            return '{"decision":"pass","issues":[],"repair_instruction":""}'
        delta = {"party": [{"gold": 11}]} if self.wrong_gold else {"party": [{"inventory": ["短剑", "绳索", "铜币 ×1"]}]}
        return "===NARRATION===\n助手点头，你领取了她赠予的一枚铜币，背包变化等待确认。\n===CHOICES===\n- 向助手道别\n- 询问医务点开放时间\n===DM_NOTES===\n只领取一枚铜币。\n===MEMORY===\n助手赠予一枚铜币，角色卡尚未应用领取提案。\n===STATE_DELTA===\n" + json.dumps(delta, ensure_ascii=False)


class CurrencyPlaytestTests(unittest.TestCase):
    def run_fixture(self, delegate):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.sqlite3"
            init_db(path)
            conn = get_connection(path)
            try:
                return run_currency(conn, path, delegate)
            finally:
                conn.close()

    def test_real_pipeline_and_approval_preserve_gold_and_add_one_copper(self):
        report = self.run_fixture(CurrencyRoles())
        self.assertEqual(report["status"], "targeted_fixture_passed_requires_narrative_audit", report.get("failure"))
        self.assertEqual(report["usage"]["logical_calls"], 3)
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["reviews"][0]["status"], "applied")
        self.assertTrue(report["published_character_unchanged_before_approval"])

    def test_wrong_denomination_is_rejected_even_if_fake_judge_passes(self):
        report = self.run_fixture(CurrencyRoles(wrong_gold=True))
        self.assertEqual(report["status"], "stopped_at_first_failure")
        self.assertEqual(report["reviews"][0]["status"], "rejected")
        self.assertFalse(report["reviews"][0]["exact_one_copper_only"])

    def test_quantity_and_extra_rewards_are_not_fuzzy_matched(self):
        for item in ("铜币", "几枚铜币", "2枚铜币", "一枚银币", "一枚金币", "铜币×10"):
            after = json.loads(json.dumps(INITIAL))
            after["party"][0]["inventory"].append(item)
            self.assertFalse(exact_copper_change(INITIAL, after), item)
        after = json.loads(json.dumps(INITIAL))
        after["party"][0]["inventory"].append("一枚铜币")
        after["party"][0]["gold"] = 11
        self.assertFalse(exact_copper_change(INITIAL, after))

    def test_provider_failure_stops_without_restart(self):
        report = self.run_fixture(CurrencyRoles(fail=True))
        self.assertEqual(report["status"], "stopped_at_first_failure")
        self.assertEqual(report["usage"]["logical_calls"], 1)
        self.assertIn("durable_run", report["failure"])

    def test_live_cli_uses_guarded_configuration_and_does_not_overwrite_report(self):
        with tempfile.TemporaryDirectory() as temporary, patch("builtins.print"):
            output = Path(temporary) / "report.json"
            cfg = LLMConfig("https://api.deepseek.com/v1", "fake-only-key", "deepseek-chat", provider="deepseek")
            with patch("sys.argv", ["playtest_currency", "--live", "--output", str(output)]), patch.object(playtest_currency, "private_config", return_value=cfg) as config, patch.object(playtest_currency, "ObservedClient", return_value=CurrencyRoles()):
                self.assertEqual(playtest_currency.main(), 0)
                config.assert_called_once_with(playtest_currency.ROOT)
                report = json.loads(output.read_text())
                self.assertFalse(report["database_retained"])
                self.assertEqual(report["usage"]["logical_calls"], 3)
                with self.assertRaises(SystemExit):
                    playtest_currency.main()


if __name__ == "__main__":
    unittest.main()

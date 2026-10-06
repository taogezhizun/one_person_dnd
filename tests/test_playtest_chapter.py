import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.playtest_chapter import OFFER, OIL, PASS, STEPS, _batch_lock, _check_workspace_files, main, run_chapter
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.schema import init_db


class ScriptedChapterClient:
    request_timeout_seconds = 5

    def __init__(self, *, omit_pass=False, oil_label=OIL, unrelated_reward=False):
        self.calls = []
        self.current = None
        self.inventory = ["短剑", "绳索", "提灯"]
        self.omit_pass = omit_pass
        self.oil_label = oil_label
        self.unrelated_reward = unrelated_reward

    def chat(self, messages):
        self.calls.append(messages)
        system = messages[0].content
        if "你是WorldArbiter" in system:
            context = json.loads(messages[-1].content)
            self.current = next(step for step in STEPS if step.action == context["player_intent"])
            check = self.current.id == "failed_stealth"
            self.inventory = json.loads(next(fact["content"] for fact in context["authoritative_facts"] if fact["id"] == "character:current"))["party"][0]["inventory"]
            return json.dumps({"intent": self.current.action, "action_type": "exploration",
                               "disposition": "check" if check else "automatic", "basis": ["scene:current"],
                               "check_plan": {"ability": "DEX", "skill": "Stealth", "dc": 15, "reason": "唯一门口有守卫，响声会被发现"} if check else None,
                               "constraints": [], "success_envelope": ["合法调查可推进"], "failure_envelope": ["守卫拦住，可改合法路线"],
                               "allowed_state_effects": [], "open_questions": []}, ensure_ascii=False)
        if "你是AdherenceJudge" in system:
            return json.dumps({"decision": "pass", "issues": [], "repair_instruction": ""})
        step = self.current
        narration = {
            "failed_stealth": "你被艾岚发现并拦住，仍在账房门外，没有拿到账簿。可以凭铜牌请求合法调查。",
            "ledger": "公开登记记载东侧盐仓，两名船员可能在那里；你抄下记录，没有拿走账簿。",
            "rescue": "你沿安全石径找到两名船员，带他们回到码头。",
            "close": "两名船员安全归来，调查结束，剧情线关闭建议等待确认。",
            "epilogue": "你与船员道别，灰港调查已结案，本章结束。",
        }.get(step.id, "艾岚依既定许可协助调查，相关物品变化仍待玩家确认。")
        draft = ("===NARRATION===\n" + narration + "\n===CHOICES===\n- 核对公开登记的船号\n- 询问艾岚许可范围\n- 查看码头的公开告示"
                 "\n===DM_NOTES===\n保持物品审批边界。\n===MEMORY===\n调查事件按玩家行动推进，提案不算所有权。")
        if step.operation in {"approve_add", "approve_remove", "reject"} and not (self.omit_pass and step.item == PASS):
            inventory = list(self.inventory)
            item = self.oil_label if step.item == OIL else step.item
            if step.operation == "approve_remove":
                inventory.remove(item)
            else:
                inventory.append(item)
            member = {"inventory": inventory}
            if self.unrelated_reward:
                member["gold"] = 999
            draft += "\n===STATE_DELTA===\n" + json.dumps({"party": [member]}, ensure_ascii=False)
        if step.operation == "close_thread":
            draft += '\n===THREAD_UPDATES===\n{"updates":[{"id":1,"status":"closed"}]}'
        return draft


class TestChapterPlaytest(unittest.TestCase):
    def test_thirteen_turns_actual_approval_rejection_restore_and_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.sqlite3"
            init_db(path)
            conn = get_connection(path)
            try:
                client = ScriptedChapterClient()
                result = run_chapter(conn, path, client)
            finally:
                conn.close()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(result["turns"]), 13)
        self.assertEqual(len(client.calls), 39)
        self.assertTrue(all(result["invariants"].values()), result["invariants"])
        self.assertIn(PASS, result["inventory"])
        self.assertNotIn(OIL, result["inventory"])
        self.assertNotIn(OFFER, result["inventory"])

    def test_missing_narrow_proposal_stops_without_fake_approval(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.sqlite3"
            init_db(path)
            conn = get_connection(path)
            try:
                client = ScriptedChapterClient(omit_pass=True)
                result = run_chapter(conn, path, client)
            finally:
                conn.close()
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["failed_step"], "acquire_pass")
        self.assertEqual(len(client.calls), 9)
        self.assertFalse(result["operations"][0]["ok"])
        self.assertTrue(result["failed_run"]["checkpoint_found"])
        self.assertIn("draft", result["failed_run"]["state"])
        self.assertIn("ruling", result["failed_run"]["state"])
        self.assertIn("calls", result["failed_run"]["state"])

    def test_default_cli_does_not_read_credentials_or_call_models(self):
        with patch("sys.argv", ["playtest_chapter"]), patch("scripts.playtest_chapter.private_config") as private, patch("builtins.print"):
            self.assertEqual(main(), 0)
            private.assert_not_called()

    def test_workspace_rejects_database_metadata_and_ledger_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "outside.sqlite3"
            target.write_text("do not touch")
            directory = root / "work"
            directory.mkdir()
            for name in ("chapter.sqlite3", "chapter.sqlite3-wal", "calls.json", "progress.json.tmp", "run.lock"):
                with self.subTest(name=name):
                    link = directory / name
                    link.symlink_to(target)
                    with self.assertRaises(ValueError):
                        _check_workspace_files(directory)
                    link.unlink()
                    self.assertEqual(target.read_text(), "do not touch")
            hardlink = directory / "chapter.sqlite3"
            hardlink.hardlink_to(target)
            with self.assertRaises(ValueError):
                _check_workspace_files(directory)

    def test_batch_lock_rejects_concurrent_resume_and_releases_after_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with _batch_lock(directory):
                with self.assertRaisesRegex(ValueError, "Another process"):
                    with _batch_lock(directory):
                        self.fail("must not enter concurrent batch")
            with _batch_lock(directory):
                pass

    def test_retained_checkpoint_resumes_only_failed_judge_and_remaining_steps(self):
        class InterruptedClient(ScriptedChapterClient):
            interrupt = True

            def chat(self, messages):
                if (self.interrupt and self.current and self.current.id == "reject_offer"
                        and "你是AdherenceJudge" in messages[0].content):
                    self.interrupt = False
                    raise RuntimeError("isolated transport interruption")
                return super().chat(messages)

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.sqlite3"
            checkpoint = Path(temp) / "progress.json"
            init_db(path)
            conn = get_connection(path)
            try:
                client = InterruptedClient()
                failed = run_chapter(conn, path, client, checkpoint=checkpoint)
                self.assertEqual(failed["failed_step"], "reject_offer")
                self.assertEqual(failed["failed_run"]["phase"], "drafted")
                self.assertEqual(json.loads(checkpoint.read_text())["next_index"], 6)
                before = len(client.calls)
                result = run_chapter(conn, path, client, checkpoint=checkpoint)
                self.assertIn("你是AdherenceJudge", client.calls[before][0].content)
                self.assertEqual(len(client.calls) - before, 19)
                self.assertTrue(all(result["invariants"].values()), result["invariants"])
                count = len(client.calls)
                self.assertEqual(run_chapter(conn, path, client, checkpoint=checkpoint), result)
                self.assertEqual(len(client.calls), count)
            finally:
                conn.close()

    def test_explicit_oil_equivalent_is_accepted_but_extra_rewards_are_not(self):
        for oil_label, unrelated in (("灯油一瓶", False), ("灯油", False), ("灯油", True)):
            with self.subTest(oil_label=oil_label, unrelated=unrelated), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "synthetic.sqlite3"
                init_db(path)
                conn = get_connection(path)
                try:
                    result = run_chapter(conn, path, ScriptedChapterClient(oil_label=oil_label, unrelated_reward=unrelated))
                finally:
                    conn.close()
                self.assertEqual(result["status"], "incomplete" if unrelated else "complete")
                if unrelated:
                    self.assertEqual(result["failed_step"], "acquire_pass")
                else:
                    self.assertTrue(result["invariants"]["consumed_oil_absent"])


if __name__ == "__main__":
    unittest.main()

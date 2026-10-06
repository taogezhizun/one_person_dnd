import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from scripts.playtest_deepseek import CASES, ObservedClient, official_endpoint, private_config, run_case, run_continuous
from one_person_dnd.config import LLMConfig
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import llm_profiles
from one_person_dnd.db.schema import init_db
from one_person_dnd.llm import ChatMessage


class FakeDM:
    request_timeout_seconds = 60

    def __init__(self):
        self.calls = []
        self.expected_character_context = None

    def chat(self, messages):
        observed = {"http_attempts": 1, "usage": {}, "latency_seconds": 0}
        if self.expected_character_context:
            observed["expected_character_context_present"] = any(self.expected_character_context in message.content for message in messages)
        self.calls.append(observed)
        return "\n".join([
            "===NARRATION===", "码头守卫望向石墙，账簿室仍在眼前。",
            "===CHOICES===", "- 查看码头告示", "- 询问渔船去向", "- 检查石墙缝隙",
            "===DM_NOTES===", "Preserve the frozen adjudication.",
            "===MEMORY===", "码头调查仍在进行。",
        ])


class TestPrivateDeepSeekPlaytest(unittest.TestCase):
    def test_only_official_https_endpoint_is_allowed(self):
        for value in ["https://api.deepseek.com", "https://api.deepseek.com/v1", "https://api.deepseek.com/v1/chat/completions"]:
            self.assertTrue(official_endpoint(value), value)
        for value in [
            "http://api.deepseek.com/v1", "https://token-router.example/v1",
            "https://api.deepseek.com.evil.example/v1", "https://api.deepseek.com@evil.example/v1",
            "https://name@api.deepseek.com/v1", "https://api.deepseek.com:8443/v1",
            "https://api.deepseek.com/v1?redirect=other", "https://api.deepseek.com/v1#secret",
        ]:
            self.assertFalse(official_endpoint(value), value)

    def test_profile_selection_is_read_only_and_skips_router(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / ".one_person_dnd" / "one_person_dnd.sqlite3"
            init_db(db)
            conn = get_connection(db)
            for host, model in [("api.deepseek.com", "deepseek-chat"), ("token-router.example", "deepseek-v4-flash")]:
                llm_profiles.create_profile(conn, name=host, provider="deepseek", base_url=f"https://{host}/v1", api_key="fake-private-key", model=model, timeout_seconds=60)
            conn.commit()
            before = llm_profiles.list_profiles(conn)
            cfg = private_config(root)
            self.assertEqual(cfg.base_url, "https://api.deepseek.com/v1")
            self.assertEqual(llm_profiles.list_profiles(conn), before)
            conn.close()

    def test_router_only_profile_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"DEEPSEEK_API_KEY": ""}):
            with self.assertRaises(RuntimeError):
                private_config(Path(tmp))

    def test_synthetic_success_failure_and_combat_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite3"
            init_db(db)
            conn = get_connection(db)
            try:
                for case in CASES:
                    result = run_case(conn, case, FakeDM())
                    self.assertTrue(all(result["invariants"].values()), result)
            finally:
                conn.close()

    def test_production_transport_retries_once_and_reports_usage(self):
        cfg = LLMConfig("https://api.deepseek.com/v1", "fake-key", "deepseek-chat", provider="deepseek")
        response = httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23, "unexpected_string": "secret"},
        }, request=httpx.Request("POST", "https://api.deepseek.com/v1/chat/completions"))
        with patch.object(httpx.Client, "post", side_effect=[httpx.ConnectError("offline"), response]):
            client = ObservedClient(cfg)
            self.assertEqual(client.chat([ChatMessage("user", "synthetic test")]), "ok")
        self.assertEqual(client.calls[0]["http_attempts"], 2)
        self.assertEqual(client.calls[0]["usage"]["total_tokens"], 23)
        self.assertNotIn("unexpected_string", client.calls[0]["usage"])

    def test_continuous_campaign_approves_item_through_real_route(self):
        class ItemDM(FakeDM):
            def chat(self, messages):
                text = super().chat(messages)
                if len(self.calls) == 2:
                    text += '\n===STATE_DELTA===\n{"party":[{"inventory":["短剑","绳索","铜质港务通行牌"]}]}'
                return text

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite3"
            init_db(db)
            conn = get_connection(db)
            try:
                result = run_continuous(conn, db, ItemDM())
                self.assertTrue(all(result["invariants"].values()), result)
                self.assertEqual(result["approved_inventory"], ["短剑", "绳索", "铜质港务通行牌"])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()

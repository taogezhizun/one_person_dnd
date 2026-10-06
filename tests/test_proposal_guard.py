import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from one_person_dnd.agents.pipeline import TurnPipeline
from one_person_dnd.agents.proposal_guard import ProposalGuardAgent, validate_character_proposal
from one_person_dnd.config import MemoryConfig
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import campaigns, character_sheets, plot_threads, sessions, state_change_requests, turn_logs
from one_person_dnd.db.schema import init_db
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.engine.guardrails import GuardrailError
from one_person_dnd.engine.parser import parse_dm_text
from one_person_dnd.web.turn_presenter import TurnPresenter


def dm_text(state="", threads=""):
    result = (
        "===NARRATION===\n你在桌上发现一枚钥匙。\n"
        "===CHOICES===\n- 检查钥匙的纹路\n- 查看桌下的脚印\n- 询问守卫钥匙的来历\n"
        "===DM_NOTES===\n保持当前事实。\n===MEMORY===\n桌上有一枚钥匙。\n"
    )
    if state:
        result += "===STATE_DELTA===\n" + state + "\n"
    if threads:
        result += "===THREAD_UPDATES===\n" + threads + "\n"
    return result


class TestCharacterProposal(unittest.TestCase):
    def setUp(self):
        self.member = {"name": "A", "hp": 8, "max_hp": 12, "gold": 5, "level": 2, "abilities": {"STR": 14}, "inventory": ["剑"]}
        self.base = json.dumps({"party": [self.member]})

    def test_ordinary_inventory_and_partial_hp_remain_valid(self):
        self.assertEqual(validate_character_proposal(self.base, '{"party":[{"hp":6,"inventory":["剑","银钥匙"]}]}'), [])
        self.assertEqual(validate_character_proposal(self.base, '{"party":[{"inventory":[]}]}'), [])
        self.assertEqual(validate_character_proposal(json.dumps(self.member), '{"hp":0}'), [])

    def test_bad_numeric_and_container_values_are_rejected(self):
        for delta in ({"hp": True}, {"hp": -1}, {"hp": 13}, {"max_hp": 3}, {"gold": 2.5}, {"level": 21}, {"abilities": {"STR": 31}}, {"inventory": [{"name": "剑"}]}, {"conditions": None}):
            with self.subTest(delta=delta):
                self.assertIn("invalid_character_state", validate_character_proposal(self.base, json.dumps({"party": [delta]})))

    def test_world_rules_and_alias_conflicts_are_rejected(self):
        for delta in ({"world_bible": "改写"}, {"check_advantages": {"*": ["永久优势"]}}, {"hp": 7}):
            with self.subTest(delta=delta):
                self.assertIn("unsupported_state_field", validate_character_proposal(self.base, json.dumps(delta)))
        self.assertIn("invalid_character_state", validate_character_proposal(self.base, '{"party":[{"abilities":{"strength":30}}]}'))

    def test_party_structure_cannot_be_erased_or_extended(self):
        for party in ([], None, [None], [{"hp": 6}, {"name": "new"}]):
            with self.subTest(party=party):
                self.assertIn("invalid_character_state", validate_character_proposal(self.base, json.dumps({"party": party})))
        self.assertIn("unsupported_state_field", validate_character_proposal(json.dumps(self.member), '{"party":[{"hp":7}]}'))

    def test_custom_existing_fields_preserve_schema_without_arbitrary_limits(self):
        base = '{"psionics":{"reserve":10},"stress":5}'
        self.assertEqual(validate_character_proposal(base, '{"psionics":{"reserve":999},"stress":100}'), [])
        self.assertIn("unsupported_state_field", validate_character_proposal(base, '{"psionics":{"reserve":10,"world":"override"}}'))
        self.assertIn("unsupported_state_field", validate_character_proposal(base, '{"stress":true}'))
        self.assertEqual(validate_character_proposal('{"abilities":{"Psionics":50}}', '{"abilities":{"Psionics":999}}'), [])

    def test_system_owned_combat_and_milestone_records_cannot_be_rewritten(self):
        for key in ("combat", "advancement", "rest"):
            base = json.dumps({key: {"counter": 2}})
            self.assertEqual(validate_character_proposal(base, base), [])
            self.assertIn("unsupported_state_field", validate_character_proposal(base, json.dumps({key: {"counter": 0}})))

    def test_level_changes_use_the_atomic_advancement_workflow(self):
        for base, same, changed in (
            (self.base, '{"party":[{"level":2}]}', '{"party":[{"level":3}]}'),
            ('{"level":2}', '{"level":2}', '{"level":3}'),
        ):
            with self.subTest(base=base):
                self.assertEqual(validate_character_proposal(base, same), [])
                self.assertIn("unsupported_state_field", validate_character_proposal(base, changed))

    def test_legacy_hp_alias_and_party_root_fallback_cannot_bypass_limits(self):
        for base in ('{"hp":8,"hp_max":12}', '{"max_hp":12,"party":[{"hp":8}]}'):
            delta = '{"hp":13}' if "party" not in base else '{"party":[{"hp":13}]}'
            self.assertIn("invalid_character_state", validate_character_proposal(base, delta))
        self.assertIn("invalid_character_state", validate_character_proposal('{"hp":8,"hp_max":12}', '{"hp_max":-3}'))
        self.assertIn("invalid_character_state", validate_character_proposal('{"hp":8,"max_hp":12,"hp_max":12}', '{"hp_max":3}'))
        self.assertIn("invalid_character_state", validate_character_proposal('{"abilities":{"STR":14},"ability_scores":{"STR":14}}', '{"abilities":{"STR":20}}'))

    def test_nonfinite_json_never_reaches_state_review(self):
        for value in ("NaN", "Infinity", "-Infinity", "1e999"):
            with self.subTest(value=value), self.assertRaises(GuardrailError):
                validate_character_proposal("{}", '{"gold":' + value + "}")


class TestProposalGuardPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.sqlite3"
        init_db(self.path)
        self.conn = get_connection(self.path)
        self.campaign_id = campaigns.create_campaign(self.conn, "test")
        self.session_id = sessions.create_session(self.conn, campaign_id=self.campaign_id, title="chapter", current_scene="门厅")
        self.sheet = '{"party":[{"name":"A","hp":8,"max_hp":12,"gold":5,"inventory":["剑"]}]}'
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session_id, json_text=self.sheet)
        self.action = PlayerAction(campaign_id=self.campaign_id, session_id=self.session_id, text="我检查桌子", attempt_id="guard-attempt")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_unknown_and_other_session_threads_are_blocked_but_new_thread_is_valid(self):
        other = sessions.create_session(self.conn, campaign_id=self.campaign_id, title="other", current_scene="")
        foreign_id = plot_threads.create_thread(self.conn, session_id=other, title="other quest")
        guard = ProposalGuardAgent()
        for thread_id in (foreign_id, 999):
            report = guard.run(self.conn, session_id=self.session_id, dm=parse_dm_text(dm_text(threads=json.dumps({"updates": [{"id": thread_id, "status": "closed"}]}))))
            self.assertEqual(report.warnings, ["unknown_thread_reference"])
            self.assertTrue(report.output["thread_updates_blocked"])
        valid = guard.run(self.conn, session_id=self.session_id, dm=parse_dm_text(dm_text(threads='{"updates":[{"title":"钥匙的来历"}]}')))
        self.assertEqual(valid.warnings, [])
        self.assertFalse(valid.output["thread_updates_blocked"])

    def test_streaming_persistence_blocks_only_bad_segment_without_model_calls(self):
        class NoCalls:
            def chat(self, messages):
                raise AssertionError("stream completion must not call the model")
        raw = dm_text('{"party":[{"hp":99}]}', '{"updates":[{"title":"调查钥匙"}]}')
        pipeline = TurnPipeline(dm_client=NoCalls())
        prepared = pipeline.prepare_turn(self.conn, action=self.action, memory_cfg=MemoryConfig())
        result = pipeline.persist_dm_output(self.conn, action=prepared.action, dm_raw=raw, recalled_world=[], dice_events=prepared.dice_events, action_assessment=prepared.action_assessment)
        pending = state_change_requests.list_pending(self.conn, session_id=self.session_id)
        self.assertEqual([p["kind"] for p in pending], ["thread_updates"])
        self.assertEqual(result.dm.state_delta_json, "")
        self.assertIn("invalid_character_state", result.critic_warnings)
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session_id), self.sheet)
        row = turn_logs.get_by_attempt(self.conn, session_id=self.session_id, attempt_id=self.action.attempt_id)
        self.assertEqual(row["dm_text"], raw)
        # Re-evaluating against the changed sheet would wrongly accept this old delta.
        character_sheets.upsert_character_sheet(self.conn, session_id=self.session_id, json_text='{"party":[{"hp":99,"max_hp":100}]}')
        self.conn.commit()
        replay = TurnPipeline(dm_client=NoCalls()).run_non_streaming(self.conn, action=self.action, memory_cfg=MemoryConfig())
        self.assertTrue(replay.replayed)
        self.assertEqual(replay.dm.state_delta_json, "")
        self.assertIn("invalid_character_state", replay.critic_warnings)
        history = TurnPresenter().present_history([row], campaign_id=self.campaign_id, session_id=self.session_id)[0]
        self.assertIn("invalid_character_state", history["critic_warnings"])
        self.assertEqual(len(turn_logs.list_all_for_session(self.conn, session_id=self.session_id)), 1)

    def test_nonstream_repairs_once_and_preserves_review_gate(self):
        class Client:
            def __init__(self):
                self.calls = []
            def chat(self, messages):
                self.calls.append(messages)
                return dm_text('{"party":[{"hp":99}]}' if len(self.calls) == 1 else '{"party":[{"hp":6,"inventory":["剑","银钥匙"]}]}')
        client = Client()
        result = TurnPipeline(dm_client=client).run_non_streaming(self.conn, action=self.action, memory_cfg=MemoryConfig())
        self.assertEqual(len(client.calls), 2)
        self.assertIn("invalid_character_state", client.calls[1][-1].content)
        self.assertIn("提案安全审查", client.calls[1][-1].content)
        self.assertEqual(result.critic_warnings, [])
        self.assertEqual(len(state_change_requests.list_pending(self.conn, session_id=self.session_id)), 1)
        self.assertEqual(character_sheets.get_character_sheet(self.conn, session_id=self.session_id), self.sheet)

    def test_failed_repair_is_bounded_and_suppressed(self):
        class Client:
            def __init__(self):
                self.calls = 0
            def chat(self, messages):
                self.calls += 1
                return dm_text('{"party":[{"hp":true}]}')
        client = Client()
        result = TurnPipeline(dm_client=client).run_non_streaming(self.conn, action=self.action, memory_cfg=MemoryConfig())
        self.assertEqual(client.calls, 2)
        self.assertEqual(result.dm.state_delta_json, "")
        self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.session_id), [])

    def test_guard_failure_preserves_raw_turn_and_fails_closed(self):
        guard = ProposalGuardAgent()
        raw = dm_text('{"party":[{"hp":6}]}')
        with patch.object(guard, "run", side_effect=RuntimeError("guard unavailable")):
            result = TurnPipeline(dm_client=None, proposal_guard=guard).persist_dm_output(self.conn, action=self.action, dm_raw=raw, recalled_world=[], dice_events=[])
        self.assertIn("proposal_guard_unavailable", result.critic_warnings)
        self.assertEqual(result.dm.state_delta_json, "")
        self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.session_id), [])
        self.assertEqual(turn_logs.list_all_for_session(self.conn, session_id=self.session_id)[0]["dm_text"], raw)

    def test_snapshot_roundtrip_preserves_guard_report(self):
        raw = dm_text('{"party":[{"gold":-3}]}')
        TurnPipeline(dm_client=None).persist_dm_output(self.conn, action=self.action, dm_raw=raw, recalled_world=[], dice_events=[])
        captured = turn_logs.list_all_for_session(self.conn, session_id=self.session_id)
        turn_logs.delete_all_for_session(self.conn, session_id=self.session_id)
        turn_logs.bulk_insert(self.conn, session_id=self.session_id, rows=captured)
        self.assertEqual(turn_logs.list_all_for_session(self.conn, session_id=self.session_id)[0]["review_guard_json"], captured[0]["review_guard_json"])

    def test_empty_and_unchanged_proposals_never_create_review_or_repair(self):
        class Client:
            def __init__(self, state):
                self.calls = 0
                self.state = state
            def chat(self, messages):
                self.calls += 1
                return dm_text(self.state, '{"updates":[]}')
        for index, state in enumerate(('{}', '{"party":[{}]}', '{"party":[{"hp":8}]}')):
            with self.subTest(state=state):
                client = Client(state)
                action = PlayerAction(campaign_id=self.campaign_id, session_id=self.session_id, text="我观察桌子", attempt_id=f"empty-{index}")
                result = TurnPipeline(dm_client=client).run_non_streaming(self.conn, action=action, memory_cfg=MemoryConfig())
                self.assertEqual(client.calls, 1)
                self.assertEqual(result.dm.state_delta_json, "")
                self.assertEqual(result.dm.thread_updates_json, "")
                self.assertEqual(result.critic_warnings, [])
        self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.session_id), [])


if __name__ == "__main__":
    unittest.main()

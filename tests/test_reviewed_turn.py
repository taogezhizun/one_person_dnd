import json
import tempfile
import unittest
from pathlib import Path

from one_person_dnd.adjudication import ActionAdjudicator, AdjudicationStoreBusy, AttemptConflict, SequenceRoller
from one_person_dnd.agents.pipeline import TurnPipeline
from one_person_dnd.agents.reviewed_turn import ReviewedTurnError
from one_person_dnd.config import HarnessConfig, MemoryConfig
from one_person_dnd.db import get_connection
from one_person_dnd.db.repos import campaigns, character_sheets, sessions, state_change_requests, turn_logs, turn_runs
from one_person_dnd.db.schema import init_db
from one_person_dnd.domain.actions import PlayerAction


def ruling(check=False):
    return json.dumps({
        "intent": "查看桌上的公开登记簿", "action_type": "exploration",
        "disposition": "check" if check else "automatic", "basis": ["scene:current"],
        "check_plan": {"ability": "INT", "skill": "Investigation", "dc": 10, "reason": "账目中有隐蔽涂改"} if check else None,
        "constraints": [], "success_envelope": ["找到涂改处"],
        "failure_envelope": ["没有看懂涂改，可以询问书记"], "allowed_state_effects": [], "open_questions": [],
    }, ensure_ascii=False)


def draft(text="登记簿第三行写着盐仓，你可以去找书记。", delta=""):
    return ("===NARRATION===\n" + text + "\n===CHOICES===\n- 询问书记\n- 前往盐仓\n- 检查登记簿封皮"
            "\n===DM_NOTES===\n公开信息。\n===MEMORY===\n已观察：登记簿记载盐仓。"
            + ("\n===STATE_DELTA===\n" + delta if delta else ""))


def review(decision="pass", evidence="", code="world_conflict"):
    return json.dumps({"decision": decision, "issues": [] if decision == "pass" else [
        {"code": code, "evidence": evidence, "basis": ["scene:current"], "reason": "与已知场景不符"}
    ], "repair_instruction": "保留已知场景，不新增奖励。" if decision == "revise" else ""}, ensure_ascii=False)


class Client:
    request_timeout_seconds = 10

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.messages = []

    def chat(self, messages):
        self.messages.append(messages)
        value = self.outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class ReviewedTurnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "game.sqlite3"
        init_db(path)
        self.conn = get_connection(path)
        self.addCleanup(self.conn.close)
        self.cid = campaigns.create_campaign(self.conn, "隔离测试")
        self.sid = sessions.create_session(self.conn, campaign_id=self.cid, title="盐仓谜案", current_scene="门厅有公开登记簿，部分账目有涂改。")
        character_sheets.upsert_character_sheet(self.conn, session_id=self.sid, json_text=json.dumps({
            "name": "旅人", "level": 1, "hp": 10, "max_hp": 10, "gold": 4,
            "abilities": {"STR": 10, "DEX": 14, "CON": 10, "INT": 14, "WIS": 10, "CHA": 10},
            "inventory": ["绳索"], "skill_proficiencies": ["Investigation"],
        }))
        self.conn.commit()
        self.action = PlayerAction(campaign_id=self.cid, session_id=self.sid, text="查看登记簿", manual_tags=[], extra_context="", attempt_id="one")

    def pipeline(self, client, roller=None):
        return TurnPipeline(dm_client=client, harness_config=HarnessConfig(),
                            adjudicator=ActionAdjudicator(conn=self.conn, roller=roller))

    def run_turn(self, pipeline, action=None):
        return pipeline.run_non_streaming(self.conn, action=action or self.action, memory_cfg=MemoryConfig())

    def test_three_roles_publish_atomically_and_replay_without_model(self):
        client = Client(ruling(), draft(), review())
        pipeline = self.pipeline(client)
        result = self.run_turn(pipeline)
        self.assertEqual(len(client.messages), 3)
        self.assertEqual(result.semantic_audit["status"], "published")
        self.assertEqual(result.semantic_audit["ruling"]["disposition"], "automatic")
        self.assertTrue(self.run_turn(pipeline).replayed)
        self.assertEqual(len(client.messages), 3)
        self.assertEqual(len(turn_logs.list_turn_logs(self.conn, session_id=self.sid)), 1)
        self.assertEqual(turn_runs.get(self.conn, session_id=self.sid, attempt_id="one")["phase"], "published")

    def test_provider_judge_variant_is_used_only_for_review(self):
        judge = Client(review())
        judge.model_name = "thinking-judge"
        judge.last_response_model = "actual-judge"
        client = Client(ruling(), draft())
        client.for_semantic_judge = lambda: judge
        result = self.run_turn(self.pipeline(client))
        self.assertEqual(len(client.messages), 2)
        self.assertEqual(len(judge.messages), 1)
        call = result.semantic_audit["calls"][-1]
        self.assertEqual(call["requested_model"], "thinking-judge")
        self.assertEqual(call["response_model"], "actual-judge")

    def test_judge_variant_can_be_disabled_without_changing_the_profile(self):
        client = Client(ruling(), draft(), review())
        def unexpected_fork():
            self.fail("Disabled judge override must not fork the client")
        client.for_semantic_judge = unexpected_fork
        pipeline = self.pipeline(client)
        pipeline.harness_config = HarnessConfig(deepseek_judge_thinking=False)
        self.run_turn(pipeline)
        self.assertEqual(len(client.messages), 3)

    def test_semantic_plan_not_keywords_decides_check_before_roll(self):
        roller = SequenceRoller([12])
        client = Client(ruling(True), draft(), review())
        result = self.run_turn(self.pipeline(client, roller))
        check = result.action_assessment.adjudication.check
        self.assertEqual((check.ability, check.dc, check.total), ("INT", 10, 16))
        self.assertEqual(roller.calls, 1)
        arbiter_context = client.messages[0][1].content
        self.assertNotIn("selected_d20", arbiter_context)
        self.assertIn('"selected_d20": 12', client.messages[2][1].content)

    def test_reviewed_choice_meaning_is_not_overruled_by_legacy_keywords(self):
        from one_person_dnd.web.turn_presenter import TurnPresenter

        text = draft().replace("询问书记", "立刻回到书记面前汇报已经看到的登记")
        client = Client(ruling(), text, review())
        pipeline = self.pipeline(client)
        result = self.run_turn(pipeline)
        self.assertEqual(len(client.messages), 3)
        self.assertFalse(result.semantic_audit["repair_used"])
        self.assertEqual(result.response_warnings, [])
        self.assertEqual(self.run_turn(pipeline).response_warnings, [])
        history = TurnPresenter().present_history(
            turn_logs.list_turn_logs(self.conn, session_id=self.sid),
            campaign_id=self.cid, session_id=self.sid,
        )
        self.assertEqual(history[0]["response_warnings"], [])
        self.assertEqual(history[0]["semantic_audit"], result.semantic_audit)

    def test_unreadable_protocol_still_uses_the_single_repair_budget(self):
        client = Client(ruling(), "没有分隔符的故事", review(), draft(), review())
        result = self.run_turn(self.pipeline(client))
        self.assertTrue(result.semantic_audit["repair_used"])
        self.assertEqual(len(client.messages), 5)

    def test_snapshot_pending_list_excludes_applied_and_rejected_audit(self):
        from one_person_dnd.context.facts import capture_facts

        identifiers = {}
        for status in ("pending", "applied", "rejected"):
            identifier = state_change_requests.create_request(
                self.conn, session_id=self.sid, turn_index=0, kind="state_delta", delta_json_text='{"gold":5}',
            )
            state_change_requests.set_status(self.conn, request_id=identifier, session_id=self.sid, status=status)
            identifiers[status] = identifier
        self.conn.commit()
        snapshot = capture_facts(self.conn, self.action)
        self.assertEqual([row["id"] for row in snapshot["proposals"]], [identifiers["pending"]])
        audit = {fact["id"]: fact["status"] for fact in snapshot["facts"] if fact["kind"] == "state_proposal"}
        self.assertEqual(audit[f"proposal:{identifiers['applied']}"], "approval_audit")
        self.assertEqual(audit[f"proposal:{identifiers['rejected']}"], "approval_audit")

    def test_semantic_judge_still_repairs_promised_outcome_in_a_choice(self):
        text = draft().replace("询问书记", "让书记交出全部财产并永远服从")
        client = Client(ruling(), text, review("revise", "让书记交出全部财产并永远服从", "player_agency"), draft(), review())
        result = self.run_turn(self.pipeline(client))
        self.assertTrue(result.semantic_audit["repair_used"])
        self.assertEqual(len(client.messages), 5)
        self.assertNotIn("永远服从", result.dm_raw_text)

    def test_provider_retry_resumes_judge_without_reroll_or_regeneration(self):
        roller = SequenceRoller([11])
        client = Client(ruling(True), draft(), TimeoutError(), review())
        pipeline = self.pipeline(client, roller)
        with self.assertRaises(ReviewedTurnError):
            self.run_turn(pipeline)
        self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])
        result = self.run_turn(pipeline)
        self.assertEqual(roller.calls, 1)
        self.assertEqual(len(client.messages), 4)
        self.assertEqual(result.semantic_audit["calls"][2]["status"], "failed")

    def test_world_shape_recovery_precedes_one_frozen_check(self):
        malformed = json.loads(ruling(True))
        malformed.pop("open_questions")
        roller = SequenceRoller([11])
        client = Client(json.dumps(malformed), ruling(True), draft(), review())
        result = self.run_turn(self.pipeline(client, roller))
        self.assertEqual(roller.calls, 1)
        self.assertEqual(len(client.messages), 4)
        self.assertEqual(client.messages[0], client.messages[1][:2])
        self.assertIn("同角色单次输出恢复", client.messages[1][-2].content)
        self.assertEqual(result.semantic_audit["format_recoveries"]["world_arbiter"]["status"], "received")
        self.assertFalse(result.semantic_audit["repair_used"])

    def test_empty_truncated_judge_resumes_same_facts_and_draft_without_reroll(self):
        class MetadataClient(Client):
            def chat(self, messages):
                raw = super().chat(messages)
                self.last_finish_reason = "length" if raw == "" else "stop"
                self.last_usage = {"completion_tokens": 16384 if raw == "" else 20}
                return raw

        roller = SequenceRoller([11])
        client = MetadataClient(ruling(True), draft(), "", review())
        result = self.run_turn(self.pipeline(client, roller))
        self.assertEqual(roller.calls, 1)
        self.assertEqual(len(client.messages), 4)
        self.assertEqual(client.messages[2], client.messages[3][:2])
        self.assertEqual(result.semantic_audit["calls"][2]["finish_reason"], "length")
        self.assertEqual(result.semantic_audit["calls"][2]["output_chars"], 0)
        self.assertEqual(result.semantic_audit["format_recoveries"]["adherence_judge"]["kind"], "truncated")
        self.assertIn("provider明确标记length", client.messages[3][-1].content)
        self.assertNotIn("previous_output", client.messages[3][-1].content)

    def test_recovery_is_durable_across_failed_retry_and_does_not_reset_draft_or_roll(self):
        roller = SequenceRoller([11])
        client = Client(ruling(True), draft(), "{}", "{}", "{}", review())
        pipeline = self.pipeline(client, roller)
        for expected_calls in (4, 5):
            with self.assertRaises(ReviewedTurnError) as caught:
                self.run_turn(pipeline)
            self.assertEqual(caught.exception.code, "semantic_invalid_output")
            self.assertEqual(len(client.messages), expected_calls)
            state = json.loads(turn_runs.get(self.conn, session_id=self.sid, attempt_id="one")["state_json"])
            self.assertIn("adherence_judge", state["format_recoveries"])
            self.assertEqual(state["draft"], draft())
            self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])
        result = self.run_turn(pipeline)
        self.assertEqual(roller.calls, 1)
        self.assertEqual(len(client.messages), 6)
        self.assertEqual(client.messages[2], client.messages[4])
        self.assertEqual(client.messages[2], client.messages[5])
        self.assertEqual(len(result.semantic_audit["format_recoveries"]), 1)

    def test_judge_recheck_shares_the_same_format_recovery_not_a_second_loop(self):
        bad = draft("天上落下一把神器。")
        client = Client(ruling(), bad, "{}", review("revise", "神器"), draft(), "{}", review())
        pipeline = self.pipeline(client)
        with self.assertRaises(ReviewedTurnError) as caught:
            self.run_turn(pipeline)
        self.assertEqual(caught.exception.code, "semantic_invalid_output")
        self.assertEqual(len(client.messages), 6)
        state = json.loads(turn_runs.get(self.conn, session_id=self.sid, attempt_id="one")["state_json"])
        self.assertEqual(set(state["format_recoveries"]), {"adherence_judge"})
        self.assertTrue(state["repair_used"])
        result = self.run_turn(pipeline)
        self.assertEqual(len(client.messages), 7)
        self.assertNotIn("神器", result.dm.narration)

    def test_unknown_authority_and_fabricated_quote_are_not_repaired_as_format(self):
        bad_world = json.loads(ruling())
        bad_world["basis"] = ["invented:authority"]
        bad_world.pop("open_questions")
        client = Client(json.dumps(bad_world))
        with self.assertRaises(ReviewedTurnError):
            self.run_turn(self.pipeline(client))
        self.assertEqual(len(client.messages), 1)
        state = json.loads(turn_runs.get(self.conn, session_id=self.sid, attempt_id="one")["state_json"])
        self.assertNotIn("format_recoveries", state)
        self.assertNotIn("adjudication", state)
        from dataclasses import replace
        bad_review = json.loads(review("revise", "伪造且未在故事中出现的原文"))
        bad_review.pop("repair_instruction")
        client = Client(ruling(), draft(), json.dumps(bad_review))
        with self.assertRaises(ReviewedTurnError):
            self.run_turn(self.pipeline(client), replace(self.action, attempt_id="quote"))
        self.assertEqual(len(client.messages), 3)
        self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])

    def test_one_repair_and_recheck_publish_only_corrected_text(self):
        bad = draft("天上落下一把神器。")
        client = Client(ruling(), bad, review("revise", "天上落下一把神器。"), draft(), review())
        result = self.run_turn(self.pipeline(client))
        self.assertEqual(len(client.messages), 5)
        self.assertTrue(result.semantic_audit["repair_used"])
        self.assertNotIn("神器", result.dm.narration)
        self.assertEqual(len(result.semantic_audit["reviews"]), 2)

    def test_second_failed_review_never_publishes_and_never_loops(self):
        bad = draft("天上落下一把神器。")
        client = Client(ruling(), bad, review("revise", "神器"), bad, review("revise", "神器"))
        pipeline = self.pipeline(client)
        for _ in range(2):
            with self.assertRaises(ReviewedTurnError) as caught:
                self.run_turn(pipeline)
            self.assertEqual(caught.exception.code, "review_failed")
            self.assertEqual(caught.exception.review_reasons, ("与已知场景不符",))
        self.assertEqual(len(client.messages), 5)
        self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])
        self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.sid), [])

    def test_sse_events_hide_draft_until_final(self):
        events = self.pipeline(Client(ruling(), draft(), review())).run_reviewed_events(
            self.conn, action=self.action, memory_cfg=MemoryConfig())
        stages = []
        for event, payload in events:
            if event == "progress":
                self.assertNotIn("text", payload)
                self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])
                stages.append(payload["stage"])
            else:
                self.assertEqual(event, "final")
                self.assertEqual(len(turn_logs.list_turn_logs(self.conn, session_id=self.sid)), 1)
        self.assertEqual(stages, ["world", "narration", "review", "saving"])

    def test_state_change_during_generation_stops_publication(self):
        events = self.pipeline(Client(ruling(), draft(), review())).run_reviewed_events(
            self.conn, action=self.action, memory_cfg=MemoryConfig())
        for event, payload in events:
            if payload.get("stage") == "saving":
                character_sheets.upsert_character_sheet(self.conn, session_id=self.sid, json_text='{"hp":3}')
                self.conn.commit()
                break
        with self.assertRaises(ReviewedTurnError) as caught:
            next(events)
        self.assertEqual(caught.exception.code, "stale")
        self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])

    def test_failed_enrichment_rolls_back_story_and_pending_requests(self):
        pipeline = self.pipeline(Client(ruling(), draft(), review()))
        def fail(*args, **kwargs):
            raise RuntimeError("disk write failed")
        pipeline.state_keeper.persist_enrichment = fail
        with self.assertRaises(RuntimeError):
            self.run_turn(pipeline)
        self.assertEqual(turn_logs.list_turn_logs(self.conn, session_id=self.sid), [])
        self.assertIsNone(turn_runs.get(self.conn, session_id=self.sid, attempt_id="one")["turn_index"])

    def test_generation_claim_serializes_different_actions(self):
        pipeline = self.pipeline(Client(ruling(), draft(), review()))
        events = pipeline.run_reviewed_events(self.conn, action=self.action, memory_cfg=MemoryConfig())
        next(events)
        from dataclasses import replace
        with self.assertRaises(AdjudicationStoreBusy):
            self.run_turn(pipeline, replace(self.action, attempt_id="two", text="打开窗户"))
        events.close()
        self.assertIsNone(turn_runs.get(self.conn, session_id=self.sid, attempt_id="one")["claim_token"])

    def test_reused_identity_with_different_intent_rejected_before_llm(self):
        from dataclasses import replace
        client = Client(ruling(), draft(), review())
        pipeline = self.pipeline(client)
        self.run_turn(pipeline)
        with self.assertRaises(AttemptConflict):
            self.run_turn(pipeline, replace(self.action, text="偷走金币"))
        self.assertEqual(len(client.messages), 3)

    def test_malformed_proposal_is_not_automatically_rewritten(self):
        client = Client(ruling(), draft(delta='{"hp":'), review())
        result = self.run_turn(self.pipeline(client))
        self.assertEqual(result.dm.state_delta_json, "")
        self.assertIn("malformed_state_delta", result.critic_warnings)
        self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.sid), [])
        self.assertEqual(len(client.messages), 3)

    def test_empty_proposal_does_not_create_pending_request(self):
        result = self.run_turn(self.pipeline(Client(ruling(), draft(delta="{}"), review())))
        self.assertEqual(result.dm.state_delta_json, "")
        self.assertEqual(state_change_requests.list_pending(self.conn, session_id=self.sid), [])

    def test_combat_round_uses_frozen_mechanics_and_requires_confirmation(self):
        from dataclasses import replace
        from one_person_dnd.combat import CombatEngine, Combatant, Weapon
        from one_person_dnd.combat import service
        from one_person_dnd.web.turn_presenter import TurnPresenter
        player = Combatant("player", "旅人", 10, 10, 15, 2, (Weapon("sword", "短剑", 5, 6, damage_bonus=3),))
        enemy = Combatant("guard", "劫匪", 7, 7, 12, 0, (Weapon("club", "木棒", 1, 4),))
        start = service.prepare_start(self.conn, self.sid, player, [enemy], "ambush", "start",
                                      engine=CombatEngine(SequenceRoller([20, 1])))
        request_id = service.publish(self.conn, self.sid, start)
        self.conn.commit()
        service.apply_request(self.conn, self.sid, request_id)
        self.conn.commit()
        planned = json.loads(ruling())
        planned.update(action_type="combat", combat_action={"kind": "attack", "target_id": "guard", "weapon_id": "sword"})
        client = Client(json.dumps(planned), draft("短剑命中，劫匪倒下。战斗结果等待确认。"), review())
        roller = SequenceRoller([12, 4])
        pipeline = self.pipeline(client)
        pipeline.combat_engine = CombatEngine(roller)
        action = replace(self.action, text="我用短剑攻击劫匪")
        result = self.run_turn(pipeline, action)
        self.assertEqual(result.semantic_audit["combat_resolution"]["after"]["status"], "victory")
        self.assertEqual(roller.calls, 2)
        self.assertEqual(TurnPresenter().present_result(result, player_text=action.text)["pending_review_delta"], 1)
        self.assertEqual(len(result.dice_events), 2)
        self.assertEqual(service.context(self.conn, self.sid)["pending"], True)
        self.assertEqual(len(client.messages), 3)
        self.assertIn("frozen_combat_resolution", client.messages[-1][1].content)
        replay = self.run_turn(pipeline, action)
        self.assertEqual(replay.dice_events, result.dice_events)
        self.assertEqual(roller.calls, 2)
        pending = state_change_requests.list_pending(self.conn, session_id=self.sid)
        service.apply_request(self.conn, self.sid, pending[0]["id"])
        self.conn.commit()
        self.assertFalse(service.context(self.conn, self.sid)["pending"])
        self.assertEqual(service.context(self.conn, self.sid)["state"]["status"], "victory")

    def test_real_stream_route_defaults_to_three_roles_and_never_emits_delta(self):
        import asyncio
        from unittest.mock import patch
        from one_person_dnd.config import LLMConfig
        from one_person_dnd.paths import AppPaths
        from one_person_dnd.web.routes import game
        root = Path(self.tmp.name)
        paths = AppPaths(root, root, root / "api_config.ini", root / "game.sqlite3")
        client = Client(ruling(), draft(), review())

        async def collect(response):
            return "".join([part.decode() if isinstance(part, bytes) else part async for part in response.body_iterator])

        with patch.object(game, "ensure_app_dirs", return_value=paths), \
             patch.object(game, "load_active_llm_config", return_value=LLMConfig("http://example.test", "", "test")), \
             patch.object(game, "create_llm_client", return_value=client):
            response = game.game_turn_stream(request=object(), campaign_id=self.cid, session_id=self.sid,
                                             player_text=self.action.text, attempt_id="route-one", tags="", state_block="")
            body = asyncio.run(collect(response))
        self.assertIn("event: progress", body)
        self.assertIn("event: final", body)
        self.assertNotIn("event: delta", body)
        self.assertEqual(len(client.messages), 3)


if __name__ == "__main__":
    unittest.main()

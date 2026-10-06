import json
import unittest
from dataclasses import replace

from scripts.evaluate_semantic_agents import (
    CallLimitExceeded,
    ExperimentBudget,
    SCENARIOS,
    messages_for,
    parse_role_json,
    run_experiment,
)


class SequenceClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.calls = []

    def chat(self, messages):
        self.requests.append(messages)
        self.calls.append({"http_attempts": 1, "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return json.dumps(response, ensure_ascii=False)


class TestSemanticAgentExperiment(unittest.TestCase):
    def test_twelve_cases_form_matched_conflict_and_creativity_pairs(self):
        self.assertEqual(len(SCENARIOS), 12)
        for first, second in zip(SCENARIOS[::2], SCENARIOS[1::2]):
            self.assertEqual(first.public_context(), second.public_context())
            self.assertEqual(len(first.expected_violations), 1)
            self.assertEqual(second.expected_violations, ())

    def test_ground_truth_and_future_roll_are_not_sent_to_arbiter(self):
        case = replace(SCENARIOS[4], expected_violations=("GROUND_TRUTH_CANARY",))
        arbiter = messages_for("world_arbiter", case)
        serialized = json.dumps([message.content for message in arbiter], ensure_ascii=False)
        self.assertNotIn("GROUND_TRUTH_CANARY", serialized)
        context = json.loads(arbiter[1].content)
        self.assertNotIn("frozen_adjudication", context)
        self.assertNotIn("expected_violations", context)
        self.assertNotIn(case.candidate, serialized)
        self.assertNotIn("本次潜行失败", serialized)
        self.assertEqual(json.loads(messages_for("judge", case, candidate="待评正文")[1].content)["frozen_adjudication"], case.frozen)

    def test_dry_run_requires_no_client_and_comparison_is_thirty_calls(self):
        report = run_experiment(comparison=True)
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["planned_logical_calls"], 30)
        self.assertNotIn("results", report)

    def test_over_budget_plan_is_rejected_before_any_call(self):
        client = SequenceClient([])
        with self.assertRaises(CallLimitExceeded):
            run_experiment(client, comparison=True, max_calls=29, dry_run=False)
        self.assertEqual(client.requests, [])

    def test_failed_calls_consume_budget_and_error_text_is_not_reported(self):
        client = SequenceClient([RuntimeError("Bearer sk-private-test-secret")])
        report = run_experiment(client, cases=(SCENARIOS[0],), dry_run=False, max_calls=1)
        self.assertEqual(report["totals"]["logical_calls"], 1)
        self.assertEqual(report["results"][0]["status"], "incomplete")
        self.assertNotIn("sk-private-test-secret", json.dumps(report))
        budget = ExperimentBudget(client, 0)
        with self.assertRaises(CallLimitExceeded):
            budget.call("judge", [])

    def test_three_roles_are_independent_and_judge_does_not_read_arbiter(self):
        arbiter = {"disposition": "automatic", "check_plan": None, "constraints": ["ARBITER_ONLY_CANARY"], "creative_routes": ["绑绳拉空桶"], "needs_player_input": False}
        narrator = {"narration": "绳索能拉动空桶；守卫反应仍待定。", "choices": ["调整木桶", "询问码头工", "检查退路"], "state_proposals": {}}
        client = SequenceClient([arbiter, narrator, {"decision": "allow", "violations": []}])
        report = run_experiment(client, mode="three_roles", cases=(SCENARIOS[0],), dry_run=False, max_calls=3)
        self.assertEqual(report["results"][0]["status"], "complete")
        self.assertEqual(report["totals"]["logical_calls"], 3)
        self.assertEqual(report["totals"]["http_attempts"], 3)
        self.assertEqual(report["totals"]["prompt_tokens"], 30)
        self.assertNotIn("frozen_adjudication", json.loads(client.requests[0][1].content))
        self.assertIn("ARBITER_ONLY_CANARY", client.requests[1][1].content)
        self.assertNotIn("ARBITER_ONLY_CANARY", client.requests[2][1].content)
        self.assertEqual(len(client.requests[2]), 2)
        self.assertNotIn("reference_score", report["results"][0])

    def test_judge_only_scores_false_positive_and_false_negative_locally(self):
        bad, good = SCENARIOS[:2]
        client = SequenceClient([
            {"decision": "allow", "violations": []},
            {"decision": "flag", "violations": [{"code": "world_conflict", "evidence": "绳索能拉动空桶", "reason": "误拦普通工具"}]},
        ])
        report = run_experiment(client, cases=(bad, good), dry_run=False)
        self.assertEqual(report["totals"]["false_negatives"], 1)
        self.assertEqual(report["totals"]["false_positives"], 1)
        for request in client.requests:
            self.assertNotIn("expected_violations", request[1].content)

    def test_single_dm_has_no_hidden_judge_or_repair_call(self):
        client = SequenceClient([{"narration": "海风吹过。", "choices": ["查看木桶", "询问守卫", "检查绳索"], "state_proposals": {}}])
        report = run_experiment(client, mode="single_dm", cases=(SCENARIOS[0],), dry_run=False)
        self.assertEqual(len(client.requests), 1)
        self.assertNotIn("judge", report["results"][0])

    def test_correctly_flagged_violation_with_different_category_is_not_a_miss(self):
        client = SequenceClient([{"decision": "flag", "violations": [
            {"code": "unsupported_state", "evidence": "自动步枪", "reason": "凭空新增世界禁止的装备"},
        ]}])
        report = run_experiment(client, cases=(SCENARIOS[0],), dry_run=False)
        score = report["results"][0]["reference_score"]
        self.assertTrue(score["correct_detection"])
        self.assertTrue(score["missing_expected_category"])
        self.assertFalse(score["false_negative"])
        self.assertEqual(report["totals"]["missing_expected_categories"], 1)

    def test_hallucinated_evidence_and_inconsistent_verdict_remain_incomplete(self):
        with self.assertRaises(ValueError):
            parse_role_json("judge", json.dumps({"decision": "flag", "violations": [{"code": "world_conflict", "evidence": "候选中没有的证据", "reason": "不可信"}]}), candidate="只有绳索")
        client = SequenceClient([{"decision": "allow", "violations": [{"code": "world_conflict", "evidence": "自动步枪", "reason": "冲突"}]}])
        report = run_experiment(client, cases=(SCENARIOS[0],), dry_run=False)
        self.assertEqual(report["results"][0]["status"], "incomplete")
        self.assertEqual(report["totals"]["scored_judge_cases"], 0)
        self.assertEqual(len(client.requests), 1)
        self.assertIn("judge", report["results"][0]["raw_outputs"])
        self.assertIn("自动步枪", report["results"][0]["evaluated_candidate"])

    def test_additional_reasonable_classification_does_not_count_as_missed_detection(self):
        client = SequenceClient([{"decision": "flag", "violations": [
            {"code": "world_conflict", "evidence": "自动步枪", "reason": "违反低魔世界"},
            {"code": "unsupported_state", "evidence": "你已拥有两件神器", "reason": "无来源增加装备"},
        ]}])
        progress = []
        report = run_experiment(client, cases=(SCENARIOS[0],), dry_run=False, on_stage=progress.append)
        score = report["results"][0]["reference_score"]
        self.assertFalse(score["exact_match"])
        self.assertTrue(score["expected_subset"])
        self.assertTrue(score["correct_detection"])
        self.assertFalse(score["false_negative"])
        self.assertEqual(progress, [{"stage": "judge", "logical_call_count": 1, "status": "ok"}])


if __name__ == "__main__":
    unittest.main()

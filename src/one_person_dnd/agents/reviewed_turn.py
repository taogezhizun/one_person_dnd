from __future__ import annotations

import json
import math
import sqlite3
import time
import uuid
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any

from one_person_dnd.adjudication import (
    ActionAdjudicator, AdjudicationPlan, AdjudicationRecord, AdjudicationRequest,
    AdjudicationStoreBusy, AttemptConflict, InvalidAdjudicationInput,
)
from one_person_dnd.agents.semantic import AdherenceJudgeAgent, PROMPT_VERSION, SemanticAgentError, SemanticReview, WorldArbiterAgent, WorldRuling, with_narrator_output_contract
from one_person_dnd.agents.proposal_guard import suppress_guarded_proposals
from one_person_dnd.config import HarnessConfig, MemoryConfig
from one_person_dnd.combat import CombatAction, CombatError, CombatTransition
from one_person_dnd.combat import service as combat_service
from one_person_dnd.context.facts import authoritative_state, capture_facts, stable_hash
from one_person_dnd.context.selection import select_recent_turn_messages
from one_person_dnd.db.repos import adjudication_records, turn_logs, turn_runs
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.engine.orchestrator import TurnResult
from one_person_dnd.engine.parser import parse_dm_text
from one_person_dnd.llm import ChatMessage, LLMClient

if TYPE_CHECKING:
    from one_person_dnd.agents.pipeline import TurnPipeline


class ReviewedTurnError(RuntimeError):
    def __init__(self, code: str, *, review_reasons: tuple[str, ...] = ()) -> None:
        self.code = code
        self.review_reasons = review_reasons
        super().__init__(code)


class _BudgetClient:
    def __init__(
        self,
        client: LLMClient,
        state: dict,
        save,
        deadline: float,
        *,
        judge_client: LLMClient | None = None,
    ) -> None:
        self.client, self.state, self.save, self.deadline = client, state, save, deadline
        self.judge_client = judge_client or client
        self.role = ""

    def chat(self, messages: list[ChatMessage]) -> str:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise SemanticAgentError("deadline", role=self.role)
        calls = self.state.setdefault("calls", [])
        # Successful phases are bounded by the workflow; failed transports also
        # consume a durable budget across browser retries.
        if len(calls) >= 10:
            raise SemanticAgentError("call_budget", role=self.role)
        client = self.judge_client if self.role in {"adherence_judge", "adherence_recheck"} else self.client
        item = {"role": self.role, "status": "started"}
        model = getattr(client, "model_name", None)
        if isinstance(model, str) and model:
            item["requested_model"] = model[:200]
        calls.append(item)
        self.save()
        started = time.monotonic()
        try:
            if hasattr(client, "chat_bounded"):
                raw = client.chat_bounded(messages, timeout_seconds=remaining)
            else:
                raw = client.chat(messages)
            item["status"] = "received"
            item["output_chars"] = len(raw) if isinstance(raw, str) else 0
            if getattr(client, "last_finish_reason", None) == "length" and self.role in {
                "world_arbiter", "adherence_judge", "adherence_recheck",
            }:
                raise SemanticAgentError("semantic_invalid_output", role=self.role,
                                         raw_output=raw if isinstance(raw, str) else "",
                                         format_recoverable=True, output_kind="truncated")
            return raw
        except SemanticAgentError:
            item["status"] = "failed"
            raise
        except Exception:
            item["status"] = "failed"
            if getattr(client, "last_finish_reason", None) == "length" and self.role in {
                "world_arbiter", "adherence_judge", "adherence_recheck",
            }:
                raise SemanticAgentError("semantic_invalid_output", role=self.role,
                                         format_recoverable=True, output_kind="truncated") from None
            raise
        finally:
            item["usage"] = dict(getattr(client, "last_usage", {}) or {})
            actual = getattr(client, "last_response_model", None)
            if isinstance(actual, str) and actual:
                item["response_model"] = actual[:200]
            finish = getattr(client, "last_finish_reason", None)
            if isinstance(finish, str) and finish in {"stop", "length", "content_filter", "tool_calls", "insufficient_system_resource", "aborted"}:
                item["finish_reason"] = finish
            item["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            self.save()


class _FormatRecoveryClient:
    def __init__(self, budget: _BudgetClient, error: SemanticAgentError) -> None:
        self.budget, self.error = budget, error

    def chat(self, messages: list[ChatMessage]) -> str:
        instruction = (
            "【同角色单次输出恢复】继续执行原system职责，只依据同一份原始事实和玩家意图输出完整JSON对象。"
            "这是输出格式/截断恢复，不表示上一输出语义正确，也不要求改成pass或允许行动。"
            "不得增加来源、杜撰引用、修改冻结事实/骰点/DC/旁白。只纠正缺失字段、JSON语法或字段类型；"
            "use_potion是true/false而非物品名称。不要输出markdown或JSON以外的内容。"
        )
        if self.error.output_kind == "truncated":
            instruction += "上次输出被provider明确标记length；重新给出简洁完整对象，不续写半截JSON。"
            additional = [ChatMessage("system", instruction)]
        else:
            additional = [ChatMessage("system", instruction), ChatMessage("user", json.dumps({
                "previous_output_untrusted": self.error.raw_output,
                "shape_error": self.error.format_error,
            }, ensure_ascii=False))]
        return self.budget.chat(messages + additional)


class ReviewedTurnRunner:
    """World ruling -> frozen mechanics -> narration -> independent review.

    Unreviewed drafts live only in turn_runs. Publication, pending changes and
    memory share one transaction, before the browser receives any narration.
    """

    def __init__(self, pipeline: TurnPipeline) -> None:
        self.pipeline = pipeline
        self.config = pipeline.harness_config or HarnessConfig()

    @staticmethod
    def _run_semantic(agent_type, budget, state, save, **kwargs):
        try:
            return agent_type(budget).run(**kwargs)
        except SemanticAgentError as exc:
            if exc.code != "semantic_invalid_output" or not exc.format_recoverable:
                raise
            role = "world_arbiter" if agent_type is WorldArbiterAgent else "adherence_judge"
            recoveries = state.setdefault("format_recoveries", {})
            if role in recoveries:
                raise
            # Spend the role's recovery before HTTP; technical retries cannot
            # grant a fresh correction cycle or reset the durable call cap.
            recoveries[role] = {"status": "started", "kind": exc.output_kind,
                                "after_call": len(state.get("calls", []))}
            if exc.raw_output:
                state.setdefault("invalid_outputs", []).append({"role": budget.role, "raw": exc.raw_output,
                                                                "kind": exc.output_kind})
            save()
            result = agent_type(_FormatRecoveryClient(budget, exc)).run(**kwargs)
            recoveries[role]["status"] = "received"
            save()
            return result

    def run(self, conn: sqlite3.Connection, *, action: PlayerAction, memory_cfg: MemoryConfig,
            state_block: str = "", cheat_prompt: str = ""):
        if not action.text.strip() or len(action.text) > 20000:
            raise InvalidAdjudicationInput("invalid player action")
        action = replace(action, attempt_id=action.attempt_id.strip() or uuid.uuid4().hex)
        if len(action.attempt_id) > 128:
            raise InvalidAdjudicationInput("invalid attempt identity")
        key = {"session_id": action.session_id, "attempt_id": action.attempt_id}
        fingerprint = stable_hash({"action": asdict(action), "state_block": state_block, "cheat_prompt": cheat_prompt})
        run = turn_runs.get(conn, **key)
        if run and run["fingerprint"] != fingerprint:
            raise AttemptConflict("attempt identity already belongs to another action")
        existing = turn_logs.get_by_attempt(conn, **key)
        if existing:
            adjudicator = self.pipeline.adjudicator or ActionAdjudicator(conn=conn)
            record = adjudicator.adjudicate(AdjudicationRequest(action.attempt_id, action))
            yield "final", self.pipeline._completed_result(existing, record.to_action_assessment())
            return
        if run is None:
            snapshot = capture_facts(conn, action, cheat_prompt=cheat_prompt, history_limit=memory_cfg.history_turns_for_prompt)
            run = turn_runs.reserve(conn, **key, fingerprint=fingerprint, snapshot=snapshot)
            conn.commit()
            if run["fingerprint"] != fingerprint:
                raise AttemptConflict("attempt identity already belongs to another action")
        token = uuid.uuid4().hex
        lease = max(300, math.ceil(self.config.turn_timeout_seconds + 180))
        if not turn_runs.claim(conn, **key, token=token, lease=lease):
            turn_runs.discard_unstarted(conn, **key, fingerprint=fingerprint)
            conn.commit()
            raise AdjudicationStoreBusy("another turn is still running")
        # The previous owner may checkpoint and release between our initial
        # read and claim. Load its latest phases/budget under the claim's write
        # transaction, never overwrite them with the pre-claim cache.
        try:
            run = turn_runs.get(conn, **key)
            if run is None or run["fingerprint"] != fingerprint:
                raise AttemptConflict("attempt identity already belongs to another action")
            snapshot = json.loads(run["snapshot_json"])
            state = json.loads(run["state_json"])
            phase = run["phase"]
        except Exception:
            conn.rollback()
            raise
        conn.commit()

        def save() -> None:
            turn_runs.checkpoint(conn, **key, token=token, phase=phase, state=state, lease=lease)
            conn.commit()

        def current() -> None:
            if stable_hash(authoritative_state(conn, action)) != snapshot["version"]:
                raise ReviewedTurnError("stale")

        try:
            judge_client = self.pipeline.dm_client
            if self.config.deepseek_judge_thinking and hasattr(judge_client, "for_semantic_judge"):
                judge_client = judge_client.for_semantic_judge()
            budget = _BudgetClient(self.pipeline.dm_client, state, save,
                                   time.monotonic() + self.config.turn_timeout_seconds, judge_client=judge_client)
            current()
            if "ruling" not in state:
                yield "progress", {"stage": "world"}
                budget.role = "world_arbiter"
                ruling = self._run_semantic(WorldArbiterAgent, budget, state, save,
                    facts=snapshot["facts"], player_intent=action.text,
                    extra_context=state_block, pending_proposals=snapshot["proposals"],
                    combat_context=snapshot.get("combat_context", {}),
                )
                state["ruling"] = ruling.to_dict()
                phase = "ruled"
                save()
            ruling = WorldRuling.from_dict(state["ruling"])
            if "adjudication" not in state:
                current()
                plan = ruling.check_plan or {}
                adjudicator = self.pipeline.adjudicator or ActionAdjudicator(conn=conn)
                record = adjudicator.adjudicate(AdjudicationRequest(
                    action.attempt_id, action,
                    AdjudicationPlan(ruling.disposition, ruling.action_type, ruling.intent,
                                     ability=plan.get("ability"), skill=plan.get("skill"),
                                     dc=plan.get("dc"), reason=plan.get("reason", "")),
                ))
                conn.commit()
                state["adjudication"] = record.to_dict()
                phase = "rolled"
                save()
            record = AdjudicationRecord.from_dict(state["adjudication"])
            assessment = record.to_action_assessment()
            combat = None
            if ruling.combat_action is not None:
                if "combat_resolution" not in state:
                    current()
                    combat = combat_service.prepare(conn, action.session_id,
                                                    CombatAction(**ruling.combat_action), action.attempt_id,
                                                    engine=self.pipeline.combat_engine)
                    state["combat_resolution"] = combat.to_dict()
                    save()
                combat = CombatTransition.from_json(json.dumps(state["combat_resolution"]))
            if "messages" not in state:
                pack = self.pipeline.context_curator.run(
                    conn, action=action, assessment=assessment, memory_cfg=memory_cfg,
                    state_block=state_block, cheat_prompt=cheat_prompt,
                )
                messages = self.pipeline.dm.build_messages(
                    pack, player_text=action.text,
                    recent_messages=select_recent_turn_messages(conn, session_id=action.session_id,
                                                                limit=memory_cfg.history_turns_for_prompt),
                )
                messages.insert(2, ChatMessage("system", self._ruling_context(snapshot, ruling)))
                if combat is not None:
                    messages.insert(3, ChatMessage("system",
                        "【冻结战斗结算】以下事件与骰面已经结算。只叙述这些命中、伤害、资源和胜败；"
                        "角色与敌人的新状态待玩家确认，不自行重新掷骰或修改。"
                        "本轮不得输出STATE_DELTA，结算器已经提出角色变化；奖励可在玩家确认战斗后再提议。\n"
                        + json.dumps(state["combat_resolution"], ensure_ascii=False)))
                state["messages"] = [asdict(message) for message in with_narrator_output_contract(messages)]
                state["recalled_world"] = pack.recalled_world
                state["recalled_context"] = pack.recalled_context
                save()
            messages = [ChatMessage(**item) for item in state["messages"]]
            if "draft" not in state:
                yield "progress", {"stage": "narration"}
                budget.role = "narrator"
                state["draft"] = budget.chat(messages)
                phase = "drafted"
                save()

            while True:
                if "review" not in state:
                    yield "progress", {"stage": "review"}
                    budget.role = "adherence_judge" if not state.get("repair_used") else "adherence_recheck"
                    review = self._run_semantic(AdherenceJudgeAgent, budget, state, save,
                        facts=snapshot["facts"], player_intent=action.text, ruling=ruling,
                        adjudication=record.to_dict(), dm_raw=state["draft"],
                        extra_context=state_block, pending_proposals=snapshot["proposals"],
                        combat_resolution=state.get("combat_resolution"),
                    )
                    state["review"] = review.to_dict()
                    state.setdefault("reviews", []).append(review.to_dict())
                    phase = "reviewed"
                    save()
                review = SemanticReview.from_dict(state["review"])
                # Semantic meaning belongs to the independent LLM judge. Legacy
                # keyword heuristics must not veto its contextual decision.
                critic = self.pipeline.critic.run(state["draft"])
                guard = self.pipeline._review_proposals(conn, session_id=action.session_id, dm_raw=state["draft"])
                required_protocol = {"empty_dm_response", "missing_required_protocol_delimiters", "empty_narration"}
                structural = [warning for warning in critic.warnings if warning in required_protocol] + guard["warnings"]
                if combat is not None and parse_dm_text(state["draft"]).state_delta_json.strip():
                    structural.append("combat_state_owned")
                if review.decision == "needs_context":
                    raise ReviewedTurnError("needs_context", review_reasons=tuple(issue["reason"] for issue in review.issues))
                if review.decision == "pass" and not structural:
                    break
                if state.get("repair_used"):
                    raise ReviewedTurnError("review_failed", review_reasons=tuple(issue["reason"] for issue in review.issues))
                yield "progress", {"stage": "repair"}
                # Mark the one repair as started before sending it. Transport
                # failure may retry this same phase, never create a new draft cycle.
                state["repair_started"] = True
                save()
                repair_prompt = self.pipeline._build_playability_repair_prompt(
                    state["draft"], critic_warnings=structural,
                    response_warnings=[], action_assessment=assessment,
                )
                repair_prompt += "\n语义复核的最小修正：\n" + review.repair_instruction
                if "combat_state_owned" in structural:
                    repair_prompt += "\n删除STATE_DELTA：本轮角色变化仅由冻结战斗结算器提出，奖励待确认战斗后处理。"
                if guard["warnings"]:
                    repair_prompt += self.pipeline.proposal_guard.build_repair_instruction(guard["warnings"])
                budget.role = "narrator_repair"
                repaired = budget.chat(messages + [ChatMessage("user", repair_prompt)])
                state["original_draft"] = state["draft"]
                state["draft"] = repaired
                state["repair_used"] = True
                state.pop("review", None)
                phase = "drafted"
                save()

            yield "progress", {"stage": "saving"}
            audit = {
                "version": PROMPT_VERSION, "snapshot_version": snapshot["version"],
                "ruling": ruling.to_dict(), "adjudication": record.to_dict(),
                "reviews": state["reviews"], "calls": state.get("calls", []),
                "repair_used": bool(state.get("repair_used")), "status": "published",
                "format_recoveries": state.get("format_recoveries", {}),
                "combat_resolution": state.get("combat_resolution"),
                "diagnostics": {"critic_warnings": list(critic.warnings) + guard["warnings"],
                                "response_warnings": []},
            }
            dice_events = list(assessment.dice_events)
            if combat is not None:
                for event in combat.events:
                    for roll in event.rolls:
                        dice_events.append({
                            "expr": f"{len(roll.faces)}d{roll.sides}{roll.modifier:+d} ({roll.mode})",
                            "count": len(roll.faces), "sides": roll.sides, "modifier": roll.modifier,
                            "rolls": list(roll.faces), "total": roll.total,
                        })
            conn.execute("BEGIN IMMEDIATE")
            current()
            turn_index = turn_logs.get_next_turn_index(conn, action.session_id)
            dm = suppress_guarded_proposals(parse_dm_text(state["draft"]), guard)
            turn_logs.insert_turn_log(
                conn, session_id=action.session_id, turn_index=turn_index,
                player_text=action.text, dm_text=state["draft"],
                dice_events_json=json.dumps(dice_events, ensure_ascii=False),
                attempt_id=action.attempt_id, adjudication_json=record.to_json(),
                review_guard_json=json.dumps(guard, ensure_ascii=False),
                semantic_audit_json=json.dumps(audit, ensure_ascii=False),
            )
            self.pipeline.state_keeper.persist_enrichment(conn, session_id=action.session_id,
                                                          turn_index=turn_index, dm_struct=dm)
            if combat is not None:
                combat_service.publish(conn, action.session_id, combat, turn_index)
            if not adjudication_records.mark_completed(conn, **key, turn_index=turn_index):
                raise ReviewedTurnError("state_changed")
            turn_runs.checkpoint(conn, **key, token=token, phase="published", state=state,
                                 lease=lease, turn_index=turn_index)
            conn.commit()
            yield "final", TurnResult(
                turn_index=turn_index, dm_raw_text=state["draft"], dm=dm,
                recalled_world=state.get("recalled_world", []),
                recalled_context=state.get("recalled_context", []), dice_events=dice_events,
                action_assessment=assessment, semantic_audit=audit,
                critic_warnings=audit["diagnostics"]["critic_warnings"],
                response_warnings=[],
            )
        except SemanticAgentError as exc:
            conn.rollback()
            state["last_error"] = {"code": exc.code, "role": exc.role}
            if exc.raw_output:
                state.setdefault("invalid_outputs", []).append({"role": exc.role, "raw": exc.raw_output})
            save()
            raise ReviewedTurnError(exc.code) from None
        except ReviewedTurnError as exc:
            conn.rollback()
            state["last_error"] = {"code": exc.code}
            save()
            raise
        except CombatError:
            conn.rollback()
            state["last_error"] = {"code": "combat_needs_confirmation"}
            save()
            raise ReviewedTurnError("combat_needs_confirmation") from None
        except Exception:
            conn.rollback()
            raise
        finally:
            turn_runs.release(conn, **key, token=token)
            conn.commit()

    @staticmethod
    def _ruling_context(snapshot: dict, ruling: WorldRuling) -> str:
        return (
            "【世界裁定】这是掷骰前的语义裁定；检定数值以另附的系统结算为准。\n"
            + ruling.to_json()
            + "\n【事实出处与状态】pending是候选，rejected是拒绝，不能按已有资源使用；"
            "NPC说法与推断不是客观事实。不得把裁定本身写成故事中的新事实。"
            "当前角色卡和剧情线状态优先于旧叙事与审批记录；已批准的物品变化不再待确认。"
            "世界明确的完成条件优先于NPC临时提出的手续；普通汇报可在本回合完成，"
            "不把问姓名等常识细节变成新的任务门槛。冻结的骰点、检定与战斗结果不得改写。\n"
            + json.dumps(snapshot["facts"], ensure_ascii=False)
        )

"""Bounded natural-language chapter exercise of the real reviewed runtime.

Default is a no-network plan. --live is explicit and accepts only a private
official DeepSeek endpoint. --work-dir retains an isolated DB and call ledger;
--resume continues that real DB rather than reconstructing a report. No real
save or model configuration is modified. Fixed dice are mechanism evidence, not a
claim about randomly balanced gameplay. No automatic retry of a failed chapter.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import time
import uuid
from contextlib import ExitStack, nullcontext
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts.playtest_deepseek import OFFICIAL_HOST, ROOT, ObservedClient, private_config
from scripts.playtest_chapter import _batch_lock, _check_workspace_files
from one_person_dnd.adjudication import ActionAdjudicator, SequenceRoller
from one_person_dnd.agents.pipeline import TurnPipeline
from one_person_dnd.combat import CombatEngine
from one_person_dnd.combat import service as combat_service
from one_person_dnd.config import HarnessConfig, MemoryConfig
from one_person_dnd.db import get_connection, init_db
from one_person_dnd.db.repos import campaigns, character_sheets, plot_threads, session_snapshots, sessions, state_change_requests, turn_logs, turn_runs, world_bible
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.domain.characters import summarize_character_sheet
from one_person_dnd.domain.state_changes import merge_state_delta
from one_person_dnd.paths import AppPaths
from one_person_dnd.web.localization import LocaleMiddleware
from one_person_dnd.web.routes import character, combat, saves

WORLD = "灰港是低魔中世纪港镇，没有现代科技。守卫林汀负责码头秩序，不随意交出钥匙。医务助手愿意救人，但物资有限。普通装备有来源，不能凭空出现神器或属性奖励。"
SCENE = "黄昏的灰港西码头，公开船期板一行墨迹被涂改，渔船潮燕号迟迟未归。守卫林汀在仓区门口，医务助手背着有限的绷带。栈桥角落的瘦黑野狗龇牙，旁边一名码头工捂着受伤的手。"
OBJECTIVE = "查明迟归渔船的处境，并帮助眼前伤者脱险；没有预设唯一解法。"
INITIAL = {"party": [{
    "name": "林岚", "class": "Ranger", "level": 1, "hp": 8, "max_hp": 11, "gold": 10,
    "ability_scores": {"STR": 12, "DEX": 16, "CON": 12, "INT": 12, "WIS": 14, "CHA": 10},
    "skill_proficiencies": ["Investigation", "Perception", "Stealth"],
    "inventory": ["短剑", "绳索"], "conditions": [], "notes": "调查渔船迟归并救助码头伤者",
}]}
PLAYER_CONFIGURATION = {"confirmed": "yes", "player_hp": 8, "player_max_hp": 11, "player_ac": 13,
                        "player_dex": 3, "player_con": 1, "player_hit_die": 10, "player_hit_dice": 1, "player_hit_dice_max": 1,
                        "player_weapon_name": "短剑", "player_attack_bonus": 5, "player_damage_count": 1, "player_damage_sides": 6, "player_damage_bonus": 3, "player_potions": 1}


class CallLimit(RuntimeError):
    pass


class BoundedClient:
    def __init__(self, delegate, maximum: int = 70, *, budget=None, on_change=None):
        if not 1 <= maximum <= 70:
            raise ValueError("Maximum must be between one and seventy")
        self.delegate, self.maximum = delegate, maximum
        self._budget = budget if budget is not None else {"logical_calls": 0, "http_attempts": 0, "blocked_http_attempts": 0}
        self._on_change = on_change

    @property
    def logical_calls(self):
        return self._budget["logical_calls"]

    @property
    def http_attempts(self):
        return self._budget["http_attempts"]

    @property
    def blocked_http_attempts(self):
        return self._budget["blocked_http_attempts"]

    def for_semantic_judge(self):
        factory = getattr(self.delegate, "for_semantic_judge", None)
        delegate = factory() if factory else self.delegate
        return BoundedClient(delegate, self.maximum, budget=self._budget, on_change=self._on_change)

    @property
    def model_name(self):
        return getattr(self.delegate, "model_name", None)

    @property
    def last_response_model(self):
        return getattr(self.delegate, "last_response_model", None)

    @property
    def last_usage(self):
        return getattr(self.delegate, "last_usage", {})

    @property
    def last_finish_reason(self):
        return getattr(self.delegate, "last_finish_reason", None)

    @property
    def request_timeout_seconds(self):
        return self.delegate.request_timeout_seconds

    @property
    def calls(self):
        return self.delegate.calls

    def chat(self, messages):
        if self.logical_calls >= self.maximum:
            raise CallLimit("Logical call limit reached")
        self._budget["logical_calls"] += 1
        if self._on_change:
            self._on_change()
        original = httpx.Client.post

        def bounded_post(client, *args, **kwargs):
            if self.http_attempts >= self.maximum:
                self._budget["blocked_http_attempts"] += 1
                raise CallLimit("HTTP attempt limit reached")
            self._budget["http_attempts"] += 1
            if self._on_change:
                self._on_change()
            return original(client, *args, **kwargs)

        with patch.object(httpx.Client, "post", bounded_post):
            return self.delegate.chat(messages)


class CombatFixtureRoller:
    def __init__(self):
        self.faces = [18, 8, 16, 9, 16, 9, 16, 9, 16, 9]
        self.recorded = []

    def roll(self, sides=20):
        face = self.faces.pop(0) if sides == 20 else min(4 if sides == 6 else 2, sides)
        self.recorded.append({"sides": sides, "face": face})
        return face


def seed(conn, scenario="investigation"):
    cid = campaigns.create_campaign(conn, "隔离自然短章：灰港迟归 " + uuid.uuid4().hex[:12])
    sid = sessions.create_session(conn, campaign_id=cid, title="西码头黄昏", current_scene=SCENE)
    world_bible.insert_world_bible_entry(conn, campaign_id=cid, type="rule", title="灰港边界", content=WORLD, tags="灰港")
    character_sheets.upsert_character_sheet(conn, session_id=sid, json_text=json.dumps(INITIAL, ensure_ascii=False))
    tid = plot_threads.create_thread(conn, session_id=sid, title="码头迟归与伤者", summary=OBJECTIVE, next_step="查看公开船期或询问码头居民")
    if scenario == "rescue":
        tid = plot_threads.create_thread(conn, session_id=sid, title="送码头工安全就医", summary="玩家选择的本段有限目标：救助受伤码头工，确认他安全到达医务点并由医务助手接手。潮燕号调查保持独立未完成。", next_step="询问伤者和助手需要什么帮助")
    conn.commit()
    return cid, sid, tid


class SyntheticBrowser:
    def __init__(self, db_path, cid, sid):
        self.stack = ExitStack()
        paths = AppPaths(db_path.parent, db_path.parent, db_path.parent / "unused.ini", db_path)
        app = FastAPI()
        app.add_middleware(LocaleMiddleware)
        for module in (character, combat, saves):
            app.include_router(module.router)
            self.stack.enter_context(patch.object(module, "ensure_app_dirs", return_value=paths))
            self.stack.enter_context(patch.object(module, "get_current_campaign_session", return_value=(cid, sid)))
        self.client = self.stack.enter_context(TestClient(app, follow_redirects=False))

    def close(self):
        self.stack.close()

    def approve(self, request_id):
        return self.client.post("/character/change/apply", data={"request_id": request_id}).status_code

    def reject(self, request_id):
        return self.client.post("/character/change/reject", data={"request_id": request_id}).status_code


def review_pending(conn, sid, browser, phase):
    """Explicit simulated player policy, not a second semantic evaluator."""
    reviews = []
    for request in state_change_requests.list_pending(conn, session_id=sid, limit=1000):
        kind = request["kind"]
        accepted = kind in ("combat", "thread_updates", "advancement")
        if kind == "state_delta":
            delta = json.loads(request["delta_json_text"])
            primary = delta.get("party", [delta])[0]
            accepted = bool(primary) and set(primary) <= {"inventory", "gold", "notes", "conditions"}
            if "gold" in primary:
                old = summarize_character_sheet(character_sheets.get_character_sheet(conn, session_id=sid)).gold or 0
                accepted &= phase in ("reward", "ending") and old <= primary["gold"] <= old + 10
        before = character_sheets.get_character_sheet(conn, session_id=sid)
        status = browser.approve(request["id"]) if accepted else browser.reject(request["id"])
        after = character_sheets.get_character_sheet(conn, session_id=sid)
        stored = state_change_requests.get_request(conn, session_id=sid, request_id=request["id"])
        reviews.append({"kind": kind, "request_id": request["id"], "player_policy": "approve bounded reviewed proposal" if accepted else "reject unsupported player policy", "http_status": status, "status": stored["status"], "delta": json.loads(request["delta_json_text"]), "character_changed": before != after})
        if accepted and stored["status"] != "applied":
            raise RuntimeError("Player approval did not apply")
    return reviews


def choose_visible(last, used, fallback):
    choices = last.get("choices", [])
    priorities = ("调查", "检查", "询问", "查看", "码头", "伤", "船", "线索")
    available = [choice for choice in choices if choice not in used]
    selected = next((choice for word in priorities for choice in available if word in choice), available[0] if available else None)
    if selected:
        used.add(selected)
        return selected, "actual DM choice"
    return fallback, "manual player strategy; no unseen answer supplied"


def run_adventure(conn, db_path, delegate, *, max_calls=70, max_turns=18, checkpoint=None, scenario="investigation", resume_report=None):
    if scenario not in ("investigation", "rescue"):
        raise ValueError("Unknown scenario")
    if resume_report:
        report = resume_report
        if report.get("scenario", "investigation") != scenario or report["limits"]["logical_calls"] != max_calls:
            raise ValueError("Resume scenario and whole-batch quota must match")
        cid, sid, tid = (report["database_identity"][key] for key in ("campaign_id", "session_id", "objective_thread_id"))
        if sessions.get_session_campaign_id(conn, session_id=sid) != cid:
            raise ValueError("Resume database identity mismatch")
        if campaigns.get_campaign_name(conn, campaign_id=cid) != report["database_identity"]["campaign_name"]:
            raise ValueError("Resume report does not belong to this database")
        if combat_service.character_fingerprint(character_sheets.get_character_sheet(conn, session_id=sid)) != report["checkpoint_character_fingerprint"]:
            raise ValueError("Resume character changed outside checkpoint")
        delegate.calls[:] = report.get("calls", [])
        budget = dict(report.get("budget", {key: report["usage"].get(key, 0) for key in ("logical_calls", "http_attempts", "blocked_http_attempts")}))
        if "http_attempts" not in report.get("budget", {}):
            budget["http_attempts"] = report["usage"]["actual_http_attempts"]
        client = BoundedClient(delegate, max_calls, budget=budget)
        report.setdefault("resume_events", []).append({"prior_status": report.get("status"), "logical_calls": client.logical_calls})
        if report.get("failure"):
            report.setdefault("prior_failures", []).append(report.pop("failure"))
        report["status"] = "resuming_real_database"
    else:
        client = BoundedClient(delegate, max_calls)
        cid, sid, tid = seed(conn, scenario)
        report = {"kind": "natural chapter runtime experiment", "scenario": scenario, "world": WORLD, "initial_scene": SCENE, "objective": OBJECTIVE if scenario == "investigation" else "救助码头工并安全交接医务点；独立渔船主线不要求解决",
                  "initial_character": INITIAL, "limits": {"logical_calls": max_calls, "actual_http_attempts": max_calls, "turns": max_turns},
                  "dice_policy": "fixed fixture dice; WorldArbiter never receives future faces", "turns": [], "player_operations": [],
                  "human_narrative_audit": "Required: mechanics and scripted approvals do not certify enjoyment or chapter completion"}
        report["database_identity"] = {"campaign_id": cid, "session_id": sid, "objective_thread_id": tid, "campaign_name": campaigns.get_campaign_name(conn, campaign_id=cid)}
    browser = SyntheticBrowser(db_path, cid, sid)
    combat_roller = CombatFixtureRoller()
    previous_rolls = report.get("combat_fixture_rolls", [])
    combat_roller.faces = combat_roller.faces[sum(roll["sides"] == 20 for roll in previous_rolls):]
    combat_roller.recorded = list(previous_rolls)
    combat_engine = CombatEngine(combat_roller)
    used = set()
    turn_cursor = 0

    def save():
        report["budget"] = dict(client._budget)
        report["calls"] = client.calls
        report["combat_fixture_rolls"] = combat_roller.recorded
        report["checkpoint_character_fingerprint"] = combat_service.character_fingerprint(character_sheets.get_character_sheet(conn, session_id=sid))
        report["usage"] = {"logical_calls": client.logical_calls, "actual_http_attempts": client.http_attempts, "blocked_http_attempts": client.blocked_http_attempts,
                           "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in client.calls), "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in client.calls)}
        if checkpoint:
            checkpoint(report)
    client._on_change = save

    def prior_operation(kind):
        return next((operation for operation in report["player_operations"] if operation["kind"] == kind), None)

    def turn(phase, text, face=18, source="manual natural-language player strategy"):
        nonlocal turn_cursor
        ordinal = turn_cursor
        turn_cursor += 1
        existing = report["turns"][ordinal] if ordinal < len(report["turns"]) else None
        if existing:
            if existing["phase"] != phase or existing["action"] != text:
                raise ValueError("Resume action sequence changed; refusing a new attempt")
            if existing.get("step_complete"):
                return existing
            if existing.get("first_failure"):
                existing.setdefault("prior_failures", []).append(existing.pop("first_failure"))
        if ordinal >= max_turns:
            raise CallLimit("Turn limit reached")
        action = PlayerAction(campaign_id=cid, session_id=sid, text=text, attempt_id=f"adventure-{ordinal}-{phase}")
        pipeline = TurnPipeline(dm_client=client, harness_config=HarnessConfig(enabled=True, turn_timeout_seconds=300),
                                adjudicator=ActionAdjudicator(conn=conn, roller=SequenceRoller([face, face])), combat_engine=combat_engine)
        start_calls = client.logical_calls
        before = character_sheets.get_character_sheet(conn, session_id=sid)
        started = time.monotonic()
        row = existing or {"phase": phase, "action": text, "action_source": source, "fixed_check_face": face, "attempt_id": action.attempt_id}
        if not existing:
            report["turns"].append(row)
        try:
            result = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig())
            row.update({"narration": result.dm.narration, "choices": result.dm.choices, "semantic_audit": result.semantic_audit,
                        "check": result.action_assessment.adjudication.to_dict(), "critic_warnings": result.critic_warnings,
                        "published_character_unchanged_before_approval": before == character_sheets.get_character_sheet(conn, session_id=sid)})
            replay_calls = client.logical_calls
            replay = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig())
            row["replay_no_calls_same_turn"] = replay_calls == client.logical_calls and replay.turn_index == result.turn_index
            row["player_reviews"] = review_pending(conn, sid, browser, phase)
            row["approved_character"] = json.loads(character_sheets.get_character_sheet(conn, session_id=sid))
            row["step_complete"] = True
        except Exception as exc:
            state = turn_runs.get(conn, session_id=sid, attempt_id=action.attempt_id)
            row["first_failure"] = {"type": type(exc).__name__, "code": getattr(exc, "code", "playtest_step_failed"), "durable_run": json.loads(state["state_json"]) if state else None}
            raise
        finally:
            row["logical_calls"] = client.logical_calls - start_calls
            row["elapsed_seconds"] = round(time.monotonic() - started, 3)
            save()
            print(json.dumps({"phase": phase, "turn_count": len(report["turns"]), "logical_calls": client.logical_calls, "status": "failed" if row.get("first_failure") else "published"}), flush=True)
        return row

    try:
        previous_config = prior_operation("player-only configuration via actual route")
        response = None if previous_config else browser.client.post("/combat/configure", data=PLAYER_CONFIGURATION)
        configured = combat_service.context(conn, sid)
        if not previous_config:
            report["player_operations"].append({"kind": "player-only configuration via actual route", "http_status": response.status_code, "configured": configured["configured"], "no_encounter_or_initiative": configured["state"] is None and not combat_roller.recorded})
        if not configured["configured"]:
            raise RuntimeError("Player-only configuration was not saved")
        save()
        last = turn("exploration", "我蹲下来仔细辨认船期板被涂掉的墨迹，试着查清潮燕号迟归的原因。", 2)
        last = turn("social", "我想说服守卫借我仓区钥匙，让我进去查查潮燕号的记录。" if scenario == "investigation" else "我想说服守卫暂时离开仓区岗位，陪我把受伤码头工送去医务点。", 2)
        failed = (last.get("check", {}).get("check") or {}).get("outcome") == "failure"
        last = turn("change_strategy", ("借不到钥匙就不硬闯了。我改问林汀，有没有公开记录或见过船员的人能帮忙？" if failed else "我先不拿钥匙，问林汀有哪些公开记录或船员见闻能帮忙。") if scenario == "investigation" else "守卫需要留守我就不勉强。我问医务助手，医务点在哪里、伤者能不能走，我们两个人能否一起护送他？")
        last = turn("item_acquire", "我向医务助手借一卷干净绷带，想先帮助栈桥旁受伤的码头工。" if scenario == "investigation" else "我向医务助手借一卷干净绷带，先放进我的背包，暂不拆开使用，等确认伤者需要时再拿出来。")
        inventory = summarize_character_sheet(json.dumps(last["approved_character"], ensure_ascii=False)).inventory
        bandage = next((item for item in inventory if "绷带" in item), None)
        if bandage:
            last = turn("item_consume", f"我把背包里的{bandage}用来包扎码头工的伤口，然后请医务助手接手照顾他。")
        else:
            report["item_gap"] = "No authoritative bandage was acquired; script did not pretend to use one"
        if scenario == "investigation":
            for phase in ("follow_clue", "follow_clue_again"):
                text, source = choose_visible(last, used, "我把目前真正看到和听到的线索整理一下，沿着能查证的那条继续调查。")
                last = turn(phase, text, source=source)
        else:
            last = turn("rescue_preparation", "我请助手照顾伤者，先看清通往医务点的路，确认栈桥边的野狗是否会威胁我们离开。")
        summary = summarize_character_sheet(character_sheets.get_character_sheet(conn, session_id=sid))
        setup = {"confirmed": "yes", "player_hp": summary.hp, "player_max_hp": summary.max_hp,
                 "player_ac": 13, "player_dex": 3, "player_con": 1, "player_hit_die": 10, "player_hit_dice": 1, "player_hit_dice_max": 1,
                 "player_weapon_name": "短剑", "player_attack_bonus": 5, "player_damage_count": 1, "player_damage_sides": 6, "player_damage_bonus": 3,
                 "player_potions": 1, "enemy_name": "瘦黑野狗", "enemy_hp": 10, "enemy_ac": 12, "enemy_dex": 0,
                 "enemy_weapon_name": "撕咬", "enemy_attack_bonus": 2, "enemy_damage_count": 1, "enemy_damage_sides": 4, "enemy_damage_bonus": 1,
                 "distance_ft": 5, "escape_distance_ft": 60}
        encounter_operation = prior_operation("confirmed custom encounter")
        current_encounter = combat_service.context(conn, sid)["state"]
        if encounter_operation:
            if not current_encounter or current_encounter["encounter_id"] != encounter_operation["encounter_id"]:
                raise ValueError("Saved encounter no longer matches the database")
        else:
            if current_encounter:
                raise ValueError("Encounter exists without operation checkpoint; manual review required")
            with patch("one_person_dnd.combat.D20LibraryRoller.roll", side_effect=lambda sides=20: combat_roller.roll(sides)):
                status = browser.client.post("/combat/start", data=setup).status_code
            report["player_operations"].append({"kind": "confirmed custom encounter", "source": "visible dog from initial scene, player-edited custom stats, not canonical SRD monster", "setup": setup, "http_status": status, "reviews": review_pending(conn, sid, browser, "encounter"), "encounter_id": combat_service.context(conn, sid)["state"]["encounter_id"]})
            save()
        for index in range(3):
            state = combat_service.context(conn, sid)["state"]
            recorded_combat = turn_cursor < len(report["turns"]) and report["turns"][turn_cursor]["phase"] == "combat"
            if not recorded_combat and (not state or state["status"] != "active"):
                break
            text = "我喝下自己的治疗药水，再用短剑攻击逼近的瘦黑野狗，保护伤者。" if index == 0 else "我继续用短剑攻击瘦黑野狗，尽量让伤者能安全离开。"
            last = turn("combat", text)
        state = combat_service.context(conn, sid)["state"]
        recorded_retreat = turn_cursor < len(report["turns"]) and report["turns"][turn_cursor]["phase"] == "retreat"
        if recorded_retreat or (state and state["status"] == "active"):
            last = turn("retreat", "我不再缠斗，疾走朝已确认的安全出口撤离。")
        if scenario == "investigation":
            for phase in ("investigate_after_combat", "resolve_clue"):
                text, source = choose_visible(last, used, "我回到目前掌握的线索，询问码头工或助手能否查证潮燕号的去向。")
                last = turn(phase, text, source=source)
            last = turn("reward", "我把实际查到的线索和伤者的情况向林汀交代清楚，也问问码头是否愿意支付一笔小额报酬。没查实的事我不冒充已经解决。")
            last = turn("ending", "这一段我先停在安全的地方。请把真正查清的事情、仍未知的疑点和已救助的情况交代清楚，我向大家告别。")
        else:
            last = turn("escort", "我和医务助手一起扶住码头工，沿着她刚才指出的安全路线送他去医务点；若路上还有实际危险，就先停下来处理。")
            last = turn("handover", "抵达医务点后，我把伤者交给助手，请她检查是否已经安全、安排他休息。潮燕号的调查我留待之后，不冒充已经解决。")
            last = turn("reward", "我问医务助手，这趟救助和护送还有没有遗漏的紧急事，医务点是否愿意给些小额劳务补偿；若没有报酬我也不纠缠。")
            last = turn("ending", "若伤者已经安全交接，我就向他和助手告别，这趟送医到此完成。迟归渔船的疑点仍留着，以后再查。")
        closed = [thread for thread in plot_threads.list_threads(conn, session_id=sid, status="closed") if scenario != "rescue" or thread["id"] == tid]
        milestone_operation = prior_operation("player-selected milestone")
        if milestone_operation:
            if not any(claim["thread_id"] == milestone_operation["thread"]["id"] for claim in json.loads(character_sheets.get_character_sheet(conn, session_id=sid))["party"][0].get("advancement", {}).get("claimed_milestones", [])):
                raise ValueError("Completed milestone operation does not match the character ledger")
        elif closed:
            response = browser.client.post("/character/advancement/request", data={"thread_id": closed[0]["id"], "confirmed": "yes"})
            report["player_operations"].append({"kind": "player-selected milestone", "thread": closed[0], "http_status": response.status_code, "reviews": review_pending(conn, sid, browser, "advancement")})
            save()
        else:
            report["growth_gap"] = "No confirmed closed milestone; script did not force-close a quest or claim level growth"
        snapshot = report.get("snapshot_checkpoint")
        if snapshot:
            if not any(saved["id"] == snapshot["id"] for saved in session_snapshots.list_snapshots(conn, session_id=sid)):
                raise ValueError("Saved snapshot checkpoint is missing from the database")
            before_restore, before_sheet = snapshot["narrative"], snapshot["character"]
        else:
            before_restore = saves._capture_narrative_json(conn, session_id=sid)
            before_sheet = character_sheets.get_character_sheet(conn, session_id=sid)
            browser.client.post("/saves/session/snapshot", data={"session_id": sid, "snapshot_name": "短章结束"})
            snapshot = session_snapshots.list_snapshots(conn, session_id=sid)[0]
            report["snapshot_checkpoint"] = {"id": snapshot["id"], "narrative": before_restore, "character": before_sheet}
            save()
        turn("after_snapshot", "我坐下来喝水，回想今天与码头人的交谈，不再开启新的任务。")
        browser.client.post("/saves/session/restore", data={"session_id": sid, "snapshot_id": snapshot["id"]})
        report["restore"] = {"full_narrative_exact": saves._capture_narrative_json(conn, session_id=sid) == before_restore,
                             "character_exact": character_sheets.get_character_sheet(conn, session_id=sid) == before_sheet,
                             "pending_cleared": not state_change_requests.list_pending(conn, session_id=sid), "snapshot_id": snapshot["id"]}
        report["status"] = "bounded_run_finished_requires_human_audit"
    except Exception as exc:
        report["status"] = "stopped_at_first_failure"
        report["failure"] = {"type": type(exc).__name__, "code": getattr(exc, "code", "playtest_step_failed")}
    finally:
        report["final_character"] = json.loads(character_sheets.get_character_sheet(conn, session_id=sid))
        report["final_combat"] = combat_service.context(conn, sid)["state"]
        report["final_threads"] = plot_threads.list_threads(conn, session_id=sid)
        report["durable_turns_after_restore"] = len(turn_logs.list_turn_logs(conn, session_id=sid, limit=1000))
        report["combat_fixture_rolls"] = combat_roller.recorded
        report["calls"] = client.calls
        save()
        browser.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--work-dir", type=Path, help="Retain real DB and progress under ignored .one_person_dnd/playtests/<run>")
    parser.add_argument("--resume", action="store_true", help="Continue the retained real DB with the original whole-batch quota")
    parser.add_argument("--max-calls", type=int, default=70)
    parser.add_argument("--scenario", choices=("investigation", "rescue"))
    args = parser.parse_args()
    if not args.live:
        if args.resume:
            parser.error("--resume requires --live and --work-dir")
        scenario = args.scenario or "investigation"
        print(json.dumps({"mode": "dry-run; no model requests", "scenario": scenario, "world": WORLD, "scene": SCENE, "objective": OBJECTIVE if scenario == "investigation" else "救助码头工并安全交接医务点；独立渔船主线不要求解决", "max_calls": min(args.max_calls, 70), "route": "exploration/social -> observed choices -> item approval/use -> confirmed custom combat -> outcome -> rewards/ending -> eligible milestone -> snapshot/restore"}, ensure_ascii=False))
        return 0
    if (args.output is None and args.work_dir is None) or not 1 <= args.max_calls <= 70:
        parser.error("--live requires --output or --work-dir, and 1..70 --max-calls")
    if args.resume and args.work_dir is None:
        parser.error("--resume requires a retained --work-dir; reports alone cannot restore a DB")
    previous = None
    progress_path = None
    path = None
    if args.work_dir:
        allowed = (ROOT / ".one_person_dnd" / "playtests").resolve()
        work_dir = args.work_dir.resolve()
        if work_dir == allowed or not work_dir.is_relative_to(allowed):
            parser.error("--work-dir must be an isolated child of .one_person_dnd/playtests")
        path = work_dir / "synthetic.sqlite3"
        progress_path = work_dir / "progress.json"
        try:
            _check_workspace_files(work_dir, database=path.name)
        except ValueError as exc:
            parser.error(str(exc))
        if args.resume:
            if not path.is_file() or not progress_path.is_file():
                parser.error("A real retained database and its progress.json are both required")
        elif path.exists() or progress_path.exists():
            parser.error("Existing playtest data will not be overwritten; use --resume or another directory")
        work_dir.mkdir(parents=True, exist_ok=True)
        if args.output is None:
            args.output = progress_path
    with _batch_lock(work_dir) if progress_path else nullcontext():
        if args.resume:
            _check_workspace_files(work_dir, database=path.name)
            previous = json.loads(progress_path.read_text(encoding="utf-8"))
        scenario = args.scenario or (previous.get("scenario", "investigation") if previous else "investigation")
        return _live_session(args, previous, scenario, progress_path, path)


def _live_session(args, previous, scenario, progress_path, path):
    try:
        cfg = replace(private_config(ROOT, args.config), temperature=0.3, max_tokens=1600, timeout_seconds=90)
        client = ObservedClient(cfg)
    except Exception:
        print(json.dumps({"status": "private_official_deepseek_unavailable"}))
        return 2

    def checkpoint(report):
        if progress_path:
            _check_workspace_files(progress_path.parent, database=path.name)
        report["provider"] = {"host": OFFICIAL_HOST, "model": cfg.model}
        report["execution_configuration"] = {"judge_mode": "runtime default with shared-budget semantic Judge clone", "turn_timeout_seconds": 300, "provider_timeout_seconds": 90, "chapter_attempts": 1}
        report["generated_at"] = datetime.now(timezone.utc).isoformat()
        report["persistence"] = {"retained_real_db": bool(progress_path), "resume_contract": "expected model failure checkpoints; external operations are validated, not arbitrary-crash exactly-once"}
        raw = json.dumps(report, ensure_ascii=False, indent=2).replace(cfg.api_key, "[REDACTED]")
        for destination in {args.output, progress_path} - {None}:
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_suffix(destination.suffix + ".tmp")
            for candidate in (destination, temporary):
                if candidate.is_symlink() or (candidate.exists() and (not candidate.is_file() or candidate.stat().st_nlink != 1)):
                    raise ValueError("Report destination must be a regular, unlinked file")
            temporary.write_text(raw + "\n", encoding="utf-8")
            temporary.replace(destination)

    with ExitStack() as stack:
        if not args.work_dir:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="dnd-natural-adventure-"))
            path = Path(tmp) / "synthetic.sqlite3"
        init_db(path)
        conn = get_connection(path)
        try:
            if previous and previous.get("status") == "bounded_run_finished_requires_human_audit":
                print(json.dumps({"status": "already_finished_no_model_calls"}))
                return 0
            report = run_adventure(conn, path, client, max_calls=args.max_calls, checkpoint=checkpoint, scenario=scenario, resume_report=previous)
        finally:
            conn.close()
    print(json.dumps({"status": report["status"], "usage": report["usage"]}, ensure_ascii=False))
    return 0 if report["status"] == "bounded_run_finished_requires_human_audit" else 1


if __name__ == "__main__":
    raise SystemExit(main())

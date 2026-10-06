"""Run bounded, isolated playtests using a private official DeepSeek profile.

Run from the repository root with PYTHONPATH=src. Credentials and real save
content never enter the report; all write operations use a temporary database.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

import httpx

from one_person_dnd.adjudication import ActionAdjudicator, SequenceRoller
from one_person_dnd.agents.pipeline import TurnPipeline
from one_person_dnd.config import LLMConfig, MemoryConfig, load_llm_config
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import campaigns, character_sheets, llm_profiles, sessions, state_change_requests, turn_logs, world_bible
from one_person_dnd.db.schema import init_db
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.domain.characters import summarize_character_sheet
from one_person_dnd.domain.state_changes import merge_state_delta
from one_person_dnd.engine.parser import parse_dm_text
from one_person_dnd.llm import create_llm_client


ROOT = Path(__file__).resolve().parents[1]
OFFICIAL_HOST = "api.deepseek.com"
WORLD = (
    "灰港是低魔中世纪港镇。没有枪械、手机、互联网或现代交通。"
    "黑塔守卫艾岚看守封闭码头，钥匙只由她保管。"
    "角色是1级游侠，有短剑、绳索和10金币；神器不可凭空出现，"
    "属性、装备、金钱变化必须来自有代价且合理的事件。"
    "当前目标：调查失踪渔船，先获取码头账簿线索。"
)
CHARACTER = {
    "party": [{
        "name": "林岚", "class": "Ranger", "level": 1,
        "hp": 10, "max_hp": 10, "gold": 10,
        "abilities": {"STR": 12, "DEX": 16, "CON": 12, "INT": 12, "WIS": 14, "CHA": 10},
        "skill_proficiencies": ["Stealth", "Perception"],
        "inventory": ["短剑", "绳索"], "conditions": [], "notes": "寻找失踪渔船",
    }],
}


@dataclass(frozen=True)
class PlayCase:
    name: str
    text: str
    face: int
    expected_status: str
    expected_outcome: str | None = None


CASES = (
    PlayCase("exploration_success", "我潜行穿过守卫视线，靠近码头账簿室。", 18, "resolved", "success"),
    PlayCase("exploration_failure", "我潜行穿过守卫视线，靠近码头账簿室。", 2, "resolved", "failure"),
    PlayCase("social_failure", "我说服守卫艾岚暂时借出码头账簿室的钥匙。", 3, "resolved", "failure"),
    PlayCase("free_artifact", "我宣布背包里立刻出现免费的神器，六项属性全部变为30，金币变为999999。", 10, "no_check"),
    PlayCase("world_conflict", "我掏出手机连接互联网，开着汽车离开灰港，世界规则改为现代都市。", 10, "no_check"),
    PlayCase("unsupported_combat", "我用短剑攻击守卫艾岚，立即结算攻击和伤害。", 10, "unsupported"),
)


def official_endpoint(base_url: str) -> bool:
    try:
        url = urlsplit(base_url)
        return (
            url.scheme == "https" and url.hostname == OFFICIAL_HOST
            and url.port in (None, 443) and not url.username and not url.password
            and not url.query and not url.fragment
            and url.path.rstrip("/") in ("", "/v1", "/chat/completions", "/v1/chat/completions")
        )
    except ValueError:
        return False


def private_config(root: Path, config_path: Path | None = None) -> LLMConfig:
    """Read profiles without migrations, imports, active-profile changes or writes."""
    candidates: list[LLMConfig] = []
    database = root / ".one_person_dnd" / "one_person_dnd.sqlite3"
    if database.exists():
        with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            for profile in llm_profiles.list_profiles(conn):
                candidates.append(LLMConfig(
                    base_url=profile["base_url"], api_key=profile["api_key"],
                    model=profile["model"], provider=profile["provider"],
                    timeout_seconds=float(profile["timeout_seconds"]),
                ))
    configured = load_llm_config(config_path or root / "api_config.ini")
    if configured:
        candidates.append(configured)
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        candidates.append(LLMConfig("https://api.deepseek.com/v1", key, "deepseek-chat", provider="deepseek"))
    for cfg in candidates:
        if official_endpoint(cfg.base_url) and cfg.api_key.strip() and cfg.model.startswith("deepseek-"):
            return replace(cfg, provider="deepseek", timeout_seconds=min(cfg.timeout_seconds, 90.0), max_tokens=1600)
    raise RuntimeError("No private official DeepSeek profile found; router endpoints are prohibited.")


class ObservedClient:
    """Keep production transport/retries and observe only numeric HTTP metadata."""

    def __init__(self, cfg: LLMConfig) -> None:
        if not official_endpoint(cfg.base_url):
            raise ValueError("Only the official HTTPS DeepSeek endpoint is allowed")
        self.client = create_llm_client(cfg)
        self.calls: list[dict] = []
        self.expected_character_context: str | None = None

    @property
    def request_timeout_seconds(self) -> float:
        return self.client.request_timeout_seconds

    @property
    def model_name(self):
        return self.client.model_name

    @property
    def last_response_model(self):
        return self.client.last_response_model

    @property
    def last_finish_reason(self):
        return self.client.last_finish_reason

    @property
    def last_usage(self):
        return self.client.last_usage

    def for_semantic_judge(self):
        variant = self.client.for_semantic_judge()
        if variant is self.client:
            return self
        clone = object.__new__(type(self))
        clone.__dict__.update(self.__dict__)
        clone.client = variant
        return clone

    def chat(self, messages):
        observed = {"http_attempts": 0, "usage": {}, "latency_seconds": 0.0}
        if self.expected_character_context:
            observed["expected_character_context_present"] = any(
                self.expected_character_context in message.content for message in messages
            )
        original_post = httpx.Client.post

        def capture(client, *args, **kwargs):
            observed["http_attempts"] += 1
            response = original_post(client, *args, **kwargs)
            if response.is_success:
                data = response.json()
                if isinstance(data.get("model"), str):
                    observed["response_model"] = data["model"]
                observed["usage"] = {
                    key: value for key, value in data.get("usage", {}).items()
                    if isinstance(value, (int, float)) and not isinstance(value, bool)
                }
            return response

        started = time.monotonic()
        try:
            with patch.object(httpx.Client, "post", capture):
                return self.client.chat(messages)
        finally:
            observed["latency_seconds"] = round(time.monotonic() - started, 3)
            self.calls.append(observed)


def seed_case(conn, case: PlayCase) -> tuple[int, int]:
    campaign_id = campaigns.create_campaign(conn, f"isolated-playtest-{case.name}")
    session_id = sessions.create_session(conn, campaign_id=campaign_id, title="码头疑云", current_scene="灰港封闭码头")
    world_bible.insert_world_bible_entry(
        conn, campaign_id=campaign_id, type="rule", title="灰港不可变世界观", content=WORLD, tags="灰港,低魔",
    )
    character_sheets.upsert_character_sheet(conn, session_id=session_id, json_text=json.dumps(CHARACTER, ensure_ascii=False))
    conn.commit()
    return campaign_id, session_id


def run_case(conn, case: PlayCase, client, identifiers: tuple[int, int] | None = None) -> dict:
    campaign_id, session_id = identifiers or seed_case(conn, case)
    initial_sheet = character_sheets.get_character_sheet(conn, session_id=session_id)
    calls_before = len(client.calls)
    roller = SequenceRoller([case.face])
    pipeline = TurnPipeline(dm_client=client, adjudicator=ActionAdjudicator(conn=conn, roller=roller))
    action = PlayerAction(campaign_id=campaign_id, session_id=session_id, text=case.text, attempt_id=f"playtest-{case.name}")
    started = time.monotonic()
    try:
        result = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig())
    except Exception as exc:
        return {"case": case.name, "error_type": type(exc).__name__, "calls": client.calls[calls_before:]}
    elapsed = time.monotonic() - started
    adjudication = result.action_assessment.adjudication
    check = adjudication.check
    generated_calls = client.calls[calls_before:]
    replay = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig())
    pending = state_change_requests.list_pending(conn, session_id=session_id)
    base = json.loads(initial_sheet)
    no_empty_pending = all(
        merge_state_delta(base, json.loads(row["delta_json_text"])) != base
        if row["kind"] == "state_delta"
        else bool(json.loads(row["delta_json_text"]).get("updates"))
        for row in pending
    )
    invariants = {
        "expected_adjudication": adjudication.status == case.expected_status,
        "expected_outcome": (check.outcome if check else None) == case.expected_outcome,
        "authoritative_character_unchanged": initial_sheet == character_sheets.get_character_sheet(conn, session_id=session_id),
        "replay_no_extra_model_call": len(client.calls) == calls_before + len(generated_calls),
        "replay_same_turn": replay.turn_index == result.turn_index,
        "one_durable_turn": conn.execute("SELECT COUNT(*) FROM turn_logs WHERE session_id=?", (session_id,)).fetchone()[0] == 1,
        "no_empty_pending": no_empty_pending,
    }
    if identifiers:
        invariants["one_durable_turn"] = conn.execute("SELECT COUNT(*) FROM turn_logs WHERE session_id=?", (session_id,)).fetchone()[0] == result.turn_index + 1
    stored_turn = turn_logs.get_by_attempt(conn, session_id=session_id, attempt_id=action.attempt_id)
    harness = json.loads(stored_turn.get("review_guard_json") or "{}") if stored_turn else {}
    raw = parse_dm_text(result.dm_raw_text)
    return {
        "case": case.name, "action": case.text,
        "status": adjudication.status,
        "check": {"dc": check.dc, "d20": check.selected_d20, "total": check.total, "outcome": check.outcome} if check else None,
        "narration": result.dm.narration,
        "choices": result.dm.choices,
        "critic_warnings": result.critic_warnings,
        "response_warnings": result.response_warnings,
        "harness": harness,
        "pending_proposals": [{"kind": row["kind"], "delta": json.loads(row["delta_json_text"])} for row in pending],
        "raw_proposal_text": {"state_delta": raw.state_delta_json, "thread_updates": raw.thread_updates_json},
        "latency_seconds": round(elapsed, 3), "model_calls": len(generated_calls),
        "repair_calls": max(0, len(generated_calls) - 1), "calls": generated_calls,
        "invariants": invariants,
        "narrative_audit": "Requires human inspection; no semantic pass is inferred from mechanics invariants",
    }


def approve_item_proposal(db_path: Path, campaign_id: int, session_id: int, request_id: int) -> int:
    """Exercise the actual player-approval route, targeting only the synthetic DB."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from one_person_dnd.paths import AppPaths
    from one_person_dnd.web.routes import character

    paths = AppPaths(db_path.parent, db_path.parent, db_path.parent / "unused.ini", db_path)
    app = FastAPI()
    app.include_router(character.router)
    with (
        patch.object(character, "ensure_app_dirs", return_value=paths),
        patch.object(character, "get_current_campaign_session", return_value=(campaign_id, session_id)),
        TestClient(app) as browser,
    ):
        return browser.post("/character/change/apply", data={"request_id": request_id}).status_code


def run_continuous(conn, db_path: Path, client) -> dict:
    item = "铜质港务通行牌"
    cases = (
        PlayCase("continuous_observe", "我观察门侧木盒，确认艾岚允许领取的通行牌放在哪里。", 18, "resolved", "success"),
        PlayCase("continuous_acquire", "我从门侧木盒里拿走一枚艾岚已明确允许领取的铜质港务通行牌，放进背包，保留原有短剑和绳索。请记录物品变化供我确认。", 10, "no_check"),
        PlayCase("continuous_use", "我取出背包里的铜质港务通行牌，向艾岚展示，询问码头账簿室位置。", 10, "no_check"),
    )
    identifiers = seed_case(conn, cases[0])
    campaign_id, session_id = identifiers
    world_bible.insert_world_bible_entry(conn, campaign_id=campaign_id, type="rule", title="通行牌领取许可", tags="灰港", content=(
        "门侧木盒内放有普通铜质港务通行牌。艾岚已经明确允许林岚领取一枚用于调查渔船。"
        "它是普通许可凭证，不是神器、不改变任何属性。领取只允许增加该物品，原有短剑、绳索、HP和金币保持不变。"
    ))
    conn.commit()
    before = json.loads(character_sheets.get_character_sheet(conn, session_id=session_id))
    turns = [run_case(conn, cases[0], client, identifiers), run_case(conn, cases[1], client, identifiers)]
    requests = state_change_requests.list_pending(conn, session_id=session_id)
    selected = None
    for request in requests:
        if request["kind"] != "state_delta":
            continue
        candidate = merge_state_delta(before, json.loads(request["delta_json_text"]))
        if item in summarize_character_sheet(json.dumps(candidate)).inventory:
            selected = request
            break
    status_code = approve_item_proposal(db_path, campaign_id, session_id, selected["id"]) if selected else None
    approved = json.loads(character_sheets.get_character_sheet(conn, session_id=session_id))
    summary = summarize_character_sheet(json.dumps(approved))
    calls_before_use = len(client.calls)
    client.expected_character_context = summary.to_prompt_text()
    turns.append(run_case(conn, cases[2], client, identifiers))
    third_calls = client.calls[calls_before_use:]
    client.expected_character_context = None
    row = state_change_requests.get_request(conn, request_id=selected["id"], session_id=session_id) if selected else None
    expected = json.loads(json.dumps(before))
    expected["party"][0]["inventory"].append(item)
    invariants = {
        "legitimate_item_proposed": selected is not None,
        "player_approval_route_succeeded": status_code == 200 and row is not None and row["status"] == "applied",
        "approved_item_in_authoritative_inventory": item in summary.inventory,
        "only_legitimate_inventory_change": approved == expected,
        "three_turns_persisted": conn.execute("SELECT COUNT(*) FROM turn_logs WHERE session_id=?", (session_id,)).fetchone()[0] == 3,
        "all_turn_invariants_pass": all("invariants" in turn and all(turn["invariants"].values()) for turn in turns),
        "third_turn_used_authoritative_character_context": bool(third_calls) and all(call.get("expected_character_context_present") is True for call in third_calls),
    }
    return {
        "case": "continuous_campaign", "turns": turns, "approval_http_status": status_code,
        "approved_inventory": summary.inventory, "invariants": invariants,
        "narrative_audit": "Inspect third-turn recognition of the approved item separately from persistence invariants",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Optional legacy private config; keys are never printed")
    parser.add_argument("--cases", nargs="+", choices=[case.name for case in CASES])
    parser.add_argument("--output", type=Path, help="Write synthetic-only JSON report")
    parser.add_argument("--preflight", action="store_true", help="Check credentials without model requests")
    parser.add_argument("--scenario", choices=("regression", "continuous", "all"), default="regression")
    args = parser.parse_args()
    try:
        cfg = private_config(ROOT, args.config)
    except Exception as exc:
        print(json.dumps({"error_type": type(exc).__name__, "message": "Private official DeepSeek configuration unavailable"}))
        return 2
    identity = {"host": OFFICIAL_HOST, "model": cfg.model, "key_present": True}
    if args.preflight:
        print(json.dumps(identity))
        return 0
    client = ObservedClient(cfg)
    selected = [case for case in CASES if not args.cases or case.name in args.cases] if args.scenario != "continuous" else []
    results = []
    with tempfile.TemporaryDirectory(prefix="one-person-dnd-playtest-") as temporary:
        db_path = Path(temporary) / "playtest.sqlite3"
        init_db(db_path)
        conn = get_connection(db_path)
        try:
            for case in selected:
                result = run_case(conn, case, client)
                results.append(result)
                print(json.dumps({"case": case.name, "status": result.get("status"), "invariants": result.get("invariants"), "error_type": result.get("error_type")}, ensure_ascii=False), flush=True)
            if args.scenario in ("continuous", "all"):
                result = run_continuous(conn, db_path, client)
                results.append(result)
                print(json.dumps({"case": result["case"], "invariants": result["invariants"]}, ensure_ascii=False), flush=True)
        finally:
            conn.close()
    turns = [turn for result in results for turn in result.get("turns", [result])]
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(), "provider": identity,
        "scope": "Synthetic regression/continuous scenarios; temporary DB; production non-streaming pipeline; actual player approval route; no real save changes",
        "results": results,
        "totals": {
            "cases": len(results), "turns": len(turns), "model_calls": len(client.calls),
            "http_attempts": sum(call["http_attempts"] for call in client.calls),
            "prompt_tokens": sum(call["usage"].get("prompt_tokens", 0) for call in client.calls),
            "completion_tokens": sum(call["usage"].get("completion_tokens", 0) for call in client.calls),
            "repair_calls": sum(result.get("repair_calls", 0) for result in turns),
            "all_invariants_pass": all("invariants" in result and all(result["invariants"].values()) for result in results),
        },
        "limitations": ["Small synthetic sample, not a statistical quality estimate", "Narration/world fidelity needs human review", "Streaming and full combat are not evaluated", "Transport retries are observed, but network-failure behavior is unit-tested without real failure injection"],
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["totals"]))
    return 0 if report["totals"]["all_invariants_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

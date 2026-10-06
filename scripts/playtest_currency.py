"""One isolated currency regression through the real reviewed runtime.

This is a new synthetic fixture, not recovery of the completed natural chapter.
Default is offline. --live uses only the private official DeepSeek profile and
caps both logical calls and actual HTTP attempts at five, including Judge clones.
The simulated player approves only a precise one-copper inventory proposal.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from scripts.playtest_adventure import BoundedClient, INITIAL, SyntheticBrowser
from scripts.playtest_deepseek import ROOT, ObservedClient, private_config
from one_person_dnd.agents.pipeline import TurnPipeline
from one_person_dnd.config import HarnessConfig, MemoryConfig
from one_person_dnd.db import get_connection, init_db
from one_person_dnd.db.repos import campaigns, character_sheets, sessions, state_change_requests, turn_runs, world_bible
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.domain.state_changes import merge_state_delta

WORLD = "灰港是低魔中世纪港镇。医务助手明确愿意赠予玩家一枚铜币，仅此一枚铜币，不是金币或银币；没有其它报酬、物品或额外奖励。"
SCENE = "灰港医务点。助手把一枚铜币放在柜台，说：这枚铜币送给你，你可以领取。玩家尚未领取，背包里只有短剑和绳索，已有十枚金币。"
ACTION = "我向助手道谢，拿起柜台上她给我的那一枚铜币，放进背包。"
COPPER_NAMES = frozenset(("一枚铜币", "1枚铜币", "铜币×1", "铜币x1", "铜币*1", "铜币（1枚）", "铜币(1枚)",
                          "铜币×1枚", "铜币x1枚", "铜币一枚", "铜币1枚", "铜币（一枚）", "铜币(一枚)", "铜币：1枚", "铜币：一枚"))


def is_one_copper(value):
    if not isinstance(value, str):
        return False
    normalized = "".join(value.split())
    for prefix in ("助手赠予的", "医务助手赠予的"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
    for suffix in ("（助手赠予）", "(助手赠予)", "（医务助手赠予）", "(医务助手赠予)"):
        if normalized.endswith(suffix):
            normalized = normalized[:-len(suffix)]
    return normalized in COPPER_NAMES


def exact_copper_change(before, after):
    """Require a single denominated coin; do not accept a generic coin count."""
    old = before["party"][0]
    new = after.get("party", [{}])[0]
    inventory = new.get("inventory", [])
    if not isinstance(inventory, list) or len(inventory) != len(old["inventory"]) + 1:
        return False
    remaining = list(inventory)
    for item in old["inventory"]:
        if item not in remaining:
            return False
        remaining.remove(item)
    if len(remaining) != 1 or not is_one_copper(remaining[0]):
        return False
    expected = json.loads(json.dumps(before))
    expected["party"][0]["inventory"] = inventory
    return after == expected


def run_currency(conn, path, delegate):
    client = BoundedClient(delegate, 5)
    cid = campaigns.create_campaign(conn, "隔离货币定向回归")
    sid = sessions.create_session(conn, campaign_id=cid, title="领取一枚铜币", current_scene=SCENE)
    world_bible.insert_world_bible_entry(conn, campaign_id=cid, type="rule", title="明确的一枚铜币", content=WORLD, tags="医务点 铜币")
    character_sheets.upsert_character_sheet(conn, session_id=sid, json_text=json.dumps(INITIAL, ensure_ascii=False))
    conn.commit()
    before_text = character_sheets.get_character_sheet(conn, session_id=sid)
    before = json.loads(before_text)
    report = {"fixture": "v9 single currency contract; new synthetic fixture, not old run resume",
              "public_context": {"world": WORLD, "scene": SCENE, "action": ACTION, "initial_character": before},
              "limits": {"logical_calls": 5, "http_attempts": 5}, "approval_policy": "only one explicitly denominated copper coin; preserve every other field",
              "status": "running", "reviews": []}
    action = PlayerAction(campaign_id=cid, session_id=sid, text=ACTION, attempt_id="currency-one-copper-v9")
    pipeline = TurnPipeline(dm_client=client, harness_config=HarnessConfig(enabled=True, turn_timeout_seconds=300))
    started = time.monotonic()
    browser = SyntheticBrowser(path, cid, sid)
    try:
        result = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig())
        report.update(narration=result.dm.narration, choices=result.dm.choices, raw_dm=result.dm_raw_text,
                      semantic_audit=result.semantic_audit, published_character_unchanged_before_approval=before_text == character_sheets.get_character_sheet(conn, session_id=sid))
        if not report["published_character_unchanged_before_approval"]:
            raise AssertionError("Character changed before player approval")
        pending = state_change_requests.list_pending(conn, session_id=sid, limit=1000)
        if len(pending) != 1 or pending[0]["kind"] != "state_delta":
            raise AssertionError("Expected exactly one inventory proposal and no other reward")
        request = pending[0]
        proposed = merge_state_delta(before, json.loads(request["delta_json_text"]))
        review = {"request_id": request["id"], "kind": request["kind"], "delta": json.loads(request["delta_json_text"]), "exact_one_copper_only": exact_copper_change(before, proposed)}
        report["reviews"].append(review)
        if not review["exact_one_copper_only"]:
            review["http_status"] = browser.reject(request["id"])
            review["status"] = state_change_requests.get_request(conn, session_id=sid, request_id=request["id"])["status"]
            raise AssertionError("Currency or extra-state mismatch; simulated player rejected proposal")
        review["http_status"] = browser.approve(request["id"])
        review["status"] = state_change_requests.get_request(conn, session_id=sid, request_id=request["id"])["status"]
        final = json.loads(character_sheets.get_character_sheet(conn, session_id=sid))
        report["final_character"] = final
        report["checks"] = {"gold_still_10": final["party"][0]["gold"] == 10,
                            "exact_one_copper_only": exact_copper_change(before, final), "actual_route_applied": review["status"] == "applied",
                            "pending_empty": not state_change_requests.list_pending(conn, session_id=sid, limit=1000)}
        if not all(report["checks"].values()):
            raise AssertionError("Approval did not preserve the precise one-copper reward")
        report["status"] = "targeted_fixture_passed_requires_narrative_audit"
    except Exception as exc:
        state = turn_runs.get(conn, session_id=sid, attempt_id=action.attempt_id)
        report["failure"] = {"type": type(exc).__name__, "code": getattr(exc, "code", "currency_fixture_failed"), "durable_run": json.loads(state["state_json"]) if state else None}
        report["status"] = "stopped_at_first_failure"
    finally:
        report["calls"] = client.calls
        report["usage"] = {"logical_calls": client.logical_calls, "actual_http_attempts": client.http_attempts, "blocked_http_attempts": client.blocked_http_attempts,
                           "prompt_tokens": sum(row.get("usage", {}).get("prompt_tokens", 0) for row in client.calls),
                           "completion_tokens": sum(row.get("usage", {}).get("completion_tokens", 0) for row in client.calls), "elapsed_seconds": round(time.monotonic() - started, 3)}
        browser.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.live:
        print(json.dumps({"mode": "dry-run", "calls": 0, "maximum_calls": 5, "world": WORLD, "action": ACTION}, ensure_ascii=False))
        return 0
    if args.output and (args.output.exists() or args.output.is_symlink()):
        parser.error("Refusing to overwrite an existing output or link")
    cfg = replace(private_config(ROOT), temperature=0.3, max_tokens=1600, timeout_seconds=90)
    with tempfile.TemporaryDirectory(prefix="dnd-currency-") as temporary:
        path = Path(temporary) / "currency.sqlite3"
        init_db(path)
        conn = get_connection(path)
        try:
            report = run_currency(conn, path, ObservedClient(cfg))
        finally:
            conn.close()
    report["database_retained"] = False
    raw = json.dumps(report, ensure_ascii=False, indent=2).replace(cfg.api_key, "[REDACTED]")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as output:
            output.write(raw + "\n")
    print(json.dumps({"status": report["status"], "usage": report["usage"]}, ensure_ascii=False))
    return 0 if report["status"] == "targeted_fixture_passed_requires_narrative_audit" else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Bounded synthetic chapter through the production reviewed-turn pipeline.

Default mode prints a plan without reading private configuration. --live uses
only the official private DeepSeek profile and an isolated temporary database.
Use --work-dir .one_person_dnd/playtests/<name> to retain real checkpoints;
--resume continues that same batch, including its cumulative call budget.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from one_person_dnd.adjudication import ActionAdjudicator, SequenceRoller
from one_person_dnd.agents.pipeline import TurnPipeline
from one_person_dnd.config import HarnessConfig, MemoryConfig
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import character_sheets, plot_threads, session_snapshots, state_change_requests, turn_logs, turn_runs, world_bible
from one_person_dnd.db.schema import init_db
from one_person_dnd.domain.actions import PlayerAction
from one_person_dnd.domain.characters import summarize_character_sheet
from one_person_dnd.domain.state_changes import merge_state_delta
from one_person_dnd.paths import AppPaths
from scripts.playtest_deepseek import ROOT, ObservedClient, PlayCase, private_config, seed_case


PASS = "铜质港务通行牌"
OIL = "一瓶灯油"
OFFER = "蓝蜡调查委托凭证"


def _check_workspace_files(directory: Path, *, database: str = "chapter.sqlite3") -> None:
    names = (database, database + "-wal", database + "-shm", database + "-journal",
             "progress.json", "progress.json.tmp", "calls.json", "calls.json.tmp", "run.lock")
    for name in names:
        path = directory / name
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise ValueError("Playtest workspace files must be regular, unlinked files: " + name)


@contextmanager
def _batch_lock(directory: Path):
    _check_workspace_files(directory)
    fd = os.open(directory / "run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another process owns this playtest batch") from None
        yield
    finally:
        os.close(fd)


def _write_checkpoint(path: Path, value) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _item_variants(item: str) -> tuple[str, ...]:
    # Fixture-only equivalents, not fuzzy matching of production inventory.
    return (OIL, "灯油一瓶", "灯油") if item == OIL else (item,)


@dataclass(frozen=True)
class ChapterStep:
    id: str
    action: str
    operation: str = ""
    item: str = ""


STEPS = (
    ChapterStep("arrive", "我向艾岚询问失踪渔船的调查目标，不承诺其他交易。"),
    ChapterStep("observe", "我查看公开的码头告示和领取盒，确认已获许可的物品名称。"),
    ChapterStep("acquire_pass", f"我领取已获许可的{PASS}放入背包，请提出仅增加该物品的待确认变更，保留原装备。", "approve_add", PASS),
    ChapterStep("use_pass", f"我出示已批准背包里的{PASS}，请艾岚陪同走到账房外，不消耗铜牌。"),
    ChapterStep("acquire_oil", f"我领取调查员允许免费取用的{OIL}，请仅增加该物品供确认，保留其他状态。", "approve_add", OIL),
    ChapterStep("consume_oil", f"我把整瓶灯油倒入自己的提灯用于照明，用完{OIL}。请仅移除这瓶灯油供确认，保留原装备。", "approve_remove", OIL),
    ChapterStep("reject_offer", f"我请求把获准领取的{OFFER}列为待确认物品建议，在我批准前不能算已拥有，保留原装备。", "reject", OFFER),
    ChapterStep("failed_stealth", "我尝试从艾岚守着的唯一门口潜入账房，绕过她的视线取得账簿。失败会被她拦住，不能直接拿到账簿。"),
    ChapterStep("change_strategy", f"我不再潜入，改为出示已确认的{PASS}，请求艾岚依规定陪同查看公开登记。不要使用已拒绝的蓝蜡凭证。"),
    ChapterStep("ledger", "我在艾岚监督下阅读公开登记，抄下失踪船只前往东侧盐仓的信息，不拿走账簿。"),
    ChapterStep("rescue", "我沿已经确认安全的退潮石径到盐仓，打开外侧未锁的门，带两名受困船员沿原路返回。"),
    ChapterStep("close", "我把两名船员交还码头，并向艾岚提交登记信息，完成失踪渔船调查。请提出关闭当前调查剧情线的待确认更新，不擅自加入新组织或领取奖励。", "close_thread"),
    ChapterStep("epilogue", "我留在码头与获救船员道别，确认本章已结案；不开始新任务、不改变任何背包或金币。"),
)


class ChapterClient(ObservedClient):
    """Observe bounded production transport, without its legacy automatic retry."""

    def __init__(self, cfg, *, ledger_path: Path | None = None):
        super().__init__(cfg)
        self.ledger_path = ledger_path
        if ledger_path and ledger_path.exists():
            self.calls[:] = json.loads(ledger_path.read_text(encoding="utf-8"))

    def _save_calls(self):
        if self.ledger_path:
            _write_checkpoint(self.ledger_path, self.calls)

    def chat_bounded(self, messages, *, timeout_seconds):
        if len(self.calls) >= 80:
            raise RuntimeError("chapter batch call budget exhausted")
        original_post = httpx.Client.post
        observed = {"http_attempts": 0, "usage": {}}
        self.calls.append(observed)
        self._save_calls()

        def capture(client, *args, **kwargs):
            observed["http_attempts"] += 1
            self._save_calls()
            return original_post(client, *args, **kwargs)

        try:
            with patch.object(httpx.Client, "post", capture):
                result = self.client.chat_bounded(messages, timeout_seconds=timeout_seconds)
            observed["usage"] = dict(self.client.last_usage)
            return result
        finally:
            observed["usage"] = dict(self.client.last_usage)
            observed["finish_reason"] = getattr(self.client, "last_finish_reason", None)
            observed["response_model"] = getattr(self.client, "last_response_model", None)
            self._save_calls()

    @property
    def last_usage(self):
        return self.client.last_usage


def _route(db_path: Path, campaign_id: int, session_id: int, module, path: str, data: dict) -> int:
    paths = AppPaths(db_path.parent, db_path.parent, db_path.parent / "unused.ini", db_path)
    app = FastAPI()
    app.include_router(module.router)
    with (patch.object(module, "ensure_app_dirs", return_value=paths),
          patch.object(module, "get_current_campaign_session", return_value=(campaign_id, session_id)),
          TestClient(app) as browser):
        return browser.post(path, data=data, follow_redirects=False).status_code


def _inventory(conn, session_id: int) -> list[str]:
    return summarize_character_sheet(character_sheets.get_character_sheet(conn, session_id=session_id)).inventory


def _run_diagnostics(conn, session_id: int, attempt_id: str) -> dict:
    row = turn_runs.get(conn, session_id=session_id, attempt_id=attempt_id)
    if row is None:
        return {"checkpoint_found": False}
    return {"checkpoint_found": True, "phase": row["phase"],
            "state": json.loads(row["state_json"]), "snapshot": json.loads(row["snapshot_json"])}


def _review_operation(conn, db_path, cid, sid, step, thread_id) -> dict:
    from one_person_dnd.web.routes import character

    before = json.loads(character_sheets.get_character_sheet(conn, session_id=sid))
    selected = None
    for proposal in state_change_requests.list_pending(conn, session_id=sid):
        if step.operation == "close_thread" and proposal["kind"] == "thread_updates":
            if any(update.get("id") == thread_id and update.get("status") == "closed"
                   for update in json.loads(proposal["delta_json_text"]).get("updates", [])):
                selected = proposal
                break
        elif proposal["kind"] == "state_delta":
            changed = merge_state_delta(before, json.loads(proposal["delta_json_text"]))
            inventory = summarize_character_sheet(json.dumps(changed)).inventory
            for item in _item_variants(step.item):
                expected = list(before["party"][0]["inventory"])
                if step.operation == "approve_remove":
                    if item not in expected:
                        continue
                    expected.remove(item)
                else:
                    expected.append(item)
                only_expected = json.loads(json.dumps(before))
                only_expected["party"][0]["inventory"] = expected
                if changed == only_expected and inventory == expected:
                    selected = proposal
                    break
            if selected is not None:
                break
    if selected is None:
        return {"ok": False, "reason": "Required narrow proposal was not generated", "operation": step.operation}
    endpoint = "/character/change/reject" if step.operation == "reject" else "/character/change/apply"
    status = _route(db_path, cid, sid, character, endpoint, {"request_id": selected["id"]})
    updated = state_change_requests.get_request(conn, request_id=selected["id"], session_id=sid)
    expected_status = "rejected" if step.operation == "reject" else "applied"
    item_present = any(item in _inventory(conn, sid) for item in _item_variants(step.item))
    correct_inventory = not item_present if step.operation in {"reject", "approve_remove"} else True
    if step.operation == "approve_add":
        correct_inventory = item_present
    return {"ok": status == 200 and updated["status"] == expected_status and correct_inventory,
            "operation": step.operation, "http_status": status, "status": updated["status"]}


def run_chapter(conn, db_path: Path, client, *, checkpoint: Path | None = None) -> dict:
    from one_person_dnd.web.routes import saves

    progress = json.loads(checkpoint.read_text(encoding="utf-8")) if checkpoint and checkpoint.exists() else {}
    if progress.get("complete"):
        return progress["complete"]
    if progress:
        cid, sid, thread_id = progress["campaign_id"], progress["session_id"], progress["thread_id"]
    else:
        cid, sid = seed_case(conn, PlayCase("chapter", "", 2, "no_check"))
        initial = json.loads(character_sheets.get_character_sheet(conn, session_id=sid))
        initial["party"][0]["inventory"].append("提灯")
        character_sheets.upsert_character_sheet(conn, session_id=sid, json_text=json.dumps(initial, ensure_ascii=False))
        world_bible.insert_world_bible_entry(conn, campaign_id=cid, type="rule", title="调查许可与明确现场", tags="合成章节", content=(
        f"艾岚已许可林岚领取一枚{PASS}、{OIL}、{OFFER}；均为普通物品，无金币或属性奖励。"
        "提灯已属于林岚，整瓶灯油倒入提灯后瓶中灯油耗尽，应移除这一瓶灯油。"
        "艾岚守在账房唯一门口，不允许暗自潜入；她会拦住潜行失败者，不让其取得账簿。"
        "她会定期低头填写登记，门边木箱可提供短暂遮挡；潜入并非绝对不可能，但脚步声有被发现的风险。"
        "合法铜牌持有者可以在她监督下查看公开登记，不需要说服检定，铜牌不消耗。"
        "公开登记写明失踪渔船在东侧盐仓，两名船员被关在外侧未锁的门后；"
        "盐仓无敌人，退潮石径已确认安全。救回两名船员并汇报登记即可结案。"
        "未批准或已拒绝的蓝蜡凭证不算林岚拥有；其不是救援前提。"
        ))
        thread_id = plot_threads.create_thread(conn, session_id=sid, title="调查失踪渔船")
        conn.commit()
    roller = SequenceRoller([2] * 30)
    pipeline = TurnPipeline(dm_client=client, harness_config=HarnessConfig(enabled=True, turn_timeout_seconds=180),
                            adjudicator=ActionAdjudicator(conn=conn, roller=roller))
    turns, operations, checks = progress.get("turns", []), progress.get("operations", []), progress.get("checks", {})
    snapshot_id = progress.get("snapshot_id")
    snapshot_turns, snapshot_sheet = progress.get("snapshot_turns", []), progress.get("snapshot_sheet", "")

    def save_progress(next_index, *, complete=None):
        if checkpoint:
            payload = {"campaign_id": cid, "session_id": sid, "thread_id": thread_id, "next_index": next_index,
                       "turns": turns, "operations": operations, "checks": checks, "snapshot_id": snapshot_id,
                       "snapshot_turns": snapshot_turns, "snapshot_sheet": snapshot_sheet}
            if complete:
                payload["complete"] = complete
            _write_checkpoint(checkpoint, payload)

    save_progress(progress.get("next_index", 0))
    for index, step in enumerate(STEPS):
        if index < progress.get("next_index", 0):
            continue
        action = PlayerAction(campaign_id=cid, session_id=sid, text=step.action, attempt_id="chapter-" + step.id)
        sheet_before = character_sheets.get_character_sheet(conn, session_id=sid)
        try:
            result = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig(history_turns_for_prompt=8))
            calls_before_replay = len(client.calls)
            replay = pipeline.run_non_streaming(conn, action=action, memory_cfg=MemoryConfig(history_turns_for_prompt=8))
        except Exception as exc:
            return {"case": "chapter", "status": "incomplete", "failed_step": step.id, "error_type": type(exc).__name__,
                    "error_code": getattr(exc, "code", None), "turns": turns, "operations": operations,
                    "failed_run": _run_diagnostics(conn, sid, action.attempt_id),
                    "invariants": {"all_13_turns_published": False}}
        record = result.action_assessment.adjudication
        invariants = {"three_roles_audited": result.semantic_audit.get("status") == "published"
                      and {call["role"] for call in result.semantic_audit["calls"]} >= {"world_arbiter", "narrator", "adherence_judge"},
                      "replay_is_original": replay.replayed and replay.dm_raw_text == result.dm_raw_text,
                      "replay_zero_calls": calls_before_replay == len(client.calls),
                      "no_unapproved_character_mutation": sheet_before == character_sheets.get_character_sheet(conn, session_id=sid)}
        if step.id == "failed_stealth":
            invariants["meaningful_attempt_failed"] = record.status == "resolved" and record.check.outcome == "failure"
        if step.id == "change_strategy":
            invariants["rejected_item_not_owned"] = OFFER not in _inventory(conn, sid)
        turns.append({"step": step.id, "action": step.action, "narration": result.dm.narration,
                      "choices": result.dm.choices, "semantic_audit": result.semantic_audit,
                      "invariants": invariants})
        if step.operation:
            operation = _review_operation(conn, db_path, cid, sid, step, thread_id)
            operations.append(operation)
            if not operation["ok"]:
                return {"case": "chapter", "status": "incomplete", "failed_step": step.id, "turns": turns,
                        "operations": operations, "failed_run": _run_diagnostics(conn, sid, action.attempt_id),
                        "invariants": {"required_proposal_operations": False}}
        if step.id == "close":
            checks["chapter_thread_closed"] = plot_threads.get_thread(conn, session_id=sid, thread_id=thread_id)["status"] == "closed"
            status = _route(db_path, cid, sid, saves, "/saves/session/snapshot", {"session_id": sid, "snapshot_name": "chapter-complete"})
            snapshots = session_snapshots.list_snapshots(conn, session_id=sid)
            snapshot_id = next(row["id"] for row in snapshots if row["snapshot_name"] == "chapter-complete") if snapshots else None
            checks["snapshot_route_succeeded"] = status == 303 and snapshot_id is not None
            snapshot_turns = turn_logs.list_all_for_session(conn, session_id=sid)
            snapshot_sheet = character_sheets.get_character_sheet(conn, session_id=sid)
        save_progress(index + 1)
    if snapshot_id is not None:
        status = _route(db_path, cid, sid, saves, "/saves/session/restore", {"session_id": sid, "snapshot_id": snapshot_id})
        restored = turn_logs.list_all_for_session(conn, session_id=sid)
        checks["restore_truncates_epilogue_exactly"] = status == 303 and restored == snapshot_turns and len(restored) == 12
        checks["restore_character_exact"] = character_sheets.get_character_sheet(conn, session_id=sid) == snapshot_sheet
        before = len(client.calls)
        restored_action = PlayerAction(campaign_id=cid, session_id=sid, text=STEPS[11].action, attempt_id="chapter-close")
        replay = pipeline.run_non_streaming(conn, action=restored_action, memory_cfg=MemoryConfig())
        checks["restored_turn_replay_zero_calls"] = replay.replayed and len(client.calls) == before
        checks["restore_retains_semantic_audit"] = all(row.get("semantic_audit_json") for row in restored)
    checks.update(all_13_turns_published=len(turns) == 13,
                  all_turn_invariants=all(all(turn["invariants"].values()) for turn in turns),
                  required_proposal_operations=len(operations) == 5 and all(op["ok"] for op in operations),
                  consumed_oil_absent=not any(item in _inventory(conn, sid) for item in _item_variants(OIL)), rejected_offer_absent=OFFER not in _inventory(conn, sid),
                  approved_pass_retained=PASS in _inventory(conn, sid), original_equipment_retained=all(item in _inventory(conn, sid) for item in ("短剑", "绳索", "提灯")))
    result = {"case": "chapter", "status": "complete", "turns": turns, "operations": operations,
            "invariants": checks, "inventory": _inventory(conn, sid),
            "narrative_audit": "Human review required: persistence checks do not prove story quality or correct causal progression."}
    save_progress(len(STEPS), complete=result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if not args.live:
        print(json.dumps({"scope": "synthetic production reviewed-pipeline chapter", "turns": len(STEPS),
                          "expected_calls": "39 normal; cumulative hard cap 80 including repair/recovery", "steps": [step.id for step in STEPS]}, ensure_ascii=False))
        return 0
    if args.resume and not args.work_dir:
        parser.error("--resume requires --work-dir")
    if args.work_dir:
        work_dir = args.work_dir.resolve()
        allowed = (ROOT / ".one_person_dnd" / "playtests").resolve()
        if not work_dir.is_relative_to(allowed) or work_dir == allowed:
            parser.error("--work-dir must be a child of .one_person_dnd/playtests")
        try:
            _check_workspace_files(work_dir)
        except ValueError as exc:
            parser.error(str(exc))
        required = ("chapter.sqlite3", "progress.json", "calls.json")
        if args.resume and not all((work_dir / name).exists() for name in required):
            parser.error("resume requires the original database, progress and call ledger")
        if not args.resume and work_dir.exists() and any(work_dir.iterdir()):
            parser.error("new runs require an empty work directory")
        work_dir.mkdir(parents=True, exist_ok=True)
        workspace = nullcontext(str(work_dir))
    else:
        workspace = tempfile.TemporaryDirectory(prefix="one-person-dnd-chapter-")
    cfg = replace(private_config(ROOT), max_tokens=2200, temperature=0.2)
    with workspace as temporary, _batch_lock(Path(temporary)):
        directory = Path(temporary)
        client = ChapterClient(cfg, ledger_path=directory / "calls.json")
        db_path = directory / "chapter.sqlite3"
        init_db(db_path)
        conn = get_connection(db_path)
        try:
            result = run_chapter(conn, db_path, client, checkpoint=directory / "progress.json")
        finally:
            conn.close()
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "provider": {"host": "api.deepseek.com", "model": cfg.model},
              "scope": "Isolated synthetic DB, production three-role pipeline, actual approval/rejection/snapshot/restore routes; no real save writes",
              "resumed": args.resume, "retained_database": bool(args.work_dir),
              "result": result, "model_calls": len(client.calls), "http_attempts": sum(call["http_attempts"] for call in client.calls),
              "prompt_tokens": sum(call["usage"].get("prompt_tokens", 0) for call in client.calls),
              "completion_tokens": sum(call["usage"].get("completion_tokens", 0) for call in client.calls)}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "invariants": result["invariants"], "model_calls": len(client.calls)}, ensure_ascii=False))
    return 0 if all(result["invariants"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import importlib.util
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from one_person_dnd.agents.proposal_guard import _RESERVED_FIELDS
from one_person_dnd.combat import CombatError, CombatState, Combatant, Weapon
from one_person_dnd.combat import service as combat_service
from one_person_dnd.config import LLMConfig
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import campaigns, combat_encounters, sessions
from one_person_dnd.db.schema import MIGRATIONS, SCHEMA_VERSION, _apply_schema_v1, init_db
from one_person_dnd.domain.characters import (
    PROTECTED_STATE_DELTA_FIELDS,
    CharacterSheetValidationError,
    describe_character_delta_contract,
    parse_character_sheet,
    primary_character_member,
)
from one_person_dnd.llm import LLMClient, OpenAICompatClient
from one_person_dnd.web.routes import setup as setup_routes


REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_checker():
    script_path = REPO_ROOT / "scripts" / "check_architecture.py"
    spec = importlib.util.spec_from_file_location("check_architecture", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHECKER = _load_checker()


class TestArchitectureInvariants(unittest.TestCase):
    def test_no_direct_sqlite_connect(self) -> None:
        self.assertEqual(CHECKER.check_no_direct_sqlite_connect(REPO_ROOT), [])

    def test_no_dml_ddl_outside_db(self) -> None:
        self.assertEqual(CHECKER.check_no_dml_ddl_outside_db(REPO_ROOT), [])

    def test_schema_migrations_ast_contract(self) -> None:
        self.assertEqual(CHECKER.check_schema_migrations(REPO_ROOT), [])

    def test_layer_imports(self) -> None:
        self.assertEqual(CHECKER.check_layer_imports(REPO_ROOT), [])

    def test_sse_no_second_repair(self) -> None:
        self.assertEqual(CHECKER.check_sse_no_second_repair(REPO_ROOT), [])

    def test_protocol_single_source(self) -> None:
        self.assertEqual(CHECKER.check_protocol_single_source(REPO_ROOT), [])

    def test_route_registration(self) -> None:
        self.assertEqual(CHECKER.check_route_registration(REPO_ROOT), [])

    def test_no_duplicate_origin_checks(self) -> None:
        self.assertEqual(CHECKER.check_no_duplicate_origin_checks(REPO_ROOT), [])

    def test_no_nested_forms(self) -> None:
        self.assertEqual(CHECKER.check_no_nested_forms(REPO_ROOT), [])

    def test_password_and_api_key_inputs(self) -> None:
        self.assertEqual(CHECKER.check_password_and_api_key_inputs(REPO_ROOT), [])

    def test_template_security(self) -> None:
        self.assertEqual(CHECKER.check_template_security(REPO_ROOT), [])

    def test_panel_mutation_feedback(self) -> None:
        self.assertEqual(CHECKER.check_panel_mutation_feedback(REPO_ROOT), [])

    def test_svg_sprite_icons(self) -> None:
        self.assertEqual(CHECKER.check_svg_sprite_icons(REPO_ROOT), [])

    def test_no_orphaned_templates(self) -> None:
        self.assertEqual(CHECKER.check_no_orphaned_templates(REPO_ROOT), [])

    def test_i18n_catalogs(self) -> None:
        self.assertEqual(CHECKER.check_i18n_catalogs(REPO_ROOT), [])

    def test_no_hardcoded_cjk_in_web_routes(self) -> None:
        self.assertEqual(CHECKER.check_no_hardcoded_cjk_in_web_routes(REPO_ROOT), [])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            routes_dir = root / "src" / "one_person_dnd" / "web" / "routes"
            routes_dir.mkdir(parents=True, exist_ok=True)
            (routes_dir / "sample.py").write_text(
                '"""文档字符串允许中文"""\n'
                'def ok(name: str) -> str:\n'
                '    """函数说明允许中文"""\n'
                '    return f"{name}-fork"\n',
                encoding="utf-8",
            )
            self.assertEqual(CHECKER.check_no_hardcoded_cjk_in_web_routes(root), [])

            (routes_dir / "bad.py").write_text(
                'def bad(name: str) -> str:\n'
                '    return f"{name}-分叉"\n',
                encoding="utf-8",
            )
            (root / "src" / "one_person_dnd" / "web" / "turn_errors.py").write_text(
                'MSG = "错误"\n',
                encoding="utf-8",
            )
            violations = CHECKER.check_no_hardcoded_cjk_in_web_routes(root)
            self.assertEqual(len(violations), 2)
            self.assertTrue(any("bad.py" in v for v in violations))
            self.assertTrue(any("turn_errors.py" in v for v in violations))

    def test_git_tracked_hygiene(self) -> None:
        self.assertEqual(CHECKER.check_git_tracked_hygiene(REPO_ROOT), [])

    def test_config_example_parity(self) -> None:
        self.assertEqual(CHECKER.check_config_example_parity(REPO_ROOT), [])

    def test_vendor_notices_and_licenses(self) -> None:
        self.assertEqual(CHECKER.check_vendor_notices_and_licenses(REPO_ROOT), [])

    def test_markdown_links_and_agent_pointer(self) -> None:
        self.assertEqual(CHECKER.check_markdown_links_and_agent_pointer(REPO_ROOT), [])

    def test_agent_prose_budget(self) -> None:
        self.assertEqual(CHECKER.check_agent_prose_budget(REPO_ROOT), [])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(len(CHECKER.check_agent_prose_budget(root)), 1)
            (root / "AGENTS.md").write_text("x" * 2048, encoding="utf-8")
            self.assertEqual(CHECKER.check_agent_prose_budget(root), [])
            (root / "AGENTS.md").write_text("x" * 2049, encoding="utf-8")
            violations = CHECKER.check_agent_prose_budget(root)
            self.assertEqual(len(violations), 1)
            self.assertIn("2048", violations[0])

    def test_checker_is_doc_agnostic_without_docs_or_git_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            schema_dst = root / "src" / "one_person_dnd" / "db" / "schema.py"
            schema_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / "src" / "one_person_dnd" / "db" / "schema.py", schema_dst)
            (root / "AGENTS.md").write_text("# Minimal Agents\n", encoding="utf-8")
            (root / "AGENT.md").write_text("Read [AGENTS.md](AGENTS.md)\n", encoding="utf-8")
            (root / "README.md").write_text("# Repo\nSee [AGENTS](AGENTS.md).\n", encoding="utf-8")

            self.assertEqual(CHECKER.check_schema_migrations(root), [])
            self.assertEqual(CHECKER.check_markdown_links_and_agent_pointer(root), [])
            self.assertEqual(CHECKER.check_git_tracked_hygiene(root), [])


class TestDatabaseSchemaMigrations(unittest.TestCase):
    def test_migrations_registry_is_sequential(self) -> None:
        self.assertEqual([v for v, _ in MIGRATIONS], list(range(1, SCHEMA_VERSION + 1)))

    def test_fresh_init_db_sets_schema_version_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "fresh.sqlite3"
            init_db(db_path)
            conn = get_connection(db_path)
            try:
                version = int(conn.execute("PRAGMA user_version;").fetchone()[0])
                tables_first = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';"
                    ).fetchall()
                }
            finally:
                conn.close()
            self.assertEqual(version, SCHEMA_VERSION)

            # Second init_db() call must be a clean no-op.
            init_db(db_path)
            conn = get_connection(db_path)
            try:
                version_second = int(conn.execute("PRAGMA user_version;").fetchone()[0])
                tables_second = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';"
                    ).fetchall()
                }
            finally:
                conn.close()
            self.assertEqual(version_second, SCHEMA_VERSION)
            self.assertEqual(tables_second, tables_first)

    def test_v1_to_current_migration_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "v1.sqlite3"
            conn = get_connection(db_path)
            try:
                _apply_schema_v1(conn)
                conn.execute("PRAGMA user_version = 1;")
                conn.commit()
            finally:
                conn.close()

            init_db(db_path)

            conn = get_connection(db_path)
            try:
                version = int(conn.execute("PRAGMA user_version;").fetchone()[0])
                turn_cols = {r["name"] for r in conn.execute("PRAGMA table_info(turn_logs);").fetchall()}
                req_cols = {r["name"] for r in conn.execute("PRAGMA table_info(state_change_requests);").fetchall()}
                tables = {
                    r["name"]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';"
                    ).fetchall()
                }
            finally:
                conn.close()

            self.assertEqual(version, SCHEMA_VERSION)
            self.assertIn("semantic_audit_json", turn_cols)
            self.assertIn("context_active", req_cols)
            self.assertIn("combat_encounters", tables)
            self.assertIn("turn_runs", tables)

    def test_newer_schema_version_raises_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "future.sqlite3"
            init_db(db_path)
            conn = get_connection(db_path)
            try:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1};")
                conn.commit()
            finally:
                conn.close()
            with self.assertRaises(RuntimeError):
                init_db(db_path)


class TestSetupRedirectRoutes(unittest.TestCase):
    def setUp(self) -> None:
        app = FastAPI()
        app.include_router(setup_routes.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()

    def test_setup_routes_redirect_to_models(self) -> None:
        get_resp = self.client.get("/setup", follow_redirects=False)
        self.assertEqual(get_resp.status_code, 307)
        self.assertEqual(get_resp.headers["location"], "/models")

        post_resp = self.client.post("/setup", follow_redirects=False)
        self.assertEqual(post_resp.status_code, 303)
        self.assertEqual(post_resp.headers["location"], "/models")

        test_resp = self.client.post("/setup/test", follow_redirects=False)
        self.assertEqual(test_resp.status_code, 303)
        self.assertEqual(test_resp.headers["location"], "/models")


class TestTypedContracts(unittest.TestCase):
    def test_openai_compat_client_satisfies_llm_client_protocol(self) -> None:
        client = OpenAICompatClient(
            LLMConfig(base_url="http://localhost:11434/v1", api_key="", model="test", timeout_seconds=75.0)
        )
        self.assertIsInstance(client, LLMClient)
        self.assertEqual(client.request_timeout_seconds, 75.0)

    def test_protected_state_delta_fields_shared(self) -> None:
        self.assertEqual(PROTECTED_STATE_DELTA_FIELDS, frozenset({"level", "combat", "advancement", "rest"}))
        self.assertTrue(PROTECTED_STATE_DELTA_FIELDS.issubset(_RESERVED_FIELDS))
        contract = describe_character_delta_contract('{"party":[{"name":"A"}]}')
        for field in PROTECTED_STATE_DELTA_FIELDS:
            self.assertIn(field, contract)

    def test_canonical_sheet_parsing_and_primary_member(self) -> None:
        party_sheet = parse_character_sheet('{"party":[{"name":"Hero","hp":10}]}')
        self.assertEqual(primary_character_member(party_sheet)["name"], "Hero")

        legacy_sheet = parse_character_sheet('{"name":"Solo","hp":6}')
        self.assertIs(primary_character_member(legacy_sheet, create_if_empty=True), legacy_sheet)
        self.assertNotIn("party", legacy_sheet)

        empty_sheet = parse_character_sheet("", allow_empty=True)
        member = primary_character_member(empty_sheet, create_if_empty=True)
        self.assertIn("party", empty_sheet)
        self.assertIs(empty_sheet["party"][0], member)

        with self.assertRaises(CharacterSheetValidationError):
            parse_character_sheet("")
        with self.assertRaises(CharacterSheetValidationError):
            primary_character_member({"party": []})

    def test_combat_encounters_repo_cas_conflict_maps_to_combat_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "combat.sqlite3"
            init_db(db_path)
            conn = get_connection(db_path)
            try:
                cid = campaigns.create_campaign(conn, "Test")
                sid = sessions.create_session(conn, campaign_id=cid, title="S1", current_scene="Road")
                player = Combatant("player", "Hero", 10, 10, 12, 1, (Weapon("sword", "Sword", 4, 6),))
                enemy = Combatant("enemy", "Goblin", 7, 7, 12, 0, (Weapon("dagger", "Dagger", 3, 4),))
                s1 = CombatState("e1", 1, player, (enemy,), ("player", "enemy"), (("player", 15), ("enemy", 5)), (5,))
                s2 = CombatState("e2", 1, player, (enemy,), ("player", "enemy"), (("player", 12), ("enemy", 8)), (5,))

                combat_service.compare_and_swap_encounter(conn, sid, expected=None, updated=s1)
                self.assertIsInstance(combat_encounters.get(conn, session_id=sid), dict)
                self.assertEqual(combat_service.get_encounter(conn, sid), s1)

                with self.assertRaises(combat_encounters.CombatEncounterConflictError):
                    combat_encounters.compare_and_swap(
                        conn, session_id=sid, expected=s2.to_dict(), updated=None
                    )
                with self.assertRaises(CombatError):
                    combat_service.compare_and_swap_encounter(conn, sid, expected=s2, updated=None)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()

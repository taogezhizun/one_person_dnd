from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from one_person_dnd.config import AppState, load_app_state, save_app_state
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import campaigns, character_sheets, sessions, state_change_requests, turn_logs
from one_person_dnd.paths import ensure_app_dirs
from one_person_dnd.web.app import create_app


class IsolatedDataRecoveryTests(unittest.TestCase):
    def test_online_backup_restores_data_and_config_without_copying_live_wal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original, restored = root / "original", root / "restored"
            with patch.dict(os.environ, {"DND_DATA_DIR": str(original), "DND_CONFIG_PATH": "", "DND_AUTH_REQUIRED": "0"}):
                create_app()
                source_paths = ensure_app_dirs()
                source = get_connection(source_paths.db_path)
                self.addCleanup(source.close)
                campaign = campaigns.create_campaign(source, "Synthetic backup fixture")
                session = sessions.create_session(source, campaign_id=campaign, title="Recovery", current_scene="Stone bridge")
                character_sheets.upsert_character_sheet(source, session_id=session, json_text=json.dumps({"name": "Traveler", "hp": 8, "max_hp": 10, "inventory": ["Rope"]}))
                turn_logs.insert_turn_log(source, session_id=session, turn_index=0, player_text="Inspect bridge", dm_text="Synthetic story", dice_events_json="[]")
                state_change_requests.create_request(source, session_id=session, turn_index=0, kind="state_delta", delta_json_text='{"gold":3}')
                source.commit()
                save_app_state(source_paths.config_path, AppState(active_campaign_id=campaign, active_session_id=session))
                expected_dump = list(source.iterdump())
                self.assertGreater(Path(str(source_paths.db_path) + "-wal").stat().st_size, 0)

                restored.mkdir()
                target_path = restored / source_paths.db_path.name
                with closing(get_connection(target_path)) as target:
                    source.backup(target)
                shutil.copy2(source_paths.config_path, restored / "api_config.ini")
                source.close()

            with patch.dict(os.environ, {"DND_DATA_DIR": str(restored), "DND_CONFIG_PATH": "", "DND_AUTH_REQUIRED": "0"}):
                create_app()
                target_paths = ensure_app_dirs()
                target = get_connection(target_paths.db_path)
                self.addCleanup(target.close)
                self.assertEqual(list(target.iterdump()), expected_dump)
                self.assertEqual(target.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(target.execute("PRAGMA foreign_key_check").fetchall(), [])
                recovered = load_app_state(target_paths.config_path)
                self.assertEqual((recovered.active_campaign_id, recovered.active_session_id), (campaign, session))
                self.assertEqual(len(turn_logs.list_turn_logs(target, session_id=session)), 1)
                self.assertEqual(len(state_change_requests.list_pending(target, session_id=session)), 1)
                self.assertNotEqual(target_paths.db_path, source_paths.db_path)
                target.close()


if __name__ == "__main__":
    unittest.main()

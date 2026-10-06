import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from one_person_dnd.paths import ensure_app_dirs, get_app_paths


class TestDeploymentPaths(unittest.TestCase):
    def test_default_paths_remain_project_local(self) -> None:
        with patch.dict(os.environ, {"DND_DATA_DIR": "", "DND_CONFIG_PATH": ""}):
            paths = get_app_paths()
        self.assertEqual(paths.app_dir, paths.project_root / ".one_person_dnd")
        self.assertEqual(paths.db_path, paths.app_dir / "one_person_dnd.sqlite3")
        self.assertEqual(paths.config_path, paths.project_root / "api_config.ini")

    def test_data_override_isolates_both_config_and_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary).resolve() / "persistent"
            with patch.dict(os.environ, {"DND_DATA_DIR": str(data), "DND_CONFIG_PATH": ""}):
                paths = ensure_app_dirs()
            self.assertEqual(paths.app_dir, data)
            self.assertEqual(paths.config_path, data / "api_config.ini")
            self.assertEqual(paths.db_path, data / "one_person_dnd.sqlite3")
            self.assertTrue(data.is_dir())
            self.assertFalse(paths.config_path.exists())
            self.assertFalse(paths.db_path.exists())

    def test_config_override_is_independent_and_parent_created(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            config = root / "configuration" / "private.ini"
            with patch.dict(os.environ, {"DND_DATA_DIR": str(root / "data"), "DND_CONFIG_PATH": str(config)}):
                paths = ensure_app_dirs()
            self.assertEqual(paths.config_path, config)
            self.assertTrue(config.parent.is_dir())
            self.assertFalse(config.exists())

    def test_relative_override_resolves_at_call_time(self) -> None:
        with patch.dict(os.environ, {"DND_DATA_DIR": "isolated-data", "DND_CONFIG_PATH": "isolated.ini"}):
            paths = get_app_paths()
        self.assertEqual(paths.app_dir, Path("isolated-data").resolve())
        self.assertEqual(paths.config_path, Path("isolated.ini").resolve())


if __name__ == "__main__":
    unittest.main()

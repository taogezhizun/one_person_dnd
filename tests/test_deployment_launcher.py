from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from one_person_dnd.config import ServerConfig
from one_person_dnd.launcher import main
from one_person_dnd.paths import AppPaths


class TestDeploymentPort(unittest.TestCase):
    def _launch(self, port_env: str, args: list[str]):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = AppPaths(root, root / "data", root / "data/config.ini", root / "data/db.sqlite3")
            app = object()
            with (
                patch.dict(os.environ, {"PORT": port_env}),
                patch("one_person_dnd.launcher.ensure_app_dirs", return_value=paths),
                patch("one_person_dnd.launcher.load_server_config", return_value=ServerConfig()),
                patch("one_person_dnd.launcher.create_app", return_value=app),
                patch("one_person_dnd.launcher.uvicorn.run") as server,
            ):
                main(["--no-browser", *args])
                return server.call_args.kwargs

    def test_platform_port_is_respected(self) -> None:
        self.assertEqual(self._launch("10000", [])["port"], 10000)

    def test_explicit_cli_port_wins(self) -> None:
        self.assertEqual(self._launch("10000", ["--port", "8123"])["port"], 8123)

    def test_invalid_port_fails_before_server_starts(self) -> None:
        for value in ("", "secret-looking-invalid-value", "0", "65536"):
            with self.subTest(value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self._launch(value, [])


if __name__ == "__main__":
    unittest.main()

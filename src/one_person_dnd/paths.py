from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    project_root: Path
    app_dir: Path
    config_path: Path
    db_path: Path


def get_app_paths() -> AppPaths:
    """
    Prefer project-local config unless deployment paths are explicitly provided:

    - Config: <project_root>/api_config.ini
    - Runtime data (DB): <project_root>/.one_person_dnd/one_person_dnd.sqlite3
    - DND_DATA_DIR moves data and the default config into a persistent directory.
    - DND_CONFIG_PATH overrides the config path independently.
    """
    # src/one_person_dnd/paths.py -> project_root is three levels up
    #   paths.py -> one_person_dnd -> src -> project_root
    project_root = Path(__file__).resolve().parents[2]
    data_override = os.environ.get("DND_DATA_DIR", "").strip()
    config_override = os.environ.get("DND_CONFIG_PATH", "").strip()
    app_dir = Path(data_override).expanduser().resolve() if data_override else project_root / ".one_person_dnd"
    if config_override:
        config_path = Path(config_override).expanduser().resolve()
    else:
        config_path = (app_dir if data_override else project_root) / "api_config.ini"

    return AppPaths(
        project_root=project_root,
        app_dir=app_dir,
        config_path=config_path,
        db_path=app_dir / "one_person_dnd.sqlite3",
    )


def ensure_app_dirs() -> AppPaths:
    paths = get_app_paths()
    paths.app_dir.mkdir(parents=True, exist_ok=True)
    paths.config_path.parent.mkdir(parents=True, exist_ok=True)
    return paths

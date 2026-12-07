from __future__ import annotations

from pathlib import Path

from fastapi.templating import Jinja2Templates

from one_person_dnd.config import AppState, LLMConfig, load_app_state, load_llm_config, save_app_state
from one_person_dnd.db import get_connection
from one_person_dnd.db.defaults import (
    DEFAULT_CAMPAIGN_NAME,
    DEFAULT_LLM_PROFILE_NAME,
    DEFAULT_SCENE,
    DEFAULT_SESSION_TITLE,
)
from one_person_dnd.db.repos import app_settings, campaigns, llm_profiles, sessions
from one_person_dnd.paths import ensure_app_dirs
from one_person_dnd.web.labels import register_jinja_globals
from one_person_dnd.web.localization import localization_context

WEB_DIR = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"), context_processors=[localization_context])

# Single source of truth for the UI's coded display labels (see
# `one_person_dnd.web.labels`). Registered as Chinese globals for standalone
# template compatibility; request rendering replaces them with localized maps.
# Jinja partials reference those stable names, and `base.html` serializes the
# request-localized maps for the streaming renderer in app.js.
register_jinja_globals(templates.env)

ACTIVE_LLM_PROFILE_KEY = "active_llm_profile_id"


def ensure_default_campaign_session() -> tuple[int, int]:
    """
    Ensure at least one campaign + one session exists.
    Return (campaign_id, session_id) of the first ones.
    """
    paths = ensure_app_dirs()
    conn = get_connection(paths.db_path)
    try:
        campaign_id = campaigns.get_first_campaign_id(conn)
        if campaign_id is None:
            campaign_id = campaigns.create_campaign(conn, DEFAULT_CAMPAIGN_NAME)
            session_id = sessions.create_session(
                conn, campaign_id=campaign_id, title=DEFAULT_SESSION_TITLE, current_scene=DEFAULT_SCENE
            )
            conn.commit()
            return campaign_id, session_id

        session_id = sessions.get_first_session_id(conn, campaign_id)
        if session_id is None:
            session_id = sessions.create_session(
                conn, campaign_id=campaign_id, title=DEFAULT_SESSION_TITLE, current_scene=DEFAULT_SCENE
            )
            conn.commit()
            return campaign_id, session_id
        return campaign_id, session_id
    finally:
        conn.close()


def get_current_campaign_session() -> tuple[int, int]:
    """
    Determine the currently selected (campaign_id, session_id) from api_config.ini [app].
    Falls back to the first campaign/session, creating defaults if necessary.
    """
    paths = ensure_app_dirs()
    default_campaign_id, _default_session_id = ensure_default_campaign_session()
    state = load_app_state(paths.config_path)

    conn = get_connection(paths.db_path)
    try:
        campaign_id = state.active_campaign_id or default_campaign_id
        if not campaigns.campaign_exists(conn, campaign_id):
            campaign_id = default_campaign_id

        session_id = state.active_session_id
        if session_id is not None:
            if sessions.session_exists_under_campaign(conn, session_id=session_id, campaign_id=campaign_id):
                return campaign_id, session_id

        session_id = sessions.get_first_session_id(conn, campaign_id)
        if session_id is None:
            session_id = sessions.create_session(
                conn, campaign_id=campaign_id, title=DEFAULT_SESSION_TITLE, current_scene=DEFAULT_SCENE
            )
            conn.commit()
    finally:
        conn.close()

    save_app_state(paths.config_path, AppState(active_campaign_id=campaign_id, active_session_id=session_id))
    return campaign_id, session_id


def ensure_default_llm_profile_from_ini() -> None:
    """
    If no LLM profiles exist in DB, and api_config.ini has [llm] configured,
    import it as a default profile and set it active.
    """
    paths = ensure_app_dirs()
    conn = get_connection(paths.db_path)
    try:
        existing = llm_profiles.list_profiles(conn)
        if existing:
            return
        ini_cfg = load_llm_config(paths.config_path)
        if ini_cfg is None:
            return
        profile_id = llm_profiles.create_profile(
            conn,
            name=DEFAULT_LLM_PROFILE_NAME,
            provider=(ini_cfg.provider or "openai_compat"),
            base_url=ini_cfg.base_url,
            api_key=ini_cfg.api_key,
            model=ini_cfg.model,
            timeout_seconds=ini_cfg.timeout_seconds,
        )
        app_settings.set(conn, ACTIVE_LLM_PROFILE_KEY, str(profile_id))
        conn.commit()
    finally:
        conn.close()


def load_active_llm_config() -> LLMConfig | None:
    """
    Prefer DB profiles. Fall back to api_config.ini [llm] if no active profile.
    """
    ensure_default_llm_profile_from_ini()
    paths = ensure_app_dirs()
    conn = get_connection(paths.db_path)
    try:
        active_id = app_settings.get(conn, ACTIVE_LLM_PROFILE_KEY)
        if active_id:
            try:
                pid = int(active_id)
            except Exception:
                pid = 0
            if pid:
                row = llm_profiles.get_profile(conn, pid)
                if row:
                    return LLMConfig(
                        provider=(row.get("provider") or "openai_compat"),
                        base_url=(row.get("base_url") or ""),
                        api_key=(row.get("api_key") or ""),
                        model=(row.get("model") or ""),
                        timeout_seconds=float(row.get("timeout_seconds") or 60.0),
                    )
    finally:
        conn.close()

    # fallback (legacy)
    return load_llm_config(paths.config_path)

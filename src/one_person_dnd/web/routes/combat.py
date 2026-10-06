from __future__ import annotations

import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from one_person_dnd.combat import CombatAction, CombatError, Combatant, Weapon, default_configuration
from one_person_dnd.combat import service
from one_person_dnd.db import get_connection
from one_person_dnd.db.repos import character_sheets
from one_person_dnd.domain.characters import summarize_character_sheet
from one_person_dnd.paths import ensure_app_dirs
from one_person_dnd.web.localization import locale_for
from one_person_dnd.web.state_notices import state_error_notice
from one_person_dnd.web.routes.common import get_current_campaign_session, templates

router = APIRouter()


def _number(form, key: str, fallback: int) -> int:
    try:
        return int(form.get(key, fallback))
    except (ValueError, TypeError) as exc:
        raise CombatError(f"{key} needs a whole number") from exc


def _weapon(form, prefix: str, *, ranged: bool = False) -> Weapon:
    return Weapon(
        id=f"{prefix}-weapon", name=str(form.get(f"{prefix}_weapon_name", "Weapon")).strip(),
        attack_bonus=_number(form, f"{prefix}_attack_bonus", 0),
        damage_sides=_number(form, f"{prefix}_damage_sides", 6),
        damage_count=_number(form, f"{prefix}_damage_count", 1),
        damage_bonus=_number(form, f"{prefix}_damage_bonus", 0),
        kind="ranged" if ranged else "melee",
        normal_range_ft=_number(form, f"{prefix}_normal_range", 80) if ranged else 0,
        long_range_ft=_number(form, f"{prefix}_long_range", 320) if ranged else 0,
        ammo_resource="ammunition" if ranged else None,
    )


def _panel(request: Request, session_id: int, *, notice: str = "", status_code: int = 200) -> HTMLResponse:
    conn = get_connection(ensure_app_dirs().db_path)
    try:
        view = service.context(conn, session_id)
        summary = summarize_character_sheet(character_sheets.get_character_sheet(conn, session_id=session_id))
    finally:
        conn.close()
    return templates.TemplateResponse(request=request, name="partials/combat_panel.html", context={"combat_view": view, "character_summary": summary, "combat_notice": notice}, status_code=status_code)


def _character_panel(request: Request, session_id: int, notice: str = ""):
    from one_person_dnd.web.routes.character import _render_panel

    return _render_panel(request, session_id=session_id, notice_message=notice)


@router.get("/combat/panel", response_class=HTMLResponse)
def combat_panel(request: Request):
    _, session_id = get_current_campaign_session()
    return _panel(request, session_id)


def _player_from_form(conn, session_id, form):
    raw = character_sheets.get_character_sheet(conn, session_id=session_id)
    summary = summarize_character_sheet(raw)
    hp = _number(form, "player_hp", summary.hp if summary.hp is not None else 1)
    max_hp = _number(form, "player_max_hp", summary.max_hp or max(1, hp))
    config = service.context(conn, session_id)["configuration"] or default_configuration(raw)
    config.update({
        "ac": _number(form, "player_ac", config["ac"]), "dex_modifier": _number(form, "player_dex", config["dex_modifier"]),
        "constitution_modifier": _number(form, "player_con", config["constitution_modifier"]),
        "speed_ft": _number(form, "player_speed", config.get("speed_ft", 30)),
        "hit_die_sides": _number(form, "player_hit_die", config.get("hit_die_sides", 8)),
        "hit_dice_remaining": _number(form, "player_hit_dice", config.get("hit_dice_remaining", 1)),
        "hit_dice_max": _number(form, "player_hit_dice_max", config.get("hit_dice_max", 1)),
        "weapons": [as_weapon_dict(_weapon(form, "player"))],
        "resources": {"healing_potion": _number(form, "player_potions", 0)},
    })
    if form.get("ranged_enabled") == "yes":
        config["weapons"].append(as_weapon_dict(_weapon(form, "ranged", ranged=True)))
        config["resources"]["ammunition"] = _number(form, "player_ammo", 0)
    return Combatant.from_dict({**config, "id": "player", "name": summary.name or "Player", "hp": hp, "max_hp": max_hp})


@router.post("/combat/configure", response_class=HTMLResponse)
async def combat_configure(request: Request):
    _, session_id = get_current_campaign_session()
    form = await request.form()
    conn = get_connection(ensure_app_dirs().db_path)
    try:
        if form.get("confirmed") != "yes":
            raise CombatError("Player confirmation is required")
        service.save_configuration(conn, session_id, _player_from_form(conn, session_id, form))
        conn.commit()
        notice = locale_for(request)("combat.configuration_saved")
    except (ValueError, TypeError, KeyError) as exc:
        conn.rollback()
        notice = state_error_notice(locale_for(request), exc)
    finally:
        conn.close()
    return _character_panel(request, session_id, notice)


@router.post("/combat/start", response_class=HTMLResponse)
async def combat_start(request: Request):
    _, session_id = get_current_campaign_session()
    form = await request.form()
    conn = get_connection(ensure_app_dirs().db_path)
    try:
        if form.get("confirmed") != "yes":
            raise CombatError(locale_for(request)("combat.confirm"))
        player = _player_from_form(conn, session_id, form)
        enemy_hp = _number(form, "enemy_hp", 8)
        enemy = Combatant("enemy-1", str(form.get("enemy_name", "Opponent")).strip(), enemy_hp, enemy_hp, _number(form, "enemy_ac", 12), _number(form, "enemy_dex", 0), (_weapon(form, "enemy"),), speed_ft=_number(form, "enemy_speed", 30))
        transition = service.prepare_start(conn, session_id, player, [enemy], str(uuid.uuid4()), str(uuid.uuid4()), distance_ft=_number(form, "distance_ft", 5), escape_distance_ft=_number(form, "escape_distance_ft", 60))
        service.publish(conn, session_id, transition)
        conn.commit()
    except CombatError as exc:
        conn.rollback()
        return _character_panel(request, session_id, state_error_notice(locale_for(request), exc))
    finally:
        conn.close()
    return _character_panel(request, session_id)


def as_weapon_dict(weapon: Weapon) -> dict:
    from dataclasses import asdict

    return asdict(weapon)


@router.post("/combat/rest", response_class=HTMLResponse)
async def combat_rest(request: Request):
    _, session_id = get_current_campaign_session()
    form = await request.form()
    conn = get_connection(ensure_app_dirs().db_path)
    try:
        kind = str(form.get("kind", "short_rest"))
        if kind not in ("short_rest", "long_rest"):
            raise CombatError("Choose short_rest or long_rest")
        action = CombatAction(kind, hit_dice=_number(form, "hit_dice", 1), rest_hours=_number(form, "rest_hours", 0), safe_rest=form.get("safe_rest") == "yes")
        transition = service.prepare_rest(conn, session_id, action, str(uuid.uuid4()))
        service.publish_rest(conn, session_id, transition)
        conn.commit()
    except CombatError as exc:
        conn.rollback()
        return _character_panel(request, session_id, state_error_notice(locale_for(request), exc))
    finally:
        conn.close()
    return _character_panel(request, session_id)


@router.post("/combat/end", response_class=HTMLResponse)
async def combat_end(request: Request):
    _, session_id = get_current_campaign_session()
    form = await request.form()
    conn = get_connection(ensure_app_dirs().db_path)
    try:
        if form.get("confirmed") != "yes":
            raise CombatError(locale_for(request)("combat.end_confirm"))
        service.end_encounter(conn, session_id)
        conn.commit()
    except CombatError as exc:
        conn.rollback()
        return _panel(request, session_id, notice=state_error_notice(locale_for(request), exc))
    finally:
        conn.close()
    return _panel(request, session_id)

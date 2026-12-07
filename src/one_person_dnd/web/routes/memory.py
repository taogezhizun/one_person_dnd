from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from one_person_dnd.db import get_connection
from one_person_dnd.db.defaults import format_structured_world_bible_content
from one_person_dnd.db.repos import campaigns, story_journal, world_bible
from one_person_dnd.paths import ensure_app_dirs
from one_person_dnd.web.routes.common import get_current_campaign_session, templates

router = APIRouter()


@router.get("/memory/world", response_class=HTMLResponse)
def world_bible_list(request: Request) -> HTMLResponse:
    paths = ensure_app_dirs()
    campaign_id, _session_id = get_current_campaign_session()
    conn = get_connection(paths.db_path)
    try:
        entries = world_bible.list_world_bible_entries(conn, campaign_id=campaign_id, limit=200)
        campaign_name = campaigns.get_campaign_name(conn, campaign_id) or ""
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name="world_bible_list.html",
        context={"entries": entries, "campaign_id": campaign_id, "campaign_name": campaign_name},
    )


@router.get("/memory/world/new", response_class=HTMLResponse)
def world_bible_new(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request=request, name="world_bible_new.html", context={})


@router.post("/memory/world/new")
def world_bible_create(
    type: str = Form(...),
    title: str = Form(...),
    tags: str = Form(""),
    # structured template fields (optional)
    location_geo: str = Form(""),
    location_factions: str = Form(""),
    location_resources: str = Form(""),
    location_dangers: str = Form(""),
    location_points: str = Form(""),
    npc_appearance: str = Form(""),
    npc_motivation: str = Form(""),
    npc_secret: str = Form(""),
    npc_relations: str = Form(""),
    npc_combat: str = Form(""),
    org_goal: str = Form(""),
    org_resources: str = Form(""),
    org_enemies: str = Form(""),
    org_influence: str = Form(""),
    rule_hard_constraints: str = Form(""),
    rule_magic: str = Form(""),
    rule_taboos: str = Form(""),
    content_free: str = Form(""),
) -> RedirectResponse:
    paths = ensure_app_dirs()
    campaign_id, _session_id = get_current_campaign_session()
    conn = get_connection(paths.db_path)
    try:
        t = type.strip()
        content = format_structured_world_bible_content(
            entry_type=t,
            content_free=content_free,
            fields={
                "location_geo": location_geo,
                "location_factions": location_factions,
                "location_resources": location_resources,
                "location_dangers": location_dangers,
                "location_points": location_points,
                "npc_appearance": npc_appearance,
                "npc_motivation": npc_motivation,
                "npc_secret": npc_secret,
                "npc_relations": npc_relations,
                "npc_combat": npc_combat,
                "org_goal": org_goal,
                "org_resources": org_resources,
                "org_enemies": org_enemies,
                "org_influence": org_influence,
                "rule_hard_constraints": rule_hard_constraints,
                "rule_magic": rule_magic,
                "rule_taboos": rule_taboos,
            },
        )
        world_bible.insert_world_bible_entry(
            conn,
            campaign_id=campaign_id,
            type=t,
            title=title.strip(),
            content=content,
            tags=tags.strip(),
        )
        conn.commit()
    finally:
        conn.close()

    return RedirectResponse(url="/memory/world", status_code=303)


@router.get("/memory/story", response_class=HTMLResponse)
def story_journal_list(request: Request) -> HTMLResponse:
    paths = ensure_app_dirs()
    _campaign_id, session_id = get_current_campaign_session()
    conn = get_connection(paths.db_path)
    try:
        entries = story_journal.list_story_journal_entries(conn, session_id=session_id, limit=200)
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name="story_list.html",
        context={"entries": entries, "session_id": session_id},
    )

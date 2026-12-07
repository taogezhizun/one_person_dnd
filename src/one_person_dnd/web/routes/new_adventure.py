from __future__ import annotations

import json

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from one_person_dnd.config import AppState, save_app_state
from one_person_dnd.db import get_connection
from one_person_dnd.db.repos import campaigns, character_sheets, sessions, world_bible
from one_person_dnd.domain.characters import (
    CharacterSheetValidationError,
    normalize_generated_character_sheet,
)
from one_person_dnd.engine.adventure_prompts import (
    CANONICAL_ADVENTURE_DEFAULTS,
    DEFAULT_ADVENTURE_NAME,
    DEFAULT_CHAPTER_TITLE,
    DEFAULT_OPENING_SCENE,
    build_adventure_generation_prompts,
    build_adventure_proposal_prompts,
)
from one_person_dnd.llm import ChatMessage, LLMClientError, create_llm_client
from one_person_dnd.paths import ensure_app_dirs
from one_person_dnd.web.localization import Localizer, SUPPORTED_LOCALES, locale_for
from one_person_dnd.web.routes.common import load_active_llm_config, templates

router = APIRouter()


DEFAULT_FORM_VALUES = dict(CANONICAL_ADVENTURE_DEFAULTS)
_DEFAULT_GENRE = str(DEFAULT_FORM_VALUES["genre"])
_DEFAULT_TONE = str(DEFAULT_FORM_VALUES["tone"])
_DEFAULT_TECH_LEVEL = str(DEFAULT_FORM_VALUES["tech_level"])
_DEFAULT_THEMES = str(DEFAULT_FORM_VALUES["themes"])
_LOCALIZED_DEFAULT_FIELDS = ("genre", "tone", "tech_level", "themes")


class _LocalizedInputError(ValueError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _new_context(request: object | None = None, **overrides: object) -> dict[str, object]:
    ui = locale_for(request)
    form_values = dict(DEFAULT_FORM_VALUES)
    form_values.update(
        {
            "genre": ui("new.defaults.genre"),
            "tone": ui("new.defaults.tone"),
            "tech_level": ui("new.defaults.tech_level"),
            "themes": ui("new.defaults.themes"),
        }
    )
    context: dict[str, object] = {
        "llm_ready": load_active_llm_config() is not None,
        "form_values": form_values,
    }
    context.update(overrides)
    return context


def _canonical_prompt_form_values(form_values: dict[str, object]) -> dict[str, object]:
    """Keep localized presets out of prompts while preserving player-entered text."""
    normalized = dict(form_values)
    for field in _LOCALIZED_DEFAULT_FIELDS:
        value = str(normalized.get(field) or "").strip()
        localized_presets = {
            Localizer(locale)(f"new.defaults.{field}")
            for locale in SUPPORTED_LOCALES
        }
        if value in localized_presets:
            normalized[field] = DEFAULT_FORM_VALUES[field]
    return normalized


def _public_error_text(request: object | None, exc: Exception) -> str:
    """Localize route-owned errors without rewriting provider/model content."""
    ui = locale_for(request)
    if isinstance(exc, _LocalizedInputError):
        return ui(exc.key)
    if ui.locale == "en" and isinstance(exc, CharacterSheetValidationError):
        return ui("new.error.character_rules_invalid")
    if ui.locale == "en" and isinstance(exc, (json.JSONDecodeError, TypeError, ValueError)):
        return ui("new.error.invalid_generated_result")
    return str(exc)


def _decode_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise _LocalizedInputError("new.error.json_root")
    return obj


def _bounded_text(value: object, fallback: str, *, max_length: int = 120) -> str:
    text = str(value or "").strip()
    return (text or fallback)[:max_length]


def _bounded_int(value: object, fallback: int, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = fallback
    return max(minimum, min(maximum, parsed))


def _encode_source_form(form_values: dict[str, object], proposal: dict[str, str]) -> str:
    return json.dumps(
        {"form_values": form_values, "proposal": proposal},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _decode_source_form(raw: str) -> tuple[dict[str, object], dict[str, str]]:
    source = _decode_json_object(raw)
    raw_values = source.get("form_values")
    raw_proposal = source.get("proposal")
    if not isinstance(raw_values, dict) or not isinstance(raw_proposal, dict):
        raise _LocalizedInputError("new.error.source_form")

    form_values: dict[str, object] = dict(DEFAULT_FORM_VALUES)
    for key in ("adventure_brief", "genre", "tone", "tech_level", "themes", "extra_constraints"):
        if key in raw_values:
            form_values[key] = str(raw_values.get(key) or "").strip()
    form_values["character_count"] = _bounded_int(
        raw_values.get("character_count"),
        int(DEFAULT_FORM_VALUES["character_count"]),
        minimum=1,
        maximum=4,
    )
    proposal = {
        "adventure_name": str(raw_proposal.get("adventure_name") or "").strip()[:120],
        "chapter_title": str(raw_proposal.get("chapter_title") or "").strip()[:120],
    }
    return form_values, proposal


@router.get("/new", response_class=HTMLResponse)
def new_get(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="new.html",
        context=_new_context(request),
    )


@router.post("/new/propose", response_class=HTMLResponse)
def new_propose(
    request: Request,
    adventure_brief: str = Form(""),
    genre: str = Form(_DEFAULT_GENRE),
    tone: str = Form(_DEFAULT_TONE),
    tech_level: str = Form(_DEFAULT_TECH_LEVEL),
    themes: str = Form(_DEFAULT_THEMES),
    character_count: int = Form(1),
    extra_constraints: str = Form(""),
) -> HTMLResponse:
    llm_cfg = load_active_llm_config()
    form_values = {
        "adventure_brief": adventure_brief.strip(),
        "genre": genre.strip() or _DEFAULT_GENRE,
        "tone": tone.strip() or _DEFAULT_TONE,
        "tech_level": tech_level.strip() or _DEFAULT_TECH_LEVEL,
        "themes": themes.strip() or _DEFAULT_THEMES,
        "character_count": max(1, min(4, int(character_count))),
        "extra_constraints": extra_constraints.strip(),
    }
    if llm_cfg is None:
        return templates.TemplateResponse(
            request=request,
            name="new.html",
            context=_new_context(
                request,
                llm_ready=False,
                form_values=form_values,
                error=locale_for(request)("new.error.model_not_configured"),
            ),
        )

    prompt_values = _canonical_prompt_form_values(form_values)
    system, user = build_adventure_proposal_prompts(prompt_values)
    try:
        client = create_llm_client(llm_cfg)
        obj = _decode_json_object(
            client.chat([ChatMessage(role="system", content=system), ChatMessage(role="user", content=user)])
        )
        form_values.update(
            {
                "adventure_brief": _bounded_text(obj.get("adventure_brief"), form_values["adventure_brief"], max_length=1200),
                "genre": _bounded_text(obj.get("genre"), form_values["genre"]),
                "tone": _bounded_text(obj.get("tone"), form_values["tone"]),
                "tech_level": _bounded_text(obj.get("tech_level"), form_values["tech_level"]),
                "themes": _bounded_text(obj.get("themes"), form_values["themes"], max_length=240),
                "character_count": max(1, min(4, int(obj.get("character_count") or form_values["character_count"]))),
                "extra_constraints": _bounded_text(
                    obj.get("extra_constraints"), form_values["extra_constraints"], max_length=800
                ),
            }
        )
        proposal = {
            "adventure_name": _bounded_text(obj.get("adventure_name"), DEFAULT_ADVENTURE_NAME),
            "chapter_title": _bounded_text(obj.get("chapter_title"), DEFAULT_CHAPTER_TITLE),
        }
    except (LLMClientError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="new.html",
            context=_new_context(
                request,
                form_values=form_values,
                error=_public_error_text(request, exc),
            ),
        )

    return templates.TemplateResponse(
        request=request,
        name="new.html",
        context=_new_context(request, form_values=form_values, proposal=proposal),
    )


@router.post("/new/generate", response_class=HTMLResponse)
def new_generate(
    request: Request,
    adventure_brief: str = Form(""),
    genre: str = Form(_DEFAULT_GENRE),
    tone: str = Form(_DEFAULT_TONE),
    tech_level: str = Form(_DEFAULT_TECH_LEVEL),
    themes: str = Form(_DEFAULT_THEMES),
    character_count: int = Form(1),
    extra_constraints: str = Form(""),
    proposed_adventure_name: str = Form(""),
    proposed_chapter_title: str = Form(""),
) -> HTMLResponse:
    llm_cfg = load_active_llm_config()
    char_n = max(1, min(4, int(character_count)))
    form_values = {
        "adventure_brief": adventure_brief.strip(),
        "genre": genre.strip() or _DEFAULT_GENRE,
        "tone": tone.strip() or _DEFAULT_TONE,
        "tech_level": tech_level.strip() or _DEFAULT_TECH_LEVEL,
        "themes": themes.strip() or _DEFAULT_THEMES,
        "character_count": char_n,
        "extra_constraints": extra_constraints.strip(),
    }
    proposal = {
        "adventure_name": proposed_adventure_name.strip(),
        "chapter_title": proposed_chapter_title.strip(),
    }
    if llm_cfg is None:
        return templates.TemplateResponse(
            request=request,
            name="new.html",
            context=_new_context(
                request,
                llm_ready=False,
                form_values=form_values,
                proposal=proposal if any(proposal.values()) else None,
                error=locale_for(request)("new.error.model_not_configured"),
            ),
        )

    prompt_values = _canonical_prompt_form_values(form_values)
    system, user = build_adventure_generation_prompts(prompt_values, proposal, character_count=char_n)

    try:
        client = create_llm_client(llm_cfg)
        obj = _decode_json_object(
            client.chat([ChatMessage(role="system", content=system), ChatMessage(role="user", content=user)])
        )
        entries = obj.get("world_bible_entries") or []
        sheet = obj.get("character_sheet") or {}
        if not isinstance(entries, list) or not isinstance(sheet, dict):
            raise _LocalizedInputError("new.error.generated_shape")
        sheet = normalize_generated_character_sheet(sheet)
        obj["character_sheet"] = sheet
        obj["adventure_name"] = _bounded_text(
            obj.get("adventure_name"), proposal["adventure_name"] or DEFAULT_ADVENTURE_NAME
        )
        obj["chapter_title"] = _bounded_text(
            obj.get("chapter_title"), proposal["chapter_title"] or DEFAULT_CHAPTER_TITLE
        )
        obj["opening_scene"] = _bounded_text(obj.get("opening_scene"), DEFAULT_OPENING_SCENE, max_length=240)
        preview_json = json.dumps(obj, ensure_ascii=False, indent=2)
    except (LLMClientError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="new.html",
            context=_new_context(
                request,
                form_values=form_values,
                proposal=proposal if any(proposal.values()) else None,
                error=_public_error_text(request, exc),
            ),
        )

    return templates.TemplateResponse(
        request=request,
        name="new_preview.html",
        context={
            "preview_obj": obj,
            "preview_json": preview_json,
            "source_form_json": _encode_source_form(form_values, proposal),
        },
    )


@router.post("/new/return", response_class=HTMLResponse)
def new_return(
    request: Request,
    source_form_json: str = Form(...),
    adventure_name: str = Form(""),
    chapter_title: str = Form(""),
) -> HTMLResponse:
    try:
        form_values, proposal = _decode_source_form(source_form_json)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="new.html",
            context=_new_context(
                request,
                error=locale_for(request)(
                    "new.error.restore_draft",
                    detail=_public_error_text(request, exc),
                ),
            ),
        )

    # Names are editable on the preview page; returning should preserve those
    # latest edits along with every field captured before generation.
    proposal["adventure_name"] = str(adventure_name or "").strip()[:120]
    proposal["chapter_title"] = str(chapter_title or "").strip()[:120]
    return templates.TemplateResponse(
        request=request,
        name="new.html",
        context=_new_context(
            request,
            form_values=form_values,
            proposal=proposal if any(proposal.values()) else None,
        ),
    )


@router.post("/new/apply")
def new_apply(
    preview_json: str = Form(...),
    adventure_name: str = Form(""),
    chapter_title: str = Form(""),
    request: Request = None,
) -> RedirectResponse:
    ui = locale_for(request)
    paths = ensure_app_dirs()
    try:
        obj = _decode_json_object(preview_json)
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail=ui(
                "new.error.apply_preview",
                detail=_public_error_text(request, exc),
            ),
        ) from exc

    entries = obj.get("world_bible_entries") or []
    sheet = obj.get("character_sheet") or {}
    if not isinstance(entries, list) or not isinstance(sheet, dict):
        raise HTTPException(status_code=400, detail=ui("new.error.preview_missing_content"))
    try:
        # The preview is editable client input. Re-establish the canonical
        # character contract at the final persistence boundary instead of
        # trusting that it still matches the earlier generated preview.
        sheet = normalize_generated_character_sheet(sheet)
    except CharacterSheetValidationError as exc:
        raise HTTPException(
            status_code=400,
            detail=ui(
                "new.error.apply_character",
                detail=_public_error_text(request, exc),
            ),
        ) from exc

    final_adventure_name = _bounded_text(adventure_name, _bounded_text(obj.get("adventure_name"), DEFAULT_ADVENTURE_NAME))
    final_chapter_title = _bounded_text(chapter_title, _bounded_text(obj.get("chapter_title"), DEFAULT_CHAPTER_TITLE))
    opening_scene = _bounded_text(obj.get("opening_scene"), DEFAULT_OPENING_SCENE, max_length=240)

    conn = get_connection(paths.db_path)
    try:
        campaign_id = campaigns.create_campaign(conn, final_adventure_name)
        session_id = sessions.create_session(
            conn,
            campaign_id=campaign_id,
            title=final_chapter_title,
            current_scene=opening_scene,
        )
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            title = _bounded_text(entry.get("title"), "", max_length=180)
            content = str(entry.get("content") or "").strip()
            if not title or not content:
                continue
            world_bible.insert_world_bible_entry(
                conn,
                campaign_id=campaign_id,
                type=_bounded_text(entry.get("type"), "Rule", max_length=40),
                title=title,
                content=content,
                tags=_bounded_text(entry.get("tags"), "", max_length=300),
            )
        character_sheets.upsert_character_sheet(
            conn,
            session_id=session_id,
            json_text=json.dumps(sheet, ensure_ascii=False, indent=2),
        )
        conn.commit()
    finally:
        conn.close()

    save_app_state(
        paths.config_path,
        AppState(active_campaign_id=campaign_id, active_session_id=session_id),
    )
    return RedirectResponse(url="/game", status_code=303)

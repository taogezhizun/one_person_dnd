from __future__ import annotations

import hmac
from pathlib import Path
import secrets
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from one_person_dnd.web.auth import AuthRuntime, LOGIN_BODY_LIMIT, login_next_path, verify_password
from one_person_dnd.web.localization import locale_for, localization_context

router = APIRouter()
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent / "templates"), context_processors=[localization_context]
)


def _runtime(request: Request) -> AuthRuntime:
    return request.app.state.owner_auth


async def _form_values(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/x-www-form-urlencoded":
        raise HTTPException(status_code=415, detail="Unsupported login form")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > LOGIN_BODY_LIMIT:
            raise HTTPException(status_code=413, detail="Login form too large")
        body.extend(chunk)
    try:
        fields = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=4)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid login form") from None
    if any(len(values) != 1 for values in fields.values()):
        raise HTTPException(status_code=400, detail="Invalid login form")
    return {key: values[0] for key, values in fields.items()}


def _login_page(request: Request, *, next_path: str = "/game", error: str = "", status: int = 200) -> HTMLResponse:
    token = request.session.get("login_csrf")
    if not isinstance(token, str) or len(token) != 43:
        token = secrets.token_urlsafe(32)
        request.session["login_csrf"] = token
    return templates.TemplateResponse(
        request,
        "login.html",
        {"csrf": token, "next_path": login_next_path(next_path), "error": error},
        status_code=status,
    )


@router.get("/healthz")
def health() -> Response:
    return PlainTextResponse("ok", headers={"Cache-Control": "no-store"})


@router.get("/auth/login")
def login_page(request: Request, next: str = "/game") -> Response:
    if _runtime(request).settings is None or request.state.authenticated:
        return RedirectResponse(login_next_path(next), status_code=303)
    return _login_page(request, next_path=next)


@router.post("/auth/login")
async def login(request: Request) -> Response:
    runtime = _runtime(request)
    if runtime.settings is None:
        return PlainTextResponse("Not found", status_code=404)
    fields = await _form_values(request)
    expected = request.session.get("login_csrf", "")
    provided = fields.get("csrf", "")
    if not isinstance(expected, str) or not expected or not hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8")):
        return PlainTextResponse(locale_for(request)("auth.invalid_request"), status_code=403)
    client = request.client.host if request.client else "unknown"
    retry_after = runtime.reserve_login(client)
    if retry_after:
        response = _login_page(
            request, next_path=fields.get("next_path", "/game"), error=locale_for(request)("auth.rate_limited"), status=429
        )
        response.headers["Retry-After"] = str(retry_after)
        return response
    valid = await run_in_threadpool(verify_password, fields.get("password", ""), runtime.settings.password_hash)
    if not valid:
        return _login_page(
            request, next_path=fields.get("next_path", "/game"), error=locale_for(request)("auth.invalid_password"), status=401
        )
    runtime.revoke(request.session.get("owner_sid"))
    session_id, _csrf = runtime.create_session()
    request.session.clear()
    request.session["owner_sid"] = session_id
    return RedirectResponse(login_next_path(fields.get("next_path", "/game")), status_code=303)


@router.post("/auth/logout")
async def logout(request: Request) -> Response:
    runtime = _runtime(request)
    if runtime.settings is None:
        return PlainTextResponse("Not found", status_code=404)
    fields = await _form_values(request)
    expected = request.state.auth_csrf
    if not expected or not hmac.compare_digest(expected.encode("utf-8"), fields.get("csrf", "").encode("utf-8")):
        return PlainTextResponse(locale_for(request)("auth.invalid_request"), status_code=403)
    runtime.revoke(request.session.get("owner_sid"))
    request.session.clear()
    return RedirectResponse("/auth/login", status_code=303)

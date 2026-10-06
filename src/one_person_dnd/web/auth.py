"""Optional single-owner authentication for one process and one instance."""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
import getpass
import hashlib
import hmac
import ipaddress
import math
import os
import secrets
import threading
import time
from urllib.parse import quote, unquote, urlsplit

from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from one_person_dnd.web.localization import Localizer, safe_next_path

SESSION_COOKIE = "opd_owner_session"
PASSWORD_ITERATIONS = 600_000
SESSION_SECONDS = 12 * 60 * 60
LOGIN_WINDOW_SECONDS = 5 * 60
LOGIN_PER_CLIENT_LIMIT = 5
LOGIN_GLOBAL_LIMIT = 30
LOGIN_BODY_LIMIT = 8_192


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be 1 or 0")


def _password_parts(encoded: str) -> tuple[int, bytes, bytes]:
    try:
        algorithm, rounds, salt_hex, digest_hex = encoded.split("$")
        iterations = int(rounds)
        salt, digest = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if (
            algorithm != "pbkdf2_sha256"
            or not PASSWORD_ITERATIONS <= iterations <= 2_000_000
            or not 16 <= len(salt) <= 64
            or len(digest) != 32
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("DND_AUTH_PASSWORD_HASH must be a supported PBKDF2-SHA256 hash") from None
    return iterations, salt, digest


def hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(password) < 12 or len(encoded) > 1_024:
        raise ValueError("Use a password of at least 12 characters and at most 1024 UTF-8 bytes")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", encoded, salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded_hash: str) -> bool:
    iterations, salt, expected = _password_parts(encoded_hash)
    encoded = password.encode("utf-8")
    if len(encoded) > 1_024:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", encoded, salt, iterations)
    return hmac.compare_digest(actual, expected)


def is_loopback_name(host: str) -> bool:
    normalized = host.strip().strip("[]").casefold()
    if normalized in {"localhost", "localhost."}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def login_next_path(value: str | None) -> str:
    try:
        candidate = safe_next_path(value)
        decoded = unquote(candidate)
        if (
            decoded.startswith("//")
            or "\\" in decoded
            or any(ord(char) < 32 or ord(char) == 127 for char in decoded)
            or urlsplit(candidate).path.startswith("/auth/")
        ):
            return "/game"
    except ValueError:
        return "/game"
    return candidate


@dataclass(frozen=True)
class AuthSettings:
    password_hash: str
    session_secret: str
    cookie_secure: bool = True
    public_origin: str | None = None

    @classmethod
    def from_env(cls) -> AuthSettings | None:
        if not _env_bool("DND_AUTH_REQUIRED", False):
            return None
        password_hash = os.environ.get("DND_AUTH_PASSWORD_HASH", "").strip()
        _password_parts(password_hash)
        secret = os.environ.get("DND_AUTH_SESSION_SECRET", "")
        if len(secret) < 32:
            raise ValueError("DND_AUTH_SESSION_SECRET must contain at least 32 random characters")
        secure = _env_bool("DND_AUTH_COOKIE_SECURE", True)
        origin = os.environ.get("DND_PUBLIC_ORIGIN", "").strip() or None
        if origin:
            from one_person_dnd.web.security import _origin_parts

            parsed = _origin_parts(origin)
            if parsed is None:
                raise ValueError("DND_PUBLIC_ORIGIN must be an HTTP(S) origin without a path")
            if secure and parsed[0] != "https":
                raise ValueError("DND_PUBLIC_ORIGIN must use HTTPS for secure authentication")
            if not secure and not is_loopback_name(parsed[1]):
                raise ValueError("Insecure auth cookies are allowed only for a loopback development origin")
            origin = origin.rstrip("/")
        return cls(password_hash=password_hash, session_secret=secret, cookie_secure=secure, public_origin=origin)


class AuthRuntime:
    """Bounded, process-local sessions and login throttling; restart revokes sessions."""

    def __init__(self, settings: AuthSettings | None) -> None:
        self.settings = settings
        self._sessions: dict[str, tuple[float, str]] = {}
        self._login_attempts: deque[tuple[float, str]] = deque()
        self._lock = threading.Lock()

    def reserve_login(self, client: str) -> int:
        now = time.monotonic()
        with self._lock:
            while self._login_attempts and self._login_attempts[0][0] <= now - LOGIN_WINDOW_SECONDS:
                self._login_attempts.popleft()
            client_attempts = [stamp for stamp, host in self._login_attempts if host == client]
            blocked_since = None
            if len(self._login_attempts) >= LOGIN_GLOBAL_LIMIT:
                blocked_since = self._login_attempts[0][0]
            elif len(client_attempts) >= LOGIN_PER_CLIENT_LIMIT:
                blocked_since = client_attempts[0]
            if blocked_since is not None:
                return max(1, math.ceil(blocked_since + LOGIN_WINDOW_SECONDS - now))
            self._login_attempts.append((now, client))
        return 0

    def create_session(self) -> tuple[str, str]:
        now = time.monotonic()
        session_id, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self._lock:
            self._sessions = {key: value for key, value in self._sessions.items() if value[0] > now}
            if len(self._sessions) >= 512:
                oldest = min(self._sessions, key=lambda key: self._sessions[key][0])
                del self._sessions[oldest]
            self._sessions[session_id] = (now + SESSION_SECONDS, csrf)
        return session_id, csrf

    def session_csrf(self, session_id: object) -> str | None:
        if not isinstance(session_id, str):
            return None
        with self._lock:
            entry = self._sessions.get(session_id)
            if entry and entry[0] > time.monotonic():
                return entry[1]
            self._sessions.pop(session_id, None)
        return None

    def revoke(self, session_id: object) -> None:
        if isinstance(session_id, str):
            with self._lock:
                self._sessions.pop(session_id, None)


class OwnerAccessMiddleware:
    def __init__(self, app: ASGIApp, runtime: AuthRuntime) -> None:
        self.app = app
        self.runtime = runtime

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        settings = self.runtime.settings
        state = scope.setdefault("state", {})
        state["auth_enabled"] = settings is not None
        if settings is None:
            await self.app(scope, receive, send)
            return
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        csrf = self.runtime.session_csrf(scope.get("session", {}).get("owner_sid"))
        state["auth_csrf"] = csrf or ""
        state["authenticated"] = csrf is not None
        path = scope.get("path", "")
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if not settings.cookie_secure:
            host = dict(scope.get("headers", [])).get(b"host", b"").decode("latin-1")
            try:
                hostname = urlsplit(f"http://{host}").hostname or ""
            except ValueError:
                hostname = ""
            if not is_loopback_name(hostname):
                await PlainTextResponse("Secure authentication required", status_code=503)(scope, receive, send)
                return
        if path not in {"/auth/login", "/healthz"} and csrf is None:
            session = scope.get("session", {})
            if "owner_sid" in session:
                session.clear()
            ui = state.get("ui", Localizer())
            headers = dict(scope.get("headers", []))
            if scope["method"] in {"GET", "HEAD"} and b"text/html" in headers.get(b"accept", b""):
                next_path = login_next_path(path)
                response = RedirectResponse("/auth/login?next=" + quote(next_path, safe=""), status_code=303)
            else:
                response = PlainTextResponse(ui("auth.required"), status_code=401)
            response.headers["Cache-Control"] = "no-store"
            await response(scope, receive, send)
            return

        async def private_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "same-origin"
                headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'self'"
            await send(message)

        await self.app(scope, receive, private_send)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a password hash without a password in shell arguments")
    parser.add_argument("command", choices=["hash-password"])
    parser.parse_args(argv)
    password = getpass.getpass("Password (at least 12 characters): ")
    if not hmac.compare_digest(password.encode("utf-8"), getpass.getpass("Repeat password: ").encode("utf-8")):
        parser.error("Passwords do not match")
    try:
        print(hash_password(password))
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

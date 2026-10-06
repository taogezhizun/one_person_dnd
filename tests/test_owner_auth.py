import os
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from one_person_dnd.web.app import create_app
from one_person_dnd.web.auth import (
    AuthRuntime, AuthSettings, LOGIN_GLOBAL_LIMIT, LOGIN_WINDOW_SECONDS,
    SESSION_COOKIE, SESSION_SECONDS, hash_password, login_next_path, verify_password,
)

PASSWORD = "synthetic-owner-password"
ORIGIN = "https://private.example"


class TestOwnerAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.password_hash = hash_password(PASSWORD)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        env = patch.dict(os.environ, {
            "DND_DATA_DIR": self.temporary.name,
            "DND_CONFIG_PATH": str(Path(self.temporary.name) / "api_config.ini"),
            "DND_AUTH_REQUIRED": "1",
            "DND_AUTH_PASSWORD_HASH": self.password_hash,
            "DND_AUTH_SESSION_SECRET": "synthetic-session-secret-not-a-real-key-123456",
            "DND_AUTH_COOKIE_SECURE": "1",
            "DND_PUBLIC_ORIGIN": ORIGIN,
        })
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()
        self.client = TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        self.addCleanup(self.client.close)

    def _login_fields(self) -> dict[str, str]:
        response = self.client.get("/auth/login")
        self.assertEqual(response.status_code, 200)
        token = re.search(r'name="csrf" value="([^"]+)"', response.text)
        self.assertIsNotNone(token)
        return {"csrf": token.group(1), "password": PASSWORD, "next_path": "/game"}

    def _login(self):
        response = self.client.post("/auth/login", data=self._login_fields(), follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/game")
        return response

    def test_default_local_mode_does_not_require_auth(self) -> None:
        with patch.dict(os.environ, {"DND_AUTH_REQUIRED": "0"}):
            with TestClient(create_app()) as local:
                response = local.get("/models")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("/auth/logout", response.text)

    def test_missing_cloud_secret_fails_before_database_initialization(self) -> None:
        for name, value in (("DND_AUTH_SESSION_SECRET", ""), ("DND_AUTH_PASSWORD_HASH", "")):
            with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                with patch("one_person_dnd.web.app.ensure_app_dirs") as directories:
                    with self.assertRaises(ValueError):
                        create_app()
                    directories.assert_not_called()

    def test_all_business_paths_static_openapi_and_sse_require_auth(self) -> None:
        for path in ("/", "/game", "/models", "/saves", "/new", "/memory/world", "/threads", "/static/style.css", "/openapi.json"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        with patch("one_person_dnd.web.routes.game.create_llm_client") as model:
            response = self.client.post("/game/turn/stream", data={"action": "do not invoke a model"})
            self.assertEqual(response.status_code, 401)
            model.assert_not_called()

    def test_browser_navigation_redirects_and_health_contains_no_data(self) -> None:
        response = self.client.get("/saves", headers={"Accept": "text/html"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/auth/login?next=%2Fsaves")
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "ok")
        self.assertNotIn("set-cookie", response.headers)

    def test_login_sets_secure_signed_cookie_and_unlocks_pages(self) -> None:
        response = self._login()
        cookie = response.headers["set-cookie"].lower()
        for flag in ("httponly", "secure", "samesite=strict", "path=/", f"max-age={SESSION_SECONDS}"):
            self.assertIn(flag, cookie)
        for secret in (PASSWORD, self.password_hash, "synthetic-session-secret"):
            self.assertNotIn(secret, cookie)
        page = self.client.get("/models")
        self.assertEqual(page.status_code, 200)
        self.assertIn("/auth/logout", page.text)
        self.assertEqual(page.headers["cache-control"], "no-store")

    def test_cookie_tampering_is_rejected(self) -> None:
        self._login()
        cookie = self.client.cookies.get(SESSION_COOKIE)
        with TestClient(self.app, base_url=ORIGIN) as stranger:
            response = stranger.get("/models", headers={"Cookie": f"{SESSION_COOKIE}={cookie}.tampered"})
        self.assertEqual(response.status_code, 401)

    def test_absolute_session_expiry_does_not_slide(self) -> None:
        self._login()
        now = time.monotonic()
        with patch("one_person_dnd.web.auth.time.monotonic", return_value=now + SESSION_SECONDS + 1):
            response = self.client.get("/models")
        self.assertEqual(response.status_code, 401)

    def test_signed_cookie_timestamp_expiry_is_rejected(self) -> None:
        self._login()
        future = time.time() + SESSION_SECONDS + 1
        with patch("itsdangerous.timed.time.time", return_value=future):
            response = self.client.get("/models")
        self.assertEqual(response.status_code, 401)

    def test_logout_revokes_even_a_copied_old_cookie(self) -> None:
        self._login()
        cookie = self.client.cookies.get(SESSION_COOKIE)
        page = self.client.get("/models")
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        invalid = self.client.post("/auth/logout", data={"csrf": "wrong"}, follow_redirects=False)
        self.assertEqual(invalid.status_code, 403)
        response = self.client.post("/auth/logout", data={"csrf": csrf}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/auth/login")
        self.assertEqual(self.client.get("/models").status_code, 401)
        with TestClient(self.app, base_url=ORIGIN) as stale:
            self.assertEqual(stale.get("/models", headers={"Cookie": f"{SESSION_COOKIE}={cookie}"}).status_code, 401)

    def test_process_restart_revokes_old_sessions(self) -> None:
        self._login()
        cookie = self.client.cookies.get(SESSION_COOKIE)
        with TestClient(create_app(), base_url=ORIGIN) as restarted:
            self.assertEqual(restarted.get("/models", headers={"Cookie": f"{SESSION_COOKIE}={cookie}"}).status_code, 401)

    def test_incorrect_password_does_not_authenticate(self) -> None:
        fields = self._login_fields()
        fields["password"] = "wrong-password"
        response = self.client.post("/auth/login", data=fields)
        self.assertEqual(response.status_code, 401)
        self.assertIn("密码不正确", response.text)
        self.assertNotIn("wrong-password", response.text)
        self.assertEqual(self.client.get("/models").status_code, 401)

    def test_denied_favicon_does_not_destroy_login_csrf_session(self) -> None:
        fields = self._login_fields()
        self.assertEqual(self.client.get("/favicon.ico").status_code, 401)
        self.assertEqual(self.client.get("/models").status_code, 401)
        response = self.client.post("/auth/login", data=fields, follow_redirects=False)
        self.assertEqual(response.status_code, 303)

    def test_csrf_and_cross_origin_login_are_rejected_without_hash_work(self) -> None:
        fields = self._login_fields()
        with patch("one_person_dnd.web.auth_routes.verify_password") as verifier:
            for token in ("", "forged", "非ASCII输入"):
                with self.subTest(token=token):
                    response = self.client.post("/auth/login", data={**fields, "csrf": token})
                    self.assertEqual(response.status_code, 403)
            response = self.client.post("/auth/login", data=fields, headers={"Origin": "https://evil.example"})
            self.assertEqual(response.status_code, 403)
            response = self.client.post("/auth/login", data=fields, headers={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(response.status_code, 403)
            verifier.assert_not_called()

    def test_cloud_writes_require_origin_but_configured_https_origin_survives_proxy_http(self) -> None:
        fields = self._login_fields()
        cookie = self.client.cookies.get(SESSION_COOKIE)
        with TestClient(self.app, base_url="http://internal.proxy") as proxy:
            no_origin = proxy.post("/auth/login", data=fields, headers={"Cookie": f"{SESSION_COOKIE}={cookie}"})
            self.assertEqual(no_origin.status_code, 403)
            response = proxy.post("/auth/login", data=fields, headers={"Cookie": f"{SESSION_COOKIE}={cookie}", "Origin": ORIGIN}, follow_redirects=False)
            self.assertEqual(response.status_code, 303)

    def test_throttling_cannot_be_bypassed_with_forwarded_for_header(self) -> None:
        fields = self._login_fields()
        with patch("one_person_dnd.web.auth_routes.verify_password", return_value=False) as verifier:
            for attempt in range(5):
                response = self.client.post("/auth/login", data=fields, headers={"X-Forwarded-For": f"198.51.100.{attempt}"})
                self.assertEqual(response.status_code, 401)
            response = self.client.post("/auth/login", data=fields)
            self.assertEqual(response.status_code, 429)
            self.assertLessEqual(int(response.headers["Retry-After"]), LOGIN_WINDOW_SECONDS)
            self.assertEqual(verifier.call_count, 5)

    def test_login_body_is_bounded_and_password_never_echoed(self) -> None:
        fields = self._login_fields()
        with patch("one_person_dnd.web.auth_routes.verify_password") as verifier:
            response = self.client.post("/auth/login", data={**fields, "password": "x" * 9000})
            self.assertEqual(response.status_code, 413)
            verifier.assert_not_called()

    def test_global_rate_limit_and_expiry_are_bounded(self) -> None:
        runtime = AuthRuntime(None)
        with patch("one_person_dnd.web.auth.time.monotonic", return_value=1000):
            for attempt in range(LOGIN_GLOBAL_LIMIT):
                self.assertEqual(runtime.reserve_login(str(attempt)), 0)
            self.assertEqual(runtime.reserve_login("new-client"), LOGIN_WINDOW_SECONDS)
        with patch("one_person_dnd.web.auth.time.monotonic", return_value=1000 + LOGIN_WINDOW_SECONDS + 1):
            self.assertEqual(runtime.reserve_login("new-client"), 0)

    def test_insecure_cookie_override_is_only_for_loopback(self) -> None:
        with patch.dict(os.environ, {"DND_AUTH_COOKIE_SECURE": "0"}):
            with self.assertRaises(ValueError):
                AuthSettings.from_env()
        with patch.dict(os.environ, {"DND_AUTH_COOKIE_SECURE": "0", "DND_PUBLIC_ORIGIN": "http://127.0.0.1:8123"}):
            self.assertFalse(AuthSettings.from_env().cookie_secure)

    def test_redirect_cannot_leave_this_origin(self) -> None:
        for path in ("//evil.example", "https://evil.example", "/%2f%2fevil.example", "/\\evil.example", "/%0aevil", "/auth/logout"):
            with self.subTest(path=path):
                self.assertIn(login_next_path(path), ("/", "/game"))
        self.assertEqual(login_next_path("/saves?campaign_id=2"), "/saves?campaign_id=2")

    def test_password_hash_has_random_salt_and_constant_time_verification(self) -> None:
        self.assertTrue(verify_password(PASSWORD, self.password_hash))
        self.assertFalse(verify_password("incorrect", self.password_hash))
        self.assertNotIn(PASSWORD, self.password_hash)
        self.assertFalse(verify_password("x" * 1025, self.password_hash))
        with self.assertRaises(ValueError):
            hash_password("short")


if __name__ == "__main__":
    unittest.main()

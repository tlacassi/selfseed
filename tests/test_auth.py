"""Runs the real server locally and tries to get around it."""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import app
import auth

PASSWORD = "local-test-only-1234"


class Auth(unittest.TestCase):
    def setUp(self):
        auth.STATE_DIR = app.STATE_DIR = tempfile.mkdtemp()
        auth.failures.clear()
        auth.time.sleep = lambda s: None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, **headers):
        url = f"http://127.0.0.1:{self.server.server_port}{path}"
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers.setdefault("Content-Type", "application/json")
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=10)
        except urllib.error.HTTPError as e:
            r = e
        with r:
            return r.status, r.headers, r.read().decode()

    def signup(self, token, name="test", password=PASSWORD, **headers):
        return self.call("/api/register", {"token": token, "user": name, "password": password}, **headers)

    def cookie(self, response):
        return response[1]["Set-Cookie"].split(";")[0]

    def admin(self):
        return self.cookie(self.signup(auth.new_link()))

    def member(self):
        return self.cookie(self.signup(auth.new_link("member"), "ami", "abc123"))

    def test_first_account_is_admin_and_link_works_once(self):
        token = auth.new_link("member")
        self.assertEqual(self.signup("faux")[0], 403)
        code, head, _ = self.signup(token, **{"X-Forwarded-Proto": "https"})
        self.assertEqual(code, 200)
        for flag in ("HttpOnly", "SameSite=Strict", "Secure"):
            self.assertIn(flag, head["Set-Cookie"])
        self.assertEqual(auth.users()["test"]["role"], "admin")
        self.assertEqual(self.signup(token, "autre")[0], 403)

    def test_six_characters_minimum(self):
        self.assertEqual(self.signup(auth.new_link(), password="12345")[0], 400)
        self.assertEqual(self.signup(auth.new_link(), password="123456")[0], 200)

    def test_expired_link(self):
        token = auth.new_link()
        auth.save("links.json", {auth.digest(token): {"role": "admin", "user": None, "expires": time.time() - 1}})
        self.assertEqual(self.signup(token)[0], 403)

    def test_nothing_without_session(self):
        self.admin()
        self.assertIn("Sign in", self.call("/")[2])
        for path in ("/api/status", "/api/me", "/api/users", "/api/services", "/account", "/common.js"):
            self.assertEqual(self.call(path)[0], 401)
        for path in ("/api/config", "/api/add", "/api/invite", "/api/reset", "/api/password", "/api/user/delete"):
            self.assertEqual(self.call(path, {})[0], 401)

    def test_member_cannot_administer(self):
        self.admin()
        cookie = self.member()
        for path in ("/api/users", "/api/cleanup", "/api/cards"):
            self.assertEqual(self.call(path, Cookie=cookie)[0], 403)
        for path in ("/api/config", "/api/delete", "/api/cleanup", "/api/service", "/api/service/delete",
                     "/api/invite", "/api/reset", "/api/link/revoke", "/api/user/delete",
                     "/api/card/token"):
            self.assertEqual(self.call(path, {"user": "test"}, Cookie=cookie)[0], 403)
        self.assertEqual(self.call("/api/me", Cookie=cookie)[0], 200)

    def test_change_password_drops_other_sessions(self):
        here = self.admin()
        there = self.cookie(self.call("/api/login", {"user": "test", "password": PASSWORD}))
        self.assertEqual(self.call("/api/password", {"current": "faux", "new": "nouveau1"}, Cookie=here)[0], 403)
        self.assertEqual(self.call("/api/password", {"current": PASSWORD, "new": "nouveau1"}, Cookie=here)[0], 200)
        self.assertEqual(self.call("/api/me", Cookie=here)[0], 200)
        self.assertEqual(self.call("/api/me", Cookie=there)[0], 401)
        self.assertEqual(self.call("/api/login", {"user": "test", "password": "nouveau1"})[0], 200)

    def test_reset_link_and_delete(self):
        boss = self.admin()
        friend = self.member()
        token = json.loads(self.call("/api/reset", {"user": "ami"}, Cookie=boss)[2])["token"]
        self.assertEqual(self.signup(token, "ignore", "tout-neuf")[0], 200)
        self.assertEqual(self.call("/api/me", Cookie=friend)[0], 401)
        self.assertEqual(sorted(auth.users()), ["ami", "test"])
        self.assertEqual(self.call("/api/user/delete", {"user": "test"}, Cookie=boss)[0], 400)
        self.assertEqual(self.call("/api/user/delete", {"user": "ami"}, Cookie=boss)[0], 200)
        self.assertEqual(self.call("/api/login", {"user": "ami", "password": "tout-neuf"})[0], 403)

    def test_old_single_account_is_migrated(self):
        auth.save("account.json", {"user": "ancien", **auth.secret_record("abcdef")})
        self.assertEqual(self.call("/api/login", {"user": "ancien", "password": "abcdef"})[0], 200)
        self.assertEqual(auth.users()["ancien"]["role"], "admin")

    def test_session_is_on_disk_without_the_token(self):
        cookie = self.admin()
        self.assertNotIn(cookie.split("=")[1], json.dumps(auth.load("sessions.json")))
        self.assertIn("Max-Age=15552000", self.call("/", Cookie=cookie)[1]["Set-Cookie"])

    def test_logout(self):
        cookie = self.admin()
        self.assertEqual(self.call("/api/logout", {}, Cookie=cookie)[0], 200)
        self.assertEqual(self.call("/api/me", Cookie=cookie)[0], 401)

    def test_brute_force_is_blocked(self):
        os.environ["TRUSTED_IP_HEADER"] = "CF-Connecting-IP"
        self.addCleanup(os.environ.pop, "TRUSTED_IP_HEADER")
        self.admin()
        bad = {"user": "test", "password": "nope00"}
        attacker = {"CF-Connecting-IP": "203.0.113.9"}
        for _ in range(auth.MAX_PER_IP):
            self.assertEqual(self.call("/api/login", bad, **attacker)[0], 403)
        good = {"user": "test", "password": PASSWORD}
        self.assertIn("15 minutes", self.call("/api/login", good, **attacker)[2])
        self.assertEqual(self.call("/api/login", good)[0], 200)

    def test_client_header_is_ignored_by_default(self):
        self.admin()
        bad = {"user": "test", "password": "nope00"}
        for n in range(auth.MAX_PER_IP):
            self.call("/api/login", bad, **{"CF-Connecting-IP": f"203.0.113.{n}"})
        self.assertIn("15 minutes", self.call("/api/login", bad)[2])

    def test_other_site_is_refused(self):
        self.assertEqual(self.call("/api/login", {}, Origin="https://evil.example")[0], 403)


if __name__ == "__main__":
    unittest.main()

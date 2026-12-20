"""Lance le vrai serveur en local et essaie de le contourner."""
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

    def signup(self, token, **headers):
        return self.call("/api/setup", {"token": token, "user": "test", "password": PASSWORD}, **headers)

    def test_needs_the_link_and_link_works_once(self):
        token = auth.new_link()
        self.assertEqual(self.signup("faux")[0], 403)
        code, head, _ = self.signup(token, **{"X-Forwarded-Proto": "https"})
        self.assertEqual(code, 200)
        for flag in ("HttpOnly", "SameSite=Strict", "Secure"):
            self.assertIn(flag, head["Set-Cookie"])
        self.assertEqual(self.signup(token)[0], 403)
        with self.assertRaises(ValueError):
            auth.new_link()

    def test_expired_link(self):
        token = auth.new_link()
        auth.save("setup.json", {"hash": auth.digest(token), "expires": time.time() - 1})
        self.assertEqual(self.signup(token)[0], 403)

    def test_nothing_without_session(self):
        self.signup(auth.new_link())
        self.assertIn("Se connecter", self.call("/")[2])
        for path in ("/api/status", "/api/finds", "/api/stats", "/api/services", "/torrents", "/storage", "/common.js", "/api/cleanup", "/api/files"):
            self.assertEqual(self.call(path)[0], 401)
        for path in ("/api/config", "/api/add", "/api/delete", "/api/pick", "/api/service", "/api/service/delete", "/api/cleanup"):
            self.assertEqual(self.call(path, {})[0], 401)

    def test_login_logout(self):
        self.signup(auth.new_link())
        code, head, _ = self.call("/api/login", {"user": "test", "password": PASSWORD})
        self.assertEqual(code, 200)
        cookie = head["Set-Cookie"].split(";")[0]
        self.assertIn("Déconnexion", self.call("/", Cookie=cookie)[2])
        self.assertEqual(self.call("/api/logout", {}, Cookie=cookie)[0], 200)
        self.assertEqual(self.call("/api/status", Cookie=cookie)[0], 401)

    def test_brute_force_is_blocked(self):
        os.environ["TRUSTED_IP_HEADER"] = "CF-Connecting-IP"
        self.addCleanup(os.environ.pop, "TRUSTED_IP_HEADER")
        self.signup(auth.new_link())
        bad = {"user": "test", "password": "nope"}
        attacker = {"CF-Connecting-IP": "203.0.113.9"}
        for _ in range(auth.MAX_PER_IP):
            self.assertEqual(self.call("/api/login", bad, **attacker)[0], 403)
        good = {"user": "test", "password": PASSWORD}
        self.assertIn("15 minutes", self.call("/api/login", good, **attacker)[2])
        self.assertEqual(self.call("/api/login", good)[0], 200)

    def test_session_is_on_disk_without_the_token(self):
        cookie = self.signup(auth.new_link())[1]["Set-Cookie"].split(";")[0]
        stored = auth.load("sessions.json")
        self.assertNotIn(cookie.split("=")[1], json.dumps(stored))
        self.assertIn("Max-Age=15552000", self.call("/", Cookie=cookie)[1]["Set-Cookie"])

    def test_client_header_is_ignored_by_default(self):
        self.signup(auth.new_link())
        bad = {"user": "test", "password": "nope"}
        for n in range(auth.MAX_PER_IP):
            self.call("/api/login", bad, **{"CF-Connecting-IP": f"203.0.113.{n}"})
        self.assertIn("15 minutes", self.call("/api/login", bad)[2])

    def test_other_site_is_refused(self):
        self.assertEqual(self.call("/api/login", {}, Origin="https://evil.example")[0], 403)


if __name__ == "__main__":
    unittest.main()

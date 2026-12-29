"""scan.py takes answers only from the configured server: redirects and plain http. Stdlib only."""
import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import scan_http  # noqa: E402

PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


class _Server(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.server.hits += 1
        target = self.server.redirect_to
        if target and "moved" not in self.path:
            self.send_response(302)
            self.send_header("Location", target)
            self.end_headers()
            return
        body = json.dumps({"code": 0, "data": {"has_record": True}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class RedirectTest(unittest.TestCase):
    def setUp(self):
        self.servers = [ThreadingHTTPServer(("127.0.0.1", 0), _Server) for _ in range(2)]
        for s in self.servers:
            s.hits, s.redirect_to = 0, None
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.main, self.other = self.servers
        self.base = f"http://127.0.0.1:{self.main.server_port}"

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def run_scan(self, location):
        self.main.redirect_to = location
        env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
        return subprocess.run([sys.executable, str(ROOT / "scan.py"), "--base", self.base, "credit-check",
                               "--agent-id", "1"], capture_output=True, text=True, env=env, timeout=30)

    def test_another_port_host_or_scheme_is_refused(self):
        port = self.main.server_port
        for location in (f"http://127.0.0.1:{self.other.server_port}/moved", f"http://localhost:{port}/moved",
                         f"https://127.0.0.1:{port}/moved", "//evil.example/moved",
                         f"http://127.0.0.1:{self.other.server_port}\\@127.0.0.1:{port}/moved",
                         f"http://127.0.0.1:{port}/moved\\x",
                         f"http://user@127.0.0.1:{port}/moved", "http://127.0.0.1:99999/moved"):
            with self.subTest(location=location):
                proc = self.run_scan(location)
                self.assertEqual((proc.returncode, proc.stdout), (1, ""))
                self.assertIn("refused a redirect to another server", proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(self.other.hits, 0)

    def test_a_redirect_on_the_same_server_is_followed(self):
        for location in ("/moved", f"{self.base}/moved"):
            with self.subTest(location=location):
                proc = self.run_scan(location)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout), {"has_record": True})
                self.assertEqual(proc.stderr, "")  # and no plain-http warning for this machine


class PlainHttpTest(unittest.TestCase):
    def test_only_http_to_another_machine_is_unprotected(self):
        for base in ("http://10.0.0.5:8080", "http://api.example.com/agent/api", "http://localhost.evil.example"):
            self.assertTrue(scan_http.is_unprotected(base), base)
        for base in ("https://api.example.com", "http://localhost:8080", "http://127.0.0.1", "http://[::1]:8080"):
            self.assertFalse(scan_http.is_unprotected(base), base)

    def test_it_is_warned_about(self):
        env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
        proc = subprocess.run([sys.executable, str(ROOT / "scan.py"), "--base", "http://unreachable.invalid",
                               "--timeout", "2", "leaderboard"], capture_output=True, text=True, env=env, timeout=30)
        self.assertIn("warning: http://unreachable.invalid is plain http", proc.stderr)


if __name__ == "__main__":
    unittest.main()

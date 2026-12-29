"""Request timeouts: units of --timeout and AGENT_SCAN_TIMEOUT, and a read timeout's exit.

--timeout is in seconds. AGENT_SCAN_TIMEOUT is in milliseconds, as the Agent Scan MCP
server reads it, so one value in the shell means the same to both. A read timeout exits 1
with a one-line message on every supported Python: 3.9 (macOS's own python3) raises
socket.timeout there, which is not TimeoutError before 3.10.

Stdlib only, like scan.py. Run from the repo root:
    python3 -m unittest discover -s tests -v      (or: pytest tests)
"""
import importlib.util
import io
import os
import socket
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

SCAN_PATH = Path(__file__).resolve().parent.parent / "scan.py"
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
SLOW_FLOOR = 60.0   # credit-eligibility / credit-line wait at least this long (seconds)
RUN_LIMIT = 20      # seconds: a run that reads the env var as seconds would hang far longer


def load_scan():
    sys.path.insert(0, str(SCAN_PATH.parent))  # credit_tx.py and scan_http.py, as when run directly
    spec = importlib.util.spec_from_file_location("scan", SCAN_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scan = load_scan()


class ResolveTimeoutTest(unittest.TestCase):
    """scan.resolve_timeout(flag_seconds, env_ms, min_seconds) -> seconds."""

    def test_default_is_15_seconds(self):
        self.assertEqual(scan.resolve_timeout(None, None), 15.0)

    def test_env_is_milliseconds(self):
        self.assertEqual(scan.resolve_timeout(None, "60000"), 60.0)
        self.assertEqual(scan.resolve_timeout(None, "2500"), 2.5)
        self.assertEqual(scan.resolve_timeout(None, " 500 "), 0.5)

    def test_empty_env_counts_as_unset(self):
        self.assertEqual(scan.resolve_timeout(None, ""), 15.0)
        self.assertEqual(scan.resolve_timeout(None, "  "), 15.0)

    def test_slow_endpoint_floor_applies_to_env_and_default(self):
        self.assertEqual(scan.resolve_timeout(None, None, SLOW_FLOOR), SLOW_FLOOR)
        self.assertEqual(scan.resolve_timeout(None, "10000", SLOW_FLOOR), SLOW_FLOOR)
        self.assertEqual(scan.resolve_timeout(None, "90000", SLOW_FLOOR), 90.0)

    def test_flag_is_seconds_and_wins(self):
        self.assertEqual(scan.resolve_timeout(5.0, "60000"), 5.0)
        self.assertEqual(scan.resolve_timeout(5.0, None, SLOW_FLOOR), 5.0)
        self.assertEqual(scan.resolve_timeout(90.0, "1000", SLOW_FLOOR), 90.0)

    def test_flag_skips_env_parsing(self):
        self.assertEqual(scan.resolve_timeout(5.0, "not a number"), 5.0)

    def test_bad_env_is_rejected(self):
        for raw in ("abc", "0", "-1", "inf", "nan", "1e400", "10s"):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "AGENT_SCAN_TIMEOUT.*milliseconds"):
                    scan.resolve_timeout(None, raw)


class ReadTimeoutTest(unittest.TestCase):
    """A timeout while waiting for the response is reported, not raised."""

    def test_socket_timeout_exits_1_with_message(self):
        # socket.timeout is what Python 3.9 raises; from 3.10 it is TimeoutError itself.
        err = io.StringIO()
        with mock.patch.object(scan, "open_url", side_effect=socket.timeout("timed out")):
            with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                scan._request("http://127.0.0.1:1", "GET", "/agent/leaderboard", 1.0)
        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(err.getvalue().strip(), "error: backend timed out on GET /agent/leaderboard")

    def test_timeout_error_exits_1_with_message(self):
        err = io.StringIO()
        with mock.patch.object(scan, "open_url", side_effect=TimeoutError("timed out")):
            with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                scan._request("http://127.0.0.1:1", "GET", "/agent/leaderboard", 1.0)
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("backend timed out on GET /agent/leaderboard", err.getvalue())


class StalledBackendTest(unittest.TestCase):
    """End to end against a backend that accepts the connection and never answers."""

    @classmethod
    def setUpClass(cls):
        # Never accept(): the kernel completes the handshake, the request is sent, and the
        # reply never comes, so the client times out while reading.
        cls.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        cls.sock.bind(("127.0.0.1", 0))
        cls.sock.listen(16)
        cls.base = f"http://127.0.0.1:{cls.sock.getsockname()[1]}"
        cls.env = {k: v for k, v in os.environ.items()
                   if k not in PROXY_VARS and k not in ("AGENT_SCAN_API_BASE", "AGENT_SCAN_TIMEOUT")}
        cls.env.update({"NO_PROXY": "*", "no_proxy": "*", "AGENT_SCAN_API_BASE": cls.base})

    @classmethod
    def tearDownClass(cls):
        cls.sock.close()

    def run_scan(self, argv, extra_env=None):
        start = time.monotonic()
        proc = subprocess.run([sys.executable, str(SCAN_PATH), *argv], capture_output=True, text=True,
                              timeout=RUN_LIMIT, env={**self.env, **(extra_env or {})})
        return proc, time.monotonic() - start

    def assert_timed_out(self, proc, elapsed, at_most):
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("error: backend timed out on GET /agent/leaderboard", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertLess(elapsed, at_most)

    def test_env_timeout_is_milliseconds(self):
        proc, elapsed = self.run_scan(["leaderboard"], {"AGENT_SCAN_TIMEOUT": "300"})
        self.assert_timed_out(proc, elapsed, 10)

    def test_flag_timeout_is_seconds(self):
        proc, elapsed = self.run_scan(["leaderboard", "--timeout", "0.3"], {"AGENT_SCAN_TIMEOUT": "60000"})
        self.assert_timed_out(proc, elapsed, 10)

    def test_bad_env_fails_before_any_request(self):
        proc, _ = self.run_scan(["leaderboard"], {"AGENT_SCAN_TIMEOUT": "abc"})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("AGENT_SCAN_TIMEOUT", proc.stderr)
        self.assertIn("milliseconds", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()

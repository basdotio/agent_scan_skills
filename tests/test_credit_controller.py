"""credit-delegate and credit-leave: argument checks and the backend routes they call.

A local HTTP server stands in for the backend (backend root style base), records each
request and answers a canned envelope. Stdlib only, like scan.py. Run from the repo root:
    python3 -m unittest discover -s tests -v      (or: pytest tests)
"""
import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

import credit_fixtures as fx

SCAN_PATH = Path(__file__).resolve().parent.parent / "scan.py"
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
DELEGATE = "0x000000000000000000000000000000000000dEaD"
OWNER = "0x7ee596E6e883700fC6541C273ca7F7168E1ec76C"
ZERO = "0x0000000000000000000000000000000000000000"
POOL = "0x1DE1b539c6503113F5DdAB5E25F80DED9E77D4B5"   # CreditPool proxy, BSC mainnet

DELEGATE_QUOTE = {
    "agent_id": "3072", "owner": OWNER, "current_delegate": "", "delegate": DELEGATE, "clears": False,
    "sender": "owner",
    "transaction": {"chain_id": "56", "to": POOL, "data": fx.call("0x94dcf2e6", "3072", DELEGATE),
                    "value": "0", "gas": 150000,
                    "description": "Set the agent's delegate (owner only)"},
}
LEAVE_QUOTE = {
    "agent_id": "3072", "owner": OWNER, "delegate": "", "sponsor_id": "425229", "bas_line": True,
    "line": "5000000000000000000", "line_usd": "5", "frozen": False,
    "bond": {"depositor": OWNER, "amount": "5000000000000000000", "amount_usd": "5",
             "releasable_after": 1796324003},
    "sender": "owner or delegate",
    "transaction": {"chain_id": "56", "to": POOL, "data": fx.call("0x67dfd4c9", "3072"), "value": "0", "gas": 600000,
                    "description": "Leave the line, handing it back to the sponsor (owner or delegate sends)"},
}


class _Backend(BaseHTTPRequestHandler):
    """Answers every GET with the server's current envelope and records path + query."""

    def do_GET(self):  # noqa: N802 (http.server naming)
        parts = urllib.parse.urlsplit(self.path)
        self.server.seen.append((parts.path, dict(urllib.parse.parse_qsl(parts.query))))
        body = json.dumps(self.server.envelope).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class CreditControllerCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Backend)
        cls.server.seen = []
        cls.server.envelope = {}
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.seen.clear()

    def run_scan(self, args: List[str], envelope: Dict[str, Any]) -> Tuple[int, str, str]:
        self.server.envelope = envelope
        env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
        env.pop("AGENT_SCAN_API_BASE", None)
        env["TZ"] = "Asia/Singapore"
        proc = subprocess.run([sys.executable, str(SCAN_PATH), "--base", self.base, *args],
                              capture_output=True, text=True, env=env, timeout=30)
        return proc.returncode, proc.stdout, proc.stderr

    def ok(self, data):
        return {"code": 0, "status": "success", "msg": "", "data": data}

    def test_delegate_sends_agent_and_address(self):
        code, out, err = self.run_scan(["credit-delegate", "--agent-id", "3072", "--delegate", DELEGATE],
                                       self.ok(DELEGATE_QUOTE))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), DELEGATE_QUOTE)
        self.assertEqual(self.server.seen, [("/agent/credit/tx/delegate", {"agent_id": "3072", "delegate": DELEGATE})])

    def test_clear_sends_the_zero_address(self):
        code, _, err = self.run_scan(["credit-delegate", "--agent-id", "3072", "--clear"],
                                     self.ok(fx.delegate(ZERO, "3072")))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.server.seen, [("/agent/credit/tx/delegate", {"agent_id": "3072", "delegate": ZERO})])

    def test_delegate_argument_errors_send_nothing(self):
        for args in (
            ["credit-delegate", "--agent-id", "3072"],                                   # neither
            ["credit-delegate", "--agent-id", "3072", "--delegate", DELEGATE, "--clear"],  # both
            ["credit-delegate", "--agent-id", "3072", "--delegate", ZERO],               # zero needs --clear
            ["credit-delegate", "--agent-id", "3072", "--delegate", "0x123"],
            ["credit-delegate", "--agent-id", "0", "--delegate", DELEGATE],
            ["credit-delegate", "--delegate", DELEGATE],
        ):
            with self.subTest(args=args):
                code, _, _ = self.run_scan(args, self.ok(DELEGATE_QUOTE))
                self.assertEqual(code, 2)
                self.assertEqual(self.server.seen, [])

    def test_zero_address_error_points_at_clear(self):
        _, _, err = self.run_scan(["credit-delegate", "--agent-id", "3072", "--delegate", ZERO], self.ok({}))
        self.assertIn("--clear", err)

    def test_leave_sends_the_agent(self):
        code, out, err = self.run_scan(["credit-leave", "--agent-id", "3072"], self.ok(LEAVE_QUOTE))
        self.assertEqual(code, 0, err)
        bond = {**LEAVE_QUOTE["bond"], "releasable_after_local": "2026-12-04 02:53:23 UTC+08:00"}
        self.assertEqual(json.loads(out), {**LEAVE_QUOTE, "bond": bond})
        self.assertEqual(self.server.seen, [("/agent/credit/tx/leave", {"agent_id": "3072"})])

    def test_leave_argument_errors_send_nothing(self):
        for args in (["credit-leave"], ["credit-leave", "--agent-id", "abc"], ["credit-leave", "--agent-id", "0"]):
            with self.subTest(args=args):
                code, _, _ = self.run_scan(args, self.ok(LEAVE_QUOTE))
                self.assertEqual(code, 2)
                self.assertEqual(self.server.seen, [])

    def test_a_rejection_says_when_to_try_again_in_words(self):
        envelope = {"code": 1, "status": "failed", "msg": "Rejected",
                    "data": {"reason": "EPOCH_FULL", "next_step": "wait", "retry_at": 1799229586}}
        code, out, _ = self.run_scan(["credit-leave", "--agent-id", "3072"], envelope)
        self.assertEqual(code, 3)
        self.assertRegex(json.loads(out)["data"]["retry_at_local"], r"^2027-01-06 \d\d:\d\d:46 UTC\+08:00$")

    def test_rejections_exit_3_with_reason_and_next_step(self):
        cases = (
            (["credit-leave", "--agent-id", "3068"], "LOAN_OPEN", "repay_loans"),
            (["credit-leave", "--agent-id", "3073"], "NO_LINE", "check_eligibility_again"),
            (["credit-delegate", "--agent-id", "3072", "--delegate", OWNER], "DELEGATE_IS_OWNER", "fix_request"),
            (["credit-delegate", "--agent-id", "3072", "--clear"], "DELEGATE_UNCHANGED", "fix_request"),
        )
        for args, reason, next_step in cases:
            with self.subTest(reason=reason):
                envelope = {"code": 1, "status": "failed", "msg": "Rejected",
                            "data": {"reason": reason, "next_step": next_step}}
                code, out, _ = self.run_scan(args, envelope)
                self.assertEqual(code, 3)
                got = json.loads(out)
                self.assertEqual((got["ok"], got["reason"], got["next_step"]), (False, reason, next_step))


if __name__ == "__main__":
    unittest.main()

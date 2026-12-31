"""Regression tests: scan.py reaches the backend through either base style.

Public gateway (https://<host>/agent/api) serves only /agent/api/<rest> and rewrites
it to the backend's /agent/<rest>; a backend root serves /agent/<rest> directly.

Stdlib only, like scan.py. Run from the repo root:
    python3 -m unittest discover -s tests -v      (or: pytest tests)
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Tuple

import credit_fixtures as fx

SCAN_PATH = Path(__file__).resolve().parent.parent / "scan.py"
GATEWAY_PREFIX = "/agent/api"
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
WALLET = "0x2222222222222222222222222222222222222222"
CONTRACT = "0x3333333333333333333333333333333333333333"
CONSENT = fx.consent()
# Routes whose answer carries a transaction, which scan.py checks; every other route gets {}.
ANSWERS = {
    "/agent/credit/check": lambda: {"agents": []},
    "/agent/credit/eligibility": fx.eligibility,
    "/agent/credit/line": fx.line,
    "/agent/credit/tx/borrow": lambda: fx.borrow(to=WALLET),
    "/agent/credit/tx/repay": fx.repay,
    "/agent/credit/tx/delegate": lambda: fx.delegate(WALLET),
    "/agent/credit/tx/leave": fx.leave,
}

# Every subcommand -> (extra args, backend routes it calls, in order).
# "{consent}" is replaced with a consent file path at run time.
COMMANDS: Dict[str, Tuple[List[str], List[str]]] = {
    "search": (["--name", "price"], ["/agent/identity/list"]),
    "agent": (["--uid", "86512"], ["/agent/identity/credits"]),
    "feedback": (["--uid", "86512"], ["/agent/feedback/credit", "/agent/identity/detail/feedbacks"]),
    "commerce": (["--uid", "86512", "--stats"],
                 ["/agent/identity/commerce/scores", "/agent/identity/commerce/stats"]),
    "jobs": (["--chain", "56"], ["/agent/commerce/jobs"]),
    "job": (["--chain", "56", "--contract", CONTRACT, "--job-id", "1"], ["/agent/commerce/jobs/detail"]),
    "leaderboard": (["--ecosystem"], ["/agent/leaderboard/scores", "/agent/leaderboard"]),
    "credit-check": (["--agent-id", "12345"], ["/agent/credit/check"]),
    "credit-loans": (["--agent-id", "12345", "--status", "active"], ["/agent/credit/loans"]),
    "credit-eligibility": (["--agent-id", "12345"], ["/agent/credit/eligibility"]),
    "credit-line": (["--agent-id", "12345", "--consent-file", "{consent}", "--consent-sig", "0x" + "ab" * 65],
                    ["/agent/credit/line"]),
    "credit-borrow": (["--agent-id", "12345", "--amount", "5", "--term-days", "14", "--to", WALLET],
                      ["/agent/credit/tx/borrow"]),
    "credit-repay": (["--loan-id", "7"], ["/agent/credit/tx/repay"]),
    "credit-delegate": (["--agent-id", "12345", "--delegate", WALLET], ["/agent/credit/tx/delegate"]),
    "credit-leave": (["--agent-id", "12345"], ["/agent/credit/tx/leave"]),
    "credit-register": (["--owner", WALLET, "--name", "Scout", "--description", "Tracks prices."],
                        ["/agent/credit/check"]),
}
SEMANTIC_SEARCH = (["search", "--semantic", "crypto prices"], ["/agent/identity/search/semantic"])
BACKEND_ROUTES = {r for _, routes in [*COMMANDS.values(), SEMANTIC_SEARCH] for r in routes}


def load_scan():
    sys.path.insert(0, str(SCAN_PATH.parent))  # credit_tx.py and scan_http.py, as when run directly
    spec = importlib.util.spec_from_file_location("scan", SCAN_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scan = load_scan()


class _GatewayAndBackend(BaseHTTPRequestHandler):
    """Answers like the real deployment: /agent/api/<rest> (gateway) and /agent/<rest>
    (backend) reach the same route table; anything else is 404."""

    seen: List[str] = []
    lock = threading.Lock()

    def log_message(self, *args):  # keep test output clean
        pass

    def _route(self, path: str) -> str:
        if path.startswith(GATEWAY_PREFIX + "/"):
            return "/agent" + path[len(GATEWAY_PREFIX):]
        return path

    def _handle(self):
        path = self.path.split("?", 1)[0]
        with self.lock:
            self.seen.append(path)
        if self.command == "POST":
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self._route(path) not in BACKEND_ROUTES:
            self.send_response(404)
            self.end_headers()
            return
        data = ANSWERS.get(self._route(path), dict)()
        raw = json.dumps({"code": 0, "status": "success", "msg": "", "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(raw)

    do_GET = _handle
    do_POST = _handle


def to_gateway(route: str) -> str:
    return GATEWAY_PREFIX + route[len("/agent"):]


class BackendUrlTest(unittest.TestCase):
    ROUTE = "/agent/credit/check"

    def test_backend_root_keeps_route(self):
        for base in ("http://h:8080", "http://h:8080/", "http://h:8080///"):
            with self.subTest(base=base):
                self.assertEqual(scan.backend_url(base, self.ROUTE), "http://h:8080/agent/credit/check")

    def test_backend_root_with_path_prefix_keeps_route(self):
        self.assertEqual(scan.backend_url("https://h/prefix/", self.ROUTE),
                         "https://h/prefix/agent/credit/check")

    def test_gateway_base_drops_route_agent_segment(self):
        for base in ("https://www.agent.bas.io/agent/api", "https://www.agent.bas.io/agent/api/",
                     "https://www.agent.bas.io/agent/api//"):
            with self.subTest(base=base):
                self.assertEqual(scan.backend_url(base, self.ROUTE),
                                 "https://www.agent.bas.io/agent/api/credit/check")

    def test_gateway_base_behind_path_prefix(self):
        self.assertEqual(scan.backend_url("https://h/edge/agent/api", "/agent/leaderboard"),
                         "https://h/edge/agent/api/leaderboard")

    def test_agent_api_elsewhere_is_not_rewritten(self):
        cases = {
            "https://h/agent/api/v2": "https://h/agent/api/v2/agent/credit/check",
            "https://h/agent/api/v2/": "https://h/agent/api/v2/agent/credit/check",
            "https://h/x-agent/api": "https://h/x-agent/api/agent/credit/check",
            "https://h/agent/apix": "https://h/agent/apix/agent/credit/check",
            "http://agent/api": "http://agent/api/agent/credit/check",  # host "agent", path /api
            "https://agent.api.example": "https://agent.api.example/agent/credit/check",
        }
        for base, want in cases.items():
            with self.subTest(base=base):
                self.assertEqual(scan.backend_url(base, self.ROUTE), want)

    def test_gateway_base_leaves_non_agent_route_alone(self):
        self.assertEqual(scan.backend_url("https://h/agent/api", "/agentx/y"), "https://h/agent/api/agentx/y")


class SubcommandBaseStyleTest(unittest.TestCase):
    """Runs every subcommand as a subprocess against a local gateway+backend stub."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _GatewayAndBackend)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.root = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.consent = os.path.join(cls.tmp.name, "consent.json")
        with open(cls.consent, "w", encoding="utf-8") as fh:
            json.dump(CONSENT, fh)
        cls.env = {k: v for k, v in os.environ.items()
                   if k not in PROXY_VARS and k not in ("AGENT_SCAN_API_BASE", "AGENT_SCAN_TIMEOUT")}
        cls.env.update({"NO_PROXY": "*", "no_proxy": "*"})

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def run_scan(self, base: str, argv: List[str]) -> Tuple[subprocess.CompletedProcess, List[str]]:
        args = [self.consent if a == "{consent}" else a for a in argv]
        with _GatewayAndBackend.lock:
            _GatewayAndBackend.seen.clear()
        proc = subprocess.run([sys.executable, str(SCAN_PATH), *args, "--timeout", "10"],
                              capture_output=True, text=True, timeout=60,
                              env={**self.env, "AGENT_SCAN_API_BASE": base})
        with _GatewayAndBackend.lock:
            return proc, list(_GatewayAndBackend.seen)

    def test_table_covers_every_subcommand(self):
        sub = next(a for a in scan.build_parser()._actions if a.dest == "cmd")
        self.assertEqual(set(sub.choices), set(COMMANDS))

    def assert_paths(self, base: str, argv: List[str], want: List[str]):
        proc, seen = self.run_scan(base, argv)
        self.assertEqual(proc.returncode, 0, f"{argv} on {base}: {proc.stderr}")
        self.assertEqual(seen, want, f"{argv} on {base}")

    def test_every_subcommand_backend_root(self):
        for base in (self.root, self.root + "/"):
            for name, (extra, routes) in [*COMMANDS.items(), ("search --semantic", SEMANTIC_SEARCH)]:
                argv = extra if name == "search --semantic" else [name, *extra]
                with self.subTest(base=base, cmd=name):
                    self.assert_paths(base, argv, routes)

    def test_every_subcommand_gateway(self):
        for base in (self.root + GATEWAY_PREFIX, self.root + GATEWAY_PREFIX + "/"):
            for name, (extra, routes) in [*COMMANDS.items(), ("search --semantic", SEMANTIC_SEARCH)]:
                argv = extra if name == "search --semantic" else [name, *extra]
                with self.subTest(base=base, cmd=name):
                    self.assert_paths(base, argv, [to_gateway(r) for r in routes])

    def test_base_flag_uses_gateway_too(self):
        proc, seen = self.run_scan("", ["credit-check", "--agent-id", "1", "--base", self.root + GATEWAY_PREFIX])
        self.assertEqual((proc.returncode, seen), (0, ["/agent/api/credit/check"]), proc.stderr)

    def test_agent_api_elsewhere_in_base_path_is_not_rewritten(self):
        proc, seen = self.run_scan(self.root + "/agent/api/v2", ["credit-check", "--agent-id", "1"])
        self.assertEqual(seen, ["/agent/api/v2/agent/credit/check"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("backend HTTP 404 on GET /agent/credit/check", proc.stderr)

    def test_invalid_base_fails_before_any_request(self):
        for base in ("www.agent.bas.io/agent/api", "ftp://h/agent/api", "https://h/agent/api?x=1"):
            with self.subTest(base=base):
                proc, seen = self.run_scan(base, ["leaderboard"])
                self.assertEqual((proc.returncode, seen), (1, []))
                self.assertIn("must be an http(s) URL", proc.stderr)


if __name__ == "__main__":
    unittest.main()

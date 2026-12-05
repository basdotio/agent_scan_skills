"""credit-line --consent-sig / --consent-sig-recovery: how the signature reaches the backend.

Binance's Agentic Wallet (`baw sign-message execute --json`, external-sign.md) returns
`signature` as hex without 0x and the recovery in a separate `signatureRecovery`
(example "01"); the docs elide the middle of the example, so 64 (r||s) or 65 (r||s||v)
bytes are both handled. The pool (OZ ECDSA) takes 65 bytes with v 27 or 28. Not yet
verified with a real Agentic Wallet.

A local HTTP server stands in for the backend and records the POST body. Stdlib only.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCAN_PATH = Path(__file__).resolve().parent.parent / "scan.py"
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
OWNER = "0x2222222222222222222222222222222222222222"
CONSENT = {"message": {"agentId": "12345", "sponsorId": "1", "owner": OWNER,
                       "maxPremiumBps": "0", "nonce": "0", "deadline": "1764503600"}}
R = "11" * 32
S = "22" * 32  # well below n/2: scan.py does not touch s either way
LINE_OK = {"code": 0, "status": "success", "msg": "", "data": {"agent_id": "12345", "status": "ready"}}


class _Backend(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 (http.server naming)
        length = int(self.headers.get("Content-Length", "0"))
        self.server.bodies.append(json.loads(self.rfile.read(length) or b"{}"))
        body = json.dumps(LINE_OK).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class CreditLineSignature(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Backend)
        cls.server.bodies = []
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        fd, cls.consent_path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as fh:
            json.dump(CONSENT, fh)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        os.unlink(cls.consent_path)

    def setUp(self):
        self.server.bodies.clear()

    def line(self, sig: str, recovery: Optional[str] = None) -> Tuple[int, str, List[Dict[str, Any]]]:
        self.server.bodies.clear()  # subtests share one setUp
        args = ["credit-line", "--agent-id", "12345", "--consent-file", self.consent_path, "--consent-sig", sig]
        if recovery is not None:
            args += ["--consent-sig-recovery", recovery]
        env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
        env.pop("AGENT_SCAN_API_BASE", None)
        proc = subprocess.run([sys.executable, str(SCAN_PATH), "--base", self.base, *args],
                              capture_output=True, text=True, env=env, timeout=30)
        return proc.returncode, proc.stderr, list(self.server.bodies)

    def sent_sig(self, sig: str, recovery: Optional[str] = None) -> str:
        code, err, bodies = self.line(sig, recovery)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(bodies), 1)
        return bodies[0]["consent_sig"]

    def test_65_bytes_with_or_without_0x(self):
        for sig in ("0x" + R + S + "1b", R + S + "1b", "0X" + R + S + "1c"):
            with self.subTest(sig=sig[:6]):
                self.assertEqual(self.sent_sig(sig).lower(), ("0x" + R + S + sig[-2:]).lower())

    def test_without_recovery_the_bytes_are_left_alone(self):
        # A contract wallet's (ERC-1271) signature may end in 0 or 1, and may be longer than 65 bytes.
        self.assertEqual(self.sent_sig(R + S + "00"), "0x" + R + S + "00")
        self.assertEqual(self.sent_sig("0x" + "ab" * 130), "0x" + "ab" * 130)

    def test_64_bytes_plus_recovery_becomes_65(self):
        for recovery, v in (("01", "1c"), ("00", "1b"), ("0x01", "1c"), ("1", "1c"), ("27", "1b"),
                            ("28", "1c"), ("1b", "1b"), ("1c", "1c")):
            with self.subTest(recovery=recovery):
                self.assertEqual(self.sent_sig(R + S, recovery), "0x" + R + S + v)

    def test_65_bytes_v_0_or_1_is_normalised_when_recovery_agrees(self):
        self.assertEqual(self.sent_sig(R + S + "01", "01"), "0x" + R + S + "1c")
        self.assertEqual(self.sent_sig("0x" + R + S + "00", "00"), "0x" + R + S + "1b")
        self.assertEqual(self.sent_sig(R + S + "1c", "01"), "0x" + R + S + "1c")

    def test_refusals_send_nothing(self):
        for sig, recovery in (
            (R + S, None),                 # 64 bytes, no recovery: also the shape of a seed
            ("0x" + R, None),              # 32 bytes: the shape of a private key
            (R + S + "1c", "00"),          # signature and recovery disagree
            (R + S, "02"),                 # recovery must be 0/1 or 27/28
            (R + S, "zz"),
            (R + S + "1c" + "00", "01"),   # with a recovery, only 64 or 65 bytes
            ("0x123", None),               # odd length
            ("not hex", None),
        ):
            with self.subTest(sig=sig[:8], recovery=recovery):
                code, _, bodies = self.line(sig, recovery)
                self.assertEqual(code, 2)
                self.assertEqual(bodies, [])


if __name__ == "__main__":
    unittest.main()

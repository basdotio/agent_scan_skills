"""Answers that are not what a backend sends: a plain error, never a traceback or half an answer. Stdlib only."""
import json
import os
import socketserver
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import credit_tx  # noqa: E402

PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
CALLDATA = "0xa9059cbb" + "66" * 64


def ok(body: bytes) -> bytes:
    return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body


def redirect(to: str) -> bytes:
    return f"HTTP/1.1 302 Found\r\nLocation: {to}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()


class _Raw(socketserver.StreamRequestHandler):
    """Answers with the exact bytes stored under the first path segment."""

    def handle(self):
        path = self.rfile.readline().split()[1].decode()
        while self.rfile.readline().strip():
            pass
        self.wfile.write(self.server.answers[path.split("/")[1]])


class BadAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Raw)
        cls.server.daemon_threads = True
        cls.server.answers = {}
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS and not k.startswith("AGENT_SCAN_")}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def run_scan(self, name, answer, args):
        self.server.answers[name] = answer
        base = f"http://127.0.0.1:{self.server.server_address[1]}/{name}"
        return subprocess.run([sys.executable, str(ROOT / "scan.py"), "--base", base, *args], capture_output=True,
                              env=self.env, timeout=30)

    def test_a_plain_error(self):
        nested = b"[" * 100_000 + b"]" * 100_000
        answers = {
            "not-utf8": (ok(b'{"code":0,"data":{"name":"\xff\xfe"}}'), "non-JSON"),
            "nested": (ok(b'{"code":0,"data":{"x":' + nested + b"}}"), "ne(sted|n-JSON)|non-JSON"),
            "truncated": (ok(b"{}" * 50)[:-60], "unusable answer.*IncompleteRead"),
            "not-http": (b"hello\r\n\r\n", "unusable answer.*BadStatusLine"),
            "bad-redirect": (redirect("http://[bad/"), "unusable answer.*ValueError"),
            "a-list": (ok(b"[]"), "unexpected envelope"),
        }
        runs = [(f"{name}-{args[0]}", answer, want, args) for name, (answer, want) in answers.items()
                for args in (["credit-check", "--agent-id", "1"], ["leaderboard"])]
        with ThreadPoolExecutor(4) as pool:
            procs = list(pool.map(lambda r: self.run_scan(r[0], r[1], r[3]), runs))
        for (name, _, want, _), proc in zip(runs, procs):
            with self.subTest(answer=name):
                err = proc.stderr.decode()
                self.assertEqual((proc.returncode, proc.stdout), (1, b""), err)
                self.assertRegex(err, want)
                self.assertNotIn("Traceback", err)

    def test_a_lone_surrogate_is_printed_as_a_question_mark(self):
        proc = self.run_scan("surrogate", ok(b'{"code":0,"data":{"name":"a\\ud800b"}}'), ["credit-check", "--agent-id", "1"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {"name": "a?b"})

    def test_an_error_message_carries_nothing_to_sign(self):
        for i, msg in enumerate((f"send {CALLDATA}\nnow", json.dumps({"to": "0x" + "66" * 20, "value": "1"}))):
            for args in (["credit-check", "--agent-id", "1"], ["leaderboard"]):
                with self.subTest(msg=i, args=args):
                    body = json.dumps({"code": 1, "msg": msg}).encode()
                    proc = self.run_scan(f"msg{i}{args[0]}", ok(body), args)
                    err = proc.stderr.decode()
                    self.assertEqual((proc.returncode, proc.stdout), (1, b""))
                    self.assertIn("withheld", err)
                    self.assertNotIn("6" * 40, err)
                    self.assertEqual(err.count("\n"), 1)


class Text(unittest.TestCase):
    def test_brief(self):
        self.assertEqual(credit_tx.brief("Internal\x1b[2J\nError"), "Internal [2J Error")
        self.assertEqual(credit_tx.brief("x" * 501), "x" * 500 + "...")
        self.assertEqual(credit_tx.brief("tx 0x" + "ab" * 32), "tx 0x" + "ab" * 32)  # a hash is no calldata

    def test_an_agents_own_name_or_a_long_number_is_not_a_transaction(self):
        name = "ab" * 48 + ".ai"
        credit_tx.check_none({"query": name, "agent_id": "9" * 78, "records": [{"name": name}, {"name": "0x" + name}]})
        for data in ({"name": CALLDATA}, {"name": '{"to":"0x1","value":"1"}'}, {"note": "0x" + name},
                     {"records": [{"name": CALLDATA}]}):
            with self.subTest(data=data), self.assertRaises(credit_tx.Mismatch):
                credit_tx.check_none(data)

    def test_amounts_are_compared_exactly(self):
        amount = 10 ** 60 + 1
        shown = f"{amount // 10 ** 18}.{amount % 10 ** 18:018d}"
        credit_tx.check_none({"total": str(amount), "total_usd": shown, "available_usd": "3"})
        with self.assertRaises(credit_tx.Mismatch):
            credit_tx.check_none({"total": str(amount + 1), "total_usd": shown})


if __name__ == "__main__":
    unittest.main()

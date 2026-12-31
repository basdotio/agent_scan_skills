"""credit-register: the registration file, the transaction built for it, and the check for an agent already held.

The expected calldata was made once with Foundry's `cast calldata`, not with this code; the MCP server and
credit.bas.io are tested with the same values.
"""
import base64
import hashlib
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent_register  # noqa: E402
from seed_words import SEED_WORDS  # noqa: E402

REGISTRY = "0x8004A169FB4a3325136EB29fA0ceB6D2e539a432"
OWNER = "0x7ee596E6e883700fC6541C273ca7F7168E1ec76C"
NAME, DESCRIPTION = "Price Scout", "Tracks token prices for its owner. 查价格 📈"
VECTOR = json.loads((ROOT / "tests" / "register_vector.json").read_text(encoding="utf-8"))
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


class RegistrationFile(unittest.TestCase):
    def test_matches_the_vector_made_with_cast(self):
        made = agent_register.build(NAME, DESCRIPTION)
        self.assertEqual(made["agent_uri"], VECTOR["agent_uri"])
        self.assertEqual(made["transaction"]["data"], VECTOR["data"])

    def test_the_file_is_the_standard_one_and_holds_only_what_was_given(self):
        made = agent_register.build(NAME, DESCRIPTION)
        prefix = "data:application/json;base64,"
        self.assertTrue(made["agent_uri"].startswith(prefix))
        file = json.loads(base64.b64decode(made["agent_uri"][len(prefix):]))
        self.assertEqual(file, {"type": "https://eips.ethereum.org/EIPS/eip-8004#registration-v1", "name": NAME,
                                "description": DESCRIPTION, "services": [], "active": True})
        self.assertEqual(made["registration"], file)

    def test_the_transaction_goes_to_the_registry_and_moves_no_bnb(self):
        tx = agent_register.build(NAME, DESCRIPTION)["transaction"]
        self.assertEqual((tx["chain_id"], tx["to"], tx["value"]), ("56", REGISTRY, "0"))

    def test_the_gas_limit_covers_what_was_measured_on_mainnet(self):
        # eth_estimateGas on BSC, 2026-12-31: length of the URI in bytes -> gas used.
        for size, used in ((337, 376162), (600, 563422), (1000, 867390), (2000, 1592814)):
            limit = agent_register.gas_limit(size)
            self.assertGreater(limit, used * 1.1, size)
            self.assertLess(limit, used * 1.5, size)

    def test_spaces_and_line_breaks_become_one_space(self):
        made = agent_register.build("  Price \n Scout ", "One.\r\n\tTwo. ")
        self.assertEqual((made["registration"]["name"], made["registration"]["description"]),
                         ("Price Scout", "One. Two."))

    def test_refuses_text_that_is_empty_too_long_or_hides_something(self):
        for name, description in (("", "x"), ("   ", "x"), ("x", ""), ("a" * 61, "x"), ("x", "a" * 501),
                                  ("a\u202eb", "x"), ("a\u200bb", "x"), ("a\x00b", "x"), ("x", "a\u2028b"),
                                  ("x", "\ud800")):
            with self.assertRaises(ValueError, msg=repr((name[:9], description[:9]))):
                agent_register.build(name, description)
        agent_register.build("a" * 60, "字" * 500)
        agent_register.build("Family 👩‍💻", "An emoji joined with U+200D is fine.")

    def test_refuses_a_private_key_or_seed_phrase_because_it_would_be_public_forever(self):
        for text in VECTOR["secrets"]:
            with self.assertRaises(ValueError, msg=text[:20]) as caught:
                agent_register.build("Scout", text)
            self.assertIn("private key or a seed phrase", str(caught.exception))
            self.assertNotIn(text[:20].lower(), str(caught.exception).lower())
        for plain in VECTOR["ordinary"]:
            agent_register.build("Scout", plain)

    def test_the_seed_words_are_the_published_bip39_list(self):
        listed = "".join(w + "\n" for w in sorted(SEED_WORDS)).encode()
        self.assertEqual(hashlib.sha256(listed).hexdigest(),
                         "2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda")

    def test_a_key_given_as_the_wallet_is_not_repeated(self):
        proc = subprocess.run([sys.executable, str(ROOT / "scan.py"), "credit-register", "--owner", "0x" + "ab" * 32,
                               "--name", "Scout", "--description", "x"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("abab", proc.stdout + proc.stderr)


class _Backend(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server naming)
        parts = urllib.parse.urlsplit(self.path)
        self.server.seen.append((parts.path, dict(urllib.parse.parse_qsl(parts.query))))
        body = json.dumps(self.server.envelope).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class Command(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Backend)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.seen = []
        self.answer([])

    def answer(self, agents: Any) -> None:
        self.server.envelope = {"code": 0, "status": "success", "msg": "", "data": {"query": OWNER, "agents": agents}}

    def run_cli(self, *extra: str, name: str = NAME, description: str = DESCRIPTION,
                owner: str = OWNER) -> Tuple[int, Dict[str, Any], str]:
        env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS and not k.startswith("AGENT_SCAN")}
        args: List[str] = [sys.executable, str(ROOT / "scan.py"), "credit-register", "--base", self.base,
                           *(["--owner", owner] if owner else []), "--name", name, "--description", description, *extra]
        proc = subprocess.run(args, capture_output=True, text=True, timeout=30, env=env)
        return proc.returncode, json.loads(proc.stdout) if proc.stdout else {}, proc.stderr

    def test_a_wallet_without_an_agent_gets_the_transaction(self):
        code, out, err = self.run_cli()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.server.seen, [("/agent/credit/check", {"address": OWNER})])
        self.assertEqual((out["ok"], out["owner"], out["next_step"]), (True, OWNER, "send_registration"))
        self.assertEqual(out["registration"]["name"], NAME)
        self.assertEqual(out["transaction"]["data"], VECTOR["data"])

    def test_a_wallet_with_an_agent_is_told_so_and_gets_no_transaction(self):
        self.answer([{"agent_id": "425564", "name": None, "exists": True}, {"agent_id": "9", "exists": False}])
        code, out, err = self.run_cli()
        self.assertEqual(code, 3, err)
        self.assertEqual((out["ok"], out["reason"], out["next_step"]),
                         (False, "ALREADY_HAS_AGENT", "use_existing_agent"))
        self.assertEqual(out["data"]["agents"], [{"agent_id": "425564", "name": None}])
        self.assertNotIn("transaction", json.dumps(out))

    def test_without_a_wallet_of_its_own_the_agent_gets_a_link_for_the_owner(self):
        code, out, err = self.run_cli(owner="")
        self.assertEqual(code, 0, err)
        self.assertEqual((out["ok"], out["next_step"]), (True, "owner_registers_on_site"))
        self.assertNotIn("transaction", out)
        self.assertEqual(self.server.seen, [])
        page, _, query = out["site_link"].partition("?")
        self.assertEqual(page, "https://credit.bas.io/#/register")
        self.assertEqual(dict(urllib.parse.parse_qsl(query)), {"name": NAME, "description": DESCRIPTION})
        self.assertNotRegex(out["site_link"], r"[\s\"'<>]")

    def test_another_agent_only_when_asked_for(self):
        self.answer([{"agent_id": "425564", "exists": True}])
        code, out, _ = self.run_cli("--another")
        self.assertEqual((code, out["ok"]), (0, True))
        self.assertEqual(self.server.seen, [])

    def test_no_transaction_when_the_backend_cannot_say_what_the_wallet_holds(self):
        for envelope in ({"code": 1, "msg": "Internal Error"}, {"code": 0, "data": {"agents": "none"}},
                         {"code": 0, "data": {}}, {"code": 0, "data": {"agents": ["x"]}}):
            self.server.envelope = envelope
            code, out, err = self.run_cli()
            self.assertNotEqual(code, 0, envelope)
            self.assertNotIn("transaction", out)
            self.assertTrue(err)

    def test_bad_arguments_stop_before_any_request(self):
        for change in ({"owner": "0x123"}, {"owner": "0x" + "0" * 40}, {"name": ""}, {"description": "0x" + "ab" * 32}):
            code, out, err = self.run_cli(**change)
            self.assertEqual((code, out), (2, {}), err)
        self.assertNotIn("abab", err)
        self.assertEqual(self.server.seen, [])


if __name__ == "__main__":
    unittest.main()

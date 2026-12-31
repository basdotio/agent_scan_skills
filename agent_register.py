"""Register an ERC-8004 agent on BSC: the registration file and the unsigned transaction (stdlib only).

Built here, not by the backend: `register(string agentURI)` on the identity registry takes
nothing but the text the owner agreed to. The registration file travels inside the
transaction as a data: URI, so the owner needs no web address for it. Nothing here signs,
sends or reads the chain.
"""
import argparse
import base64
import json
import re
import unicodedata
import urllib.parse
from typing import Any, Callable, Dict, List, Optional

import credit_tx
from seed_words import SEED_WORDS

REGISTRY = "0x8004A169FB4a3325136EB29fA0ceB6D2e539a432"   # ERC-8004 identity registry, BSC mainnet
REGISTER = "0xf2c298be"                                   # register(string)
FILE_TYPE = "https://eips.ethereum.org/EIPS/eip-8004#registration-v1"
URI_PREFIX = "data:application/json;base64,"
SITE_PAGE = "https://credit.bas.io/#/register"
MAX_NAME_CHARS = 60
MAX_DESCRIPTION_CHARS = 500
WORD_BYTES = 32
# eth_estimateGas on BSC, 2026-12-31: 96,786 for an empty URI, then about 24,000 for every 32 bytes.
GAS_BASE, GAS_PER_WORD = 130_000, 25_000

ZERO_WIDTH_JOINER = "\u200d"              # joins emoji; every other invisible character is refused
_BLANKS_RE = re.compile(r"[ \t\r\n]+")
_KEY_RE = re.compile(r"[0-9a-fA-F]{64}|[xyzt]prv[1-9A-HJ-NP-Za-km-z]{20}")  # raw, or a BIP-32 extended key
_WORDS_RE = re.compile(r"[a-z]+")
MIN_SEED_WORDS = 12


def _has_seed_phrase(text: str) -> bool:
    """12 BIP-39 words in a row, whatever stands between them (numbers, commas, line breaks)."""
    run = 0
    for word in _WORDS_RE.findall(text.lower()):
        run = run + 1 if word in SEED_WORDS else 0
        if run >= MIN_SEED_WORDS:
            return True
    return False


def _looks_secret(text: str) -> bool:
    return bool(_KEY_RE.search(text)) or _has_seed_phrase(text)


def _hidden(char: str) -> bool:
    return char != ZERO_WIDTH_JOINER and unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp")


def clean_text(value: str, what: str, max_chars: int) -> str:
    """The text as it goes on chain, or a ValueError that says why not and never repeats the text."""
    text = _BLANKS_RE.sub(" ", value).strip(" ")
    if not text.strip():
        raise ValueError(f"the {what} is empty")
    if len(text) > max_chars:
        raise ValueError(f"the {what} has {len(text)} characters, at most {max_chars} fit")
    if any(_hidden(c) for c in text):
        raise ValueError(f"the {what} contains hidden or control characters")
    if _looks_secret(text):
        raise ValueError(f"the {what} looks like a private key or a seed phrase, and it would be public for good")
    return text


def clean_name(value: str) -> str:
    return clean_text(value, "name", MAX_NAME_CHARS)


def clean_description(value: str) -> str:
    return clean_text(value, "description", MAX_DESCRIPTION_CHARS)


def _words(size: int) -> int:
    return -(-size // WORD_BYTES)


def gas_limit(uri_bytes: int) -> int:
    """A cap a fifth above the estimate: what is not used is not charged."""
    return (GAS_BASE + GAS_PER_WORD * _words(uri_bytes)) * 6 // 5


def _calldata(uri: str) -> str:
    body = uri.encode("ascii")
    padded = body.ljust(_words(len(body)) * WORD_BYTES, b"\0")
    return f"{REGISTER}{WORD_BYTES:064x}{len(body):064x}{padded.hex()}"


def build(name: str, description: str) -> Dict[str, Any]:
    """{registration, agent_uri, transaction} for a name and a description, both checked."""
    file = {"type": FILE_TYPE, "name": clean_name(name), "description": clean_description(description),
            "services": [], "active": True}
    text = json.dumps(file, ensure_ascii=False, separators=(",", ":"))
    uri = URI_PREFIX + base64.b64encode(text.encode("utf-8")).decode("ascii")
    return {
        "registration": file,
        "agent_uri": uri,
        "transaction": {
            "chain_id": credit_tx.CHAIN_ID, "to": REGISTRY, "data": _calldata(uri), "value": "0",
            "gas": gas_limit(len(uri)),
            "description": "Register an ERC-8004 agent; the wallet that sends this owns it",
        },
    }


def held_agents(data: Any) -> List[Dict[str, Any]]:
    """The agents in a credit/check?address= answer, or a ValueError when it does not say."""
    agents = data.get("agents") if isinstance(data, dict) else None
    if not isinstance(agents, list) or not all(isinstance(a, dict) and a.get("agent_id") for a in agents):
        raise ValueError("the backend did not say which agents this wallet has")
    return [{"agent_id": str(a["agent_id"]), "name": a.get("name")} for a in agents if a.get("exists") is not False]


def site_link(file: Dict[str, Any]) -> str:
    """The page where the owner registers from their own wallet, with the two texts filled in."""
    query = {"name": file["name"], "description": file["description"]}
    return f"{SITE_PAGE}?{urllib.parse.urlencode(query, quote_via=urllib.parse.quote, safe='')}"


def answer(owner: Optional[str], name: str, description: str, held: Any) -> Dict[str, Any]:
    """What credit-register prints: a transaction for `owner`, or a link when there is no `owner`.

    `held` is what the backend says of the owner's agents; None when it was not asked.
    """
    agents = [] if held is None else held_agents(held)
    if agents:
        return {"ok": False, "reason": "ALREADY_HAS_AGENT", "next_step": "use_existing_agent",
                "data": {"agents": agents}}
    made = build(name, description)
    if owner is None:
        file = made["registration"]
        return {"ok": True, "next_step": "owner_registers_on_site", "registration": file, "site_link": site_link(file)}
    return {"ok": True, "owner": owner, "next_step": "send_registration", **made}


def _argument(clean: Callable[[str], str]) -> Callable[[str], str]:
    def parse(value: str) -> str:
        try:
            return clean(value)
        except ValueError as e:
            raise argparse.ArgumentTypeError(str(e))
    return parse


def add_parser(sub, common, address: Callable[[str], str], func: Callable[[Any], None]) -> None:
    def owner(value: str) -> str:
        wallet = address(value)
        if int(wallet, 16) == 0:
            raise argparse.ArgumentTypeError("the zero address is not a wallet")
        return wallet

    s = sub.add_parser("credit-register", parents=[common],
                       help="no ERC-8004 agent yet: the unsigned transaction, or a link for the owner, to register one")
    s.add_argument("--owner", type=owner,
                   help="your own wallet, which will send the transaction and so own the agent and its line; "
                        "leave it out to get a link for the owner's wallet")
    s.add_argument("--name", type=_argument(clean_name), required=True,
                   help=f"public, at most {MAX_NAME_CHARS} characters")
    s.add_argument("--description", type=_argument(clean_description), required=True,
                   help=f"what the agent does; public, at most {MAX_DESCRIPTION_CHARS} characters")
    s.add_argument("--another", action="store_true",
                   help="register one even if the wallet owns or is linked to an agent already")
    s.set_defaults(func=func)

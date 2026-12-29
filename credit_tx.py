"""Check what the backend returns before anyone is asked to sign it (stdlib only).

The backend builds the unsigned BAS Credit transactions and the consent. scan.py prints
them only after every field has been compared with the command's own arguments and with the
contracts below, so a wrong or tampered answer never reaches the owner's wallet. Each call
is `selector + 32-byte words`; nothing here signs, sends or reads the chain.
"""
import json
import re
import sys
import time
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

# BAS Credit on BSC mainnet, the only deployment (credit/SKILL.md, "Contracts").
CHAIN_ID = "56"
USDC = "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"
POOL = "0x1DE1b539c6503113F5DdAB5E25F80DED9E77D4B5"
TREASURY = "0x5b9535D343DD2EaAFc904e8b025358aaCc951Ccb"
BOND = "0x8b2564522561c24B754d963C080dA18fff3E067a"
SPONSOR_ID = 425229                      # the treasury's agentId, the consent's sponsorId

UNIT = 10 ** 18
LINE_AMOUNTS = (5 * UNIT, 25 * UNIT)
BOND_AMOUNT = 5 * UNIT                   # also the only size of a bonded line
SECONDS_PER_DAY = 86400
FEE_DAY_DIVISOR = 3000                   # 1% per 30 days: amount * days / 3000
# Largest repayment printed: the 25 USDC maximum draw plus 5%, room for a fee change.
MAX_DUE = 25 * UNIT * 105 // 100
MAX_INVITE_SECONDS = 3600                # the treasury rejects an expiry further ahead
CLOCK_SKEW_SECONDS = 120
MAX_GAS = 5_000_000

APPROVE, DEPOSIT, BORROW = "0x095ea7b3", "0xb6b55f25", "0x1a29492b"
REPAY, FIRST_LINE = "0x895a7485", "0x23bbfe96"
SET_DELEGATE, LEAVE = "0x94dcf2e6", "0x67dfd4c9"
FIRST_LINE_WORDS = 12                    # fixed part; two `bytes` follow it

TX_KEYS = ("transaction", "transactions", "bond_transactions")
CONSENT_FIELDS = ("agentId", "sponsorId", "owner", "maxPremiumBps", "nonce", "deadline")
CONSENT_DOMAIN = {"name": "BAS Credit", "version": "1", "chainId": 56, "verifyingContract": POOL}
CONSENT_TYPES = {
    "EIP712Domain": [("name", "string"), ("version", "string"), ("chainId", "uint256"),
                     ("verifyingContract", "address")],
    "Consent": [("agentId", "uint256"), ("sponsorId", "uint256"), ("owner", "address"),
                ("maxPremiumBps", "uint256"), ("nonce", "uint256"), ("deadline", "uint256")],
}

_UINT_RE = re.compile(r"[0-9]{1,78}")
_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")
_DATA_RE = re.compile(r"0x[0-9a-fA-F]+")


class Mismatch(ValueError):
    """Something is not what the command asked for."""


class Step(NamedTuple):
    """One expected transaction: where it goes and every argument it carries."""
    what: str
    to: str
    selector: str
    args: Tuple[int, ...]


def uint(value: Any, what: str) -> int:
    """A non-negative integer given as a decimal string or a JSON integer."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and _UINT_RE.fullmatch(value):
        return int(value)
    raise Mismatch(f"{what} is not a whole number: {value!r}")


def address(value: Any, what: str) -> int:
    if isinstance(value, str) and _ADDRESS_RE.fullmatch(value):
        return int(value, 16)
    raise Mismatch(f"{what} is not an address: {value!r}")


def _expect(what: str, got: Any, want: Any) -> None:
    if got != want:
        raise Mismatch(f"{what} is {got!r}, expected {want!r}")


def _expect_address(what: str, got: Any, want: str) -> None:
    if address(got, what) != int(want, 16):
        raise Mismatch(f"{what} is {got}, expected {want}")


def _words(data: Any, selector: str, what: str) -> List[int]:
    """The 32-byte words after `selector`."""
    if not isinstance(data, str) or not _DATA_RE.fullmatch(data):
        raise Mismatch(f"{what}: data is not hex")
    body = data[10:]
    _expect(f"{what}: function selector", data[:10].lower(), selector)
    if len(body) % 64:
        raise Mismatch(f"{what}: data has an incomplete argument")
    return [int(body[i:i + 64], 16) for i in range(0, len(body), 64)]


def _check_envelope(tx: Any, to: str, what: str) -> None:
    """Everything but `data`: chain, target contract, no BNB attached, a sane gas limit."""
    if not isinstance(tx, dict):
        raise Mismatch(f"{what}: not a transaction")
    _expect(f"{what}: chain_id", str(tx.get("chain_id")), CHAIN_ID)
    _expect_address(f"{what}: to", tx.get("to"), to)
    _expect(f"{what}: value", tx.get("value"), "0")
    if not 0 < uint(tx.get("gas"), f"{what}: gas") <= MAX_GAS:
        raise Mismatch(f"{what}: gas is out of range: {tx.get('gas')!r}")


def _check_step(tx: Any, step: Step) -> None:
    _check_envelope(tx, step.to, step.what)
    words = _words(tx["data"] if "data" in tx else None, step.selector, step.what)
    if len(words) != len(step.args):
        raise Mismatch(f"{step.what}: {len(words)} arguments, expected {len(step.args)}")
    for i, (got, want) in enumerate(zip(words, step.args)):
        if got != want:
            raise Mismatch(f"{step.what}: argument {i + 1} is {got} ({got:#x}), expected {want} ({want:#x})")


def _check_steps(txs: Any, steps: Sequence[Step]) -> None:
    if not isinstance(txs, list) or len(txs) != len(steps):
        raise Mismatch(f"expected {len(steps)} transactions: {', '.join(s.what for s in steps)}")
    for tx, step in zip(txs, steps):
        _check_step(tx, step)


def _only(data: Dict[str, Any], *allowed: str) -> None:
    """No transaction where this command does not expect one: it would go unchecked."""
    extra = [k for k in TX_KEYS if data.get(k) is not None and k not in allowed]
    if extra:
        raise Mismatch(f"unexpected {', '.join(extra)} in the response")


# ── consent ────────────────────────────────────────────────────────────────

def _check_typed_data(consent: Dict[str, Any]) -> None:
    """The EIP-712 wrapper is exactly the pool's: other fields or types sign something else."""
    _expect("consent: primaryType", consent.get("primaryType"), "Consent")
    domain = consent.get("domain")
    if not isinstance(domain, dict) or set(domain) != set(CONSENT_DOMAIN):
        raise Mismatch("consent: domain fields differ from the pool's")
    for key in ("name", "version"):
        _expect(f"consent: domain.{key}", domain[key], CONSENT_DOMAIN[key])
    _expect("consent: domain.chainId", uint(domain["chainId"], "consent: domain.chainId"), CONSENT_DOMAIN["chainId"])
    _expect_address("consent: domain.verifyingContract", domain["verifyingContract"], POOL)
    want = {name: [{"name": n, "type": t} for n, t in fields] for name, fields in CONSENT_TYPES.items()}
    if consent.get("types") != want:
        raise Mismatch("consent: types differ from the pool's")


def consent_words(consent: Any, agent_id: str) -> Tuple[int, ...]:
    """Check a consent (whole typed data, or its message alone) and return its six values."""
    if not isinstance(consent, dict) or not consent:
        raise Mismatch("consent must be a JSON object: the `consent` returned by credit-eligibility, unmodified")
    message = consent.get("message", consent)
    if not isinstance(message, dict):
        raise Mismatch("consent.message must be a JSON object")
    missing = [k for k in CONSENT_FIELDS if message.get(k) in (None, "")]
    if missing:
        raise Mismatch(f"consent is missing {', '.join(missing)}: save the `consent` object from "
                       "credit-eligibility, not the whole response")
    if "message" in consent:
        _check_typed_data(consent)
    if set(message) != set(CONSENT_FIELDS):
        raise Mismatch("consent has fields the pool does not know")
    values = tuple(address(message[k], f"consent: {k}") if k == "owner" else uint(message[k], f"consent: {k}")
                   for k in CONSENT_FIELDS)
    if values[0] != int(agent_id):
        raise Mismatch(f"consent is for agentId {message['agentId']}, not {agent_id}")
    _expect("consent: sponsorId (the BAS treasury)", values[1], SPONSOR_ID)
    _expect("consent: maxPremiumBps", values[3], 0)
    return values


def load_consent(path: str, agent_id: str) -> Dict[str, Any]:
    """Read and check the `consent` saved from credit-eligibility (file path or '-')."""
    try:
        if path == "-":
            raw = sys.stdin.read()
        else:
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
    except OSError as e:
        raise Mismatch(f"cannot read consent file {path}: {e.strerror or e}") from e
    try:
        consent = json.loads(raw)
    except json.JSONDecodeError as e:
        raise Mismatch("consent file is not valid JSON") from e
    consent_words(consent, agent_id)
    return consent


# ── one check per command ──────────────────────────────────────────────────

def _bond_steps(agent_id: str) -> List[Step]:
    return [Step("bond approval", USDC, APPROVE, (int(BOND, 16), BOND_AMOUNT)),
            Step("bond deposit", BOND, DEPOSIT, (int(agent_id),))]


def check_eligibility(data: Dict[str, Any], agent_id: str) -> None:
    _only(data, "bond_transactions")
    if data.get("consent") is not None:
        consent_words(data["consent"], agent_id)
    if data.get("bond_transactions") is not None:
        _check_steps(data["bond_transactions"], _bond_steps(agent_id))


def _check_first_line_layout(words: Sequence[int], what: str) -> None:
    """The invitation and the signature sit right after the fixed part, with nothing left over."""
    end = FIRST_LINE_WORDS
    for offset_at in (4, 11):
        if len(words) <= end or words[offset_at] != end * 32:
            raise Mismatch(f"{what}: unexpected data layout")
        end += 1 + (words[end] + 31) // 32
    if end != len(words):
        raise Mismatch(f"{what}: unexpected data layout")


def _check_first_line(tx: Any, agent_id: str, consent: Sequence[int], shown: Any, now: Optional[float]) -> None:
    """treasury.firstLine against the signed consent and the invite shown next to it.

    The two trailing `bytes` (the treasury's invitation and the owner's signature) are not
    compared: the contracts verify both, over exactly the values checked here.
    """
    what = "open the line"
    _check_envelope(tx, TREASURY, what)
    words = _words(tx.get("data"), FIRST_LINE, what)
    _check_first_line_layout(words, what)
    line_agent, amount, bonded, expiry = words[:4]
    _expect(f"{what}: agentId", line_agent, int(agent_id))
    if amount not in LINE_AMOUNTS or bonded not in (0, 1) or (bonded and amount != BOND_AMOUNT):
        raise Mismatch(f"{what}: no such line: amount {amount}, bonded {bonded}")
    current = time.time() if now is None else now
    if not current < expiry <= current + MAX_INVITE_SECONDS + CLOCK_SKEW_SECONDS:
        raise Mismatch(f"{what}: the invitation's expiry {expiry} has passed or is more than an hour ahead "
                       "(check this computer's clock)")
    if tuple(words[5:11]) != tuple(consent):
        raise Mismatch(f"{what}: the consent inside differs from the one the owner signed")
    if not isinstance(shown, dict):
        raise Mismatch(f"{what}: the response has no invite to show the owner")
    _expect(f"{what}: invite.amount", uint(shown.get("amount"), "invite.amount"), amount)
    _expect(f"{what}: invite.bonded", shown.get("bonded"), bool(bonded))
    _expect(f"{what}: invite.expiry", uint(shown.get("expiry"), "invite.expiry"), expiry)


def check_line(data: Dict[str, Any], agent_id: str, consent: Any, required: bool, now: Optional[float] = None) -> None:
    _only(data, "transaction", "bond_transactions")
    if data.get("bond_transactions") is not None:
        _check_steps(data["bond_transactions"], _bond_steps(agent_id))
    if required or data.get("transaction") is not None:
        _check_first_line(data.get("transaction"), agent_id, consent_words(consent, agent_id), data.get("invite"), now)


def check_borrow(data: Dict[str, Any], agent_id: str, amount: str, term_days: int, to: str) -> None:
    _only(data, "transaction")
    principal, fee = int(amount), uint(data.get("fee"), "fee")
    most = principal * term_days // FEE_DAY_DIVISOR
    if fee > most:
        raise Mismatch(f"fee {fee} is above 1% per 30 days ({most})")
    _expect("principal", uint(data.get("principal"), "principal"), principal)
    _expect("due", uint(data.get("due"), "due"), principal + fee)
    _expect("term_days", uint(data.get("term_days"), "term_days"), term_days)
    _check_step(data.get("transaction"), Step(
        "borrow", POOL, BORROW, (int(agent_id), principal, term_days * SECONDS_PER_DAY, int(to, 16), fee)))


def check_repay(data: Dict[str, Any], loan_id: str, agent_id: Optional[str]) -> None:
    _only(data, "transactions")
    _expect("loan_id", uint(data.get("loan_id"), "loan_id"), int(loan_id))
    borrower, due = uint(data.get("agent_id"), "agent_id"), uint(data.get("due"), "due")
    if agent_id is not None:
        _expect("agent_id of this draw", borrower, int(agent_id))
    if not 0 < due <= MAX_DUE:
        raise Mismatch(f"due {due} is more than any draw can cost ({MAX_DUE})")
    _check_steps(data.get("transactions"), [
        Step("repay approval", USDC, APPROVE, (int(POOL, 16), due)),
        Step("repay", POOL, REPAY, (int(loan_id), borrower, due))])


def check_delegate(data: Dict[str, Any], agent_id: str, delegate: str) -> None:
    _only(data, "transaction")
    _expect("delegate", address(data.get("delegate"), "delegate"), int(delegate, 16))
    _check_step(data.get("transaction"),
                Step("set the delegate", POOL, SET_DELEGATE, (int(agent_id), int(delegate, 16))))


def check_leave(data: Dict[str, Any], agent_id: str) -> None:
    _only(data, "transaction")
    _expect("agent_id", uint(data.get("agent_id"), "agent_id"), int(agent_id))
    _check_step(data.get("transaction"), Step("leave the line", POOL, LEAVE, (int(agent_id),)))


def check_none(data: Dict[str, Any]) -> None:
    """For read-only commands and rejections that should carry no transaction."""
    _only(data)

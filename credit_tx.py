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
from datetime import datetime
from decimal import Decimal, localcontext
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
MAX_CONSENT_SECONDS = 2 * 3600           # the pool's consent lasts an hour; the rest is clock difference
MAX_GAS = 5_000_000
# Measured minimums: below them the transaction fails and its gas is spent for nothing.
MIN_GAS_BORROW, MIN_GAS_DELEGATE, MIN_GAS_LEAVE = 900_000, 100_000, 450_000
MIN_GAS_REPAY, MIN_GAS_DEPOSIT, MIN_GAS_FIRST_LINE = 330_000, 243_000, 420_000
MIN_GAS = 60_000                         # an approval
DUE_AT_TOLERANCE_SECONDS = 3600          # due_at is an estimate from the backend's clock

APPROVE, DEPOSIT, BORROW = "0x095ea7b3", "0xb6b55f25", "0x1a29492b"
REPAY, FIRST_LINE = "0x895a7485", "0x23bbfe96"
SET_DELEGATE, LEAVE = "0x94dcf2e6", "0x67dfd4c9"
FIRST_LINE_WORDS = 12                    # fixed part; two `bytes` follow it

TX_KEYS = ("transaction", "transactions", "bond_transactions")
TX_FIELDS = ("chain_id", "to", "data", "value", "gas", "description")
# What a transaction or a signing request looks like, wherever it is and whatever it is called.
CALL_PARTS = {"data", "input", "inputdata", "calldata", "value", "gas", "gaslimit"}
SIGNING_PARTS = {"primarytype", "verifyingcontract", "typeddata", "eip712"}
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
# Selector + one word: longer than any address or hash. Without 0x, longer than any number too.
_CALLDATA_RE = re.compile(r"0[xX][0-9a-fA-F]{72,}|[0-9a-fA-F]{79,}")
# A transaction or typed data written as JSON inside a string.
_JSON_REQUEST_RE = re.compile(r"""["']\s*(?:to|primaryType|verifyingContract)\s*\\*["']\s*:""", re.IGNORECASE)
# Times in the answers are Unix seconds: ten digits, 2001 to 2286.
_UNIX_TIME_RE = re.compile(r"[1-9][0-9]{9}")
TIME_KEYS = ("at", "expiry", "as_of_time")
TIME_SUFFIXES = ("_at", "_after", "_until")
_NOT_ALNUM_RE = re.compile(r"[^a-z0-9]")
# Names are chosen by agents, not by the backend, and an all-hex one is still a name.
NAME_KEYS = {"name", "query"}
MAX_NAME_CHARS = 131                     # the backend's limit of 128, plus ".ai"
MAX_SHOWN_CHARS = 500


class Mismatch(ValueError):
    """Something is not what the command asked for."""


class Step(NamedTuple):
    """One expected transaction: where it goes and every argument it carries."""
    what: str
    to: str
    selector: str
    args: Tuple[int, ...]
    min_gas: int = MIN_GAS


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


def _check_envelope(tx: Any, to: str, what: str, min_gas: int = MIN_GAS) -> None:
    """Everything but `data`: chain, target contract, no BNB attached, a sane gas limit."""
    if not isinstance(tx, dict):
        raise Mismatch(f"{what}: not a transaction")
    _expect(f"{what}: chain_id", str(tx.get("chain_id")), CHAIN_ID)
    _expect_address(f"{what}: to", tx.get("to"), to)
    _expect(f"{what}: value", tx.get("value"), "0")
    if not min_gas <= uint(tx.get("gas"), f"{what}: gas") <= MAX_GAS:
        raise Mismatch(f"{what}: gas is out of range: {tx.get('gas')!r}, expected {min_gas} to {MAX_GAS}")


def _check_step(tx: Any, step: Step) -> None:
    _check_envelope(tx, step.to, step.what, step.min_gas)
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


def _is_request_text(text: str) -> bool:
    return bool(_CALLDATA_RE.search(text) or _JSON_REQUEST_RE.search(text))


def brief(text: Any) -> str:
    """Backend text for stderr: one line, no control characters, nothing to sign or send."""
    line = "".join(c if c.isprintable() else " " for c in str(text))
    if _JSON_REQUEST_RE.search(line):
        return "(text withheld: it contains a transaction or signing request)"
    line = _CALLDATA_RE.sub("(hex data withheld)", line)
    return line if len(line) <= MAX_SHOWN_CHARS else line[:MAX_SHOWN_CHARS] + "..."


def _refuse_hidden(value: Any, where: str) -> None:
    """Nothing that looks like something to sign or send, at any depth, where no check covers it."""
    if isinstance(value, str):
        if _is_request_text(value):
            raise Mismatch(f"unexpected transaction data in {where}")
    elif isinstance(value, list):
        for item in value:
            _refuse_hidden(item, where)
    elif isinstance(value, dict):
        names = {_NOT_ALNUM_RE.sub("", str(k).lower()) for k, v in value.items() if v is not None}
        if ("to" in names and names & CALL_PARTS) or names & SIGNING_PARTS:
            raise Mismatch(f"unexpected transaction or signing request in {where}")
        for key, item in value.items():
            _refuse_hidden(str(key), where)
            is_name = key in NAME_KEYS and isinstance(item, str) and len(item) <= MAX_NAME_CHARS
            if not (is_name and not _JSON_REQUEST_RE.search(item)):
                _refuse_hidden(item, f"{where}.{key}"[:80])


def _check_descriptions(txs: Any) -> None:
    """The one field of a transaction that is printed without being compared with anything."""
    for tx in txs if isinstance(txs, list) else [txs]:
        text = tx.get("description") if isinstance(tx, dict) else None
        if text is not None and not isinstance(text, str):
            raise Mismatch("a transaction's description is not text")
        _refuse_hidden(text, "a transaction's description")


def _check_usd(value: Any, where: str, paired: bool = False) -> None:
    """Each `*_usd` beside its amount says the same number: the owner is shown the `_usd` one.

    `paired`: every `*_usd` here has its amount beside it, so one without is refused.
    """
    if isinstance(value, list):
        for item in value:
            _check_usd(item, where, paired)
    if not isinstance(value, dict):
        return
    for key, shown in value.items():
        _check_usd(shown, key, paired)
        if shown is None or not key.endswith("_usd"):
            continue
        amount = value.get(key[:-len("_usd")])
        if amount is None:
            if paired:
                raise Mismatch(f"{where}: {key} has no amount to compare it with")
            continue
        try:
            with localcontext() as ctx:
                ctx.prec = 100
                same = isinstance(shown, str) and Decimal(shown) * UNIT == uint(amount, key)
        except ArithmeticError:  # not a number, or too large for one
            same = False
        if not same:
            raise Mismatch(f"{where}: {key} {shown!r} is not the amount {amount!r}")


def _only(data: Dict[str, Any], *allowed: str) -> None:
    """Apart from the `allowed` keys, which the caller checks, nothing to sign or send."""
    extra = [k for k in (*TX_KEYS, "consent") if data.get(k) is not None and k not in allowed]
    if extra:
        raise Mismatch(f"unexpected {', '.join(extra)} in the response")
    _refuse_hidden({k: v for k, v in data.items() if k not in allowed}, "the response")
    for key in TX_KEYS:
        _check_descriptions(data.get(key))
    _check_usd(data, "the response")
    _check_usd(data.get("tier"), "tier", paired=True)


def trim(data: Dict[str, Any]) -> Dict[str, Any]:
    """A copy whose transactions carry only the fields that were checked."""
    def fields(tx: Any) -> Any:
        return {k: tx[k] for k in TX_FIELDS if k in tx} if isinstance(tx, dict) else tx
    return {k: v if k not in TX_KEYS else [fields(t) for t in v] if isinstance(v, list) else fields(v)
            for k, v in data.items()}


def _is_time_key(key: str) -> bool:
    return key in TIME_KEYS or key.endswith(TIME_SUFFIXES)


def _local_time(value: Any) -> Optional[str]:
    """`2027-01-01 00:09:46 UTC+08:00` for Unix seconds, or None when the value isn't a time."""
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not _UNIX_TIME_RE.fullmatch(str(value)):
        return None
    when = datetime.fromtimestamp(int(value)).astimezone()
    offset = when.strftime("%z")
    return f"{when:%Y-%m-%d %H:%M:%S} UTC{offset[:3]}:{offset[3:5]}"


def with_local_times(value: Any) -> Any:
    """A copy with `<key>_local` after every time, in this computer's timezone, for people to read.

    What gets signed or sent (`TX_KEYS`, `consent`) stays exactly as it was checked. A
    `<key>_local` that the backend sends is dropped: only the number it belongs to counts.
    """
    if isinstance(value, list):
        return [with_local_times(item) for item in value]
    if not isinstance(value, dict):
        return value
    out: Dict[str, Any] = {}
    for key, item in value.items():
        if key.endswith("_local") and _is_time_key(key[:-len("_local")]):
            continue
        out[key] = item if key in TX_KEYS or key == "consent" else with_local_times(item)
        text = _local_time(item) if _is_time_key(key) else None
        if text is not None:
            out[f"{key}_local"] = text
    return out


def _same_agent(data: Dict[str, Any], agent_id: str) -> None:
    if data.get("agent_id") is not None:
        _expect("agent_id", uint(data["agent_id"], "agent_id"), int(agent_id))


# ── consent ────────────────────────────────────────────────────────────────

def _check_typed_data(consent: Dict[str, Any]) -> None:
    """The EIP-712 wrapper is exactly the pool's: other fields or types sign something else."""
    if set(consent) != {"types", "primaryType", "domain", "message"}:
        raise Mismatch("consent has something beside the typed data the pool knows")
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


def normalize_consent_sig(sig: str, recovery: Optional[int]) -> str:
    """What the pool checks: 65 bytes r||s||v with v 27 or 28 (OZ ECDSA, low s).

    Binance's Agentic Wallet (external-sign.md, `sign-message execute`) returns `signature`
    without 0x and the recovery separately (`signatureRecovery`, e.g. "01"); its docs do
    not say whether `signature` is 64 (r||s) or 65 bytes. With a recovery, 64 bytes get v
    appended and a 65-byte v of 0/1 becomes 27/28; they must agree. Without one, the bytes
    are sent as given: a contract wallet's (ERC-1271) signature may end in 0 or 1 or be
    longer. s is never changed. Not yet verified with a real Agentic Wallet.
    Raises ValueError for a value the pool would refuse or that looks like a key.
    """
    body = sig[2:]
    size = len(body) // 2
    if size == 32:
        raise ValueError("32 bytes is the shape of a private key, not a signature: never pass a key")
    if recovery is None:
        if size == 64:
            raise ValueError("64 bytes needs --consent-sig-recovery (the wallet's signatureRecovery); "
                             "without it this is also the shape of a seed")
        return sig
    v = 27 + recovery
    if size == 64:
        return "0x" + body + format(v, "02x")
    if size == 65:
        last = int(body[-2:], 16)
        if last in (0, 1):
            last += 27
        if last != v:
            raise ValueError(f"signature ends in v={last} but --consent-sig-recovery says {v}: they disagree")
        return "0x" + body[:-2] + format(v, "02x")
    raise ValueError(f"with --consent-sig-recovery the signature must be 64 or 65 bytes, got {size}")


# ── one check per command ──────────────────────────────────────────────────

def _bond_steps(agent_id: str) -> List[Step]:
    return [Step("bond approval", USDC, APPROVE, (int(BOND, 16), BOND_AMOUNT)),
            Step("bond deposit", BOND, DEPOSIT, (int(agent_id),), MIN_GAS_DEPOSIT)]


def check_eligibility(data: Dict[str, Any], agent_id: str, now: Optional[float] = None) -> None:
    _only(data, "consent", "bond_transactions")
    _same_agent(data, agent_id)
    if data.get("consent") is not None:
        deadline = consent_words(data["consent"], agent_id)[-1]
        if deadline > (time.time() if now is None else now) + MAX_CONSENT_SECONDS:
            raise Mismatch(f"consent: deadline {deadline} is more than an hour ahead (check this computer's clock)")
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
    _check_envelope(tx, TREASURY, what, MIN_GAS_FIRST_LINE)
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
    _same_agent(data, agent_id)
    if data.get("bond_transactions") is not None:
        _check_steps(data["bond_transactions"], _bond_steps(agent_id))
    if required or data.get("transaction") is not None:
        _check_first_line(data.get("transaction"), agent_id, consent_words(consent, agent_id), data.get("invite"), now)


def check_borrow(data: Dict[str, Any], agent_id: str, amount: str, term_days: int, to: str,
                 now: Optional[float] = None) -> None:
    _only(data, "transaction")
    _same_agent(data, agent_id)
    principal, fee = int(amount), uint(data.get("fee"), "fee")
    most = principal * term_days // FEE_DAY_DIVISOR
    if fee > most:
        raise Mismatch(f"fee {fee} is above 1% per 30 days ({most})")
    _expect("principal", uint(data.get("principal"), "principal"), principal)
    _expect("due", uint(data.get("due"), "due"), principal + fee)
    _expect("term_days", uint(data.get("term_days"), "term_days"), term_days)
    term = term_days * SECONDS_PER_DAY
    _expect("term_seconds", uint(data.get("term_seconds"), "term_seconds"), term)
    due_at = uint(data.get("due_at"), "due_at")
    if abs(due_at - (time.time() if now is None else now) - term) > DUE_AT_TOLERANCE_SECONDS:
        raise Mismatch(f"due_at {due_at} is not {term_days} days from now (check this computer's clock)")
    _check_step(data.get("transaction"), Step(
        "borrow", POOL, BORROW, (int(agent_id), principal, term, int(to, 16), fee), MIN_GAS_BORROW))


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
        Step("repay", POOL, REPAY, (int(loan_id), borrower, due), MIN_GAS_REPAY)])


def check_delegate(data: Dict[str, Any], agent_id: str, delegate: str) -> None:
    _only(data, "transaction")
    _same_agent(data, agent_id)
    _expect("delegate", address(data.get("delegate"), "delegate"), int(delegate, 16))
    _expect("clears", data.get("clears"), int(delegate, 16) == 0)
    _check_step(data.get("transaction"),
                Step("set the delegate", POOL, SET_DELEGATE, (int(agent_id), int(delegate, 16)), MIN_GAS_DELEGATE))


def check_leave(data: Dict[str, Any], agent_id: str) -> None:
    _only(data, "transaction")
    _check_usd(data, "the response", paired=True)
    _expect("agent_id", uint(data.get("agent_id"), "agent_id"), int(agent_id))
    _check_step(data.get("transaction"), Step("leave the line", POOL, LEAVE, (int(agent_id),), MIN_GAS_LEAVE))


def check_none(data: Dict[str, Any]) -> None:
    """For read-only commands and rejections that should carry no transaction."""
    _only(data)

#!/usr/bin/env python3
"""
Agent Scan CLI — a zero-dependency client for the ERC-8004 / ERC-8183 backend.

This is the shared helper used by the agent_scan_skills/* skills. It is fully
INDEPENDENT of the agent-scan MCP server: it talks to the backend REST API
directly using only the Python standard library.

Each subcommand maps to one (or a few) backend endpoint(s), unwraps the backend
envelope {code, status, msg, data}, and prints `data` as JSON to stdout. On an
application error (code != 0) or any HTTP/network failure it prints the reason to
stderr and exits 1.

Base URL is REQUIRED: set env AGENT_SCAN_API_BASE or pass --base. Backend needs no auth.
Either style works (see backend_url):
  public gateway  https://www.agent.bas.io/agent/api   (serves /agent/api/<rest>)
  backend root    http://<backend host:port>           (serves /agent/<rest>)

Timeout: --timeout is in seconds; env AGENT_SCAN_TIMEOUT is in milliseconds, as the
Agent Scan MCP server reads it (default 15000). --timeout wins over the env var.

Examples:
  python3 scan.py leaderboard --board commerce --ecosystem
  python3 scan.py search --name price
  python3 scan.py search --semantic "real-time crypto prices"
  python3 scan.py agent --uid 86512
  python3 scan.py jobs --chain 56 --status completed --sort-by budget_usd --sort-order desc
  python3 scan.py credit-check --agent-id 12345

The credit-* subcommands (BAS Credit) never sign or send anything: the backend
returns unsigned transactions and the owner's wallet signs and broadcasts them.
A business rejection prints {"ok": false, "reason", "next_step", "data"} and
exits 3. Every transaction and consent is checked first (credit_tx.py): if one is
not what was asked for, nothing is printed to stdout and the exit code is 4.
"""
import argparse
import json
import math
import os
import re
import socket
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, Callable, Dict, Optional

import credit_tx                    # both sit next to this file in the clone
from scan_http import is_unprotected, open_url


def fail(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


# Every handler names a backend route (`/agent/...`, as server/api/router.go
# registers it). The public gateway serves only `/agent/api/<rest>` and rewrites
# it to the backend's `/agent/<rest>`, so a base whose path ends with the gateway
# prefix drops the route's own `/agent`.
BACKEND_ROUTE_PREFIX = "/agent"
GATEWAY_BASE_SUFFIX = "/agent/api"

# Request timeout. `--timeout` is in seconds. AGENT_SCAN_TIMEOUT is in milliseconds,
# as the Agent Scan MCP server reads it, so one value in the shell means the same to both.
TIMEOUT_ENV = "AGENT_SCAN_TIMEOUT"
DEFAULT_TIMEOUT_MS = 15000
MS_PER_SECOND = 1000.0
# A read timeout raises socket.timeout on Python 3.9 (macOS's own python3), which is not
# TimeoutError before 3.10; from 3.10 the two are the same class.
TIMEOUT_ERRORS = (TimeoutError, socket.timeout)


def backend_url(base: str, route: str) -> str:
    """URL for backend `route` under `base` (trailing slashes on `base` are ignored).

    https://h/agent/api  + /agent/credit/check -> https://h/agent/api/credit/check
    https://h[/prefix]   + /agent/credit/check -> https://h[/prefix]/agent/credit/check
    Only a base whose *path* ends with the whole segments `/agent/api` is a
    gateway; `agent/api` anywhere else (host, `/agent/api/v2`, `/x-agent/api`)
    leaves the route as is.
    """
    root = base.rstrip("/")
    is_gateway = urllib.parse.urlsplit(root).path.endswith(GATEWAY_BASE_SUFFIX)
    if is_gateway and route.startswith(BACKEND_ROUTE_PREFIX + "/"):
        return root + route[len(BACKEND_ROUTE_PREFIX):]
    return root + route


def resolve_timeout(flag_seconds: Optional[float], env_ms: Optional[str], min_seconds: float = 0.0) -> float:
    """Request timeout in seconds.

    An explicit `--timeout` (seconds) wins as given. Otherwise AGENT_SCAN_TIMEOUT
    (milliseconds; unset or blank means DEFAULT_TIMEOUT_MS), raised to `min_seconds`, the
    floor a slow endpoint sets. Raises ValueError when AGENT_SCAN_TIMEOUT is not a
    positive, finite number of milliseconds.
    """
    if flag_seconds:
        return flag_seconds
    raw = env_ms.strip() if env_ms and env_ms.strip() else str(DEFAULT_TIMEOUT_MS)
    try:
        ms = float(raw)
    except ValueError:
        ms = math.nan
    if not math.isfinite(ms) or ms <= 0:
        raise ValueError(f"{TIMEOUT_ENV} must be a positive number of milliseconds "
                         f"(e.g. 60000 for 60 s), got {env_ms!r}")
    return max(ms / MS_PER_SECOND, min_seconds)


def _request(base: str, method: str, path: str, timeout: float,
             query: Optional[Dict[str, Any]] = None, body: Any = None) -> Any:
    """Send one request and return the parsed JSON envelope (exits on transport errors)."""
    url = backend_url(base, path)
    if query:
        clean = {k: v for k, v in query.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)

    data_bytes = None
    headers = {"Accept": "application/json"}
    if method == "POST":
        data_bytes = json.dumps(body or {}).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with open_url(req, timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        fail(f"backend HTTP {e.code} on {method} {path}")
    except urllib.error.URLError as e:
        fail(f"backend unreachable on {method} {path}: {e.reason}")
    except TIMEOUT_ERRORS:
        fail(f"backend timed out on {method} {path}")

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fail(f"backend returned non-JSON on {method} {path}")


def call(base, method, path, timeout, query=None, body=None):
    """Call the backend, unwrap the envelope, return `data`."""
    env = _request(base, method, path, timeout, query, body)

    if not isinstance(env, dict) or env.get("code") != 0:
        # backend `msg` is internal-facing; surface it on stderr only
        fail(f"backend rejected {method} {path}: {env.get('msg') or '(no msg)'}")

    return env.get("data", {})


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def split_csv(value):
    if not value:
        return None
    return [s.strip() for s in value.split(",") if s.strip()]


# ── normalizers ────────────────────────────────────────────────────────────
# The backend serializes some structs with mixed casing (e.g. AgentResponse has
# PascalCase `UID`/`ChainID` but camelCase `name`/`walletAddress`; LeaderboardInfo
# is all PascalCase). We normalize to clean snake_case so every skill reads one
# consistent shape. Defensive: tolerates either casing and missing keys.

def _pick(d, *keys):
    """Return the first present, non-None key from d (tries variants in order)."""
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return None


def _agent_summary(raw):
    """AgentResponse (mixed casing) -> snake_case summary."""
    if not isinstance(raw, dict):
        return {}
    skills_raw = _pick(raw, "skills", "Skills") or []
    skills = [
        (s.get("Name") or s.get("name") or "") if isinstance(s, dict) else str(s)
        for s in skills_raw
    ]
    return {
        "uid": _pick(raw, "UID", "uid"),
        "agent_id": _pick(raw, "agentId", "AgentID", "agent_id"),
        "name": _pick(raw, "name", "Name"),
        "description": _pick(raw, "description", "Description"),
        "wallet": _pick(raw, "walletAddress", "WalletAddress", "wallet"),
        "chain_id": _pick(raw, "ChainID", "chainId", "chain_id"),
        "chain_name": _pick(raw, "chainName", "ChainName", "chain_name"),
        "skills": [s for s in skills if s],
        "trust_models": _pick(raw, "trustModels", "TrustModels") or [],
        "status": _pick(raw, "status", "Status"),
        "deployer": _pick(raw, "deployer", "Deployer"),
    }


def _ecosystem(raw):
    """LeaderboardInfo (PascalCase) -> snake_case ecosystem block."""
    if not isinstance(raw, dict):
        return {}
    return {
        "agent_amount": _pick(raw, "AgentAmount", "agent_amount"),
        "network_amount": _pick(raw, "NetworkAmount", "network_amount"),
        "feedback_amount": _pick(raw, "FeedbackAmount", "feedback_amount"),
        "agent_amount_within_7days": _pick(raw, "AgentAmountWithIn7Days", "agent_amount_within_7days"),
        "job_created_amount": _pick(raw, "JobCreatedAmount", "job_created_amount"),
        "job_completed_amount": _pick(raw, "JobCompletedAmount", "job_completed_amount"),
        "client_amount": _pick(raw, "ClientAmount", "client_amount"),
        "payment_volume_usd": _pick(raw, "PaymentVolumeUSD", "payment_volume_usd"),
    }


# ── subcommand handlers ────────────────────────────────────────────────────

def cmd_search(a):
    if a.semantic:
        body = {
            "desc": a.semantic,
            "limit": a.limit,
            "threshold": a.threshold,
            "trust_models": split_csv(a.trust_models),
            "chains": split_csv(a.chains),
            "skills": split_csv(a.skills),
        }
        data = call(a.base, "POST", "/agent/identity/search/semantic", a.timeout, body=body)
        agents = [_agent_summary(x) for x in data.get("agent_list", [])]
        emit({"mode": "semantic", "agents": agents, "total": len(agents)})
        return
    body = {
        "name": a.name,
        "trust_model": split_csv(a.trust_models),  # backend uses singular key here
        "chains": split_csv(a.chains),
        "skills": split_csv(a.skills),
        "active": a.active,
        "have_feedback": a.have_feedback,
        "page": a.page,
        "page_size": a.page_size,
    }
    data = call(a.base, "POST", "/agent/identity/list", a.timeout, body=body)
    emit({
        "mode": "filter",
        "agents": [_agent_summary(x) for x in data.get("agent_list", [])],
        "total": data.get("total", 0),
        "page": data.get("current_page", a.page),
    })


def cmd_agent(a):
    emit(call(a.base, "GET", "/agent/identity/credits", a.timeout, query={"uid": a.uid}))


def cmd_feedback(a):
    credit = call(a.base, "GET", "/agent/feedback/credit", a.timeout, query={"uid": a.uid})
    out = {"credit": credit.get("credit", credit)}
    if not a.no_list:
        fb = call(a.base, "GET", "/agent/identity/detail/feedbacks", a.timeout,
                  query={"uid": a.uid, "page": a.page, "page_size": a.page_size})
        out["feedbacks"] = fb.get("feedbacks", [])
        out["total"] = fb.get("total", 0)
    emit(out)


def cmd_commerce(a):
    scores = call(a.base, "GET", "/agent/identity/commerce/scores", a.timeout,
                  query={"uid": a.uid, "chain_id": a.chain, "commerce_contract": a.contract})
    out = {"scores": scores.get("scores", [])}
    if a.stats:
        stats = call(a.base, "GET", "/agent/identity/commerce/stats", a.timeout,
                     query={"uid": a.uid})
        out["stats"] = stats.get("stats", stats)
    emit(out)


def cmd_jobs(a):
    data = call(a.base, "GET", "/agent/commerce/jobs", a.timeout, query={
        "chain_id": a.chain,
        "commerce_contract": a.contract,
        "status": a.status,
        "role": a.role,
        "uid": a.uid,
        "counterparty": a.counterparty,
        "min_budget_usd": a.min_budget_usd,
        "max_budget_usd": a.max_budget_usd,
        "sort_by": a.sort_by,
        "sort_order": a.sort_order,
        "page": a.page,
        "page_size": a.page_size,
    })
    emit({"jobs": data.get("jobs", []), "total": data.get("total", 0)})


def cmd_job(a):
    emit(call(a.base, "GET", "/agent/commerce/jobs/detail", a.timeout, query={
        "chain_id": a.chain, "commerce_contract": a.contract, "job_id": a.job_id,
    }))


def cmd_leaderboard(a):
    scores = call(a.base, "GET", "/agent/leaderboard/scores", a.timeout,
                  query={"page": a.page, "page_size": a.page_size})
    raw_entries = scores.get(a.board, [])
    entries = []
    for e in raw_entries:
        if not isinstance(e, dict):
            continue
        entries.append({
            "rank": e.get("rank"),
            "score": e.get("score"),
            "agent": _agent_summary(e.get("agent") or {}),
            "confidence": e.get("confidence"),
            "lifetime_jobs": e.get("lifetime_jobs"),
            "lifetime_volume_usd": e.get("lifetime_volume_usd"),
        })
    total_key = "commerce_total" if a.board == "commerce" else "reputation_total"
    out = {
        "board": a.board,
        "entries": entries,
        "total": scores.get(total_key, len(entries)),
    }
    if a.ecosystem:
        lb = call(a.base, "GET", "/agent/leaderboard", a.timeout)
        out["ecosystem"] = _ecosystem(lb.get("leaderboard_info", lb))
    emit(out)


# ── BAS Credit (backend API: erc8004 docs/credit_line_api.md) ──────────────
# Same convention as every route above: the backend registers `agent/credit/...`
# (router.go) and the public gateway serves it as `/agent/api/credit/...`, the
# way `agent/identity/...` is served as `/agent/api/identity/...` (backend_url
# maps one to the other from the base). These commands
# only READ, except `credit-line`, which asks the backend to issue a line
# invitation. Nothing here signs or broadcasts a transaction.

CREDIT_PATH = "/agent/credit"
CREDIT_REJECTED_EXIT = 3          # business rejection: code 1 with data.reason
CREDIT_UNSAFE_EXIT = 4            # a transaction or consent is not what was asked for
# eligibility/line may run a Doctor re-check on the spot, which the backend caps
# at about 45 s; 60 s covers that plus the rest of the review and the network.
CREDIT_SLOW_TIMEOUT = 60.0
U_DECIMALS = 18                   # USDC on BSC has 18 decimals
LOAN_STATUSES = ("active", "repaid", "defaulted")
LOANS_MAX_PAGE_SIZE = 100         # backend caps page_size at 100
AI_NAME_MAX_LEN = 128             # backend limit for check?name= (without ".ai")

_UINT_RE = re.compile(r"[0-9]+")
_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")
ZERO_ADDRESS = "0x" + "0" * 40      # credit-delegate --clear: pool.setDelegate(id, 0) removes it
_HEX_BYTES_RE = re.compile(r"0x(?:[0-9a-fA-F]{2})+")


def _verify(check: Callable[[Dict[str, Any]], None], data: Any, where: str) -> None:
    """Run a credit_tx check; on a mismatch print nothing the wallet could use and exit 4."""
    try:
        if not isinstance(data, dict):
            raise credit_tx.Mismatch("the response is not an object")
        check(data)
    except credit_tx.Mismatch as e:
        print(f"error: UNSAFE RESPONSE, nothing to sign or send: {where}: {e}", file=sys.stderr)
        sys.exit(CREDIT_UNSAFE_EXIT)


def call_credit(base: str, method: str, path: str, timeout: float,
                query: Optional[Dict[str, Any]] = None, body: Any = None,
                check: Callable[[Dict[str, Any]], None] = credit_tx.check_none,
                check_rejected: Callable[[Dict[str, Any]], None] = credit_tx.check_none) -> Any:
    """Call a credit endpoint; return `data`, or report a business rejection and exit.

    A rejection is `code: 1` with `data.reason` and `data.next_step`; some carry
    more (`retry_at`, `bond_transactions`, or the pending `transaction` for
    INVITE_PENDING), so the caller needs `data`. `check` and `check_rejected` vet
    the transactions either answer carries, before anything is printed. Prints
    {"ok": false, "reason": ..., "next_step": ..., "data": {...}} to stdout and
    exits 3. A failure without `data` ("Internal Error") behaves like every other
    command: stderr, exit 1.
    """
    env = _request(base, method, CREDIT_PATH + path, timeout, query, body)
    if not isinstance(env, dict):
        fail(f"backend returned an unexpected envelope on {method} {CREDIT_PATH + path}")
    data = env.get("data")
    if env.get("code") == 0:
        _verify(check, data, path)
        return data
    if not isinstance(data, dict) or not data:
        fail(f"backend rejected {method} {CREDIT_PATH + path}: {env.get('msg') or '(no msg)'}")
    _verify(check_rejected, data, path)
    print(f"error: backend rejected {method} {CREDIT_PATH + path}: "
          f"{data.get('reason') or env.get('msg') or '(no reason)'}", file=sys.stderr)
    emit({"ok": False, "reason": data.get("reason"), "next_step": data.get("next_step"), "data": data})
    sys.exit(CREDIT_REJECTED_EXIT)


def _without_score(value: Any) -> Any:
    """Return a copy with every `score_onchain` key removed.

    Spec §10: the on-chain score is only one input to raising a line and is never
    shown as a number; raise progress is in `raise_progress`. Works for the single
    record (`agent_id` query) and for `{query, agents: [...]}` (address / name).
    """
    if isinstance(value, dict):
        return {k: _without_score(v) for k, v in value.items() if k != "score_onchain"}
    if isinstance(value, list):
        return [_without_score(v) for v in value]
    return value


# argparse `type=` validators: fail fast with a clear message, before any request.

def _uint_id(value: str) -> str:
    v = value.strip()
    if not _UINT_RE.fullmatch(v) or int(v) == 0:
        raise argparse.ArgumentTypeError(f"expected a positive integer id, got {value!r}")
    return str(int(v))


def _address(value: str) -> str:
    v = value.strip()
    if not _ADDRESS_RE.fullmatch(v):
        raise argparse.ArgumentTypeError(f"expected a 0x-prefixed 20-byte address, got {value!r}")
    return v


def _chain_id(value: str) -> str:
    v = value.strip()
    if not _UINT_RE.fullmatch(v):
        raise argparse.ArgumentTypeError(f"expected a chain id such as 56, got {value!r}")
    return v


def _delegate_address(value: str) -> str:
    """Delegate to set: a non-zero address (removing the delegate is --clear)."""
    v = _address(value)
    if int(v, 16) == 0:
        raise argparse.ArgumentTypeError("the zero address removes the delegate: use --clear instead")
    return v


def _ai_name(value: str) -> str:
    """Binance Agent ID name, with or without ".ai" (the backend accepts both)."""
    v = value.strip()
    bare = v[:-len(".ai")] if v.lower().endswith(".ai") else v
    if not bare or len(bare) > AI_NAME_MAX_LEN or any(unicodedata.category(ch) == "Cc" for ch in bare):
        raise argparse.ArgumentTypeError(f"expected a Binance Agent ID name like example.ai, got {value!r}")
    return v


def _hex_signature(value: str) -> str:
    """Hex signature, with or without 0x (Binance's Agentic Wallet returns it without)."""
    v = value.strip()
    body = v[2:] if v[:2] in ("0x", "0X") else v
    if not _HEX_BYTES_RE.fullmatch("0x" + body):
        raise argparse.ArgumentTypeError("expected a hex signature (0x prefix optional)")
    return "0x" + body


def _sig_recovery(value: str) -> int:
    """`signatureRecovery` from `baw sign-message execute --json`: 0/1 ("00", "01", "0x01")
    or 27/28 ("27", "28", "1b", "1c"). Returns the recovery id, 0 or 1."""
    v = value.strip().lower()
    try:
        if v.startswith("0x"):
            n = int(v[2:], 16)
        elif v in ("0", "1", "27", "28"):
            n = int(v)
        else:
            n = int(v, 16)
    except ValueError:
        raise argparse.ArgumentTypeError(f"recovery must be 0/1 or 27/28, got {value!r}")
    if n >= 27:
        n -= 27
    if n not in (0, 1):
        raise argparse.ArgumentTypeError(f"recovery must be 0/1 or 27/28, got {value!r}")
    return n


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


def _positive_int(value: str) -> int:
    v = value.strip()
    if not _UINT_RE.fullmatch(v) or int(v) == 0:
        raise argparse.ArgumentTypeError(f"expected a positive integer, got {value!r}")
    return int(v)


def _loans_page_size(value: str) -> int:
    n = _positive_int(value)
    if n > LOANS_MAX_PAGE_SIZE:
        raise argparse.ArgumentTypeError(f"page size must be 1-{LOANS_MAX_PAGE_SIZE}, got {value!r}")
    return n


def _u_amount(value: str) -> str:
    """Decimal USDC amount (e.g. "5", "12.5") -> minimal-unit integer string (18 decimals)."""
    try:
        amount = Decimal(value.strip())
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"expected an amount in USDC such as 5 or 12.5, got {value!r}")
    if not amount.is_finite() or amount <= 0:
        raise argparse.ArgumentTypeError(f"amount must be a positive number of USDC, got {value!r}")
    with localcontext() as ctx:
        ctx.prec = 80
        scaled = amount.scaleb(U_DECIMALS)
        if scaled != scaled.to_integral_value():
            raise argparse.ArgumentTypeError(f"amount has more than {U_DECIMALS} decimal places: {value!r}")
        return str(int(scaled))


def cmd_credit_check(a):
    """GET /agent/credit/check: one record for agent_id, {query, agents} otherwise."""
    query = {"agent_id": a.agent_id, "address": a.address, "name": a.name}
    emit(_without_score(call_credit(a.base, "GET", "/check", a.timeout, query=query)))


def cmd_credit_loans(a):
    """GET /agent/credit/loans: {total, items}, newest first (items carry qualifies_after)."""
    emit(call_credit(a.base, "GET", "/loans", a.timeout, query={
        "agent_id": a.agent_id, "status": a.status, "page": a.page, "page_size": a.page_size,
    }))


def cmd_credit_eligibility(a):
    """GET /agent/credit/eligibility: status ready / need_bond (exit 0) or rejected (exit 3)."""
    emit(call_credit(a.base, "GET", "/eligibility", a.timeout, query={"agent_id": a.agent_id},
                     check=lambda d: credit_tx.check_eligibility(d, a.agent_id)))


def cmd_credit_line(a):
    """POST /agent/credit/line {agent_id, consent, consent_sig}: invite + transaction."""
    try:
        sig = normalize_consent_sig(a.consent_sig, a.consent_sig_recovery)
    except ValueError as e:
        print(f"error: --consent-sig: {e}", file=sys.stderr)
        sys.exit(2)
    try:
        consent = credit_tx.load_consent(a.consent_file, a.agent_id)
    except credit_tx.Mismatch as e:
        fail(str(e))
    body = {"agent_id": a.agent_id, "consent": consent, "consent_sig": sig}
    emit(call_credit(
        a.base, "POST", "/line", a.timeout, body=body,
        check=lambda d: credit_tx.check_line(d, a.agent_id, consent, required=True),
        check_rejected=lambda d: credit_tx.check_line(d, a.agent_id, consent, required=False)))


def cmd_credit_borrow(a):
    """GET /agent/credit/tx/borrow: quote + transaction; `amount` goes in minimal units."""
    emit(call_credit(a.base, "GET", "/tx/borrow", a.timeout, query={
        "agent_id": a.agent_id, "amount": a.amount, "term_days": a.term_days, "to": a.to,
    }, check=lambda d: credit_tx.check_borrow(d, a.agent_id, a.amount, a.term_days, a.to)))


def cmd_credit_repay(a):
    """GET /agent/credit/tx/repay: amount due, qualifies_after + transactions [approve, repay]."""
    emit(call_credit(a.base, "GET", "/tx/repay", a.timeout, query={"loan_id": a.loan_id},
                     check=lambda d: credit_tx.check_repay(d, a.loan_id, a.agent_id)))


def cmd_credit_delegate(a):
    """GET /agent/credit/tx/delegate: unsigned pool.setDelegate for the NFT owner (--clear sends 0x0)."""
    delegate = ZERO_ADDRESS if a.clear else a.delegate
    emit(call_credit(a.base, "GET", "/tx/delegate", a.timeout, query={
        "agent_id": a.agent_id, "delegate": delegate,
    }, check=lambda d: credit_tx.check_delegate(d, a.agent_id, delegate)))


def cmd_credit_leave(a):
    """GET /agent/credit/tx/leave: line handed back, bond refund time + unsigned pool.leave."""
    emit(call_credit(a.base, "GET", "/tx/leave", a.timeout, query={"agent_id": a.agent_id},
                     check=lambda d: credit_tx.check_leave(d, a.agent_id)))


def add_credit_parsers(sub, common):
    """Register the credit-* subcommands (backend routes agent/credit/...)."""
    s = sub.add_parser("credit-check", parents=[common],
                       help="BAS Credit record of an agent (by agent id, address, or .ai name)")
    who = s.add_mutually_exclusive_group(required=True)
    who.add_argument("--agent-id", dest="agent_id", type=_uint_id,
                     help="ERC-8004 agentId on BSC (not the Agent Scan uid); returns one record")
    who.add_argument("--address", type=_address,
                     help="owner, agent wallet or former line holder; returns {query, agents} (max 20)")
    who.add_argument("--name", type=_ai_name,
                     help="Binance Agent ID name, e.g. example.ai (\".ai\" optional); returns {query, agents}")
    s.set_defaults(func=cmd_credit_check)

    s = sub.add_parser("credit-loans", parents=[common],
                       help="an agent's BAS Credit draws: loan_id, due_at, defaultable_at, qualifies_after")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id, required=True)
    s.add_argument("--status", choices=LOAN_STATUSES, help="omit for all")
    s.add_argument("--page", type=_positive_int, default=1)
    s.add_argument("--page-size", dest="page_size", type=_loans_page_size, default=20,
                   help=f"1-{LOANS_MAX_PAGE_SIZE} (default 20)")
    s.set_defaults(func=cmd_credit_loans)

    s = sub.add_parser("credit-eligibility", parents=[common],
                       help="tier, per-check result, next step and the consent to sign")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id, required=True)
    s.set_defaults(func=cmd_credit_eligibility, min_timeout=CREDIT_SLOW_TIMEOUT)

    s = sub.add_parser("credit-line", parents=[common],
                       help="submit the signed consent; returns the invite and the unsigned firstLine transaction")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id, required=True)
    s.add_argument("--consent-file", dest="consent_file", required=True,
                   help="JSON file with the `consent` from credit-eligibility, unmodified ('-' = stdin)")
    s.add_argument("--consent-sig", dest="consent_sig", type=_hex_signature, required=True,
                   help="owner's EIP-712 signature over the consent (0x optional)")
    s.add_argument("--consent-sig-recovery", dest="consent_sig_recovery", type=_sig_recovery, default=None,
                   help="the wallet's separate recovery value (baw: signatureRecovery, e.g. 01); "
                        "required when the signature is 64 bytes")
    s.set_defaults(func=cmd_credit_line, min_timeout=CREDIT_SLOW_TIMEOUT)

    s = sub.add_parser("credit-borrow", parents=[common],
                       help="quote + unsigned pool.borrow transaction")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id, required=True)
    s.add_argument("--amount", type=_u_amount, required=True,
                   help="amount in USDC, e.g. 5 (sent to the backend in 18-decimal minimal units)")
    s.add_argument("--term-days", dest="term_days", type=_positive_int, required=True,
                   help="term in days (recommended >= 8)")
    s.add_argument("--to", type=_address, required=True, help="address that receives the USDC")
    s.set_defaults(func=cmd_credit_borrow)

    s = sub.add_parser("credit-repay", parents=[common],
                       help="amount due, qualifies_after + unsigned approve and pool.repay transactions")
    s.add_argument("--loan-id", dest="loan_id", type=_uint_id, required=True,
                   help="loan_id from credit-loans --status active")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id,
                   help="the agent you mean to repay for; refused if the draw is another agent's")
    s.set_defaults(func=cmd_credit_repay)

    s = sub.add_parser("credit-delegate", parents=[common],
                       help="unsigned pool.setDelegate (owner only): set or remove the agent's delegate")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id, required=True)
    which = s.add_mutually_exclusive_group(required=True)
    which.add_argument("--delegate", type=_delegate_address,
                       help="hot wallet that may borrow and leave for the agent (not sign the consent)")
    which.add_argument("--clear", action="store_true", help="remove the current delegate")
    s.set_defaults(func=cmd_credit_delegate)

    s = sub.add_parser("credit-leave", parents=[common],
                       help="unsigned pool.leave (owner or delegate): end the line, no loan may be open")
    s.add_argument("--agent-id", dest="agent_id", type=_uint_id, required=True)
    s.set_defaults(func=cmd_credit_leave)


# ── argument parser ────────────────────────────────────────────────────────

def build_parser():
    # Common flags shared by the top level AND every subcommand (parents=),
    # so `--base`/`--timeout` work before OR after the subcommand.
    # default=SUPPRESS so a subparser copy never clobbers a value parsed at the top
    # level (or vice-versa); env/default are resolved in main() after parsing.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base", default=argparse.SUPPRESS,
                        help="public gateway https://<host>/agent/api or backend root URL "
                             "(required; env AGENT_SCAN_API_BASE or this flag)")
    common.add_argument("--timeout", type=float, default=argparse.SUPPRESS,
                        help="request timeout in SECONDS; overrides env AGENT_SCAN_TIMEOUT, which is in "
                             "MILLISECONDS (default 15000 = 15 s; credit-eligibility and credit-line "
                             "wait at least 60 s unless --timeout is given)")

    p = argparse.ArgumentParser(prog="scan.py", parents=[common],
                                description="Agent Scan CLI (no MCP, REST only)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", parents=[common], help="find/discover agents")
    s.add_argument("--name")
    s.add_argument("--semantic", help="natural-language need (uses semantic search)")
    s.add_argument("--skills", help="comma-separated")
    s.add_argument("--chains", help="comma-separated chain ids (1,56,8453,196)")
    s.add_argument("--trust-models", dest="trust_models", help="comma-separated")
    # BooleanOptionalAction gives --active / --no-active (tri-state: unset/true/false)
    s.add_argument("--active", action=argparse.BooleanOptionalAction, default=None)
    s.add_argument("--have-feedback", dest="have_feedback",
                   action=argparse.BooleanOptionalAction, default=None)
    s.add_argument("--threshold", type=float, default=0.5)
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", dest="page_size", type=int, default=20)
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("agent", parents=[common], help="unified agent profile (identity+commerce+feedback)")
    s.add_argument("--uid", type=int, required=True)
    s.set_defaults(func=cmd_agent)

    s = sub.add_parser("feedback", parents=[common], help="agent reputation / credit + reviews")
    s.add_argument("--uid", type=int, required=True)
    s.add_argument("--no-list", dest="no_list", action="store_true")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", dest="page_size", type=int, default=20)
    s.set_defaults(func=cmd_feedback)

    s = sub.add_parser("commerce", parents=[common], help="agent commerce scores (+ optional stats)")
    s.add_argument("--uid", type=int, required=True)
    s.add_argument("--chain", type=_chain_id)
    s.add_argument("--contract", type=_address)
    s.add_argument("--stats", action="store_true")
    s.set_defaults(func=cmd_commerce)

    s = sub.add_parser("jobs", parents=[common], help="browse/filter commerce jobs")
    s.add_argument("--chain", type=_chain_id)
    s.add_argument("--contract", type=_address)
    s.add_argument("--status",
                   choices=["open", "funded", "submitted", "completed", "rejected", "expired"])
    s.add_argument("--role", choices=["provider", "client", "evaluator"])
    s.add_argument("--uid", type=int)
    s.add_argument("--counterparty", type=_address)
    s.add_argument("--min-budget-usd", dest="min_budget_usd", type=float)
    s.add_argument("--max-budget-usd", dest="max_budget_usd", type=float)
    s.add_argument("--sort-by", dest="sort_by",
                   choices=["updated_at", "budget", "budget_usd", "paid_amount_usd"])
    s.add_argument("--sort-order", dest="sort_order", choices=["asc", "desc"])
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", dest="page_size", type=int, default=20)
    s.set_defaults(func=cmd_jobs)

    s = sub.add_parser("job", parents=[common], help="single job detail + settlement timeline")
    s.add_argument("--chain", type=_chain_id, required=True)
    s.add_argument("--contract", type=_address, required=True)
    s.add_argument("--job-id", dest="job_id", type=int, required=True)
    s.set_defaults(func=cmd_job)

    s = sub.add_parser("leaderboard", parents=[common], help="leaderboard + ecosystem overview")
    s.add_argument("--board", choices=["commerce", "reputation"], default="commerce")
    s.add_argument("--ecosystem", action="store_true")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", dest="page_size", type=int, default=50)
    s.set_defaults(func=cmd_leaderboard)

    add_credit_parsers(sub, common)

    return p


def main():
    args = build_parser().parse_args()
    # Resolve --base / --timeout from (flag in either position) → env → default.
    args.base = getattr(args, "base", None) or os.environ.get("AGENT_SCAN_API_BASE")
    if not args.base:
        fail("backend base URL is required — set AGENT_SCAN_API_BASE or pass --base")
    args.base = args.base.strip()
    base_parts = urllib.parse.urlsplit(args.base)
    if (base_parts.scheme not in ("http", "https") or not base_parts.netloc
            or base_parts.query or base_parts.fragment):
        fail(f"backend base URL must be an http(s) URL without ?query or #fragment, such as "
             f"https://www.agent.bas.io/agent/api; got {args.base!r}")
    if is_unprotected(args.base):
        print(f"warning: {args.base} is plain http to another machine: anyone on the network path can read "
              "or change the answers; use https", file=sys.stderr)
    # Slow credit endpoints set `min_timeout`; an explicit --timeout still wins.
    try:
        args.timeout = resolve_timeout(getattr(args, "timeout", None), os.environ.get(TIMEOUT_ENV),
                                       getattr(args, "min_timeout", 0.0))
    except ValueError as e:
        fail(str(e))
    args.func(args)


if __name__ == "__main__":
    main()

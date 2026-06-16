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

Examples:
  python3 scan.py leaderboard --board commerce --ecosystem
  python3 scan.py search --name price
  python3 scan.py search --semantic "real-time crypto prices"
  python3 scan.py agent --uid 86512
  python3 scan.py jobs --chain 56 --status completed --sort-by budget_usd --sort-order desc
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def fail(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def call(base, method, path, timeout, query=None, body=None):
    """Call the backend, unwrap the envelope, return `data`."""
    url = base.rstrip("/") + path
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        fail(f"backend HTTP {e.code} on {method} {path}")
    except urllib.error.URLError as e:
        fail(f"backend unreachable on {method} {path}: {e.reason}")
    except TimeoutError:
        fail(f"backend timed out on {method} {path}")

    try:
        env = json.loads(raw)
    except json.JSONDecodeError:
        fail(f"backend returned non-JSON on {method} {path}")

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


# ── argument parser ────────────────────────────────────────────────────────

def build_parser():
    # Common flags shared by the top level AND every subcommand (parents=),
    # so `--base`/`--timeout` work before OR after the subcommand.
    # default=SUPPRESS so a subparser copy never clobbers a value parsed at the top
    # level (or vice-versa); env/default are resolved in main() after parsing.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base", default=argparse.SUPPRESS,
                        help="backend base URL (required; env AGENT_SCAN_API_BASE or this flag)")
    common.add_argument("--timeout", type=float, default=argparse.SUPPRESS,
                        help="request timeout seconds (default 15)")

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
    s.add_argument("--chain")
    s.add_argument("--contract")
    s.add_argument("--stats", action="store_true")
    s.set_defaults(func=cmd_commerce)

    s = sub.add_parser("jobs", parents=[common], help="browse/filter commerce jobs")
    s.add_argument("--chain")
    s.add_argument("--contract")
    s.add_argument("--status",
                   choices=["open", "funded", "submitted", "completed", "rejected", "expired"])
    s.add_argument("--role", choices=["provider", "client", "evaluator"])
    s.add_argument("--uid", type=int)
    s.add_argument("--counterparty")
    s.add_argument("--min-budget-usd", dest="min_budget_usd", type=float)
    s.add_argument("--max-budget-usd", dest="max_budget_usd", type=float)
    s.add_argument("--sort-by", dest="sort_by",
                   choices=["updated_at", "budget", "budget_usd", "paid_amount_usd"])
    s.add_argument("--sort-order", dest="sort_order", choices=["asc", "desc"])
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", dest="page_size", type=int, default=20)
    s.set_defaults(func=cmd_jobs)

    s = sub.add_parser("job", parents=[common], help="single job detail + settlement timeline")
    s.add_argument("--chain", required=True)
    s.add_argument("--contract", required=True)
    s.add_argument("--job-id", dest="job_id", type=int, required=True)
    s.set_defaults(func=cmd_job)

    s = sub.add_parser("leaderboard", parents=[common], help="leaderboard + ecosystem overview")
    s.add_argument("--board", choices=["commerce", "reputation"], default="commerce")
    s.add_argument("--ecosystem", action="store_true")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", dest="page_size", type=int, default=50)
    s.set_defaults(func=cmd_leaderboard)

    return p


def main():
    args = build_parser().parse_args()
    # Resolve --base / --timeout from (flag in either position) → env → default.
    args.base = getattr(args, "base", None) or os.environ.get("AGENT_SCAN_API_BASE")
    if not args.base:
        fail("backend base URL is required — set AGENT_SCAN_API_BASE or pass --base")
    args.timeout = getattr(args, "timeout", None) or float(
        os.environ.get("AGENT_SCAN_TIMEOUT", "15"))
    args.func(args)


if __name__ == "__main__":
    main()

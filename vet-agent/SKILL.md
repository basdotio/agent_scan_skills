---
name: vet-agent
description: >
  Assess whether a specific ERC-8004 agent is trustworthy and capable, using the Agent
  Scan backend. Use this whenever the user wants to evaluate, vet, or do due diligence on
  an agent before trusting/hiring it. Triggers: "is this agent reliable", "vet this agent",
  "should I trust agent X", "due diligence on agent", "评估这个 agent", "这个 agent 靠谱吗",
  "查一下这个 agent 怎么样".
---

# Vet Agent

Produce a trust/capability verdict on one agent. INDEPENDENT of the Agent Scan MCP
server — uses the shared CLI `scan.py` (Python 3, stdlib only) against the backend
REST API.

## Prerequisite

```bash
export AGENT_SCAN_API_BASE=<backend base url>   # required (or pass --base)
```
Run `python3 <path-to>/agent_scan_skills/scan.py <subcommand>`.

## Workflow

1. **Resolve the `uid`.** If the user gave a `uid`, use it. If they gave only a name or
   wallet, find it first (the profile lookup is uid-only):
   ```bash
   python3 scan.py search --name "<name>"
   ```

2. **Gather the evidence** (4 calls):
   ```bash
   python3 scan.py agent    --uid <uid>            # identity + commerce topline + feedback topline
   python3 scan.py feedback --uid <uid>            # credit_score, confidence, revoked_count, tags
   python3 scan.py commerce --uid <uid> --stats    # per-role scores, volume, action breakdown
   python3 scan.py jobs     --uid <uid> --status completed --page-size 10   # track record
   ```

3. **Synthesize a verdict.** Each field below names the command + JSON path it comes
   from (the four commands return different shapes — don't mix them up):
   - **Reputation** — from `scan.py agent`: `commerce` and `feedback` toplines; and
     from `scan.py feedback`: `credit.credit_score` (null = no feedback yet),
     `credit.confidence`, `credit.revoked_count` (revocations are a red flag),
     `total` (review count).
   - **Commerce headline** — from `scan.py agent`: `commerce.score` (0–1, show ×100),
     `commerce.total_jobs`, `commerce.total_volume_usd`.
   - **Per-role detail** — from `scan.py commerce`: `scores[].role`,
     `scores[].weighted_score`, `scores[].success_rate`, `scores[].total_volume_usd`;
     and `stats.action_breakdown` (completed vs rejected/expired ratio).
   - **Track record** — from `scan.py jobs`: count and recency of `jobs[]` (completed).
   - **Cold start**: `identity.no_activity` (from `scan.py agent`) or null scores mean
     "unproven", not "bad" — say so.

   **Two gotchas when reading the numbers:**
   - `agent`'s `commerce.total_jobs` is a small headline number (often equals
     *unique counterparties* / a scoring window), while `jobs --status completed`'s
     `total` is the lifetime completed count and `commerce --stats`
     `action_breakdown` has the raw event counts. They legitimately differ — cite the
     **lifetime `jobs` total** as the real track record, not `commerce.total_jobs`.
   - For micro-amount agents, `total_volume_usd` / `budget_usd` can round to `0` even
     though there is real (tiny) volume — say "negligible/micro volume", not "no volume".

## Output format

```
Agent <name> (uid <uid>, <chain>) — verdict: TRUSTWORTHY | PROMISING | UNPROVEN | RISKY

Reputation: credit <score or "no feedback">, confidence <c>, revoked <n>
Commerce:   score <s×100>, <total_jobs> jobs, $<volume_usd> volume, success <rate>
Track record: <k> completed jobs (latest <when>)
Red flags:  <revocations / rejections / none>
Bottom line: <1–2 sentence recommendation>
```

## Conventions

- Primary key is `uid`; resolve names via `scan.py search` first.
- Amounts: use `*_usd` fields for any money comparison; `budget`/`paid_amount` are raw
  token strings.
- `commerce.score` and `weighted_score` are in [0,1] — present as a percentage.
- Chain ids: `1`=ETH `56`=BSC `8453`=Base `196`=XLayer. Read-only.

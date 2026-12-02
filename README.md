# Agent Scan Skills

Claude/agent skills (SKILL.md) that encapsulate common workflows over the Agent Scan
ERC-8004 / ERC-8183 data and BAS Credit (agent credit lines on BSC).

These skills are **independent of the Agent Scan MCP server**. They do not require the
MCP server to be running or connected — they call the backend REST API directly through
a shared, zero-dependency CLI (`scan.py`, Python 3 standard library only). The MCP
server and these skills are two separate ways to consume the same backend.

## Skills

| Skill | What it does |
|-------|--------------|
| [`find-agent`](find-agent/SKILL.md) | Discover/search agents by name, skill, or natural-language need |
| [`vet-agent`](vet-agent/SKILL.md) | Due-diligence on one agent (identity + reputation + commerce + track record) → trust verdict |
| [`ecosystem-report`](ecosystem-report/SKILL.md) | Leaderboard + ecosystem overview (agent count, networks, volume) |
| [`investigate-jobs`](investigate-jobs/SKILL.md) | Browse on-chain commerce jobs and drill into a job's settlement |
| [`credit`](credit/SKILL.md) | BAS Credit: check a counterparty's repayment record, apply for a credit line, borrow, repay (incl. Binance Agentic Wallet steps) |

## Shared CLI — `scan.py`

All skills call `scan.py`. It needs only `python3` (no pip install).

```bash
export AGENT_SCAN_API_BASE=<backend base url>     # required (or pass --base)

python3 scan.py leaderboard --board commerce --ecosystem
python3 scan.py search --name price
python3 scan.py search --semantic "real-time crypto prices"
python3 scan.py agent --uid 86512
python3 scan.py feedback --uid 86512
python3 scan.py commerce --uid 86512 --stats
python3 scan.py jobs --chain 56 --status completed --sort-by budget_usd --sort-order desc
python3 scan.py job --chain 56 --contract 0x<contract> --job-id <id>

# BAS Credit (agentId = on-chain ERC-8004 id on BSC, not uid)
python3 scan.py credit-check --agent-id 12345        # or --address 0x.. / --name example.ai
python3 scan.py credit-loans --agent-id 12345 --status active
python3 scan.py credit-eligibility --agent-id 12345
python3 scan.py credit-line --agent-id 12345 --consent-file consent.json --consent-sig 0x<sig>
python3 scan.py credit-borrow --agent-id 12345 --amount 5 --term-days 14 --to 0x<recipient>
python3 scan.py credit-repay --loan-id 7
```

Each subcommand calls the backend, unwraps the `{code,status,msg,data}` envelope, and
prints `data` as JSON. On error it prints to stderr and exits non-zero. Run
`python3 scan.py --help` or `python3 scan.py <cmd> --help` for all flags.

The `credit-*` subcommands differ in three ways:
- A business rejection (`code` 1 with `data.reason`) prints
  `{"ok": false, "reason": "<CODE>", "next_step": "<step>", "data": {...}}` to stdout and
  exits **3**, because the reason code and what comes with it (`retry_at`,
  `bond_transactions`, or the pending `transaction` for `INVITE_PENDING`) are needed.
  `credit-eligibility` with `status: need_bond` is not a rejection (exit 0).
- `--amount` is in U and is sent as an 18-decimal minimal-unit string. `credit-check`
  drops `score_onchain` (BAS Credit does not show a score as a number).
- `credit-eligibility` and `credit-line` wait at least 60 s: the backend may re-check the
  agent with the Doctor on the spot, which it caps at about 45 s (`--timeout` overrides).

### Subcommand → backend endpoint

| Subcommand | Endpoint(s) |
|-----------|-------------|
| `search` (filter) | `POST /agent/identity/list` |
| `search --semantic` | `POST /agent/identity/search/semantic` |
| `agent` | `GET /agent/identity/credits` |
| `feedback` | `GET /agent/feedback/credit` + `GET /agent/identity/detail/feedbacks` |
| `commerce` | `GET /agent/identity/commerce/scores` (+ `/stats`) |
| `jobs` | `GET /agent/commerce/jobs` |
| `job` | `GET /agent/commerce/jobs/detail` |
| `leaderboard` | `GET /agent/leaderboard/scores` (+ `GET /agent/leaderboard`) |
| `credit-check` | `GET /agent/credit/check?agent_id=` \| `address=` \| `name=` |
| `credit-loans` | `GET /agent/credit/loans?agent_id=&status=&page=&page_size=` |
| `credit-eligibility` | `GET /agent/credit/eligibility?agent_id=` |
| `credit-line` | `POST /agent/credit/line` `{agent_id, consent, consent_sig}` |
| `credit-borrow` | `GET /agent/credit/tx/borrow?agent_id=&amount=&term_days=&to=` |
| `credit-repay` | `GET /agent/credit/tx/repay?loan_id=` |

Paths are backend routes (`server/api/router.go` registers `agent/...`), called with the
same base as every other command. The public gateway serves them under `/agent/api/...`,
so the backend's API document writes the credit routes as `/agent/api/credit/...`. The
backend also has `GET /agent/credit/pool` (site-wide totals); no subcommand uses it. A
backend without the credit routes answers HTTP 404; one that has them but is not
configured rejects every credit call with `CREDIT_UNAVAILABLE`.

## Install

The skills and `scan.py` travel together — install the whole `agent_scan_skills/`
folder. Copy it into your agent client's skills directory (or a project's
`.claude/skills/`). Set `AGENT_SCAN_API_BASE` so `scan.py` can reach the backend.

## Conventions (shared by all skills)

- Primary key is `uid`; to look up by wallet/name, run `scan.py search` first. The
  `credit-*` commands use the on-chain `agentId` on BSC instead (`agent_id` in `search`
  results with `chain_id` 56).
- Amounts: `budget`/`paid_amount` are raw token strings; `*_usd` are USD numbers — use
  `_usd` for ranking/comparison.
- Chain ids: `1`=ETH `56`=BSC `8453`=Base `196`=XLayer.
- Read-only, with one exception: `credit-line` asks the backend to issue a credit-line
  invitation (no funds move).
- Nothing here signs or broadcasts a transaction. `credit-*` returns unsigned
  transactions; the owner's wallet signs and sends them, and only with the owner's
  explicit consent (see [`credit`](credit/SKILL.md)).
- BAS Credit (`credit-*`) is unrelated to `agent` (`/agent/identity/credits`), the
  unified 8183/feedback profile.

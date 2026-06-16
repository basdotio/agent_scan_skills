# Agent Scan Skills

Claude/agent skills (SKILL.md) that encapsulate common workflows over the Agent Scan
ERC-8004 / ERC-8183 data.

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
```

Each subcommand calls the backend, unwraps the `{code,status,msg,data}` envelope, and
prints `data` as JSON. On error it prints to stderr and exits non-zero. Run
`python3 scan.py --help` or `python3 scan.py <cmd> --help` for all flags.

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

## Install

The skills and `scan.py` travel together — install the whole `agent_scan_skills/`
folder. Copy it into your agent client's skills directory (or a project's
`.claude/skills/`). Set `AGENT_SCAN_API_BASE` so `scan.py` can reach the backend.

## Conventions (shared by all skills)

- Primary key is `uid`; to look up by wallet/name, run `scan.py search` first.
- Amounts: `budget`/`paid_amount` are raw token strings; `*_usd` are USD numbers — use
  `_usd` for ranking/comparison.
- Chain ids: `1`=ETH `56`=BSC `8453`=Base `196`=XLayer.
- Read-only. No write operations anywhere.

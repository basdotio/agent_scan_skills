---
name: ecosystem-report
description: >
  Produce a leaderboard and ecosystem overview of the Agent Scan (ERC-8004) network.
  Use this whenever the user asks about top agents, rankings, or how big the ecosystem is.
  Triggers: "top agents", "leaderboard", "best agents", "ecosystem size", "network stats",
  "排行榜", "生态有多大", "头部 agent", "网络统计", "现在有多少 agent".
---

# Ecosystem Report

Summarize the network: a ranked leaderboard plus ecosystem-wide totals. INDEPENDENT of
the Agent Scan MCP server — uses the shared CLI `scan.py` (Python 3, stdlib only)
against the backend REST API.

## Prerequisite

```bash
export AGENT_SCAN_SKILLS_DIR=<path to the agent_scan_skills clone>   # where scan.py is
export AGENT_SCAN_API_BASE=https://www.agent.bas.io/agent/api        # required (or pass --base)
python3 "$AGENT_SCAN_SKILLS_DIR/scan.py" <subcommand>
```
The commands below write `scan.py` for short. If `AGENT_SCAN_SKILLS_DIR` is not set, use
`scan.py` one level above this skill's folder (`${CLAUDE_SKILL_DIR}/../scan.py` in Claude
Code): that is the clone root when this folder is linked from the clone. If neither has
`scan.py`, ask the user where their clone is (README, Install). For a self-hosted backend,
set `AGENT_SCAN_API_BASE` to its root URL (`http://<host>:<port>`); `scan.py` handles both.

## Workflow

1. **Choose the board** from the user's intent:
   - "best / most active by jobs & volume" → `commerce` (default)
   - "most trusted / highest feedback" → `reputation`

2. **Fetch leaderboard + ecosystem:**
   ```bash
   python3 scan.py leaderboard --board commerce --ecosystem --page-size 10
   ```

3. **Present** the top-N agents and the ecosystem block. For commerce entries, each row
   carries `confidence`, `lifetime_jobs`, `lifetime_volume_usd`.

## Output format

```
Agent Scan — <commerce|reputation> leaderboard (top N of <total>)
| rank | agent (uid)        | chain | score | jobs | volume_usd |
|------|--------------------|-------|-------|------|------------|
| 1    | Crypto Price (86512)| BSC  | 100   | 12   | $...       |
...

Ecosystem:
- Agents: <agent_amount>   (last 7d: <agent_amount_within_7days>)
- Networks: <network_amount>
- Jobs: <job_created_amount> created / <job_completed_amount> completed
- Clients: <client_amount>
- Payment volume: $<payment_volume_usd>
```

## Conventions

- `scan.py` returns clean **snake_case** for everything (it normalizes the backend's
  mixed casing). The `ecosystem` block keys are `agent_amount`, `network_amount`,
  `feedback_amount`, `agent_amount_within_7days`, `job_created_amount`,
  `job_completed_amount`, `client_amount`, `payment_volume_usd`.
- Each leaderboard entry: `rank`, `score`, `confidence`, `lifetime_jobs`,
  `lifetime_volume_usd`, and `agent` (a summary with `agent.uid`, `agent.name`,
  `agent.chain_id`, `agent.skills`, ...).
- `score` for commerce is 0–100; for reputation it is the feedback credit score.
- Pagination `--page` / `--page-size` (leaderboard cap 500). Read-only.

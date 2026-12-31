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
| [`credit`](credit/SKILL.md) | BAS Credit: check a counterparty's repayment record, register an agent if there is none, apply for a credit line, borrow, repay (incl. Binance Agentic Wallet steps) |

## Shared CLI — `scan.py`

All skills call `scan.py`, which sits at the root of this repo. It needs only `python3`
(no pip install) and the four files next to it: `credit_tx.py` (checks every BAS Credit
transaction and consent), `agent_register.py` (builds the registration of a new agent),
`seed_words.py` (keeps a seed phrase out of it) and `scan_http.py`. Keep them together.

```bash
export AGENT_SCAN_API_BASE=https://www.agent.bas.io/agent/api   # required (or pass --base)

cd "$AGENT_SCAN_SKILLS_DIR"    # the clone (see Install); or run "$AGENT_SCAN_SKILLS_DIR/scan.py"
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
python3 scan.py credit-repay --loan-id 7 --agent-id 12345   # refused if draw 7 is another agent's
python3 scan.py credit-delegate --agent-id 12345 --delegate 0x<hot wallet>   # or --clear
python3 scan.py credit-leave --agent-id 12345
python3 scan.py credit-register --name 'Price Scout' --description 'Tracks token prices.'   # no agent yet: a link for the owner; with --owner 0x<your wallet>, the transaction
```

`AGENT_SCAN_API_BASE` takes either of two base styles; `scan.py` maps every backend route
`/agent/<rest>` (table below) onto it:

| Base | Example | Route `/agent/credit/check` is requested at |
|------|---------|---------------------------------------------|
| Public gateway (base path ends with `/agent/api`) | `https://www.agent.bas.io/agent/api` | `https://www.agent.bas.io/agent/api/credit/check` |
| Backend root (self-hosted backend) | `http://<host>:<port>` | `http://<host>:<port>/agent/credit/check` |

The gateway serves only `/agent/api/...`, so the site root (`https://www.agent.bas.io`) as a
base gets HTTP 404 on every command. Trailing slashes are ignored. Only a base path that
*ends* with the whole segments `/agent/api` is treated as the gateway (`.../agent/api/v2`
is not).

Each subcommand calls the backend, unwraps the `{code,status,msg,data}` envelope, and
prints `data` as JSON. On error it prints to stderr and exits non-zero. Run
`python3 scan.py --help` or `python3 scan.py <cmd> --help` for all flags.

Timeouts use two units:

| Setting | Unit | Default |
|---------|------|---------|
| `--timeout` (flag) | seconds | — (wins over the variable) |
| `AGENT_SCAN_TIMEOUT` (environment) | **milliseconds**, as the Agent Scan MCP server reads it | `15000` (15 s) |

So one export serves both the MCP server and `scan.py`: `export AGENT_SCAN_TIMEOUT=60000`
is 60 s for each. A value that is not a positive number of milliseconds stops `scan.py`
with exit 1. A timeout prints `error: backend timed out on ...` and exits 1 on every
supported Python, 3.9 included.

Answers are taken only from the server in the base URL: a redirect to another host, port or
scheme is refused, and a plain `http://` base on another machine prints a warning.

The `credit-*` subcommands differ in four ways:
- Every unsigned transaction and consent is checked before it is printed: BSC mainnet, the
  pinned BAS Credit contracts, no BNB attached, the right function, and every argument
  equal to what the command asked for. Each `*_usd` has to equal the amount beside it, and
  anything elsewhere in the answer that looks like a transaction or a signing request is
  refused. If anything differs, nothing goes to stdout, stderr starts with
  `error: UNSAFE RESPONSE` and the exit code is **4**: don't sign or send anything.
- A business rejection (`code` 1 with `data.reason`) prints
  `{"ok": false, "reason": "<CODE>", "next_step": "<step>", "data": {...}}` to stdout and
  exits **3**, because the reason code and what comes with it (`retry_at`,
  `bond_transactions`, or the pending `transaction` for `INVITE_PENDING`) are needed.
  `credit-eligibility` with `status: need_bond` is not a rejection (exit 0).
- `--amount` is in USDC and is sent as an 18-decimal minimal-unit string. `credit-check`
  drops `score_onchain` (BAS Credit does not show a score as a number).
- `credit-eligibility` and `credit-line` wait at least 60 s whatever `AGENT_SCAN_TIMEOUT`
  says: the backend may re-check the agent with the Doctor on the spot, which it caps at
  about 45 s. Only `--timeout` (seconds) sets them lower.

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
| `credit-delegate` | `GET /agent/credit/tx/delegate?agent_id=&delegate=` (`--clear` sends the zero address) |
| `credit-leave` | `GET /agent/credit/tx/leave?agent_id=` |
| `credit-register` | `GET /agent/credit/check?address=` with `--owner`, unless `--another`; the transaction is built here |

Paths are backend routes (`server/api/router.go` registers `agent/...`), called with the
same base as every other command. The public gateway serves them under `/agent/api/...`
(so the backend's API document writes the credit routes as `/agent/api/credit/...`);
with a gateway base `scan.py` requests them there, as in the table above. The
backend also has `GET /agent/credit/pool` (site-wide totals, and `paused` /
`paused_until`: whether the pool is paused and until when); no subcommand uses it. A
backend without the credit routes answers HTTP 404; one that has them but is not
configured rejects every credit call with `CREDIT_UNAVAILABLE`.

Regression tests (stdlib only): `python3 -m unittest discover -s tests -v`.

## Install

Claude Code loads a skill only from `<skills dir>/<skill-name>/SKILL.md`: `~/.claude/skills/`
for all your projects, or a project's `.claude/skills/`. A skill one level deeper, such as
`<skills dir>/agent_scan_skills/credit/SKILL.md`, is not loaded, so don't copy this whole
repo into a skills directory. Keep the clone in one place and put each skill folder in the
skills directory on its own; the skills find `scan.py` through `AGENT_SCAN_SKILLS_DIR`.

1. Clone the repo once, somewhere stable:
   ```bash
   git clone https://github.com/basdotio/agent_scan_skills.git ~/agent_scan_skills
   ```
2. Set the two variables in the terminal you are using now, so step 3 can use them:
   ```bash
   export AGENT_SCAN_SKILLS_DIR="$HOME/agent_scan_skills"
   export AGENT_SCAN_API_BASE=https://www.agent.bas.io/agent/api
   ```
   The first is the clone, where `scan.py` is; the second is the public gateway (for a
   self-hosted backend, its root: `http://<host>:<port>`).
   Add the same lines to your shell profile (e.g. `~/.zshrc`) too, then restart your agent
   client so its shell sees them.
3. Link each skill you want into the skills directory. Links follow `git pull`:
   ```bash
   mkdir -p ~/.claude/skills
   for s in find-agent vet-agent ecosystem-report investigate-jobs credit; do
     src="${AGENT_SCAN_SKILLS_DIR:?set it first (step 2)}/$s"; dst=~/.claude/skills/"$s"
     if [ ! -f "$src/SKILL.md" ]; then echo "missing: $src"
     elif [ -e "$dst" ] && [ ! -L "$dst" ]; then echo "skipped: $dst is a folder, not a link; move it away and run this again"
     else ln -sfn "$src" "$dst" && echo "linked: $dst"; fi
   done
   ```
   `skipped` means an earlier copy of that skill is there. It would keep running the old
   version, so move it out of the skills directory and run the loop again.
   For one project only, link into `<project>/.claude/skills/` instead. Copying a skill
   folder also works, as long as `AGENT_SCAN_SKILLS_DIR` is set; after you update the clone,
   delete the copy and copy it again. Links need neither.
4. Check: `python3 "$AGENT_SCAN_SKILLS_DIR/scan.py" leaderboard --page-size 1` prints JSON,
   and `/skills` in Claude Code lists the skills you linked.

Each SKILL.md runs `python3 "$AGENT_SCAN_SKILLS_DIR/scan.py"`. If that variable is not set,
it falls back to `scan.py` one level above the skill's own folder, which is the clone root
when the skill folder is a link into the clone (step 3) or still inside it. Other agent
clients: install the same way into the directory they load skills from.

Upgrading from the earlier instruction (the whole `agent_scan_skills/` folder copied into a
skills directory): Claude Code does not load skills nested that way. Move that copy out of
the skills directory (or replace it with a fresh clone) and follow steps 1–4.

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

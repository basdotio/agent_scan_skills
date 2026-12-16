# BAS Credit testnet trial (instructions for an agent)

The owner gave you this page so you can run BAS Credit end to end on the **BSC testnet
(chain 97)** and report back. Follow it from top to bottom. You need a terminal: `git`,
`python3`, `jq`, `curl` and Foundry's `cast`.

Everything here uses test units with no value: the test token `MockU` stands in for mainnet
USDC, and this page calls it test U. Once §0 has brought the clone up to date,
read `credit/SKILL.md` in this repository. Its safety rules, its wording table and its "BSC testnet (chain 97)"
section still apply, together with the trial rules below.

## What the owner gets

The bond path, run for real on the testnet, with a short report after each step and a
final report:

1. You create a fresh trial wallet. The owner gets it some test BNB, and you mint 100 test U.
2. You register an ERC-8004 identity for the trial agent.
3. You post a 5 U bond, sign the consent and open a 5 U credit line.
4. Three rounds of draw 5 U, then repay. Each repayment counts toward the record.
5. The line is raised to 25 U.
6. You leave the line, and the bond comes back.

**Time:** about 2 to 2.5 hours, mostly waiting on the testnet's timers. A quick run
that skips rounds 2–3 and the raise takes about 1.5 hours, because the bond comes back no
earlier than 1 hour after it is posted. Tell the owner which run you are
doing and roughly when it will finish before you start.

## Trial rules (testnet only)

- **Scope:** chain 97, the five testnet contracts listed in SKILL.md, and a trial wallet
  you create here. Nothing in this trial touches mainnet (chain 56) or real funds.
- **Consent:** the owner asking you to run this trial is their yes for every transaction on
  this page, on chain 97 only. You don't stop for a yes before each one. You still run
  SKILL.md safety rule 4's checks on every transaction against the testnet addresses, and
  you report each one after sending it. On any mismatch, or anything this page doesn't
  list, stop and tell the owner.
- **The trial key:** create a new key for this trial (§1). Keep it only in
  `~/.bas-credit-trial/key.sh`, readable only by the owner's user. Never print it, and
  never put it in chat, reports, logs or commits. Never use it on chain 56 or with real
  funds, and never ask the owner for any key of their own.
- **Never leave a draw unrepaid.** A draw that isn't repaid within 1 day after its due time
  is marked not repaid on time. That is permanent: the trial wallet can never borrow
  again. If you have to stop mid-run, repay first. If you can't, tell the owner the due
  time.
- **Mainnet:** none of these exceptions apply there. SKILL.md applies in full.

## 0. Setup

Run this section every time, including when you resume a run or reuse a wallet. It
brings the clone up to date and rewrites `env.sh` and `send.sh` with this page's
versions. Install `cast` if it's missing: run `curl -L https://foundry.paradigm.xyz | bash`,
then `~/.foundry/bin/foundryup`. Then:

```bash
if [ -d ~/agent_scan_skills ]; then git -C ~/agent_scan_skills pull --ff-only   # an older clone must be brought up to date
else git clone https://github.com/basdotio/agent_scan_skills.git ~/agent_scan_skills; fi
mkdir -p ~/.bas-credit-trial && chmod 700 ~/.bas-credit-trial
cat > ~/.bas-credit-trial/env.sh <<'EOF'
export PATH="$HOME/.foundry/bin:$PATH"      # where Foundry installs cast; new shells may not have it
export ETH_RPC_URL=https://bsc-testnet-dataseed.bnbchain.org
export ETH_GAS_PRICE=100000000            # 0.1 gwei; the testnet node rejects a 1 wei tip
export ETH_PRIORITY_GAS_PRICE=100000000
export FOUNDRY_DISABLE_NIGHTLY_WARNING=1
export AGENT_SCAN_API_BASE=https://test.d3a8circuwtkjf.amplifyapp.com/agent/api
export ASSET=0x4664886cED7928c70339109C19F4Df6DaB4bEcDa      # MockU, the test token
export POOL=0xD219476E83C4b9A1901A01C8b95171F1403cfF85
export TREASURY=0xfD7FFa647Cd73347f2F0de940ebf144D44Cb6115
export BOND=0x126f5f88183350af8074901663F9e4BD1e65892F
export REGISTRY=0x8004A818BFB912233c491871b3d84c89A494BD9e
export WEB=https://test.d3a8circuwtkjf.amplifyapp.com
export EXPLORER=https://testnet.bscscan.com
# retry <command>: re-run a read-only command while it fails on a dropped connection
# (exit 1); a backend rejection (scan.py exit 3) or success returns at once
retry() { local i rc; for i in $(seq 12); do "$@"; rc=$?; [ $rc -eq 1 ] || return $rc; sleep 5; done; return 1; }
EOF
cat > ~/.bas-credit-trial/send.sh <<'EOF'
#!/usr/bin/env bash
# send.sh <file.json> <jq path>: send one unsigned transaction after the chain / value /
# target checks, and wait for its receipt. Prints the transaction hash; exits non-zero
# otherwise. The transaction is signed once and kept in pending.json until it has a
# receipt, so a dropped connection never leads to a second transaction: running the same
# command again re-sends the same signed transaction, or reports the one already mined.
set -uo pipefail
. ~/.bas-credit-trial/env.sh; . ~/.bas-credit-trial/key.sh
P=~/.bas-credit-trial/pending.json
low() { tr 'A-F' 'a-f' <<<"$1"; }
tx=$(jq -c "$2" "$1") || exit 1
if [ -f "$P" ]; then
  [ "$(jq -c .tx "$P")" = "$tx" ] || { echo "refused: an earlier transaction is still unconfirmed: $(jq -r .hash "$P") ($(jq -r .step "$P")); run that step's command again first" >&2; exit 1; }
else
  [ "$(jq -r .chain_id <<<"$tx")" = 97 ] || { echo "refused: chain_id is not 97" >&2; exit 1; }
  [ "$(jq -r .value <<<"$tx")" = 0 ] || { echo "refused: value is not 0" >&2; exit 1; }
  to=$(low "$(jq -r .to <<<"$tx")")
  case "$to" in "$(low $ASSET)"|"$(low $POOL)"|"$(low $TREASURY)"|"$(low $BOND)"|"$(low $REGISTRY)") ;;
    *) echo "refused: $to is not a testnet credit contract" >&2; exit 1 ;; esac
  nonce=""; for i in $(seq 20); do nonce=$(cast nonce "$TRIAL_ADDR" --block pending 2>/dev/null) && break; sleep 3; done
  [ -n "$nonce" ] || { echo "cannot reach the testnet RPC; nothing was sent" >&2; exit 1; }
  raw=$(cast mktx "$to" "$(jq -r .data <<<"$tx")" --private-key "$TRIAL_PK" --nonce "$nonce" --chain 97 \
        --gas-limit "$(jq -r .gas <<<"$tx")" --gas-price "$ETH_GAS_PRICE" --priority-gas-price "$ETH_PRIORITY_GAS_PRICE") || exit 1
  jq -n --argjson tx "$tx" --arg raw "$raw" --arg hash "$(cast keccak "$raw")" --arg step "$1 $2" \
     '{tx: $tx, raw: $raw, hash: $hash, step: $step}' > "$P"
fi
raw=$(jq -r .raw "$P"); h=$(jq -r .hash "$P")
for i in $(seq 60); do                         # about 5 minutes
  case "$(cast receipt "$h" status --async 2>&1)" in
    true)  rm -f "$P"; echo "$h"; exit 0 ;;
    false) rm -f "$P"; echo "reverted: $h" >&2; exit 1 ;;
  esac
  cast publish "$raw" >/dev/null 2>&1 || true   # same signed transaction every time
  sleep 5
done
echo "not confirmed yet: $h; run the same command again to keep waiting (it will not send a second transaction)" >&2
exit 2
EOF
chmod 700 ~/.bas-credit-trial/send.sh
```

Then check the tools and both connections:

```bash
cd ~/agent_scan_skills && . ~/.bas-credit-trial/env.sh
cast --version | head -1
[ "$(retry cast chain-id)" = 97 ] && echo "rpc ok" || echo "rpc NOT ok"
retry python3 scan.py credit-check --agent-id 3066 > /dev/null && echo "backend ok" || echo "backend NOT ok"
```

`cast` versions differ in their `--json` output: newer ones (1.10) wrap it in `data`,
older ones (1.6) don't. The commands on this page read both. If `rpc` or `backend` isn't
`ok`, wait a minute and run the block again. If it still fails, this terminal may reach
the internet only through a proxy: export `HTTPS_PROXY` (and `HTTP_PROXY`) as the owner's
other tools do, since `cast` and `scan.py` both use it. If that doesn't help either, tell
the owner and stop.

Every command below runs in `~/agent_scan_skills` and starts with
`. ~/.bas-credit-trial/env.sh; . ~/.bas-credit-trial/key.sh; . ~/.bas-credit-trial/state.sh 2>/dev/null;`.
Your tool may start a fresh shell for each command, so add that prefix every time. Keep
the run's state (agent id, draw ids) in `~/.bas-credit-trial/state.sh`, so you can pick up
where you left off.

`send.sh` covers the chain, value and target checks. You still check the amounts,
recipient and agent id in each transaction as SKILL.md rule 4 says, before you call it.
Report every hash as `$EXPLORER/tx/<hash>`.

The connection to the testnet and to the backend drops now and then. Wrap read-only
commands in `retry` (defined in `env.sh`), for example
`retry python3 scan.py credit-check --agent-id $AGENT_ID`.

Several steps wait minutes. Your tool may stop a command after a few minutes (some stop
at about 3 minutes), so wait in slices of about 2 minutes per command. Keep checking
until the step's condition holds.

SKILL.md's other sections quote mainnet timings (3 days grace, 7-day qualifying
hold, bond back after 4 days). On the testnet, use the timings in its "BSC testnet"
section and on this page.

Send every transaction through `send.sh`, never with `cast send` directly. If it fails
because the connection dropped, or prints `not confirmed yet`, run the **same** command
again: it re-sends the transaction it already signed, so nothing is sent twice. Don't
fetch a new quote for that step until `send.sh` has printed a hash or `reverted`.

Once `send.sh` has printed a hash, that transaction is done. Record it in `state.sh`
at once, as the commands below do. Before you send any step, look in `state.sh`, and
never send a step whose hash is already recorded.

## 1. Trial wallet and funds

If `~/.bas-credit-trial/key.sh` already exists, check that it holds a complete wallet
(this prints only `wallet ok`, never the key):

```bash
grep -qE '^export TRIAL_ADDR=0x[0-9a-fA-F]{40}$' ~/.bas-credit-trial/key.sh && grep -qE '^export TRIAL_PK=0x[0-9a-fA-F]{64}$' ~/.bas-credit-trial/key.sh && echo "wallet ok"
```

If it prints `wallet ok`, reuse that wallet. If not, an earlier attempt to create it failed.
Set the file aside with
`mv ~/.bas-credit-trial/key.sh ~/.bas-credit-trial/key-broken-$(date +%Y%m%d%H%M).sh`
and create a new wallet below.

If `state.sh` exists too, decide what kind of run this is. The earlier run is finished
when all three of these hold for its `AGENT_ID`:

- `retry python3 scan.py credit-check --agent-id $AGENT_ID` shows `line` as `null`;
- `repayment.active_loans` is `0`;
- `retry cast call $BOND "isBonded(uint256)(bool)" $AGENT_ID` prints `false`.

Then:

- **The earlier run isn't finished:** carry on from where it stopped. If its `state.sh`
  uses names this page doesn't (an older version of this page wrote it), don't rely on
  it to tell what was sent. Check `credit-loans` and the chain before sending anything.
- **It is finished** and the owner asked for a new run: move the old state aside first
  with `mv ~/.bas-credit-trial/state.sh ~/.bas-credit-trial/state-$(date +%Y%m%d%H%M).sh`.
  The new run registers a new identity.

A wallet can hold lines for at most 3 different agents over its life (the backend
answers `OWNER_LIFETIME_LIMIT` after that). Before a new run on a reused wallet, count the
agents that have already had a line on this address:

```bash
retry python3 scan.py credit-check --address $TRIAL_ADDR | jq '[.agents[] | select(.has_record)] | length'
```

If it prints 3, set this wallet aside as well and create a new one below:

```bash
mv ~/.bas-credit-trial/key.sh ~/.bas-credit-trial/key-$(date +%Y%m%d%H%M).sh
```

A new wallet needs test BNB again.

If there is no wallet yet, create one:

```bash
umask 077
cast wallet new --json > ~/.bas-credit-trial/wallet.json
# older cast prints an array, newer cast wraps it as {"data": [...], ...}: read either
jq -r '(if type=="array" then .[0] else .data[0] end) | "export TRIAL_ADDR=\(.address)\nexport TRIAL_PK=\(.private_key)"' ~/.bas-credit-trial/wallet.json > ~/.bas-credit-trial/key.sh
rm ~/.bas-credit-trial/wallet.json
grep -qE '^export TRIAL_ADDR=0x[0-9a-fA-F]{40}$' ~/.bas-credit-trial/key.sh && grep -qE '^export TRIAL_PK=0x[0-9a-fA-F]{64}$' ~/.bas-credit-trial/key.sh && echo "wallet ok"
. ~/.bas-credit-trial/key.sh; echo "$TRIAL_ADDR"
```

If the check doesn't print `wallet ok`, stop. Tell the owner what `cast wallet new --json`
printed, leaving out the private key, and set the broken `key.sh` aside as above.

**Test BNB (gas):** check it with `retry cast balance $TRIAL_ADDR --ether`. You need at least
0.002. Faucets ask for a human check, and you must not try to get around it. Ask the
owner instead:

> Please send at least 0.002 test BNB to this address: `<TRIAL_ADDR>`. Claim it from a
> BSC testnet faucet, or send it from another testnet wallet. The BNB Chain faucet
> (https://www.bnbchain.org/en/testnet-faucet) asks that the receiving address hold a
> little mainnet BNB, which this new address doesn't: claim to your own wallet and send
> it on.

Then check the balance every 60 seconds for up to 60 minutes.

**Test U:** anyone can mint it. Check the balance with `retry cast call $ASSET "balanceOf(address)(uint256)" $TRIAL_ADDR`.
If the wallet already holds 50 U or more (`50000000000000000000`), skip the mint.
Otherwise:

```bash
jq -n --arg to $ASSET --arg data "$(cast calldata 'mint(address,uint256)' $TRIAL_ADDR 100000000000000000000)" \
   '{chain_id: "97", to: $to, data: $data, value: "0", gas: 150000}' > ~/.bas-credit-trial/mint.json
H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/mint.json .) && echo "export MINT_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
retry cast call $ASSET "balanceOf(address)(uint256)" $TRIAL_ADDR      # 100 U more than before
```

Report: the trial wallet's address, its test BNB and test U, and the mint transaction if
there was one.

## 2. Agent identity

If `state.sh` already has `AGENT_ID`, the identity exists, so skip to §3. If it has
`REGISTER_TX` but no `AGENT_ID`, the identity was registered; skip the first block.

Give the identity its own name, so the activity feed tells trial runs apart. The first
run picks `bas-credit-trial-` plus 4 random hex characters and keeps it in `state.sh`;
a run that resumes uses the same name:

```bash
[ -n "$AGENT_NAME" ] || { AGENT_NAME="bas-credit-trial-$(od -An -N2 -tx1 /dev/urandom | tr -d ' \n')"; echo "export AGENT_NAME=$AGENT_NAME" >> ~/.bas-credit-trial/state.sh; }
echo $AGENT_NAME
```

Register:

```bash
jq -n --arg to $REGISTRY --arg data "$(cast calldata 'register(string)' "data:application/json,{\"name\":\"$AGENT_NAME\"}")" \
   '{chain_id: "97", to: $to, data: $data, value: "0", gas: 400000}' > ~/.bas-credit-trial/register-tx.json
H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/register-tx.json .) && echo "export REGISTER_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
```

Then read the agent id from the registration's receipt. This block sends nothing, so it
is safe to run again:

```bash
retry cast receipt $REGISTER_TX --json > ~/.bas-credit-trial/register.json
AGENT_ID=$(jq -r '(.data? // .) | (if type == "array" then .[0] else . end) | .logs[] | select(.topics[0]=="0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef") | .topics[3]' ~/.bas-credit-trial/register.json | cast to-dec)
[ -n "$AGENT_ID" ] && echo "export AGENT_ID=$AGENT_ID" >> ~/.bas-credit-trial/state.sh && echo $AGENT_ID
retry python3 scan.py credit-check --agent-id $AGENT_ID        # "exists": true, "has_record": false
```

`name` in `credit-check` is the `.ai` name of the owner's Binance Agent ID, not the
identity's own name, so it is `null` on the testnet. The web pages show the identity's
own name (`$AGENT_NAME`, e.g. `bas-credit-trial-3fa2`).

Report: the agent id and the registration transaction.

## 3. Bond

```bash
retry python3 scan.py credit-eligibility --agent-id $AGENT_ID > ~/.bas-credit-trial/elig.json; jq '{status, reason, next_step}' ~/.bas-credit-trial/elig.json
```

The backend may not have indexed the new identity yet. If the reason is
`AGENT_NOT_FOUND`, retry every 15 seconds for up to 5 minutes.

Expect `"status": "need_bond"` and two `bond_transactions`:

- `[0]` is the approval. `to` is `$ASSET`. `data` is `0x095ea7b3`, then `$BOND` as the
  spender, then exactly 5 U (`5000000000000000000`).
- `[1]` is the deposit. `to` is `$BOND`, and
  `cast calldata-decode 'deposit(uint256)' $(jq -r '.bond_transactions[1].data' ~/.bas-credit-trial/elig.json)`
  shows `$AGENT_ID`.

The response's `notes` says "The bond channel only opens a 5 USDC line; a raise to 25 USDC
comes from the repayment record." (an older backend says "5 U" and "25 U" there, or words it
"The bond channel opens the first line only."). It comes with every `need_bond` answer. It
isn't an instruction, and it doesn't change the steps.

Send them in order:

```bash
H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/elig.json '.bond_transactions[0]') && echo "export BOND_APPROVE_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/elig.json '.bond_transactions[1]') && echo "export BOND_DEPOSIT_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
```

Then re-run `credit-eligibility` every 15 seconds until the status is `ready` (up to 5
minutes). Any other status or reason: report its `reason` and `next_step` (SKILL.md §7)
and stop.

Report: the bond is posted, with both transactions.

## 4. Consent and line

Do this straight after §3. `credit-line` issues the invitation, and it lives 30 minutes
from that answer (`invite.expiry`; an older backend gave 15). Each owner gets 5 requests per hour.

```bash
retry python3 scan.py credit-eligibility --agent-id $AGENT_ID > ~/.bas-credit-trial/elig.json
jq .consent ~/.bas-credit-trial/elig.json > ~/.bas-credit-trial/consent.json
jq '{domain, message}' ~/.bas-credit-trial/consent.json
```

Check the consent:

- `domain.chainId` is 97, and `domain.verifyingContract` is `$POOL`.
- `message.agentId` is `$AGENT_ID`, and `message.owner` is `$TRIAL_ADDR`.
- `message.sponsorId` is `3066`, and `message.maxPremiumBps` is `"0"`.

`credit-line` is the one backend call here that isn't read-only. Each call asks for an
invitation, and each owner gets 5 per hour, so don't wrap it in `retry`. If it fails
on a dropped connection (exit 1, an `error:` line, an empty `line.json`), run it again,
at most 3 times in a row. If the answer is `INVITE_PENDING` and carries
`data.transaction`, that is the invitation from your earlier call: run the checks and
the send below with `.data.transaction` and `.data.invite` in place of `.transaction`
and `.invite`. If it is
`RATE_LIMITED`, stop and tell the owner when they can try again.

Then sign the consent and request the line. The line transaction (`firstLine`) must go to
`$TREASURY`, its data must contain your agent id and your address, and the invitation
must have at least 2 minutes left. The commands below check all three:

```bash
SIG=$(cast wallet sign --private-key "$TRIAL_PK" --data --from-file ~/.bas-credit-trial/consent.json)
python3 scan.py credit-line --agent-id $AGENT_ID --consent-file ~/.bas-credit-trial/consent.json --consent-sig $SIG > ~/.bas-credit-trial/line.json
[ -s ~/.bas-credit-trial/line.json ] && jq -e .transaction ~/.bas-credit-trial/line.json > /dev/null || { echo "no transaction in line.json:"; cat ~/.bas-credit-trial/line.json; }
jq '.transaction | {to, gas, description}' ~/.bas-credit-trial/line.json      # to is $TREASURY
D=$(jq -r .transaction.data ~/.bas-credit-trial/line.json | tr A-F a-f)
case "$D" in *$(printf '%064x' $AGENT_ID)*) echo "agent id ok" ;; *) echo "agent id MISSING" ;; esac
case "$D" in *$(echo ${TRIAL_ADDR#0x} | tr A-F a-f)*) echo "owner ok" ;; *) echo "owner MISSING" ;; esac
EXP=$(jq -r '.invite.expiry // empty' ~/.bas-credit-trial/line.json); NOW=$(retry cast block latest --field timestamp)
[ -n "$EXP" ] && [ -n "$NOW" ] && [ $((EXP - NOW)) -ge 120 ] && echo "invite ok, $((EXP - NOW)) s left" || echo "invite TOO SOON or missing"
```

`jq -e` exits 0 on an empty file, hence the `-s` test: an empty `line.json` is a failed
call, handled as above.

If the invitation has less than 2 minutes left, don't send it. A transaction mined after
the expiry reverts with `InviteExpired` and still costs gas. Wait until the expiry has
passed, then start §4 again from the top (a fresh `credit-eligibility` and consent);
that uses one more of the 5 hourly requests. Do the same if `send.sh` prints `reverted`
for this transaction.

If all three print `ok`, send it:

```bash
H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/line.json '.transaction') && echo "export LINE_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
```

Check `retry python3 scan.py credit-check --agent-id $AGENT_ID` every 15 seconds until `line.amount_usd` is `"5"` and
`line.bonded` is `true`. A line with no draw for 2 hours is taken back, so go on to §5
now.

Report: the 5 U line is open, with its transaction.

## 5. Draw and repay (3 rounds; 1 round for the quick run)

For each round:

1. **Quote the draw.** First look in `state.sh`: if this round's `BORROW_<n>_TX` is
   already there, the draw was sent, so go to 2. If there's no `transaction` yet (the
   indexer is behind), retry every
   15 seconds for up to 3 minutes. The term is 2 days. A 1-day term draws a
   `meets_recommendation: false` advice, because a repayment right at the due time would
   land in the grace period. Either term works here, since you repay after about 20
   minutes.

   ```bash
   retry python3 scan.py credit-borrow --agent-id $AGENT_ID --amount 5 --term-days 2 --to $TRIAL_ADDR > ~/.bas-credit-trial/borrow.json
   jq '{fee, due_at, qualifies_after, transaction: (.transaction | {to, gas})}' ~/.bas-credit-trial/borrow.json
   ```

   Check that `to` is `$POOL`, then decode the data (`borrow`, selector `0x1a29492b`).
   It must show `$AGENT_ID`, `5000000000000000000` (5 U), `172800` (2 days),
   `$TRIAL_ADDR`, and a fee cap equal to the quote's `fee`:

   ```bash
   cast calldata-decode 'borrow(uint256,uint256,uint64,address,uint256)' $(jq -r .transaction.data ~/.bas-credit-trial/borrow.json)
   ```

   Then send it and record the hash (`<n>` is the round, 1 to 3):

   ```bash
   H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/borrow.json '.transaction') && echo "export BORROW_<n>_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
   ```

2. **Find the draw.** The backend may take up to a few minutes to list it. Retry every
   10 seconds until `items[0].borrow_tx` is the hash you just sent, so that you take the
   right `loan_id`.

   ```bash
   retry python3 scan.py credit-loans --agent-id $AGENT_ID --status active | jq '.items[0] | {loan_id, borrow_tx, due_at, defaultable_at, qualifies_after}'
   ```

   Save it in `state.sh` as `LOAN_<n>`, its `qualifies_after` as
   `LOAN_<n>_QUALIFIES_AFTER`, and its `due_at` and `defaultable_at` as `LOAN_<n>_DUE_AT`
   and `LOAN_<n>_DEFAULTABLE_AT`. Use this `qualifies_after`, which is read from the
   chain. The quote's figure is an estimate and can be a few seconds early. The two other
   times say by when the draw must be repaid if the run stops before step 4.

3. **Wait** until chain time (`retry cast block latest --field timestamp`) has passed
   `qualifies_after` by 30 seconds. That is about 20 minutes. A repayment made earlier
   still works, but it doesn't count toward the record.

4. **Repay.** If `state.sh` already has `REPAY_<n>_TX`, this round is repaid; go to 5.

   ```bash
   retry python3 scan.py credit-repay --loan-id $LOAN_<n> > ~/.bas-credit-trial/repay.json
   jq '{due, past_due, in_grace, markable, qualifies_after}' ~/.bas-credit-trial/repay.json
   ```

   Check the two transactions. `[0]` is the approval: `to` is `$ASSET`, the spender is
   `$POOL`, and the amount is exactly `due`. `[1]` is the repayment (`repay`, selector
   `0x895a7485`): `to` is `$POOL`, with the `loan_id`, `$AGENT_ID` and `due`:

   ```bash
   cast calldata-decode 'approve(address,uint256)' $(jq -r '.transactions[0].data' ~/.bas-credit-trial/repay.json)
   cast calldata-decode 'repay(uint256,uint256,uint256)' $(jq -r '.transactions[1].data' ~/.bas-credit-trial/repay.json)
   ```

   Send both:

   ```bash
   H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/repay.json '.transactions[0]') && echo "export REPAY_APPROVE_<n>_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
   H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/repay.json '.transactions[1]') && echo "export REPAY_<n>_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
   ```

5. **Confirm.** Check `credit-check` every 15 seconds until `repayment.loans_repaid` has
   gone up by one.

Report after each round: draw *n*, its fee, borrowed and repaid on time, with three
transactions, and the repayment record so far (for example "合格还款 2/3").

## 6. Raise (full run)

After three repayments that count, and once the line has been open for 1 hour, the
backend's scheduled job raises the line to 25 U, if this period's raise budget can cover
it. The job starts at :04 and :34 past each hour, in UTC, and its transactions land a few
minutes later. Check `credit-check` every 5 minutes for up to 45 minutes until
`line.amount_usd` is `"25"`, and show `raise_progress` meanwhile.

- `qualified_needed` and `seconds_needed` at 0 with `blocked_by_late` false don't
  guarantee a raise. If `raise_progress.blocked_by_budget` is `true`, the network's raise
  budget for this period is used up, and no line is raised before `budget_resets_at`.
  That is a network-wide limit, not about this agent. Report it with that time (in the
  owner's time zone) and go on to §7 now. `null` means the backend couldn't tell, and an
  older backend doesn't send the field: wait as above.
- Don't wait longer than 45 minutes. A line with no draw open is taken back 2 hours after
  the latest of its opening or raise, its last draw and its last repayment. After that
  there is no line to leave in §7.

If the line hasn't been raised within the 45 minutes, report `raise_progress` as it
stands and go on to §7. The scheduled job
sends the raise itself. Its transaction is `evidence.last_tx` in `credit-check` right
after the raise.

Report: the line is now 25 U, or what is still missing.

## 7. Leave and get the bond back

Every draw must be repaid first. Record the test U balance now, so that you can see the
bond come back:

```bash
B=$(retry cast call $ASSET "balanceOf(address)(uint256)" $TRIAL_ADDR | cut -d' ' -f1) && echo "export U_BEFORE_LEAVE=$B" >> ~/.bas-credit-trial/state.sh && echo $B
```

```bash
retry python3 scan.py credit-leave --agent-id $AGENT_ID > ~/.bas-credit-trial/leave.json
jq . ~/.bas-credit-trial/leave.json
```

Check the leave transaction: `to` is `$POOL`, `data` is `0x67dfd4c9` followed by
`$AGENT_ID`, and `gas` is at least 600000. Send it:

```bash
H=$(~/.bas-credit-trial/send.sh ~/.bas-credit-trial/leave.json '.transaction') && echo "export LEAVE_TX=$H" >> ~/.bas-credit-trial/state.sh && echo $H
```

Right after the leave, `credit-check` can still show the line for a few seconds. Check it
every 15 seconds until `line` is `null` before you report the line closed.

The scheduled job returns the bond on its own, once the line is closed and the bond has
been held for 1 hour since the deposit.

```bash
retry cast call $BOND "unusedReleaseAt(uint256)(uint256)" $AGENT_ID     # earliest return time (Unix seconds)
retry cast call $BOND "isBonded(uint256)(bool)" $AGENT_ID                # false once it's back
retry cast call $ASSET "balanceOf(address)(uint256)" $TRIAL_ADDR         # 5 U higher once it's back
```

`credit-check` shows the same through `bond`: `status` is `active` with
`releasable_after` while the bond is held, and `released` with `closed_at` and `close_tx`
(the return transaction) once it is back:

```bash
retry python3 scan.py credit-check --agent-id $AGENT_ID | jq '.bond'
```

Check every 5 minutes until `bond.status` is `released` (or `isBonded` is `false`). The
scheduled job returns the bond on its first run after both of these: the leave, and the
earliest return time. That is within about 35 minutes of whichever comes later. Report
the return as `$EXPLORER/tx/<close_tx>`, and confirm it with the 5 U balance increase. If
the backend doesn't send `bond` (an older backend), `$EXPLORER/address/$TRIAL_ADDR#tokentxns`
lists the 5 U transfer from `$BOND` to the wallet, and its transaction is the return.

Report: the line is closed and the bond is back, with the leave and return transactions.

After leaving, `raise_progress` is `null`, because it only shows while a treasury line
below 25 U is open. The agent's record stays on chain: its repayments, including those
that count toward a raise, and the time it first got a line. If the same owner applies
again for this agent in the same budget period (7 days) the line was opened in (in this
trial it almost always is), `credit-eligibility` answers `LINE_OPENED_THIS_EPOCH` with
`retry_at`, the next period's start. Once a line goes through, the owner's own earlier
qualifying repayments still count toward the raise. On
the testnet the new line goes through the bond channel again, with a new 5 U bond. On
mainnet, the same owner, if never frozen and passing the no-bond checks, gets a
`returning` line with no bond. It is 25 U at once if the agent's last line was 25 U and was
never lowered, with a clean record; otherwise it is 5 U.

## 8. Final report

Give the owner, in their language, using the SKILL.md wording table:

- The trial wallet, the agent id, and roughly how long the run took.
- A table of steps. Each row has the step, the result and its transaction links.
- The final `credit-check`. It shows the repayment record: draws repaid, how many were on
  time and how many count toward the record. It also shows that the line is closed.
- Where to see it on the web:
  - `$WEB/agents/<agent_uid>#bas-credit` (`agent_uid` comes from `credit-check`)
  - `$WEB/commerce/addresses/$TRIAL_ADDR#credit`
  - `$WEB/credit`

  On the agent page, the "BAS Credit" block is at the top of the "Credit" tab: a band
  with the line, the next repayment and the repay-by time (once the line is closed: draws
  repaid on time, qualifying repayments and total repaid), then the open draws, the path
  to 25 U and the deposit. "Draw history" and "Contracts and transactions" in its footer
  open each draw and contract with its transactions. The health rating below it (`NR`
  for a new agent, which is normal) covers reputation and commerce, not BAS Credit. On
  the address page, the "BAS Credit" tab lists the wallet's agents one row each, under a
  band with the amount owed and the repay-by time; `$WEB/credit` has the network totals,
  this period's budgets and recent activity, where the trial's own transactions show up.
  Check the pages in a browser, not with `curl`: they are rendered in the browser, and
  the raw HTML contains a "404" template either way. The credit sections fill in a second or two after the
  page: before reading one, wait until it shows the record, or says there is none. If
  `$WEB/credit` itself answers HTTP 404, the credit pages aren't switched on in this
  environment. Say so, and point to the API results above as
  the record.
- Anything that didn't go as this page says, with the `reason` and `next_step` the
  backend returned.

## If something goes wrong

- A rejection carries `reason` and `next_step`. Look them up in SKILL.md §7.
- Right after a transaction, the backend can lag by a few seconds to a few minutes. Wait
  and ask again before concluding anything.
- Every call fails while other tools reach the internet: this terminal may need a proxy
  (§0's connection check).
- A dropped connection: wrap read-only commands in `retry`. For a transaction, run the
  same `send.sh` command again. It never signs a second one while the first is
  unconfirmed.
- If `cast` reports `gas tip cap 1`, `env.sh` wasn't loaded. Load it and retry.
- If the trial wallet runs out of test BNB, ask the owner as in §1.
- `OWNER_LIFETIME_LIMIT`: this wallet has already held lines for 3 agents. Set it aside
  and create a new one (§1).
- If you lose track, the state is in `~/.bas-credit-trial/`. `credit-check` and
  `credit-loans --agent-id $AGENT_ID` show where the run stands. Repay any active draw
  before you do anything else.

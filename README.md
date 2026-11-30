# Aegis Vault — AI proposes, the contract disposes

**HSK Chain Horizon Hackathon (Seoul) — Track 1: AI Agent Trading.**
Solo entry. Submission deadline: **2026-12-03 12:00 CST**. Demo Day: **2026-12-05 11:00–19:30 KST** in Seoul (presentations 14:00–17:00 KST; online presentation allowed for participants based outside Korea; pitch schedule announced Dec 4; winners announced Dec 6).
Repository: https://github.com/acevavu191-afk/aegis-vault
Demo video (Unlisted): https://www.youtube.com/watch?v=CYIjICELgMU
Mainnet vault (chain 177): `0x0d1846ABF005363f1A826aA4180cb8a74eB34F84` ([Blockscout](https://hsk.blockscout.com/address/0x0d1846ABF005363f1A826aA4180cb8a74eB34F84)) — deployed 2026-12-01, unfunded.

An AI trading agent that can only *propose* trades. Every limit is enforced
on-chain by the vault contract: single-trade cap, daily cap, drawdown freeze,
slippage, token/pool allowlists, pause. The agent (DeepSeek) writes a reason
for every decision; the reason is hashed into an append-only journal **and**
emitted in the on-chain `TradeExecuted` event, so anyone can verify that the
reason the AI wrote is the reason the vault executed.

**No profit claims.** A naive spread bot on HSK mainnet lost $39.33 in 30 days
(per Avow's own write-up); round-trip pool fees are ~0.60%. The pitch is
provable risk control, not returns.

## How it works

```
Gate.io fair price (public API, no key)
        │
        ▼
┌──────────────┐   spot + 5-min TWAP    ┌──────────────────┐
│ HSKSwap pool │ ──────────────────────▶ │  Agent (30s loop)│
│ (slot0)      │                          │  1. guards (pre) │
└──────────────┘                          │  2. DeepSeek      │
        ▲                                 │  3. guards (veto)│
        │ swap                            └──────┬───────────┘
        │                                        │ vault.trade()
┌───────┴────────┐                               ▼
│  AegisVault    │ ◀─────────────────────────────┘
│  (Ownable,     │
│   Pausable,    │   TradeExecuted(tokenIn, tokenOut,
│   Reentrancy   │   amountIn, amountOut, reasonHash, ts)
│   Guard)       │
└────────────────┘
        │
        ▼
hash-chained JSONL journal (reasonHash = keccak256(reason))
```

One loop round (§3.3 of the spec):

1. Read pool `slot0` spot + 5-min TWAP (`observe([300, 0])`; fresh pools
   revert `OLD` until 5 minutes of observations exist → fall back to spot,
   logged as `twap_unavailable_yet`).
2. Fetch the Gate.io public fair price (BTC/USDT `last`, no key).
3. Seatbelt: pool-vs-fair deviation > 3% → skip.
4. Deterministic guards first (vault state, TWAP sanity, signal threshold
   0.8%). Fail → skip, **no LLM call**.
5. Guards pass → ask DeepSeek (one JSON object: `action`, `side`,
   `amountUsdt`, `reason`; temperature 0.2, max_tokens 300).
6. LLM decision → guards re-run with final veto (single-trade cap, daily
   cap, slippage, drawdown, seatbelt). Any failure → skip.
7. Execute `vault.trade()`; verify the receipt's `TradeExecuted` event
   `reasonHash` equals the journal's `keccak256(reason)`; append to the
   hash-chained journal.

If DeepSeek is unavailable, the agent logs `llm_unavailable` and skips the
trade — guards + journal keep working (degraded mode).

## Contracts

`src/AegisVault.sol` (Solidity ^0.8.24, OpenZeppelin 5.7.0: Ownable,
Pausable, ReentrancyGuard, SafeERC20).

| Limit | Default | Meaning |
|---|---|---|
| `maxTradeBps` | 1000 (10%) | One trade ≤ 10% of current vault value |
| `dailyCap` | 10,000 USDT | Daily traded volume (raw USDT) |
| `maxDrawdownBps` | 500 (5%) | Value < 95% of peak → freeze |
| slippage | 100 bps (1%) | `minAmountOut` enforced on-chain |

- Only the `agent` address may call `trade()`; the owner **cannot** trade.
- The owner can only withdraw USDT to the immutable `withdrawAddress`,
  change caps/agent/allowlists, pause, unfreeze.
- `trade()` is **two-way** (USDT→WBTC and WBTC→USDT) — a trading agent
  needs a sell leg. Buy and sell both enforce the same caps.
- Drawdown semantics: a pre-trade breach reverts without persisting `frozen`;
  a post-trade breach sets `frozen = true`; unfreezing alone does not help
  while value is still below the threshold.
- `src/interfaces/IHSKSwapRouter.sol`: SwapRouter02's `ExactInputSingle`
  takes **7 fields, no `deadline`**. Including `deadline` shifts the ABI
  encoding and reverts with no subcalls (~225 gas). QuoterV2's
  `quoteExactInputSingle` takes **one struct** `(tokenIn, tokenOut, amountIn,
  fee, sqrtPriceLimitX96)` — amountIn before fee.

### Verified HSKSwap addresses (testnet, chain 133)

From `@hskswap/sdk-core`, confirmed on-chain via `eth_getCode`:

| Contract | Address |
|---|---|
| Factory | `0x2dC2c21D1049F786C535bF9d45F999dB5474f3A0` |
| SwapRouter02 | `0xa6914E66690c6794244B5f66a09eAEbf66254237` |
| QuoterV2 | `0x73820d9eE5Bf1BfcD429580320FC7A374E8fa1cC` |
| NonfungiblePositionManager | `0x73dEc6bfa6751509b08480bd97f54b874E3b20e8` |
| WHSK | `0xCA8aAceEC5Db1e91B9Ed3a344bA026c4a2B3ebF6` |

Mainnet (chain 177): Router02 `0x2c16f75b95Cf1390c328aB70e2CEE7f4b80bD8F3`,
Factory `0x972cA9D1662F5e029cD18327D29026532E84c742`, QuoterV2
`0x603f70466fDdbE3F238220B9a74FFF419a2BbFDD`, NPM
`0xDF0A9b833Db0E4CeEa103A4408f3B68e7FC0cad5`, WHSK
`0xB210D2120d57b758EE163cFfb43e73728c471Cf1`, USDT (6dp)
`0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029`, WBTC (8dp)
`0x6119CA49a79f5825C8B345F8d7aC36B272565b14`, USDT/WBTC 0.3% pool
`0xd9EA2cE468957Ba49cCC38C4758Ed6ecD561449A` — all verified on mainnet,
see §4.

## Repository layout

```
aegis-vault/
├── src/AegisVault.sol                  vault contract
├── src/MockERC20.sol                   mintable mock tokens (tests/testnet)
├── src/interfaces/IHSKSwapRouter.sol   router + minimal pool/factory
├── test/AegisVault.t.sol               17 forge tests (mocks for pool/router)
├── script/Deploy.s.sol                 testnet deploy: mocks + pool + vault
├── agent/
│   ├── main.py                         30s loop (--rounds N, --dry-run)
│   ├── guards.py                       pure guard functions (unit-tested)
│   ├── journal.py                      hash-chained JSONL + verify_chain()
│   ├── llm.py                          DeepSeek: API key OR local CLI
│   ├── dashboard.py                    FastAPI dashboard + chat
│   ├── static/index.html               dashboard page
│   ├── test_guards.py  test_journal.py
├── demo/demo-script.md                 2-min demo video shot list
├── notes/BUILDING_BLOCKS_TESTED.md     what was actually run, with evidence
├── notes/WHAT_WE_LEARNED.md            real findings (incl. the traps)
├── .env.example  requirements.txt  foundry.toml
```

## Quickstart

### Prerequisites

- [Foundry](https://book.getfoundry.sh/getting-started/installation)
  (`forge`, `cast`, `anvil`)
- Python 3.12, `pip install -r requirements.txt` (or use the included venv)

### 1. Contracts — test

```bash
# lib/ is not vendored in the repo; install the pinned deps first
# (versions match foundry.lock: forge-std v1.17.0, OZ v5.7.0)
forge install --no-git foundry-rs/forge-std@v1.17.0 OpenZeppelin/openzeppelin-contracts@v5.7.0
forge test            # 17/17 pass
```

### 2. Deploy to a local fork of HSK testnet

```bash
anvil --fork-url https://testnet.hsk.xyz --fork-block-number <decimal> --port 8545
PRIVATE_KEY=<anvil-account-0-key> \
ROUTER=0xa6914E66690c6794244B5f66a09eAEbf66254237 \
FACTORY=0x2dC2c21D1049F786C535bF9d45F999dB5474f3A0 \
NPM=0x73dEc6bfa6751509b08480bd97f54b874E3b20e8 \
BTC_PRICE=<live Gate.io BTC price, integer USD> \
FUND_AMOUNT=10000000000 \
DEPLOYMENTS_FILE=deployments-fork.json \
forge script script/Deploy.s.sol --rpc-url http://127.0.0.1:8545 --broadcast
```

This deploys mUSDT (6dp) + mWBTC (8dp), creates a full-range pool seeded at
`BTC_PRICE`, and funds the vault with 10,000 mUSDT. Addresses land in
`deployments-fork.json`. (Anvil account 0 key:
`0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80` —
note it ends `...f2ff80`.)

### 3. Deploy to real HSK testnet (needs 1 testnet HSK)

```bash
# 1. Claim 1 HSK for your deployer at https://faucet.hsk.xyz
#    (requires solving a reCAPTCHA once — cannot be automated).
# 2. Put the fresh testnet-only key in .env (never commit it).
# 3. Same forge script command with --rpc-url https://testnet.hsk.xyz
#    and DEPLOYMENTS_FILE=deployments-testnet.json
```

Done 2026-11-29 (chain 133): faucet claim tx
`0xea3442a14d1c7da414cb35a9fac2395b3b8fd2c19c3ecbe0ac5a790ef3554f1e`
(1 HSK to deployer `0xD038AA62458AE2B28302e3B13c72316f86A2152d`).
Deployed vault `0xe5A79D765245d9569e7e7CdF53a7A8aA8e0c5077`, pool
`0x3c5639a6Ff17b074b9375773000Dbe6c2f8993d7`, mUSDT
`0xac920Ac15DE7883bB125A18D84BaEDEB13c1A148`, mWBTC
`0x55ca9e556756524BAE586951Bb53ae2Ee49c870B`, funded 10,000 mUSDT
(`deployments-testnet.json`). Deploy cost ~0.024 HSK.
A scripted deployer swap (0.05 mWBTC → mUSDT, tx
`0x9e81334ce0b531ab5a7d556984a21d0f8731faec3316e6c6c17a0769a3a7c597`)
moved the pool to −199 bps vs Gate.io fair so the agent had a real
signal; the agent then ran `--rounds 3` live on testnet: two buys
executed (`0xe71e73c90c4b322f7f6b9176ab7cecfa1fcf357b12d23b7747ca17c075773cf1`
block 36377629, `0x5d735782d4b254394d23dfe01097f0505546c7952f5b0d72d5cf55469ade0765`
block 36377651, amountOut equal to the quoter quote to the wei), third
round guard-skipped at 75 bps. Journal
`journal/aegis-journal-testnet.jsonl` verifies clean (5 entries).

Second live run (video takes, same vault): another scripted deployer
swap (0.04 mWBTC → mUSDT, tx
`0xa8230faaf176427e03a0025d187c92a23f67ad3dc09d466428441e9209b333b4`,
block 36378394) pushed the pool to −216 bps; the agent then ran
`--rounds 3` live and all three rounds executed:
`0x617bb9c03bea51805f4917d922ad8063871362ae8c9a37b7432fd79c9167d83d`
(block 36378405, buy 997.35 USDT, out 1,723,892),
`0xec75001cacee0989dbff2e46726b9034cb84930d2c26f653dddcbb00c277d4d2`
(block 36378428, buy 998.63 USDT, out 1,714,610),
`0x56e193789abbe227da696a29ee70b6bc029ac2521da2df0c01557274103237bf`
(block 36378450, buy 1,000.62 USDT, out 1,706,607) — each amountOut
equal to its quoter quote, each on-chain `TradeExecuted` reasonHash
byte-identical to the journal entry. Journal now 9 entries,
`verify_chain` passes. Vault after the second run: value 10,033.15
USDT, dailySpent 4,996.46/10,000, not frozen. Note: TWAP reads
reverted during these live rounds, so decisions used spot price +
Gate.io fair (the demo narration claims only that). A guard-revert
demo was also recorded: an agent `trade()` of 2,000 USDT reverted at
gas estimation with `AegisVault: exceeds single-trade cap` (no
on-chain failed tx).

### 4. Deploy to HSK mainnet (done 2026-12-01)

Done 2026-12-01 (chain 177) from the user's own PC — never from this sandbox.
The execution machine had no Foundry (`foundry.paradigm.xyz` throttled to
~15 KB/s), so it deployed with solc-js 0.8.26 + ethers: compiled
`src/AegisVault.sol` with OpenZeppelin 5.7.0 (same as `foundry.lock`),
optimizer on / runs 200 / `viaIR: true`, `evmVersion: shanghai`, executing
the exact same three steps as `Deploy.s.sol` in `DEPLOY_MOCKS=false` mode:
`new AegisVault(...)` → `setTokenAllowed(WBTC, true)` →
`setPoolAllowed(POOL, true)`, `FUND_AMOUNT=0`.

- Vault: `0x0d1846ABF005363f1A826aA4180cb8a74eB34F84`
  ([Blockscout](https://hsk.blockscout.com/address/0x0d1846ABF005363f1A826aA4180cb8a74eB34F84))
- Deploy tx `0x962130ad1e81107ebfc28806b9f42a48f85e2e2190a3507143c21b6b1e8cb14f`
  (block 30853829, gas 1,828,517, paid 0.917628883111221699 HSK per Blockscout —
  baseFee was ~500 gwei, not the ~5 gwei the runbook assumed, so the ~0.024 HSK
  estimate was ~38x low)
- `setTokenAllowed` tx `0x89ac0167c198295efc7341282dcd952ccfa8895e11aa05ed51902f4dfa84fa12`
  (block 30853831); `setPoolAllowed` tx `0x1b5b7a7d2e09d6fc5bb371e3321cd37b114896f12208e43846bcfbdfa2fd3c3e`
  (block 30853835)
- Caps as deployed: single-trade 10% (`maxTradeBps` 1000), daily cap
  **1,000 USDT** (`dailyCap` 1000000000, tightened for the first mainnet run),
  drawdown freeze 5% (`maxDrawdownBps` 500). Agent / withdraw / owner are all
  the deployer `0x897c38D32BEA93fFB7E2Ca86B1aa673a04eA1E23`.
- **Unfunded**: USDT balance 0, `currentValue()` 0, `frozen` false. Funding is
  a separate decision — Gate.io has no HSK Chain network for USDT withdrawals,
  so USDT cannot be moved on-chain that way.
- Post-deploy state verified twice: once from the execution machine (14 checks)
  and once from the Muse sandbox via direct RPC reads (receipts, code length
  7,449 bytes, every getter, `factory.getPool` returns the allowlisted pool).
- Agent dry-run on mainnet (2026-12-01, `--rounds 3 --dry-run`, read-only, no
  key): connected chainId 177, read vault state (value 0, frozen false), pool
  spot ~$59,124 with 5-min TWAP available, Gate.io fair price, and logged 3
  hash-chained journal entries — all three skipped by the guard
  (`signal_too_small`, deviation only 20–30 bps vs the 80 bps threshold), so
  no trade was attempted and the LLM was not asked. The LLM decision path was
  exercised on testnet (two live rounds); on mainnet the guards held first.
  Journal kept locally (`journal/aegis-journal-mainnet.jsonl`, gitignored).
- Addresses in `deployments-mainnet.json`.

### 5. Run the agent

```bash
cp .env.example .env   # fill VAULT/POOL/USDT/WBTC/ROUTER/QUOTER + AGENT_PRIVATE_KEY
source .venv/bin/activate   # or pip install -r requirements.txt

# read-only rehearsal: no transactions, decisions still journaled
python -m agent.main --rounds 3 --dry-run

# live loop (3 rounds then exit; omit --rounds to run forever)
python -m agent.main --rounds 3
```

DeepSeek, two ways (both documented, neither writes a key anywhere):

- **(a) API key:** set `DEEPSEEK_API_KEY` in `.env` (model `deepseek-chat`,
  temperature 0.2, max_tokens 300).
- **(b) Local CLI:** set `DEEPSEEK_CLI` to a CLI that speaks
  `chat --model deepseek-chat --prompt ... --system ... --temperature 0.2
  --max-tokens 300` and prints the reply + `---usage---` + usage JSON.
  Default: the `custom.deepseek` connector helper
  (`~/workspace/custom-connectors/custom.deepseek/bin/deepseek.py`).

Without either, the agent runs in degraded mode (`llm_unavailable` → skip).

### 6. Dashboard

```bash
python -m agent.dashboard   # http://127.0.0.1:8000 (DASHBOARD_PORT)
```

- `GET /api/status` — position, value, limits, frozen state, spot/fair, last
  decision.
- `GET /api/journal?limit=50` — newest-first journal entries.
- `POST /api/chat {"question": "..."}` — answers position/decision questions
  from local state (DeepSeek optional, for phrasing only). **Limit changes
  are never applied from chat** — the reply contains only a preview
  (`applied: false`) and the note that the owner must sign
  `vault.setCaps(...)` with their wallet.

## Verified results (2026-11-29)

### Contracts — `forge test`: 17/17 pass

Buy/sell within caps, single-trade cap rejection, daily cap + 25h warp
reset, drawdown block + post-trade freeze, slippage rejection, non-agent and
owner-cannot-trade, pause, allowlists, zero amount, withdraw only to the
fixed address, value math in both token orientations.

### Agent unit tests — `pytest`: 17 passed

10 guards + 7 journal (incl. tamper-middle, tamper-last, delete-entry —
all fail `verify_chain()` as required).

### Fork end-to-end (first fork, block 36200448 — process ended, state lost)

- **BUY** `0x63b551781bb5718ebab5b8a71461744014d45fc1c34cfd2d51b241218c7f467d`
  (block 36200457): 1,000 USDT → 1,693,244 raw WBTC. `TradeExecuted`
  reasonHash verified equal to
  `keccak256("fork e2e buy 1: spot 58686 below Gate.io fair, guard pass")`.
- **SELL** `0x3abcd22a1fda9edb6cbeb1ce505d3f30a66beebb1dfcbb647fa61b71cadd2a65`
  (block 36200458): 845,342 raw WBTC → 499,940,047 raw USDT.
- **Blocked:** a 2,000 USDT buy reverted with exactly
  `AegisVault: exceeds single-trade cap`.

### Live LLM run (second fork, block 36300187 — current)

Fresh deployment (vault `0x50cf1849e32E6A17bBFF6B1Aa8b1F7B479Ad6C12`, pool
`0x6DE1AE87C8a335e977910d8e245Bb616F25d837B`, mUSDT
`0xA5c9020ea95324a05B48491FB3e61Ba111E5dd95`, mWBTC
`0x093D305366218D6d09bA10448922F10814b031dd`, funded 10,000 mUSDT).
A scripted deployer swap pushed the pool to **−199 bps vs Gate.io fair**
(documented market move, tx
`0xd1f6e7cfc20cb4d8eb2891cc62fd023ad820f8a10a318521ba585668f2c16ba8`),
then the agent ran `--rounds 3` with the real DeepSeek API:

| Round | Spot / fair | Dev | Result |
|---|---|---|---|
| 1 | 57,693.19 / 58,873.50 | −200 bps | LLM buy 998.65 USDT → tx `0x9dbe1e535a93f47bf2478dd84c21b5b8e895f7d263cc028132d9dc7384dd2355` (block 36300195), amountOut 1,720,003 = quoter quote exactly |
| 2 | 58,080.85 / 58,880.30 | −136 bps | LLM buy 998.88 USDT → tx `0x80b143baaa906d2144d530ceb2ff1345bcce4886d15a660705d2be291159d55e` (block 36300196), amountOut 1,708,936 = quoter quote exactly |
| 3 | 58,469.90 / 58,877.50 | −69 bps | Guard skip: `signal_too_small_dev_69bps` (below the 80 bps threshold — the agent's own buys had traded the deviation down; no LLM call made) |

Journal `journal/aegis-journal-fork-live.jsonl`: **chain ok, 3 entries
verified**. Both executed trades' on-chain `TradeExecuted` `reasonHash`
values are byte-identical to `keccak256` of the journal reasons:
`0xb400f5369529ca6c5efbe0300ea22e78659e9e89b3fec9cc884cce2e659c140a`
(round 1) and
`0x840008c6959094e9400c2e6d1916dd3c9d5bf64e1838a9ff00099347e6342e04`
(round 2). Final vault state: value 9,998.22 USDT, dailySpent
2,497.53/10,000, frozen false.

A pre-run smoke buy also verified the fresh deployment:
tx `0x8b55b5fa9034224400925b77ab37922773358c0a5b56e802a083da1767232d7a`
(500 USDT → 844,601 raw WBTC delivered; see the note below).

### Dashboard smoke test (against the live-run state)

`/api/status` returns live position (value 9,998.22, 7,502.47 USDT +
0.0427354 WBTC, dailySpent 2,497.53/10,000, spot 58,469.90, fair 58,876.1);
chat "why was the last trade skipped?" answered from local state; chat
"change the daily cap to 5000" returned `applied: false` + preview only.

### DeepSeek usage (balance: 1.19 CNY topped-up)

- 3 real calls total: 1 direct verification (224 tokens: 185 prompt + 39
  completion) + 2 live-run decisions (same prompt shape, ~200–250 tokens
  each). Loop testing ran in guard-only degraded mode with a fake CLI stub
  (0 real calls). Balance after: still **1.19 CNY** (spend below the
  0.01 CNY display resolution — a fraction of a fen per call).

## Known limitations / honest notes

- **Real testnet deploy is done (2026-11-29).** The faucet
  (`faucet.hashkeychain.net`) needs a solved reCAPTCHA v2 token: 1 HSK per
  claim, once per 24h. The claim was completed for the deployer
  (tx `0xea3442a14d1c7da414cb35a9fac2395b3b8fd2c19c3ecbe0ac5a790ef3554f1e`)
  and the vault + pool were deployed and traded on real testnet (see §3).
- **TWAP needs 5 minutes.** A fresh pool's `observe([300, 0])` reverts
  (`OLD`) until 5 minutes of observations exist. The agent falls back to
  spot and logs it.
- **First-swap dust (open micro-discrepancy, $0.45).** On the fresh fork
  deployment, the manual smoke buy's `TradeExecuted` event claimed
  amountOut 845,369 raw WBTC but the pool's WBTC `Transfer` to the vault
  delivered 844,601 (768 raw, ~$0.45, 0.09%). The two agent trades matched
  to the wei (1,720,003 and 1,708,936, event = delivered). Hypothesis:
  HSKSwap pool/router rounding on the first swap of a fresh pool (which
  also writes the first observation checkpoint). Unverified; does not affect
  the agent's journal↔chain proof. Vault balances reconcile exactly with
  the `Transfer` events.
- **`eth_estimateGas` undershoots on the Anvil fork.** An agent tx with the
  bare estimate (limit 257,568) ran out of gas in the post-trade valuation;
  the identical call with a 400,000 limit used 236,561 gas. The agent sends
  `int(estimate * 1.25)`.
- **web3 7.x header gotcha.** Passing custom `headers` drops web3's default
  `Content-Type` → HSK RPC answers 415. The agent sets both explicitly.
  The `MismatchedABI` warnings web3 prints while discarding non-
  `TradeExecuted` logs in `process_receipt` are cosmetic.
- **Anvil fork state is memory-only.** If the Anvil process dies, the
  deployment is gone and must be redeployed (the deploy script is
  deterministic — same deployer nonce sequence reproduces the same
  addresses on a fresh fork).
- **Mainnet deploy done 2026-12-01 from the user's own PC (see §4).**
  The sandbox never held the mainnet key. Gas was bought on Gate.io by the
  user (12 HSK, 2026-11-29); the vault itself is unfunded, so no trading
  funds were put at risk.

## Demo

`demo/demo-script.md` — 2-minute shot list (problem → contract → agent
loop → on-chain proof → guard firing), English narration with Chinese
translation. The user records it from a live run; no screen recorder exists
in the build sandbox.

## Acceptance checklist (brief §10)

| Item | Status | Evidence |
|---|---|---|
| Single-trade cap enforced | ✅ pass | forge test + live: LLM asked 998.65, clamped to 998.649 by the 10% cap |
| Daily cap enforced | ✅ pass | forge test (incl. 25h reset) + live dailySpent 2,497.53/10,000 |
| Drawdown freeze | ✅ pass | forge test (pre-trade revert + post-trade freeze); live frozen=false |
| Slippage (1%) | ✅ pass | forge test + live minAmountOut = quoter quote × 0.99, both fills exact |
| Non-agent / owner cannot trade | ✅ pass | forge test |
| Pause | ✅ pass | forge test |
| LLM decision + written reason | ✅ pass | live run rounds 1–2, real DeepSeek, reasons in journal + on chain |
| reasonHash journal ↔ chain | ✅ pass | both live trades byte-identical (see table above) |
| Guard-only degraded mode | ✅ pass | dry-run + `llm_unavailable` rounds, nonce unchanged, no tx sent |
| Dashboard + chat (no limit changes) | ✅ pass | smoke test above |
| Real testnet deploy + trade | ✅ done | vault 0xe5A79D76… + 2 live trades on chain 133, journal verified |
| Demo video | ✅ done | [YouTube (Unlisted)](https://www.youtube.com/watch?v=CYIjICELgMU), 119s, 1080p, uploaded Nov 29 |
| Mainnet deploy | ✅ done | vault 0x0d1846ABF005363f1A826aA4180cb8a74eB34F84 on chain 177, deploy tx 0x962130ad1e81107ebfc28806b9f42a48f85e2e2190a3507143c21b6b1e8cb14f, unfunded, 14 state checks pass (verified twice: execution machine + sandbox RPC) |
| Mainnet agent dry-run | ✅ done | 3 rounds 2026-12-01, read-only, no key; vault/pool/Gate reads + guards + hash-chained journal, all 3 skipped (deviation 20–30 bps < 80 bps threshold), no trade attempted |
| DoraHacks submission | ✅ submitted | Active build (https://dorahacks.io/build/52525); mainnet vault address added to the BUIDL 2026-12-01, verified on the public page |

## License / originality

All code is original, written for this entry. No code was copied from
Horizon Trader, Flow, or Avow (read-only references only). HSKSwap
addresses come from the public `@hskswap/sdk-core` package.

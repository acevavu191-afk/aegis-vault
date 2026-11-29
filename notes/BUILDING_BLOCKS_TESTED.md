# Building Blocks Tested — Aegis Vault

Every block below was actually run on 2026-11-29. "Tested" means a real call,
a real transaction, or a real test run — not a docs read. Evidence paths are
given so a stranger can re-check.

## 1. HSK Chain RPC (testnet + mainnet)

- **What:** `eth_chainId` / `eth_blockNumber` against
  `https://testnet.hsk.xyz` and `https://mainnet.hsk.xyz` via curl and web3.py.
- **Result:** testnet chainId `0x85` (133), mainnet `0xb1` (177). Both
  reachable from this sandbox.
- **Gotcha:** urllib default UA → HTTP 403; web3 custom headers drop
  `Content-Type` → HTTP 415. Fixed with explicit browser UA + Content-Type.

## 2. HSKSwap testnet contracts (on-chain code check)

- **What:** `eth_getCode` for every HSKSwap testnet address taken from the
  `@hskswap/sdk-core` npm source.
- **Result:** all have code. Factory `0x2dC2c21D1049F786C535bF9d45F999dB5474f3A0`,
  SwapRouter02 `0xa6914E66690c6794244B5f66a09eAEbf66254237`,
  QuoterV2 `0x73820d9eE5Bf1BfcD429580320FC7A374E8fa1cC`,
  NonfungiblePositionManager `0x73dEc6bfa6751509b08480bd97f54b874E3b20e8`,
  WHSK `0xCA8aAceEC5Db1e91B9Ed3a344bA026c4a2B3ebF6`.
- **Mainnet addresses** (brief §4, same source): Router02
  `0x2c16f75b95Cf1390c328aB70e2CEE7f4b80bD8F3`, Factory
  `0x972cA9D1662F5e029cD18327D29026532E84c742`, QuoterV2
  `0x603f70466fDdbE3F238220B9a74FFF419a2BbFDD`, NPM
  `0xDF0A9b833Db0E4CeEa103A4408f3B68e7FC0cad5`, WHSK
  `0xB210D2120d57b758EE163cFfb43e73728c471Cf1`.

## 3. Gate.io public fair price

- **What:** `GET /api/v4/spot/tickers?currency_pair=BTC_USDT`, no key.
- **Result:** returns `last` reliably. BTC was ~59,304 → 59,281 → 58,686
  across the session. Used as the agent's fair price and seatbelt reference.

## 4. Foundry contract suite — 17/17 tests pass

- **What:** `forge test` on `test/AegisVault.t.sol` (Foundry 1.10.1,
  OpenZeppelin 5.7.0, forge-std 1.17.0).
- **Result:** 17/17 pass. Covers: buy/sell within caps, single-trade cap
  rejection, daily cap + 25h warp reset, drawdown block + post-trade freeze,
  slippage rejection, non-agent and owner-cannot-trade, pause, allowlists,
  zero amount, withdraw only to the fixed address, value math in both token
  orientations.
- **Evidence:** `forge test` output (see README §Acceptance).

## 5. Anvil fork end-to-end with the REAL HSKSwap router (first fork)

> **Status note (2026-11-29 evening):** the first Anvil process ended and
> its in-memory state is gone. The evidence below was real and verified at
> the time (tx hashes + reasonHash matches were checked live), but the
> deployment no longer exists. The **current** verified run is §6 (second
> fork, block 36300187), which re-proved everything end-to-end.

- **What:** Anvil fork of HSK testnet at block 36200448; deploy script created
  mUSDT (6dp) + mWBTC (8dp), a full-range pool seeded at the live Gate.io BTC
  price, and a vault funded with 10,000 mUSDT.
- **Deployment** (`deployments-fork.json` at the time): vault
  `0xD69BC314bdaa329EB18F36E4897D96A3A48C3eeF`, pool
  `0x8E06008e7b7E0dd2cDb906BA1622B5685F5546b4`, mUSDT
  `0xF62eEc897fa5ef36a957702AA4a45B58fE8Fe312`, mWBTC
  `0x364C7188028348566E38D762f6095741c49f492B`.
- **BUY tx** `0x63b551781bb5718ebab5b8a71461744014d45fc1c34cfd2d51b241218c7f467d`
  (block 36200457, status 1, gas 236,573): 1,000 USDT → 1,693,244 raw WBTC.
  `TradeExecuted` reasonHash
  `0xfff4d63b68d0f79202ba75951f7ca1f3494bce2bf3af892b1c069b5dc139d99b`
  verified equal to `keccak256("fork e2e buy 1: spot 58686 below Gate.io fair,
  guard pass")` — the journal↔chain proof works.
- **SELL tx** `0x3abcd22a1fda9edb6cbeb1ce505d3f30a66beebb1dfcbb647fa61b71cadd2a65`
  (block 36200458, status 1): sold 845,342 raw WBTC → 499,940,047 raw USDT.
  reasonHash
  `0xedd5ee03abe449e4731f02ecab32a4ca5c794b813980a64976873ab864d5e592`
  matches `keccak256("fork e2e sell 1: rebalance half WBTC back to USDT, test
  sell leg")`.
- **Blocked trade:** a 2,000 USDT buy reverted with exactly
  `AegisVault: exceeds single-trade cap` — on-chain rejection evidence.
- Post-run vault state: value ≈ 9,995.65 USDT, dailySpent ≈ 1,499.94 USDT,
  frozen = false.

## 5b. Anvil fork end-to-end, LIVE LLM RUN (second fork — current)

- **What:** the first Anvil process died, so a fresh fork was started at
  testnet block 36300187 and the deploy script re-run (deterministic:
  same deployer nonce sequence reproduced the same vault/pool addresses
  as the stale first deployment — but with the current fixed bytecode,
  proven by the smoke buy below).
- **Deployment** (`deployments-fork.json` now): vault
  `0x50cf1849e32E6A17bBFF6B1Aa8b1F7B479Ad6C12`, pool
  `0x6DE1AE87C8a335e977910d8e245Bb616F25d837B`, mUSDT
  `0xA5c9020ea95324a05B48491FB3e61Ba111E5dd95`, mWBTC
  `0x093D305366218D6d09bA10448922F10814b031dd`, funded 10,000 mUSDT,
  seeded at Gate.io BTC 58,924.
- **Smoke buy** `0x8b55b5fa9034224400925b77ab37922773358c0a5b56e802a083da1767232d7a`
  (block 36300191, status 1, gas 236,549): 500 USDT → TradeExecuted
  amountOut 845,369, reasonHash
  `0x043a9680dd8ccd540acc72a50a4d51cb010cbfa13ead9221cb0b65d9f6fb1a09`
  = `keccak256("fork2 smoke buy 500: verify fresh deployment trade() works")`.
  (Delivery note: the pool's WBTC `Transfer` to the vault was 844,601, not
  845,369 — a 768-raw / ~$0.45 first-swap dust discrepancy; see §10.)
- **Scripted market move** (documented, fork-only): the deployer sold
  0.0627 WBTC into the pool, tx
  `0xd1f6e7cfc20cb4d8eb2891cc62fd023ad820f8a10a318521ba585668f2c16ba8`
  (block 36300194), pushing spot from 59,119.99 (+43bps vs fair) to
  57,693.19 (−199bps vs fair 58,866.30) — a real signal for the agent.
- **Live agent run** (`python -m agent.main --rounds 3`, real DeepSeek API,
  `POLL_SECONDS=5`, journal `journal/aegis-journal-fork-live.jsonl`):
  - Round 1: spot 57,693.19 / fair 58,873.50, dev −200bps → guards pass →
    DeepSeek `buy 998.65 USDT` ("Spot 200bps below fair, exceeds 80bps
    threshold; buy reverts toward fair.") → final veto pass → **executed
    tx `0x9dbe1e535a93f47bf2478dd84c21b5b8e895f7d263cc028132d9dc7384dd2355`
    (block 36300195), amountOut 1,720,003 = quoter quote exactly**.
    Journal reasonHash
    `0xb400f5369529ca6c5efbe0300ea22e78659e9e89b3fec9cc884cce2e659c140a`
    = `keccak256` of the reason, byte-identical to the on-chain
    `TradeExecuted` event (verified from the receipt logs).
  - Round 2: spot 58,080.85 / fair 58,880.30, dev −136bps → DeepSeek
    `buy 998.88 USDT` → **executed tx
    `0x80b143baaa906d2144d530ceb2ff1345bcce4886d15a660705d2be291159d55e`
    (block 36300196), amountOut 1,708,936 = quoter quote exactly**.
    reasonHash
    `0x840008c6959094e9400c2e6d1916dd3c9d5bf64e1838a9ff00099347e6342e04`,
    byte-identical on-chain.
  - Round 3: spot 58,469.90 / fair 58,877.50, dev −69bps → guard skip
    `signal_too_small_dev_69bps` (below the 80bps threshold — the agent's
    own buys had traded the deviation down; no LLM call made).
  - Journal: **chain ok, 3 entries verified**. Final vault state: value
    9,998.22 USDT, dailySpent 2,497.53/10,000, frozen=false.
  - The 10% single-trade cap was observed live: the LLM asked for 998.65
    but the clamp trimmed it to 998.6490176 (10% of the then-current value
    9,986.49, after the scripted move had marked the WBTC leg down).
- **Dashboard smoke test** (against the live-run state): `/api/status`
  returns live position (value 9,998.22, 7,502.47 USDT + 0.0427354 WBTC,
  dailySpent 2,497.53/10,000, spot 58,469.90, fair 58,876.1, lastDecision =
  the guard skip); `/api/journal?limit=1` returns the latest entry; chat
  "why was the last trade skipped?" answered from local state; chat
  "change the daily cap to 5000" returned `applied: false` + preview
  `{"dailyCap": "5000"}` only.

## 6. Python agent — guard-only dry run on the fork

- **What:** `python -m agent.main --rounds 3 --dry-run` against the fork
  deployment (agent built by a subagent; reviewed by the parent builder).
- **Result:** 3 rounds, 3 journal entries, chain verifies.
  Round 1–2 skipped at the pre-guard (`signal_too_small_dev_1bps` /
  `dev_3bps` — pool was ~0.01–0.03% from fair, below the 80 bps threshold,
  so no LLM call was made, correctly). Round 3 reached the LLM step and
  logged `llm_unavailable` (CLI intentionally pointed at a stub for the
  degraded-mode test) — the degraded path works: guards + journal keep
  running, no trade is attempted.
- **Evidence:** `journal/aegis-journal-fork.jsonl` (hash-chained; verify with
  `agent/journal.py:verify_chain`).

## 7. Python agent — unit tests

- **What:** `pytest agent/test_guards.py agent/test_journal.py`.
- **Result:** guards (seatbelt, signal threshold, caps, slippage, TWAP sanity,
  drawdown, vault state) and journal (append, hash chain, tamper detection)
  all pass. (Full counts in the final report / README.)

## 8. Testnet faucet — API mapped, captcha blocks automation

- **What:** traced `https://faucet.hsk.xyz` → `faucet.hashkeychain.net`;
  mapped `POST /api/faucet/drip` (`{token, address}`, HMAC-SHA256 headers)
  and `GET /api/faucet/query?txId=`; 1 HSK per claim, once per 24h.
- **Result:** the drip needs a solved reCAPTCHA v2 token. Cannot be driven
  from the sandbox; a human must claim once for the deployer
  `0xD038AA62458AE2B28302e3B13c72316f86A2152d`. This is the only blocker for
  the real testnet deploy.

## 9. DeepSeek decision API — connected, budgeted, spent

- **What:** connector helper `deepseek.py chat --model deepseek-chat
  --temperature 0.2 --max-tokens 300`; balance command.
- **Result:** verified working. Balance before the live run: **1.19 CNY**
  topped-up credit, 0.00 granted. **Actual spend: 3 real calls total** —
  1 direct verification (224 tokens: 185 prompt + 39 completion; the LLM
  returned a clean trade JSON: buy 999.92 at −199bps) + 2 live-run
  decisions (same prompt shape, ~200–250 tokens each; the usage half of
  the CLI output is discarded by `llm.py`, so only the count is exact).
  Balance after: still **1.19 CNY** (spend below the 0.01 CNY display
  resolution — a fraction of a fen per call). Loop testing ran in guard-only
  degraded mode with a fake CLI stub (0 real calls).
  Budget: ≤3 tiny verification calls during the build + one short live run
  (a handful of rounds). Prompts are ~60 tokens of market data; the LLM
  returns one JSON object `{action, side, amountUsdt, reason}`.

## 10. NOT yet done (blocked / pending)

- **Real testnet deploy** — blocked on the faucet captcha (see §8). Deploy
  script is ready (`script/Deploy.s.sol`); the fresh testnet-only deployer
  key lives in `.env` only (never in the repo). Deployer address:
  `0xD038AA62458AE2B28302e3B13c72316f86A2152d`.
- **First-swap dust (open micro-discrepancy, $0.45).** On the second fork,
  the manual smoke buy's `TradeExecuted` event claimed amountOut 845,369
  raw WBTC but the pool's WBTC `Transfer` to the vault delivered 844,601
  (768 raw, ~$0.45, 0.09%). The two agent trades matched to the wei
  (1,720,003 and 1,708,936, event = delivered). Vault balances reconcile
  exactly with the `Transfer` events (total in 4,273,540, out 0).
  Hypothesis: HSKSwap pool/router rounding on the first swap of a fresh
  pool (which also writes the first observation checkpoint — the same
  first-swap effect behind the `eth_estimateGas` undershoot). Unverified;
  does not affect the agent's journal↔chain proof.
- **Demo video** — the user records it from a live run later; the shot list
  is in `demo/demo-script.md`.
- **Mainnet deploy** — a separate user-side step (Dec 2; he buys $5–10 HSK on
  Gate.io and withdraws himself). Never done from here.
- **DoraHacks submission** — Dec 3 morning, after the testnet deploy +
  video. Project page needs the public GitHub repo + README + demo link.

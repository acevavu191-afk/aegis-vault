# What We Learned — Aegis Vault (HSK Chain Horizon Hackathon)

Real findings from building and running the vault on 2026-11-29. Nothing here is
guessed; every item comes from an actual run, a revert, or a failed call.

## 1. HSK RPC is reachable from this sandbox — with the right headers

- `https://testnet.hsk.xyz` (chain 133) and `https://mainnet.hsk.xyz` (chain 177)
  both answer JSON-RPC from curl and from Python `requests`.
- Python `urllib`'s default User-Agent gets **HTTP 403** from the sandbox egress
  proxy. Use `requests` (or curl) with a browser User-Agent.
- web3.py 7.x gotcha: when you pass custom `headers` in `request_kwargs`,
  web3 drops its own default headers — including `Content-Type`. The HSK RPC
  then answers **415 Unsupported Media Type**. Fix: set `Content-Type:
  application/json` explicitly alongside the User-Agent. (Found by the agent
  build, 2026-11-29.)

## 2. HSKSwap's SwapRouter02 `exactInputSingle` has NO deadline field

- `ExactInputSingleParams` is **7 fields**: `(tokenIn, tokenOut, fee, recipient,
  amountIn, amountOutMinimum, sqrtPriceLimitX96)`. There is no `deadline`.
- Our first version included a `deadline` field. The extra field shifted the
  ABI encoding, so the router call hit an unmatched selector and reverted
  immediately (~225 gas, no subcalls). The fix was to delete the field.
- Lesson: never assume a Uniswap V3 router interface from memory — read the
  deployed contract's ABI (we confirmed the 7-field shape from the QuickNode
  SwapRouter02 source, and the fix turned the revert into a successful swap).

## 3. QuoterV2 takes ONE struct, amountIn before fee

- `quoteExactInputSingle` takes a single tuple `(tokenIn, tokenOut, amountIn,
  fee, sqrtPriceLimitX96)`. The 5-separate-arguments form reverts.
- Field order matters: `amountIn` comes **before** `fee`.

## 4. Foundry: `via_ir = true` to beat "stack too deep"

- The deploy script (deploys two mock tokens, creates a pool, seeds it, funds
  the vault) hit Solidity's "stack too deep" error. Setting `via_ir = true`
  in `foundry.toml` fixed it. Optimizer on.

## 5. Anvil fork flags take decimal block numbers

- `--fork-block-number` rejects hex. Pass the decimal block number
  (e.g. `36200448`, not `0x2285e40`).

## 6. The Anvil account-0 key ends `...f2ff80`, not `...f4f3ff80`

- A one-character typo in the well-known Anvil key maps to a completely
  different, unfunded address (`0x7f225583E3bCE24E0DEaA116EcFF1E552Cb74272`)
  and the deploy fails with an out-of-funds error. The correct key is
  `0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80`
  (address `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`).

## 7. The testnet faucet needs a human to solve reCAPTCHA v2

- `https://faucet.hsk.xyz` redirects to `https://faucet.hashkeychain.net/faucet`.
  The API is `POST https://faucet-api.hashkeychain.net/api/faucet/drip` with
  `{token: <reCAPTCHA token>, address}`, HMAC-SHA256 headers, and polling
  `/api/faucet/query?txId=`. It pays **1 HSK per claim, once per 24h per
  address**. The captcha cannot be solved from the sandbox — a human must do
  it once. Do not try to bypass it. This is the single blocker for the real
  testnet deploy; everything else is ready.

## 8. Fresh pools have no 5-minute TWAP yet

- `pool.observe([300, 0])` reverts until the pool has 5 minutes of observation
  history. The agent falls back to the spot price and logs
  `twap_unavailable_yet`; the TWAP-sanity guard passes the round with that
  annotation. After ~5 minutes the TWAP comes online.

## 9. The single-trade cap is relative — integer dust matters

- The cap is `maxTradeBps` of the vault's *current* value. After a trade,
  integer dust can shrink the value slightly, so a trade that was exactly 10%
  of the original value can exceed 10% of the new value. The daily-cap test
  uses 999e6 trades to stay clear of this edge.

## 10. Drawdown-freeze semantics (read the contract, not the summary)

- A **pre-trade** drawdown breach reverts the trade and does **not** persist
  `frozen` (the revert rolls the state back).
- A **post-trade** breach sets `frozen = true` persistently.
- Unfreezing alone does not help while the value is still below the threshold
  — the value has to recover first, otherwise the next trade reverts again.

## 11. Gate.io public ticker needs no key

- `GET https://api.gateio.ws/api/v4/spot/tickers?currency_pair=BTC_USDT`,
  field `last`. No authentication. Used as the fair-price feed and as the
  Chainlink-style seatbelt reference (>3% pool-vs-fair deviation = skip).

## 12. DeepSeek budget discipline (balance: 1.19 CNY, 2026-11-29)

- Model `deepseek-chat`, temperature 0.2, `max_tokens` 300, short prompts
  (~60 tokens of market data). One decision call costs a few hundred tokens —
  a fraction of a fen. The whole build used only a handful of calls: loop
  testing runs in guard-only degraded mode (LLM unavailable → decision logged,
  trade skipped), and there is exactly one short live run with the LLM on.
- The agent never writes a key anywhere: `DEEPSEEK_API_KEY` from env, or the
  `DEEPSEEK_CLI` helper path. Both are documented in the README.

## 13. Honest numbers beat impressive numbers

- A naive spread bot on HSK mainnet lost $39.33 in 30 days (per Avow's own
  write-up); round-trip pool fees are ~0.60%. That is why the signal threshold
  is 0.8–1.0% and the pitch is provable risk control, never profit. Any demo
  that claims a return is lying; ours shows guards firing and a journal you
  can verify on-chain.

## 14. `eth_estimateGas` undershoots on the Anvil fork — send 1.25×

- An agent tx with the bare estimate (gas limit 257,568) ran **out of gas**
  in the post-trade valuation, while the identical call with a 400,000 limit
  used 236,561 gas. Likely cause: the pool writes a new observation
  checkpoint when the mined block's timestamp advances past the estimator's
  pending-block timestamp. Fix: the agent sends `int(estimate * 1.25)`.

## 15. The single-trade cap clamps — even by a hair

- Live proof: DeepSeek asked for 998.65 USDT, but 10% of the then-current
  vault value (9,986.49, marked down by the scripted move) was 998.6490176
  — the agent clamped the trade to 998.6490176 and executed that. The cap
  is relative to live value, not to the funding amount.

## 16. First swap on a fresh pool can deliver dust less than the event claims

- Open micro-discrepancy ($0.45): the manual smoke buy's `TradeExecuted`
  event claimed amountOut 845,369 raw WBTC, but the pool's WBTC `Transfer`
  to the vault delivered 844,601. The two agent trades matched to the wei.
  Vault balances reconcile exactly with the `Transfer` events. Hypothesis:
  HSKSwap pool/router rounding on the first swap of a fresh pool. The
  lesson for the demo: verify deliveries from `Transfer` events, not only
  from the vault's own event — and disclose the gap instead of hiding it.

## 17. Anvil fork state is memory-only — a dead process loses the deployment

- The first fork (block 36200448, with the full buy/sell/blocked-trade
  trail) died with its process; the deployment is gone. The deploy script
  is deterministic, so a fresh fork at a new block reproduced the same
  vault/pool addresses from the same deployer nonce sequence — but with
  current bytecode. Keep the deploy command + fork block number in the
  README so anyone can recreate the state.

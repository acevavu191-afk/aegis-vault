# Aegis Vault — Mainnet Deploy Runbook (2026-12-02)

Prepared 2026-11-29. Everything below is verified against the live
mainnet; nothing here is a placeholder. The deploy itself still happens
on Dec 2 with the user's own wallet.

## 0. Hard rules

- **Real money.** Mainnet USDT is real. The strategy is unproven on
  mainnet — Avow's own write-up says a naive spread bot lost $39.33 in
  30 days on HSK mainnet, round-trip pool fees ~0.60%. Fund small first.
- **Never use the testnet deployer key on mainnet.** The testnet key
  (`0xD038…2152d`) lives in the sandbox `.env` and must never touch
  mainnet. The mainnet deployer is the user's own wallet.
- **Caps stay on.** 10% single-trade / 10,000 USDT daily / 5% drawdown
  freeze are the defaults; see §4 for the suggestion to tighten the
  daily cap for the first mainnet run.

## 1. Verified mainnet addresses (checked 2026-11-29 17:29 CST)

| Item | Address | How verified |
| --- | --- | --- |
| Chain | 177, RPC https://mainnet.hsk.xyz | live `eth_chainId` = 0xb1 |
| Explorer | https://hsk.blockscout.com | — |
| HSKSwap Router (SwapRouter02) | `0x2c16f75b95Cf1390c328aB70e2CEE7f4b80bD8F3` | @hskswap/sdk-core source |
| HSKSwap Factory (V3) | `0x972cA9D1662F5e029cD18327D29026532E84c742` | @hskswap/sdk-core source |
| HSKSwap NPM | `0xDF0A9b833Db0E4CeEa103A4408f3B68e7FC0cad5` | @hskswap/sdk-core source |
| HSKSwap QuoterV2 | `0x603f70466fDdbE3F238220B9a74FFF419a2BbFDD` | @hskswap/sdk-core source |
| WHSK | `0xB210D2120d57b758EE163cFfb43e73728c471Cf1` | @hskswap/sdk-core source |
| USDT (Tether USD, 6dp) | `0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029` | Blockscout: verified contract, 5,194 holders, ~$1.17B supply |
| WBTC (Wrapped BTC, 8dp) | `0x6119CA49a79f5825C8B345F8d7aC36B272565b14` | Blockscout: verified contract, 26 holders, 0.809 BTC supply |
| USDT/WBTC pool, fee 3000 | `0xd9EA2cE468957Ba49cCC38C4758Ed6ecD561449A` | Factory `getPool` on mainnet RPC, 2026-11-29 |

Pool snapshot (2026-11-29 17:29 CST): token0 = WBTC, token1 = USDT,
fee 3000, tick 63824, unlocked, liquidity 1,823,343,427.
Implied pool price **$59,120.70** vs Gate.io **$58,731.40** (+0.66%) —
live and sane. (The other WBTC on Blockscout, `0xc153…`, has 2 holders
and **no pool** — do not use it.)

## 2. Buy on Gate.io (user does this)

1. **HSK for gas, $5–10.** Withdraw to the user's wallet on the
   **HSK Chain** network. (Earlier note: HSK withdrawal fee ~0.604 HSK;
   re-check the fee on the withdrawal page.) Deploy gas on testnet was
   ~0.024 HSK, so $5–10 is plenty.
2. **USDT for funding** — amount is the user's decision (§4). Withdraw
   to the same wallet on the **HSK Chain** network. Check at withdrawal
   time that Gate.io offers HSK Chain as a USDT network; if it does not,
   stop and re-plan instead of bridging blindly.
3. Pre-deploy checks (run before the deploy command):
   - deployer HSK balance ≥ 0.1 HSK
   - deployer USDT balance ≥ FUND_AMOUNT
   - pool price vs Gate.io fair (the agent's seatbelt refuses trades
     beyond 3% deviation, so a stale pool just means "no trade", not a
     bad trade)

## 3. Deploy command

Create `.env-mainnet` in this repo directory (`.env.*` is gitignored —
it never reaches GitHub):

```bash
PRIVATE_KEY=<user's mainnet wallet key — NEVER the testnet key>
ROUTER=0x2c16f75b95Cf1390c328aB70e2CEE7f4b80bD8F3
FACTORY=0x972cA9D1662F5e029cD18327D29026532E84c742
NPM=0xDF0A9b833Db0E4CeEa103A4408f3B68e7FC0cad5
DEPLOY_MOCKS=false
USDT=0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029
WBTC=0x6119CA49a79f5825C8B345F8d7aC36B272565b14
POOL=0xd9EA2cE468957Ba49cCC38C4758Ed6ecD561449A
FEE=3000
FUND_AMOUNT=<raw USDT, 6 decimals — e.g. 100000000 = $100; 0 = fund manually later>
DEPLOYMENTS_FILE=deployments-mainnet.json
```

Then:

```bash
cd ~/workspace/hsk-hackathon/aegis-vault
set -a; source .env-mainnet; set +a
forge script script/Deploy.s.sol --rpc-url https://mainnet.hsk.xyz --broadcast
```

What the script does on mainnet (`DEPLOY_MOCKS=false`): deploys the
vault with the real USDT/WBTC/pool, allowlists the WBTC token and the
pool, and — only if `FUND_AMOUNT > 0` — transfers that USDT from the
deployer into the vault in the same broadcast. It does **not** create a
pool and does **not** mint mock tokens. AGENT and WITHDRAW default to
the deployer address. Output lands in `deployments-mainnet.json`.

Post-deploy checks:

1. Open the vault address on https://hsk.blockscout.com — confirm the
   contract, the `setTokenAllowed` / `setPoolAllowed` setup, and the
   USDT balance (if funded).
2. If `FUND_AMOUNT` was 0, fund the vault manually: transfer USDT to
   the vault address from the deployer wallet.
3. Record the vault address in the README (same §3 style as testnet).

## 4. Decisions the user makes on Dec 2

1. **Funding amount (real USDT).** Suggestion: **$50–100 for the first
   run.** The vault cannot lose more than what is funded (caps are
   on-chain), but the funded amount is real money and the strategy has
   no profitable mainnet track record.
2. **Daily cap for the first mainnet run.** Default is 10,000 USDT/day.
   Suggestion: tighten to **1,000 USDT/day** (`DAILY_CAP=1000000000`)
   for the first run; raise it later if the run looks clean.
3. **Where the mainnet agent runs — and whose key.** The agent needs
   `AGENT_PRIVATE_KEY` (= the deployer/agent key) plus the mainnet env
   (`RPC_URL=https://mainnet.hsk.xyz`, `CHAIN_ID=177`, vault/pool/USDT/
   WBTC/router/quoter addresses, `JOURNAL_PATH=journal/aegis-journal-mainnet.jsonl`).
   Recommendation: run it on the **user's own PC**, not in the Muse
   sandbox — a mainnet key should not live in the sandbox `.env`.
   If the user wants Muse to run it, that needs an explicit say-so.

## 5. After mainnet deploy

- Run the agent live for at least one decision cycle and confirm a
  journal entry + (if it trades) an on-chain `TradeExecuted` event,
  same verification as testnet.
- DoraHacks submission is **Dec 3, 12:00 CST** — repo link + demo video
  link. The prize rules require the contract to be deployed on mainnet
  before prizes are distributed, so this deploy is on the critical path.
- The demo video (already cut from the testnet run) stays as-is; it
  shows testnet execution, which is what the submission asks for.

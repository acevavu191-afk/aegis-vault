# Aegis Vault — Demo Video Script (1–3 min)

Recorded by the user from a live run later (no screen recorder in the build
sandbox). Total target: ~2 minutes. Narration in English, with Chinese
translation below each line. No profit claims anywhere — the pitch is provable
risk control.

## Shot list

### Shot 1 — The problem (0:00–0:20, slides / terminal)
- Show: HSK Chain + HSKSwap logos; one line of text: "AI trading agents can
  lose money fast. Who enforces the limits?"
- Narration: "AI agents can trade fast — and lose money fast. Aegis Vault puts
  the risk limits inside the contract, so no decision, human or AI, can break
  them."
- 中文： “AI 交易很快，亏钱也很快。Aegis Vault 把风控限额写进合约，任何决定——
  人或 AI——都突破不了。”

### Shot 2 — The contract (0:20–0:45, code + forge test)
- Show: `src/AegisVault.sol` limits (single-trade cap 10%, daily cap,
  drawdown freeze 5%), then `forge test` output: 17/17 pass.
- Narration: "The vault caps every trade at ten percent of its value, caps
  daily volume, and freezes itself if it drops five percent below its peak.
  Seventeen tests prove each limit — including the reverts."
- 中文： “金库把每笔交易限在净值的 10% 以内，限制单日总额，净值跌破峰值 5%
  就自动冻结。17 个测试逐项证明每条限额——包括拒绝交易的情况。”

### Shot 3 — The agent loop (0:45–1:15, terminal, live run)
- Show: `python -m agent.main --rounds 3` running against the fork/testnet.
  Visible lines: `[market] spot=… fair=… dev=…bps`, `[guards] pre-check
  passed`, `[llm] {action: trade, side: buy, …}`, `[trade] executed: tx=…`.
- Narration: "Every thirty seconds the agent reads the pool price and the
  Gate.io fair price. Deterministic guards run first. Only then does DeepSeek
  decide — with a written reason. Guards get the final veto."
- 中文： “每 30 秒，Agent 读取池子价格和 Gate.io 公允价。确定性守卫先过一遍，
  然后 DeepSeek 才做决定并写下理由。守卫有一票否决权。”

### Shot 4 — The proof on-chain (1:15–1:45, Blockscout)
- Show: the trade transaction on the HSK testnet explorer; open the
  `TradeExecuted` event; highlight `reasonHash`. Then show the same hash in
  `journal/aegis-journal.jsonl` — same value, same decision text.
- Narration: "Every decision is hashed into an append-only journal, and the
  same hash is emitted on-chain. Anyone can check that the reason the AI
  wrote is the reason the vault executed."
- 中文： “每个决定都哈希进只追加日志，同一个哈希也写在链上事件里。任何人都能
  核对：AI 写下的理由，就是金库执行的理由。”

### Shot 5 — The guard firing (1:45–2:00, terminal)
- Show: a violating trade attempt (e.g. 2,000 USDT when the cap is ~1,000)
  reverting with `AegisVault: exceeds single-trade cap`, and the journal line
  `guard_blocked:…`.
- Narration: "And when a trade breaks the rules, the vault says no — on-chain,
  in public, with the reason logged. That is the whole product."
- 中文： “当一笔交易违反规则，金库会公开说不——在链上，理由记进日志。
  这就是整个产品。”

### End card (2:00–2:05)
- Text: "Aegis Vault — AI proposes, the contract disposes. HSK Chain Horizon
  Hackathon, Track 1: AI Agent Trading. GitHub: <repo link>"
- 中文： “Aegis Vault —— AI 提议，合约拍板。”

## Recording checklist for the user

1. Start the Anvil fork (or use the real testnet deployment once the faucet
   claim is done) and confirm the vault address in `.env`.
2. Run the agent with `--rounds 3` in a terminal with a large font; keep the
   terminal visible for shots 3 and 5.
3. For shot 5, send the oversized trade from `cast` (or let the agent attempt
   it) and capture the revert line.
4. Open the trade tx on the testnet explorer for shot 4; have the journal file
   open side by side to show the matching `reasonHash`.
5. Keep the microphone off; record the narration separately and overlay it.
6. Export 1080p MP4, 1–3 minutes, upload to YouTube (Unlisted), put the link
   in the README and the DoraHacks project page.

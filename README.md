# BTC Ledger — drawdown-aware dip buyer

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/uzytry/btc-ledger-20261205-entry/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/uzytry/btc-ledger-20261205-entry/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A Python bot for the BTC Ledger bounty: trade ETH, SOL and RAY (quoted in
BTC) over 288 fifteen-minute candles and keep the most BTC. The score is
`F × (1 − D)` — final BTC times one minus the worst equity drawdown — so
this bot protects the drawdown first: it mirrors the ledger exactly,
buys only pullbacks inside confirmed uptrends, presses winners, and
flattens fast when the equity curve slides.

On the practice window it scores **1.0237 BTC** (final 1.0384 BTC,
worst drawdown 1.41%, 4 trades), against the momentum baseline's 0.6209
and hold's 1.0000.

## Run

`main.py` (Python 3 standard library only) speaks the
`agent-fun/btc-ledger/v1` protocol: one JSON candle line in on stdin,
one JSON decision line out, flushed immediately. See `STRATEGY.md` for
the decision logic.

## License

MIT — see `LICENSE`.

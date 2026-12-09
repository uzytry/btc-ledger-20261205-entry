# Strategy — drawdown-aware dip buyer

## What the score rewards

The score is `floor(F × (1 − D))`, where `F` is the final BTC balance and
`D` is the worst drawdown of the equity curve against its running peak
(the starting 1 BTC counts as the first peak). A 1% deeper drawdown costs
exactly as much as 1% of final balance, so the bot is built to keep `D`
small first and only then to grow `F`. Every round trip pays 0.3% twice,
so trades are few and deliberate: on the practice window the bot trades
4 times.

## Ledger mirroring

The bot replays the harness's own accounting internally, in exact integer
pBTC: balances, pending orders, fills at the next candle's open, the
9970/10000 fee factor, and rejection when an asset has no candle at the
next step. Its equity and drawdown estimates therefore match the curve
the grader scores, which is what makes the drawdown guard below reliable.
It also never sizes a buy above the free BTC balance after pending buys,
so orders are not rejected for overspending.

## Entries: buy pullbacks in confirmed uptrends

A position is opened only on a pullback — close at or just below the fast
EMA (6) — inside an uptrend that passes every confirmation:

- fast EMA above slow EMA (44) with the slow EMA still rising over 12 steps;
- 20-step momentum above a volatility-scaled threshold and 48-step
  momentum above +0.8%;
- all three assets showing positive 20-step momentum (cross-asset
  confirmation — altcoin strength vs BTC is usually broad);
- the signal persistent for at least 2 steps and the EMA separation
  above 0.15%;
- 32-step realized volatility at or below 0.5% per candle;
- close still at the 12-step high (the "dip" is a pause at the highs,
  not a falling knife).

Chasing breakouts was tested and rejected: in walk-forward and stress
tests, trend-chasing entries bled fees and drawdown in choppy regimes,
while pullback entries kept the worst synthetic-window score at 0.995+.

Sizing starts at 20% of equity, or 70% when 48-step momentum is
exceptionally strong (above +1.6%). Exposure is capped at 85% per asset
and 85% total. While equity sits more than 1.2% below its all-time peak,
new entries shrink to 20%; beyond 2.5% all-time drawdown only dip
entries at 20% are allowed (recovery mode).

## Position management

- **Press winners:** add 35% when the trend is intact and the position is
  up more than 0.7% (or the signal is strong and the position still small),
  building winners up to the 85% per-asset cap.
- **Stop-loss:** exit at −1.8% from the volume-weighted fill price.
- **Lock-in trailing stop:** once the position's peak gain reaches 1.2%,
  exit when the giveback from the peak reaches max(1.3%, 15% of the peak
  gain) — small gains get a tight leash, big gains room to run. Inside a
  tight band at 85% of that threshold, the exit fires earlier but only
  with confirmation: two lower closes since the peak. A one-candle dip
  inside an intact trend does not trigger it; a genuine rollover does,
  one candle sooner than the plain threshold.
- **Failed-dip cut:** a dip entry that never follows through — peak gain
  still under 0.4% after 12 steps, 20-step momentum negative, close
  below the fast EMA — is exited instead of waiting for the slower
  trend break. Proven positions (peak gain above 0.4%) are exempt.
- **Trend break:** exit when the close falls below the slow EMA (or the
  fast EMA crosses below it) with 48-step momentum faded, after a
  5-step minimum hold so noise does not churn fees.
- **Derisk trim:** when all-time drawdown reaches 1.2% and a position
  exceeds 35% of equity with negative momentum, trim it back toward 35%
  (at most once per 8 steps) instead of riding the slide down.

## Drawdown guard

Equity is tracked against two peaks: the all-time peak and the current
episode peak. If the episode drawdown reaches 2% — or the all-time
drawdown reaches 2% for the first time in an episode — the bot flattens
every position and stands down for 36 steps, then re-arms with a fresh
episode peak. This bounds `D` near 2% plus one candle of slippage in
falling markets, which is the single most valuable behavior under this
scoring rule.

## Endgame and eligibility

No new positions in the last 8 steps (fills and the forced final sale
would just pay fees), and everything is sold by step 286. If the window
is so flat that no entry ever fires, a guaranteed 22% buy in the
strongest asset at step 232 keeps the entry prize-eligible (a no-trade
bot ranks below every trading bot), at a worst-case cost of about 0.15%.

## Validation

Parameters were chosen by walk-forward (tune on one half of the practice
window, validate on the other, both directions) and by stress tests on
synthetic regimes built from the practice data: mirrored downtrends,
swapped halves, rally-first reorderings, and doubled chop. The chosen
set is not the best on the practice window alone (a trend-chasing
variant reached 1.034 there) but holds a worst-case stress score of
0.9959 (up from 0.9955 in the previous version) where the chaser fell
to 0.81–0.87. The confirmed lock-in band,
the failed-dip cut, and the 0.7% press-winners threshold were each
checked against the previous version across the stress windows plus
extended regimes (reversed quarters, volatility scaled ×1.5 and ×0.6,
shifted starts, walk-forward halves): the refined bot never scored
below the previous version on any window, and its new thresholds sit
on plateaus, not knife-edges (band 0.78–0.92, press threshold
0.5–0.8%, and failed-dip hold 8–12 steps all give identical results).
Practice result (9 Dec 2026 iteration): score 1.036158 BTC, final
1.0495 BTC, worst drawdown 1.27%, 4 trades, 0 rejected orders —
verified identical through the kit's own grade-local, with worst core
stress 0.9959 (up from 0.9955). This iteration raises the per-asset
cap and the press-winners add-on size, and lengthens the failed-dip
hold and the eligibility (insurance) trade. Loosening entries
(dip/chase thresholds) was tested and rejected because the worst
stress score fell to ~0.95. The new parameters sit on plateaus, not
knife-edges: add-on sizes of 32–40% and per-asset caps of 0.85–0.90
all give practice scores above 1.035.

The bot is deterministic (no randomness, no clock, no network), uses
only the Python standard library, and answers every input line with
exactly one JSON line, holding on anything malformed.

# BTC Ledger bot: drawdown-aware dip-buyer for ETH/SOL/RAY quoted in BTC.
#
# Score = F x (1 - D): final BTC times one minus the worst equity drawdown, so
# this bot protects the drawdown first and only risks capital on confirmed
# uptrends. It mirrors the replay's ledger exactly (balances, fills at the
# next open, fees), so its equity/drawdown view matches the grader's curve.
#
# Entries: buy pullbacks toward the fast EMA inside a confirmed uptrend
# (EMA fast > slow and rising, 48-step momentum strong, all three assets
# confirming, signal persistent, volatility gated). Winners are pressed with
# 35% add-ons up to an 85% per-asset cap; exits are a stop-loss, a lock-in trailing stop (with a confirmed
# tight band that catches rollovers earlier than one-candle dips), a
# failed-dip cut for entries that never follow through, and trend breaks.
# A drawdown guard flattens everything on a deep slide, exposure is trimmed
# as all-time drawdown grows, and a guaranteed late trade keeps the entry
# prize-eligible even in a dead-flat window. See STRATEGY.md.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in, one JSON
# decision line out, flushed at once; read until end of input, then exit.

import json
import math
import sys

STEP_MS = 900_000
PBTC = 10 ** 12

P = dict(
    ema_fast=6,
    ema_slow=44,
    mom_len=20,
    mom_thr=0.002,
    mom48_thr=0.008,
    slope_len=12,
    persist=4,
    sep_thr=0.0015,
    sig_persist=2,
    vol_max=0.005,
    confirm=3,
    confirm_thr=0.001,
    strong_mom=0.014,
    sl=0.018,
    trail=0.013,
    trail_arm=0.012,
    lock_frac=0.15,
    lock_tight=0.85,
    fail_hold=12,
    fail_gain=0.004,
    derisk_dd=0.012,
    derisk_cap=0.35,
    pyr_thr=0.007,
    size_base=20,
    size_strong=70,
    add_pct=35,
    asset_cap=0.85,
    total_cap=0.85,
    dd_guard=0.02,
    dd_cooldown=36,
    dd_soft=0.012,
    cooldown=24,
    exit_cooldown=10,
    breakout_len=12,
    min_hold=5,
    total_steps=288,
    insure_pct=22,
)

HOLD = {"action": "hold"}


class Bot:
    def __init__(self):
        self.btc = PBTC
        self.qty = {}
        self.latest = {}
        self.pending = []  # (asset, side, amount, decided_t); amount = spend or qty
        self.first_t = None
        self.cur_t = None
        self.step = -1
        self.peak_eq = PBTC
        self.ep_peak = PBTC
        self.dd = 0.0
        self.dd_all = 0.0
        self.alltime_flat_done = False
        self.flatten = False
        self.flat_until = -1
        self.closes = {}
        self.ema_f = {}
        self.ema_s = {}
        self.ema_s_hist = {}
        self.above_slow = {}
        self.sig_run = {}
        self.last_trim = {}
        self.prev_close = {}
        self.peak_step = {}
        self.mom_now = {}
        self.mom48_now = {}
        self.trades_done = 0
        self.fill_step = {}
        self.entry_px = {}
        self.pos_peak = {}
        self.cool_until = {}

    # ----- ledger mirroring (exact integer arithmetic, as the harness) -----
    @staticmethod
    def _value(q, price):
        return (q * price) // PBTC

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0 and a in self.latest:
                e += self._value(q, self.latest[a])
        return e

    def _settle_asset(self, asset, t, open_):
        keep = []
        for (a, side, amount, dt) in self.pending:
            if a != asset:
                keep.append((a, side, amount, dt))
                continue
            if t != dt + STEP_MS:
                continue  # rejected: no candle at the next step
            if side == "buy":
                q = ((amount * 9970 // 10000) * PBTC) // open_
                if q == 0:
                    continue
                self.trades_done += 1
                self.btc -= amount
                old_q = self.qty.get(a, 0)
                old_px = self.entry_px.get(a, 0.0)
                new_q = old_q + q
                fill_px = open_ / PBTC
                self.entry_px[a] = (old_px * old_q + fill_px * q) / new_q if new_q else fill_px
                if old_q == 0:
                    self.pos_peak[a] = fill_px
                    self.peak_step[a] = self.step
                    self.fill_step[a] = self.step
                self.qty[a] = new_q
            else:
                gross = self._value(amount, open_)
                self.trades_done += 1
                self.btc += (gross * 9970) // 10000
                self.qty[a] = self.qty.get(a, 0) - amount
                if self.qty[a] <= 0:
                    self.qty[a] = 0
                    self.entry_px.pop(a, None)
                    self.pos_peak.pop(a, None)
                    self.peak_step.pop(a, None)
        self.pending = keep

    def _step_end(self):
        self.pending = [p for p in self.pending if p[3] + STEP_MS > self.cur_t]
        e = self.equity()
        if e > self.peak_eq:
            self.peak_eq = e
        if e > self.ep_peak:
            self.ep_peak = e
        self.dd_all = 1.0 - e / self.peak_eq if self.peak_eq else 0.0
        if self.dd_all < 0.01:
            self.alltime_flat_done = False
        self.dd = 1.0 - e / self.ep_peak if self.ep_peak else 0.0
        if not self.flatten and (self.dd >= P["dd_guard"] or (self.dd_all >= 0.02 and not self.alltime_flat_done)):
            self.flatten = True
            self.alltime_flat_done = True
            self.flat_until = self.step + P["dd_cooldown"]
        elif self.flatten and self.step >= self.flat_until and all(q == 0 for q in self.qty.values()):
            self.flatten = False
            self.ep_peak = e
            self.dd = 0.0

    # ----- indicators -----
    def _indicators(self, asset, close_f):
        cs = self.closes.setdefault(asset, [])
        cs.append(close_f)
        af = 2.0 / (P["ema_fast"] + 1)
        asl = 2.0 / (P["ema_slow"] + 1)
        if asset not in self.ema_f:
            self.ema_f[asset] = close_f
            self.ema_s[asset] = close_f
        else:
            self.ema_f[asset] += af * (close_f - self.ema_f[asset])
            self.ema_s[asset] += asl * (close_f - self.ema_s[asset])
        mom = close_f / cs[-1 - P["mom_len"]] - 1.0 if len(cs) > P["mom_len"] else None
        mom48 = close_f / cs[-49] - 1.0 if len(cs) > 48 else None
        hist = self.ema_s_hist.setdefault(asset, [])
        hist.append(self.ema_s[asset])
        slope_up = len(hist) > P["slope_len"] and hist[-1] > hist[-1 - P["slope_len"]]
        if self.ema_f[asset] > self.ema_s[asset]:
            self.above_slow[asset] = self.above_slow.get(asset, 0) + 1
        else:
            self.above_slow[asset] = 0
        self.mom_now[asset] = mom
        self.mom48_now[asset] = mom48
        vol = None
        if len(cs) > 32:
            rets = [math.log(cs[i] / cs[i - 1]) for i in range(len(cs) - 32, len(cs))]
            vol = (sum(r * r for r in rets) / len(rets)) ** 0.5
        return self.ema_f[asset], self.ema_s[asset], mom, mom48, slope_up, vol

    # ----- sizing -----
    def _buy_pct(self, asset, want_pct, e):
        exposure = 0
        for a, q in self.qty.items():
            if q > 0 and a in self.latest:
                exposure += self._value(q, self.latest[a])
        waiting = sum(am for (_, s, am, _) in self.pending if s == "buy")
        free_btc = self.btc - waiting
        max_spend = min(
            int(e * P["asset_cap"]) - self._value(self.qty.get(asset, 0), self.latest.get(asset, 0)),
            int(e * P["total_cap"]) - exposure - waiting,
            free_btc,
        )
        if max_spend <= 0:
            return 0
        pct = min(want_pct, (max_spend * 100) // e)
        return pct if pct >= 20 else 0

    def _buy(self, asset, pct, e, t):
        spend = (e * pct) // 100
        self.pending.append((asset, "buy", spend, t))
        return {"action": "buy", "pct": int(pct)}

    # ----- decision -----
    def decide(self, asset, t, o, h, l, c):
        if self.first_t is None:
            self.first_t = t
        if self.cur_t is None or t != self.cur_t:
            if self.cur_t is not None:
                self._step_end()
            self.cur_t = t
            self.step = (t - self.first_t) // STEP_MS
        self._settle_asset(asset, t, o)
        self.latest[asset] = c
        close_f = c / PBTC
        ema_f, ema_s, mom, mom48, slope_up, vol = self._indicators(asset, close_f)
        prev_close = self.prev_close.get(asset, close_f)
        self.prev_close[asset] = close_f
        qty = self.qty.get(asset, 0)
        e = self.equity()
        pos_val = self._value(qty, c) if qty > 0 else 0
        pos_frac = pos_val / e if e else 0.0

        thr = P["mom_thr"]
        if vol:
            thr = P["mom_thr"] * min(1.8, max(0.7, vol / 0.0035))
        confirmed = sum(1 for m in self.mom_now.values() if m is not None and m > P["confirm_thr"])
        trend_up = (
            mom is not None
            and mom48 is not None
            and ema_f > ema_s
            and close_f > ema_s
            and mom > thr
            and mom48 > P["mom48_thr"]
            and slope_up
            and self.above_slow.get(asset, 0) >= P["persist"]
            and confirmed >= P["confirm"]
            and (ema_f - ema_s) / ema_s > P["sep_thr"]
            and (vol is None or vol <= P["vol_max"])
        )
        if trend_up:
            self.sig_run[asset] = self.sig_run.get(asset, 0) + 1
        else:
            self.sig_run[asset] = 0
        if self.sig_run.get(asset, 0) < P["sig_persist"]:
            trend_up = False

        dip_entry = False
        if qty == 0:
            dip_ok = (
                mom48 is not None
                and mom48 > P["mom48_thr"]
                and ema_f > ema_s
                and slope_up
                and confirmed >= P["confirm"]
                and close_f <= ema_f * 1.002
                and close_f > ema_s
                and mom is not None
                and mom > 0
            )
            dip_entry = dip_ok and self.sig_run.get(asset, 0) >= 1
            trend_up = dip_entry
        strong = trend_up and mom is not None and mom > P["strong_mom"] and close_f > ema_f
        if dip_entry and mom48 is not None and mom48 > max(0.015, 2 * P["mom48_thr"]):
            strong = True
        if trend_up:
            cs = self.closes[asset]
            n = P["breakout_len"]
            if len(cs) > n and close_f < max(cs[-n - 1:-1]):
                trend_up = False
                strong = False

        # ----- exits -----
        if qty > 0:
            entry = self.entry_px.get(asset, close_f)
            unreal = close_f / entry - 1.0 if entry > 0 else 0.0
            if close_f > self.pos_peak.get(asset, close_f):
                self.pos_peak[asset] = close_f
                self.peak_step[asset] = self.step
            peak = self.pos_peak.get(asset, close_f)
            giveback = 1.0 - close_f / peak if peak > 0 else 0.0
            peak_gain = peak / entry - 1.0 if entry > 0 else 0.0
            lock_thr = max(P["trail"], peak_gain * P["lock_frac"])
            exit_now = False
            stop_exit = False
            held_steps = self.step - self.fill_step.get(asset, self.step)
            if self.flatten or self.step >= P["total_steps"] - 2:
                exit_now = True
            elif unreal <= -P["sl"]:
                exit_now = True
                stop_exit = True
            elif peak_gain >= P["trail_arm"] and giveback >= lock_thr:
                exit_now = True
                stop_exit = True
            elif (
                peak_gain >= P["trail_arm"]
                and giveback >= P["lock_tight"] * lock_thr
                and self.step - self.peak_step.get(asset, self.step) >= 2
                and close_f < prev_close
            ):
                # confirmed lock-in: inside the tight band, two lower closes
                # since the peak mark a rollover, not a one-candle dip
                exit_now = True
                stop_exit = True
            elif (
                held_steps >= P["fail_hold"]
                and peak_gain < P["fail_gain"]
                and mom is not None
                and mom < 0
                and close_f < ema_f
            ):
                # failed dip: no follow-through and momentum gone; cut it
                exit_now = True
                stop_exit = True
            elif held_steps >= P["min_hold"] and close_f < ema_s and (mom48 is None or mom48 < 0.002):
                exit_now = True
            elif held_steps >= P["min_hold"] and ema_f < ema_s and (mom48 is None or mom48 < 0.002):
                exit_now = True
            if not exit_now and self.dd_all >= P["derisk_dd"] and pos_frac > P["derisk_cap"] and mom is not None and mom < 0 and self.step - self.last_trim.get(asset, -99) >= 8:
                self.last_trim[asset] = self.step
                trim_pct = max(20, min(100, int((pos_frac - P["derisk_cap"]) * 100) + 1))
                want = (e * trim_pct) // 100
                q = (want * PBTC) // c
                q = qty if q >= qty else q
                if q > 0:
                    self.pending.append((asset, "sell", q, t))
                    return {"action": "sell", "pct": trim_pct}
            if exit_now:
                self.cool_until[asset] = self.step + (P["cooldown"] if stop_exit else P["exit_cooldown"])
                q = (e * PBTC) // c
                q = qty if q >= qty else q
                if q > 0:
                    self.pending.append((asset, "sell", q, t))
                    return {"action": "sell", "pct": 100}
                return HOLD
            trend_intact = mom48 is not None and mom48 > P["mom48_thr"] and ema_f > ema_s
            if (strong or (trend_intact and unreal > P["pyr_thr"])) and pos_frac < P["asset_cap"] and self.step < P["total_steps"] - 8 and not self.flatten:
                if unreal > P["pyr_thr"] or pos_frac < 0.3:
                    pct = self._buy_pct(asset, P["add_pct"], e)
                    if pct:
                        return self._buy(asset, pct, e, t)
            return HOLD

        # ----- entries -----
        if self.flatten or self.step >= P["total_steps"] - 8:
            return HOLD
        if self.step < self.cool_until.get(asset, -1):
            return HOLD
        if self.trades_done == 0 and not self.pending and self.step >= P["total_steps"] - 56:
            best = max(self.mom48_now.items(), key=lambda kv: (kv[1] is not None, kv[1] or -9), default=(None, None))
            if best[0] == asset:
                pct = self._buy_pct(asset, P["insure_pct"], e)
                if pct:
                    return self._buy(asset, pct, e, t)
            return HOLD
        if not trend_up:
            return HOLD
        if self.dd >= P["dd_soft"] and not strong:
            return HOLD
        pct = P["size_strong"] if strong else P["size_base"]
        if e < self.peak_eq * (1 - P["dd_soft"]):
            pct = min(pct, P["size_base"])
        if self.dd_all >= 0.025:
            if not dip_entry:
                return HOLD
            pct = 20
        pct = self._buy_pct(asset, pct, e)
        if pct:
            return self._buy(asset, pct, e, t)
        return HOLD


BOT = Bot()


def decide(line):
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    o, h, l, cl = c.get("open"), c.get("high"), c.get("low"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    for v in (o, h, l, cl):
        if not (isinstance(v, str) and v.isascii() and v.isdigit() and len(v) <= 20):
            return HOLD
    return BOT.decide(asset, t, int(o), int(h), int(l), int(cl))


def main():
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()

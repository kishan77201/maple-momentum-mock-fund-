"""Global macro and quantitative trading sleeves: ETFs across asset classes.

Both sleeves trade the same 13 liquid ETFs (stock indexes, government bonds,
gold, broad commodities and currencies), rebalance on the first trading day of
each week, and size positions so the sleeve aims for ~10% annualized volatility,
with long + short positions capped at 2x the sleeve's capital.

* Quantitative trading (trend following, like managed-futures funds): each ETF
  is held long when its price trend is up and short when it is down, measured
  over 1, 3, 6 and 12 months and scaled by the ETF's own volatility
  (time-series momentum: Moskowitz, Ooi and Pedersen 2012).
* Global macro: a balanced, risk-weighted base portfolio of stocks, bonds, gold
  and commodities, tilted by four economic signals read from market prices:
    growth    credit (high-yield vs Treasury bonds) and copper vs gold
    inflation inflation-protected vs regular Treasuries, and commodity prices
    curve     the 10-year Treasury yield minus the 3-month bill yield
    dollar    the US dollar index trend
  Currencies are held only when the signals call for them.

US-listed ETFs are treated as hedged into Canadian dollars (their local-currency
returns are used), so currency exposure comes only from the explicit currency
positions. All decisions use closes up to the previous trading day.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

import config

ASSETS = {  # ticker: (asset class, plain name)
    "XIU.TO": ("Equity index", "Canadian stocks (TSX 60)"),
    "SPY": ("Equity index", "US stocks (S&P 500)"),
    "EFA": ("Equity index", "International developed stocks"),
    "EEM": ("Equity index", "Emerging-market stocks"),
    "XBB.TO": ("Government bonds", "Canadian bonds"),
    "IEF": ("Government bonds", "US 7-10 year Treasuries"),
    "TLT": ("Government bonds", "US 20+ year Treasuries"),
    "GLD": ("Gold", "Gold"),
    "DBC": ("Commodities", "Broad commodities"),
    "UUP": ("Currencies", "US dollar index"),
    "FXE": ("Currencies", "Euro"),
    "FXY": ("Currencies", "Japanese yen"),
    "FXC": ("Currencies", "Canadian dollar"),
}
SIGNAL_TICKERS = ["HYG", "TIP", "CPER", "^TNX", "^IRX"]   # read for signals only, never traded
HORIZONS = (21, 63, 126, 252)
MIN_DAYS = 260


def tickers() -> list[str]:
    return list(ASSETS) + SIGNAL_TICKERS


def asset_class(t: str) -> str:
    return ASSETS.get(t, ("Other", t))[0]


def _usable(hist: pd.DataFrame) -> list[str]:
    return [t for t in ASSETS if t in hist.columns and hist[t].iloc[-MIN_DAYS:].notna().all()]


def _ann_vol(r: pd.Series) -> float:
    v = r.iloc[-63:].std() * math.sqrt(252)
    return float(v) if v and np.isfinite(v) and v > 1e-4 else float("nan")


def scale_to_target(w: pd.Series, rets: pd.DataFrame, target: float | None = None) -> tuple[pd.Series, float, float]:
    """Scale raw weights to the sleeve's volatility target, within the per-ETF and gross caps."""
    w = w[w.abs() > 1e-9]
    if w.empty:
        return w, 0.0, 0.0
    cov = rets[w.index].iloc[-config.COV_LOOKBACK:].cov() * 252
    vol = float(np.sqrt(max(w @ cov @ w, 0)))
    k = (target or config.SLEEVE_TARGET_VOL) / vol if vol > 0 else 0.0
    w = (w * k).clip(-config.ETF_MAX_WEIGHT, config.ETF_MAX_WEIGHT)
    gross = w.abs().sum()
    if gross > config.SLEEVE_MAX_GROSS:
        w *= config.SLEEVE_MAX_GROSS / gross
    est = float(np.sqrt(max(w @ cov @ w, 0)))
    return w, est, k


def trend_signal(px: pd.Series) -> tuple[float, dict]:
    """Average of volatility-scaled returns over 1, 3, 6 and 12 months, squashed into -1..+1."""
    r = np.log(px).diff().dropna()
    vd = r.iloc[-63:].std()
    zs, rets = [], {}
    for h in HORIZONS:
        lr = math.log(px.iloc[-1] / px.iloc[-1 - h])
        rets[f"return_{h // 21}m"] = round(math.exp(lr) - 1, 4)
        zs.append(max(-2.0, min(2.0, lr / (vd * math.sqrt(h)))) if vd > 0 else 0.0)
    return float(np.mean(zs) / 2), rets


def _hysteresis(s: float, side: int) -> float:
    """Open a trend only when the signal is clear (|s| >= 0.15); keep an existing one until it
    reverses past -0.10, so a signal hovering near zero does not flip the position every week."""
    if side == 0:
        return s if abs(s) >= 0.15 else 0.0
    if s * side <= -0.10:
        return s if abs(s) >= 0.15 else 0.0
    return side * max(abs(s) if s * side > 0 else 0.0, 0.10)


def _z_change(s: pd.Series, h: int = 63, look: int = 252) -> float:
    d = np.log(s).diff(h).dropna().iloc[-look:]
    if len(d) < 60 or not d.std():
        return 0.0
    return float((d.iloc[-1] - d.mean()) / d.std())


def _clip1(x: float) -> float:
    return max(-1.0, min(1.0, x))


def macro_regime(hist: pd.DataFrame) -> dict:
    """Four economic signals from market prices, each between -1 and +1."""
    def rel(a, b):
        return _z_change(hist[a] / hist[b]) if a in hist and b in hist else 0.0

    def own(a):
        return _z_change(hist[a]) if a in hist else 0.0

    growth = (_clip1(rel("HYG", "IEF") / 2) + _clip1(rel("CPER", "GLD") / 2)) / 2
    inflation = (_clip1(rel("TIP", "IEF") / 2) + _clip1(own("DBC") / 2)) / 2
    curve, slope = 0.0, None
    if "^TNX" in hist and "^IRX" in hist and pd.notna(hist["^TNX"].iloc[-1]) and pd.notna(hist["^IRX"].iloc[-1]):
        slope = float(hist["^TNX"].iloc[-1] - hist["^IRX"].iloc[-1])
        curve = _clip1(slope / 1.5)
    dollar = _clip1(own("UUP") / 2)
    return {"growth": round(growth, 3), "inflation": round(inflation, 3), "curve": round(curve, 3),
            "dollar": round(dollar, 3), "yield_curve_slope_pct": None if slope is None else round(slope, 2)}


# risk budget (share of the sleeve's risk) and tilt rule for each ETF
BUDGET = {"XIU.TO": 0.25, "SPY": 0.25, "EFA": 0.25, "EEM": 0.25, "XBB.TO": 1 / 3, "IEF": 1 / 3, "TLT": 1 / 3,
          "GLD": 0.4, "DBC": 0.4, "UUP": 0.25, "FXE": 0.25, "FXY": 0.25, "FXC": 0.25}


def macro_tilt(t: str, g: dict) -> float:
    G, I, C, D = g["growth"], g["inflation"], g["curve"], g["dollar"]
    cls = asset_class(t)
    if cls == "Equity index":
        x = 1 + 0.6 * G + 0.3 * C
        if t == "EEM":
            x -= 0.4 * D                       # a rising US dollar hurts emerging markets
        if t == "XIU.TO":
            x += 0.2 * I                       # the TSX is heavy in energy and materials
    elif cls == "Government bonds":
        x = 1 - 0.6 * I - 0.4 * G              # bonds do well when growth and inflation fade
    elif t == "GLD":
        x = 0.5 + 0.6 * I - 0.4 * D
    elif t == "DBC":
        x = 0.3 + 0.7 * I + 0.4 * G
    elif t == "UUP":
        x = 0.5 * D - 0.3 * G                  # the dollar is a haven when growth weakens
    elif t == "FXY":
        x = -0.5 * G                           # so is the yen
    elif t == "FXC":
        x = 0.4 * I + 0.3 * G                  # the loonie rides commodity and growth upswings
    elif t == "FXE":
        x = -0.4 * D
    else:
        x = 0.0
    return max(-1.0, min(2.0, x))


def _gross(pos, fill, nav) -> float:
    return sum(abs(p["shares"] * float(fill.get(t, 0) or 0)) for t, p in pos.items()) / nav if nav else 0.0


def _orders(pos, targets: pd.Series, fill, nav, band, prefix, facts_for):
    from engine import _order
    orders = []
    if _gross(pos, fill, nav) > config.SLEEVE_MAX_GROSS * 1.02:    # over the limit: trade everything back to target
        band = 0.0
    for t in sorted(set(pos) | set(targets.index)):
        px = float(fill.get(t, float("nan")))
        if not np.isfinite(px) or px <= 0:
            continue
        cur = pos[t]["shares"] if t in pos else 0
        tw = float(targets.get(t, 0.0))
        if abs(tw) < 0.005:
            tw = 0.0
        tgt = int(tw * nav / px)
        cw = cur * px / nav
        if tgt == cur:
            continue
        f = {"weight_before": round(cw, 4), "target_weight": round(tw, 4), **facts_for(t)}
        if cur and (tgt == 0 or (cur > 0) != (tgt > 0)):
            orders.append(_order(t, -cur, cur, f"{prefix}_close", dict(f)))
            if tgt:
                orders.append(_order(t, tgt, 0, f"{prefix}_open", {**f, "weight_before": 0.0}))
        elif cur == 0:
            orders.append(_order(t, tgt, 0, f"{prefix}_open", f))
        elif abs(tw - cw) >= (max(band, 0.25 * abs(tw)) if band else 0.0):   # small changes are not worth the cost
            orders.append(_order(t, tgt - cur, cur, f"{prefix}_resize", f))
    return orders


def _weekly(date, prev_date, inception):
    return inception or date.isocalendar()[1] != prev_date.isocalendar()[1] or (date - prev_date).days > 6


def _due(freq):
    def due(date, prev_date, inception):
        if freq == "monthly":
            return inception or date.month != prev_date.month
        return _weekly(date, prev_date, inception)
    return due


class _ETFSleeve:
    fx_hedged = True                     # US-listed ETFs are hedged back into Canadian dollars
    min_cash = False                     # these sleeves may borrow up to their gross limit
    cost_bps = property(lambda self: config.ETF_COST_BPS)

    @staticmethod
    def sector(t):
        return asset_class(t)

    rebalance_due = staticmethod(_weekly)

    @staticmethod
    def plan_risk(ledger, pos, hist, fill, nav, date):
        """Daily: if price moves push positions above 110% of the gross limit, scale everything back to it."""
        from engine import _order
        g = _gross(pos, fill, nav)
        if g <= config.SLEEVE_MAX_GROSS * 1.1:
            return []
        k = config.SLEEVE_MAX_GROSS / g
        out = []
        for t, p in pos.items():
            new = int(p["shares"] * k)
            if new != p["shares"]:
                out.append(_order(t, new - p["shares"], p["shares"], "gross_trim",
                                  {"asset": ASSETS.get(t, ("", t))[1], "gross_before": round(g, 3),
                                   "gross_limit": config.SLEEVE_MAX_GROSS}))
        return out


class TrendFollowing(_ETFSleeve):
    key = "quant"

    @staticmethod
    def rebalance_due(date, prev_date, inception):
        return _due(config.QUANT_REBALANCE)(date, prev_date, inception)

    @staticmethod
    def plan_rebalance(ledger, pos, hist, fill, nav, date):
        use = _usable(hist)
        rets = np.log(hist[use]).diff().dropna(how="all")
        raw, info = {}, {}
        for t in use:
            s, r = trend_signal(hist[t].dropna())
            v = _ann_vol(rets[t])
            if not np.isfinite(v):
                continue
            side = (pos[t]["shares"] > 0) - (pos[t]["shares"] < 0) if t in pos else 0
            s = _hysteresis(s, side)
            raw[t] = s / v / len(use)
            info[t] = {"trend_signal": round(s, 3), "volatility": round(v, 4), **r}
        w, est, k = scale_to_target(pd.Series(raw, dtype=float), rets, config.QUANT_TARGET_VOL)

        def facts(t):
            cls, name = ASSETS.get(t, ("Other", t))
            return {"asset": name, "asset_class": cls, **info.get(t, {}), "sleeve_vol_estimate": round(est, 4),
                    "vol_target": config.QUANT_TARGET_VOL, "rebalance": config.QUANT_REBALANCE, "sleeve_gross_after": round(float(w.abs().sum()), 3)}
        return _orders(pos, w, fill, nav, config.QUANT_BAND, "trend", facts), round(float(w.abs().sum()), 3)


class GlobalMacro(_ETFSleeve):
    key = "macro"

    @staticmethod
    def rebalance_due(date, prev_date, inception):
        return _due(config.MACRO_REBALANCE)(date, prev_date, inception)

    @staticmethod
    def plan_rebalance(ledger, pos, hist, fill, nav, date):
        use = _usable(hist)
        rets = np.log(hist[use]).diff().dropna(how="all")
        g = macro_regime(hist)
        raw, info = {}, {}
        for t in use:
            v = _ann_vol(rets[t])
            if not np.isfinite(v):
                continue
            tilt = macro_tilt(t, g)
            raw[t] = BUDGET.get(t, 0.25) * tilt / v
            info[t] = {"macro_tilt": round(tilt, 3), "volatility": round(v, 4)}
        w, est, k = scale_to_target(pd.Series(raw, dtype=float), rets, config.MACRO_TARGET_VOL)

        def facts(t):
            cls, name = ASSETS.get(t, ("Other", t))
            return {"asset": name, "asset_class": cls, **info.get(t, {}), "signals": g,
                    "sleeve_vol_estimate": round(est, 4), "vol_target": config.MACRO_TARGET_VOL,
                    "sleeve_gross_after": round(float(w.abs().sum()), 3)}
        return _orders(pos, w, fill, nav, config.MACRO_BAND, "macro", facts), round(float(w.abs().sum()), 3)

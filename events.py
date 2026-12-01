"""Event desk: simulated market shocks with four choices.

Every event is SIMULATED (a what-if, never real news). It is applied to the
fund's REAL positions at the latest close through a small factor model:

    position P&L = position value x (the move of the factor(s) it is exposed to)

A shock unfolds in two parts. The first part has already happened when the
desk sees the news, so every choice takes it. What happens next is uncertain:
the move either CONTINUES (a second leg in the same direction) or REBOUNDS
(part of it is recovered). The four choices change how much of the rest the
fund is exposed to, what it pays to act, and any hedge it adds:

  A  Stick to the rules   full exposure, no cost
  B  Cut risk in half     half exposure to what comes next, stressed trading costs
  C  Hedge                an event-specific hedge (pays a premium, pays off if the move continues)
  D  Lean in              1.5x exposure to what comes next, extra cost; breaks the mandate's spirit

Before choosing, the desk shows each choice's result in both paths, so the
range of what the fund could gain or lose is known. The path itself is drawn
at random (seeded by the event id) only after the choice is made.
"""
from __future__ import annotations

import hashlib
import random

import config
import replay

FACTORS = ["ca_eq", "us_eq", "intl_eq", "em_eq", "ca_bond", "us_bond", "us_long_bond", "gold", "commod", "oil",
           "usd", "eur", "jpy", "cad", "credit", "mom", "deal"]

ETF_FACTOR = {"XIU.TO": {"ca_eq": 1}, "SPY": {"us_eq": 1}, "EFA": {"intl_eq": 1}, "EEM": {"em_eq": 1},
              "XBB.TO": {"ca_bond": 1}, "IEF": {"us_bond": 1}, "TLT": {"us_long_bond": 1}, "GLD": {"gold": 1},
              "DBC": {"commod": 1}, "UUP": {"usd": 1}, "FXE": {"eur": 1}, "FXY": {"jpy": 1}, "FXC": {"cad": 1},
              "MNA": {"deal": 0.3, "us_eq": 0.2}}
SECTOR_TILT = {"Energy": {"oil": 0.6}, "Materials": {"gold": 0.3, "commod": 0.3}, "Financials": {"credit": 0.5},
               "Utilities": {"ca_bond": 0.5}, "Communication Services": {"ca_bond": 0.3},
               "Information Technology": {"us_eq": 0.4}}

# Severity scales every move in an event: mild, moderate, severe.
SEVERITY = {"mild": 0.6, "moderate": 1.0, "severe": 1.7}

# Each template: headline, background, full move per factor (moderate severity), the share of the move
# already in prices when the desk sees it, the chance the move continues, how much of it rebounds
# otherwise, and the hedge offered as choice C: (factor, notional as a share of NAV, premium as share of notional).
TEMPLATES = {
    "boc_surprise_hike": dict(
        headline="Bank of Canada surprises with a 50 bp hike as inflation re-accelerates",
        background="Core inflation prints well above target two months running and the Bank moves before the market expected.",
        move={"ca_bond": -0.035, "us_bond": -0.012, "us_long_bond": -0.025, "ca_eq": -0.04, "cad": 0.025,
              "credit": -0.02, "mom": -0.01},
        first=0.5, p_continue=0.45, rebound=0.5, hedge=("ca_bond", -0.30, 0.004),
        hedge_text="Short Canadian bonds (30% of NAV) to profit if yields keep climbing"),
    "oil_crash": dict(
        headline="Oil falls 25% in a week as a producer price war breaks out",
        background="Major producers abandon output cuts and flood the market; Canadian energy stocks and the loonie slide.",
        move={"oil": -0.25, "commod": -0.10, "ca_eq": -0.05, "cad": -0.03, "credit": -0.02, "mom": -0.03},
        first=0.6, p_continue=0.4, rebound=0.4, hedge=("oil", -0.10, 0.01),
        hedge_text="Short oil (10% of NAV) through futures-tracking ETFs"),
    "oil_spike": dict(
        headline="Oil jumps 30% after a major supply disruption in the Middle East",
        background="A key shipping route is closed; energy prices surge and inflation fears return.",
        move={"oil": 0.30, "commod": 0.12, "ca_eq": 0.01, "us_eq": -0.04, "intl_eq": -0.05, "gold": 0.04,
              "us_bond": -0.01, "cad": 0.015, "mom": 0.01},
        first=0.6, p_continue=0.35, rebound=0.6, hedge=("gold", 0.10, 0.002),
        hedge_text="Buy gold (10% of NAV) as a safe haven"),
    "tariff_escalation": dict(
        headline="US announces 25% tariffs on all Canadian imports",
        background="Talks break down and the US moves ahead with broad tariffs; Canada promises retaliation.",
        move={"ca_eq": -0.08, "cad": -0.04, "us_eq": -0.03, "ca_bond": 0.015, "credit": -0.03, "mom": -0.02},
        first=0.5, p_continue=0.4, rebound=0.55, hedge=("ca_eq", -0.20, 0.006),
        hedge_text="Buy TSX 60 put options covering 20% of NAV"),
    "credit_event": dict(
        headline="A large US regional lender fails; credit spreads blow out",
        background="Deposit flight topples a mid-sized bank and investors dump riskier debt.",
        move={"credit": -0.06, "us_eq": -0.07, "ca_eq": -0.05, "intl_eq": -0.06, "em_eq": -0.08,
              "us_bond": 0.025, "us_long_bond": 0.05, "gold": 0.03, "jpy": 0.03, "usd": 0.01, "deal": -0.03, "mom": -0.02},
        first=0.5, p_continue=0.4, rebound=0.6, hedge=("us_long_bond", 0.20, 0.0),
        hedge_text="Buy long-term Treasuries (20% of NAV) for a flight to safety"),
    "momentum_crash": dict(
        headline="Momentum crash: last year's losers rally 20% in a week",
        background="A sharp rotation into beaten-down stocks squeezes short sellers across the TSX.",
        move={"mom": -0.12, "ca_eq": 0.03, "us_eq": 0.02, "credit": 0.01},
        first=0.5, p_continue=0.35, rebound=0.4, hedge=("mom", 0.0, 0.0),
        hedge_text="Cover the riskiest shorts now (reduces short exposure by half)"),
    "hot_cpi": dict(
        headline="US inflation jumps to 5%; markets price in more rate hikes",
        background="A surprise in core services inflation sends yields to new highs.",
        move={"us_bond": -0.03, "us_long_bond": -0.07, "ca_bond": -0.02, "us_eq": -0.05, "ca_eq": -0.03,
              "intl_eq": -0.04, "em_eq": -0.05, "gold": -0.02, "usd": 0.02, "commod": 0.02},
        first=0.5, p_continue=0.45, rebound=0.5, hedge=("us_long_bond", -0.20, 0.0),
        hedge_text="Short long-term Treasuries (20% of NAV)"),
    "flash_crash": dict(
        headline="Flash crash: US stocks drop 8% in minutes before a partial recovery",
        background="An algorithmic sell-off overwhelms liquidity; spreads widen across every market.",
        move={"us_eq": -0.06, "ca_eq": -0.05, "intl_eq": -0.04, "em_eq": -0.05, "credit": -0.02, "jpy": 0.015,
              "mom": -0.02, "deal": -0.01},
        first=0.8, p_continue=0.25, rebound=0.75, hedge=("us_eq", -0.20, 0.008),
        hedge_text="Buy S&P 500 put options covering 20% of NAV"),
    "cad_plunge": dict(
        headline="Canadian dollar plunges to a 20-year low",
        background="A housing-led slowdown and rate-cut bets drive the loonie down 6% in two weeks.",
        move={"cad": -0.06, "usd": 0.02, "ca_eq": -0.02, "ca_bond": 0.01, "gold": 0.02},
        first=0.5, p_continue=0.45, rebound=0.5, hedge=("cad", -0.15, 0.001),
        hedge_text="Short the Canadian dollar (15% of NAV)"),
    "geopolitical": dict(
        headline="Military escalation in East Asia triggers a global flight to safety",
        background="Shipping lanes and chip supply chains are threatened; investors flee to bonds, gold and the yen.",
        move={"us_eq": -0.06, "intl_eq": -0.07, "em_eq": -0.10, "ca_eq": -0.04, "gold": 0.06, "jpy": 0.04,
              "usd": 0.02, "us_long_bond": 0.04, "oil": 0.08, "credit": -0.03, "mom": -0.02},
        first=0.5, p_continue=0.4, rebound=0.55, hedge=("gold", 0.15, 0.0),
        hedge_text="Buy gold (15% of NAV)"),
    "deal_break": dict(
        headline="Regulators move to block a pending takeover on the fund's deal list",
        background="The Competition Bureau signals it will challenge a deal; its target collapses toward pre-deal levels.",
        move={"deal": -0.25, "us_eq": -0.005},
        first=0.7, p_continue=0.5, rebound=0.6, hedge=("deal", 0.0, 0.0),
        hedge_text="Sell every merger-arbitrage position now and wait in cash"),
}

CHOICES = {
    "A": ("Stick to the rules",
          "No extra trading costs, keeps the fund's discipline, and captures any rebound in full.",
          "Fully exposed if the move keeps going."),
    "B": ("Cut risk in half",
          "Halves any further loss if the move continues.",
          "Pays stressed trading costs to sell and buy back, misses half of any rebound, and overrides the rules."),
    "C": ("Hedge",
          "Pays off if the move continues, while keeping the portfolio intact for a rebound.",
          "Costs a premium that is lost if markets recover, and the hedge may not match the fund's positions."),
    "D": ("Lean in",
          "Captures 1.5x any rebound: the biggest gain if the panic proves overdone.",
          "1.5x any further loss, extra trading costs, and it breaks the spirit of the risk limits."),
}


def _rng(seed: str) -> random.Random:
    return random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16))


def exposures(holdings: list[dict], sector_of) -> dict[str, dict[str, float]]:
    """Factor exposures in C$ per sleeve: {sleeve: {factor: dollars}} from real positions."""
    out: dict[str, dict[str, float]] = {}
    for h in holdings:
        s, t, v = h["sleeve"], h["ticker"], float(h["value"])
        e = out.setdefault(s, {})
        if t in ETF_FACTOR:
            loads = ETF_FACTOR[t]
        elif s == "merger_arb":
            loads = {"deal": 1.0, "ca_eq": 0.1}
        else:
            loads = {"ca_eq": 1.0, **SECTOR_TILT.get(sector_of(t), {})}
            if s == "equity_ls" or s == "":
                loads["mom"] = 0.5                       # longs are winners, shorts are losers
        for f, b in loads.items():
            e[f] = e.get(f, 0.0) + v * b
    return out


def _pnl(expo: dict[str, dict[str, float]], move: dict[str, float], k: float) -> dict[str, float]:
    return {s: sum(d.get(f, 0.0) * m * k for f, m in move.items()) for s, d in expo.items()}


def scenario(kind: str, severity: str, expo: dict, nav: float, gross: float) -> dict:
    """Each choice's result (total and per sleeve) if the move continues, and if it rebounds."""
    t = TEMPLATES[kind]
    k = SEVERITY[severity]
    first = _pnl(expo, t["move"], k * t["first"])
    cont = _pnl(expo, t["move"], k * (1 - t["first"]))                    # the second leg
    reb = _pnl(expo, t["move"], -k * t["rebound"])                          # partial recovery
    hf, hn, hp = t["hedge"]
    hedge_move = t["move"].get(hf, 0.0) * k
    out = {}
    for c in CHOICES:
        mult = {"A": 1.0, "B": 0.5, "C": 1.0, "D": 1.5}[c]
        cost = 0.0
        if c == "B":
            cost = 0.5 * gross * nav * (2 * config.ETF_COST_BPS / 1e4) * 3     # out and back in, at 3x normal cost
        if c == "D":
            cost = 0.5 * gross * nav * (config.ETF_COST_BPS / 1e4) * 3
        res = {}
        for path, rest in (("continues", cont), ("rebounds", reb)):
            sleeves = {s: first[s] + mult * rest[s] for s in first}
            extra = 0.0
            if c == "C":
                if kind == "momentum_crash":                                  # cover half the short book now
                    sleeves = {s: first[s] + rest[s] * (0.5 if s == "equity_ls" else 1.0) for s in first}
                elif kind == "deal_break":                                     # exit merger arbitrage now
                    sleeves = {s: first[s] + rest[s] * (0.0 if s == "merger_arb" else 1.0) for s in first}
                else:
                    leg = hedge_move * ((1 - t["first"]) if path == "continues" else -t["rebound"])
                    extra = hn * nav * leg - abs(hn) * nav * hp
            res[path] = {"total": round(sum(sleeves.values()) + extra - cost, 2),
                         "by_sleeve": {s: round(v, 2) for s, v in sleeves.items()},
                         "hedge": round(extra, 2), "cost": round(cost, 2)}
        out[c] = res
    return out


def _choice_costs(gross: float, nav: float) -> dict:
    return {"A": 0.0, "B": 0.5 * gross * nav * (2 * config.ETF_COST_BPS / 1e4) * 3, "C": 0.0,
            "D": 0.5 * gross * nav * (config.ETF_COST_BPS / 1e4) * 3}


def _replay_results(ev: dict, px, which: str) -> dict:
    """Each choice's result (per sleeve and total) for a replay, on either the real 'after' path or a hypothetical."""
    e = replay.EPISODES[ev["replay"]]
    h, nav, gross = ev["holdings"], ev["nav_at_event"], ev["gross_at_event"]
    r1 = replay.window_returns(px, *e["shock"])
    first = replay.pnl_by_sleeve(h, r1)
    if which == "actual":
        r2 = replay.window_returns(px, *e["after"])
    else:                                                     # half the shock again, or half of it recovered
        r2 = r1 * (0.5 if which == "continues" else -0.5)
    rest = replay.pnl_by_sleeve(h, r2)
    shorts = replay.pnl_by_sleeve([x for x in h if x["sleeve"] == "equity_ls" and float(x["value"]) < 0], r2)
    ht, hn, hp, _ = e["hedge"]
    costs = _choice_costs(gross, nav)
    out = {}
    for c in CHOICES:
        mult = {"A": 1.0, "B": 0.5, "C": 1.0, "D": 1.5}[c]
        sleeves = {s: first[s] + mult * rest.get(s, 0.0) for s in first}
        extra = 0.0
        if c == "C":
            if ht == "SHORTS":
                sleeves["equity_ls"] = sleeves.get("equity_ls", 0.0) - 0.5 * shorts.get("equity_ls", 0.0)
            else:
                extra = hn * nav * float(r2.get(ht, 0.0)) - abs(hn) * nav * hp
        out[c] = {"total": round(sum(sleeves.values()) + extra - costs[c], 2),
                  "by_sleeve": {s: round(v, 2) for s, v in sleeves.items()}, "hedge": round(extra, 2),
                  "cost": round(costs[c], 2)}
    return out, sum(first.values()), sum(rest.values())


def new_replay(event_id: str, holdings: list[dict], nav: float, px, which: int | None = None) -> dict:
    r = _rng(event_id + ":replay")
    i = which if which is not None else r.randrange(len(replay.EPISODES))
    e = replay.EPISODES[i]
    gross = sum(abs(float(x["value"])) for x in holdings) / nav if nav else 0.0
    ev = {"id": event_id, "kind": "replay", "replay": i, "severity": "historical", "simulated": True,
          "headline": e["headline"], "background": e["background"], "p_continue": 0.45,
          "nav_at_event": round(nav, 2), "gross_at_event": round(gross, 3),
          "holdings": [{"ticker": x["ticker"], "value": float(x["value"]), "sleeve": x["sleeve"]} for x in holdings],
          "status": "open"}
    cont, first, _ = _replay_results(ev, px, "continues")
    reb, _, _ = _replay_results(ev, px, "rebounds")
    ev["already_in_prices"] = round(first, 2)
    choices = []
    for c, (name, good, bad) in CHOICES.items():
        if c == "C":
            name = f"Hedge: {e['hedge'][3][0].lower()}{e['hedge'][3][1:]}"
        lo, hi = sorted([cont[c]["total"], reb[c]["total"]])
        choices.append({"key": c, "name": name, "benefit": good, "flaw": bad, "worst": lo, "best": hi,
                        "if_continues": cont[c]["total"], "if_rebounds": reb[c]["total"]})
    ev["choices"] = choices
    ev["note"] = ("Modelled on a real past crisis, applied to today's positions with real historical prices. "
                  "Which crisis, and what really happened next, is revealed after the choice.")
    return ev


def new_event(event_id: str, holdings: list[dict], sector_of, nav: float, kind: str | None = None,
              severity: str | None = None, px=None) -> dict:
    r = _rng(event_id)
    if px is not None and (kind == "replay" or (kind is None and r.random() < 0.7)):
        return new_replay(event_id, holdings, nav, px)
    kinds = list(TEMPLATES)
    has_deals = any(h["sleeve"] == "merger_arb" and h["ticker"] != config.ARB_ETF for h in holdings)
    if not has_deals:
        kinds.remove("deal_break")
    kind = kind or r.choice(kinds)
    severity = severity or r.choices(list(SEVERITY), weights=[0.4, 0.4, 0.2])[0]
    expo = exposures(holdings, sector_of)
    gross = sum(abs(float(h["value"])) for h in holdings) / nav if nav else 0.0
    t = TEMPLATES[kind]
    sc = scenario(kind, severity, expo, nav, gross)
    choices = []
    for c, (name, good, bad) in CHOICES.items():
        if c == "C":
            name, good = f"Hedge: {t['hedge_text'][0].lower()}{t['hedge_text'][1:]}", CHOICES["C"][1]
        lo, hi = sorted([sc[c]["continues"]["total"], sc[c]["rebounds"]["total"]])
        choices.append({"key": c, "name": name, "benefit": good, "flaw": bad, "worst": lo, "best": hi,
                        "if_continues": sc[c]["continues"]["total"], "if_rebounds": sc[c]["rebounds"]["total"]})
    return {"id": event_id, "kind": kind, "severity": severity, "simulated": True,
            "headline": t["headline"], "background": t["background"],
            "p_continue": t["p_continue"], "nav_at_event": round(nav, 2), "gross_at_event": round(gross, 3),
            "already_in_prices": round(sum(_pnl(expo, t["move"], SEVERITY[severity] * t["first"]).values()), 2),
            "choices": choices, "scenarios": sc, "status": "open"}


def decide(ev: dict, choice: str, px=None) -> dict:
    """Settle the event. A replay uses what really happened next; a synthetic shock draws its path
    (seeded by the event id, so it does not depend on the choice)."""
    choice = choice.upper()
    if choice not in CHOICES:
        raise ValueError("choice must be A, B, C or D")
    if ev.get("kind") == "replay":
        res_all, first, rest = _replay_results(ev, px, "actual")
        path = "continues" if (rest < 0) == (first < 0) else "rebounds"
        res = res_all[choice]
        best = max(res_all, key=lambda c: res_all[c]["total"])
        rep = {"A": 2, "B": 0, "C": 1, "D": -3}[choice] + (2 if res["total"] >= 0 else -1)
        e = replay.EPISODES[ev["replay"]]
        ev.update({"status": "decided", "choice": choice, "path": path, "result": res["total"],
                   "by_sleeve": res["by_sleeve"], "hedge_pnl": res["hedge"], "cost": res["cost"],
                   "best_choice_in_hindsight": best, "reputation_change": rep, "revealed": e["name"],
                   "all_results": {c: v["total"] for c, v in res_all.items()},
                   "window": {"shock": e["shock"], "after": e["after"]}})
        return ev
    path = "continues" if _rng(ev["id"] + ":path").random() < ev["p_continue"] else "rebounds"
    res = ev["scenarios"][choice][path]
    best = max(ev["scenarios"], key=lambda c: ev["scenarios"][c][path]["total"])
    rep = {"A": 2, "B": 0, "C": 1, "D": -3}[choice] + (2 if res["total"] >= 0 else -1)
    ev.update({"status": "decided", "choice": choice, "path": path, "result": res["total"],
               "by_sleeve": res["by_sleeve"], "hedge_pnl": res["hedge"], "cost": res["cost"],
               "best_choice_in_hindsight": best, "reputation_change": rep})
    return ev

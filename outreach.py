"""Outreach division: simulated investor prospects, pitch meetings and allocation decisions.

Every prospect is FICTIONAL (generated names, clearly labelled). A pitch is scored
from the fund's REAL record (track-record length, return over cash, Sharpe, worst
drop, correlation with the market), the desk's reputation from past events, and
how well the fund fits what this kind of investor cares about, plus some
meeting-to-meeting chance. The score decides the outcome:

    below 0.40   decline (revisit after more track record)
    0.40 - 0.52  small test allocation (25% of the ask)
    0.52 - 0.70  partial allocation (50-75%), or a fee negotiation the manager answers
    0.70 - 0.85  the full ask
    above 0.85   an upsized allocation (125% of the ask)

New money arrives on the first trading day of the next month, like a real fund's
monthly subscription day, and buys in at that day's NAV, so it never counts as
performance.
"""
from __future__ import annotations

import hashlib
import math
import random

TYPES = {
    "family_office": dict(label="Single-family office", ask=(250_000, 1_500_000),
                          wants={"return": 0.35, "diversify": 0.25, "track": 0.15, "drawdown": 0.15, "reputation": 0.10},
                          fee_sensitive=False),
    "endowment": dict(label="University endowment", ask=(500_000, 3_000_000),
                      wants={"track": 0.30, "sharpe": 0.25, "diversify": 0.20, "reputation": 0.15, "drawdown": 0.10},
                      fee_sensitive=True),
    "pension": dict(label="Pension plan", ask=(1_000_000, 5_000_000),
                    wants={"track": 0.40, "drawdown": 0.25, "sharpe": 0.15, "reputation": 0.20},
                    fee_sensitive=True),
    "fund_of_funds": dict(label="Fund of hedge funds", ask=(500_000, 2_000_000),
                          wants={"sharpe": 0.35, "diversify": 0.30, "track": 0.20, "reputation": 0.15},
                          fee_sensitive=True),
    "hnw": dict(label="High-net-worth individual", ask=(100_000, 500_000),
                wants={"return": 0.50, "reputation": 0.25, "drawdown": 0.25}, fee_sensitive=False),
    "advisor": dict(label="Wealth-advisor platform", ask=(250_000, 1_000_000),
                    wants={"drawdown": 0.30, "sharpe": 0.25, "reputation": 0.25, "track": 0.20},
                    fee_sensitive=True),
}
# Minimum LIVE track record (months) before each kind of investor will commit money, and what their
# due diligence needs. Institutions also want audited statements and an independent administrator,
# which a fund has only after its first year.
MIN_TRACK = {"hnw": 0, "family_office": 6, "advisor": 12, "fund_of_funds": 12, "endowment": 24, "pension": 36}
DILIGENCE = {
    "hnw": "Must qualify as an accredited investor (in Ontario, roughly C$1M of financial assets); reads the offering memorandum.",
    "family_office": "Wants six months of live results, a call with the manager, and the offering memorandum.",
    "advisor": "Needs a year of live results, an independent administrator, and platform approval.",
    "fund_of_funds": "Runs operational due diligence: audited financials, administrator, prime broker, compliance.",
    "endowment": "Investment committee approval; at least two years of live results and audited financials.",
    "pension": "At least three years of live results, institutional-grade operations, and capacity for a large ticket.",
}

FIRST = ["Cedar Row", "Northgate", "Harbourline", "Juniper Ridge", "Glenmore", "Bayfield", "Whitestone", "Kestrel",
         "Ashbury", "Lakeview Crest", "Birchmount", "Stonehaven", "Larkspur", "Riverbend", "Thornbury", "Westmere"]
SUFFIX = {"family_office": "Family Office", "endowment": "University Endowment", "pension": "Employees' Pension Plan",
          "fund_of_funds": "Multi-Manager Partners", "hnw": "Private Client", "advisor": "Wealth Partners"}
QUESTIONS = {
    "return": "What return should we expect over a full cycle, after fees?",
    "diversify": "How does this behave when stocks fall? Show me the correlation.",
    "track": "Your record is short. Why should we trust a backtest?",
    "drawdown": "What is the worst loss you would expect, and what happens then?",
    "sharpe": "Walk us through risk-adjusted returns by strategy.",
    "reputation": "Tell us about a decision under stress and how you handled it.",
}

NEGOTIATION = {
    "A": ("Accept 1.5% and 15%",
          "Secures the full allocation and builds the relationship.",
          "Lower fees on this money, and other investors may ask for the same terms."),
    "B": ("Counter at 1.75% and 17.5%",
          "Keeps more of the fee if they agree.",
          "About an even chance they walk away or cut the allocation in half."),
    "C": ("Hold firm at 2% and 20%",
          "Protects the fee structure and signals confidence.",
          "They are likely to commit only a small test allocation, or decline."),
    "D": ("Offer a founders' share class: 1% and 10% for a two-year lock-up",
          "Locks the money in for two years, so the fund can ride out bad stretches.",
          "The lowest fees of any option, and the lock-up leads them to commit about 25% less."),
}


def _rng(seed: str) -> random.Random:
    return random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16))


def new_prospect(pid: str, used_names: set[str], months: float = 99.0) -> dict:
    """Investors who could actually commit are three times as likely to take the meeting."""
    r = _rng(pid)
    kinds = list(TYPES)
    kind = r.choices(kinds, weights=[3 if months >= MIN_TRACK[k] else 1 for k in kinds])[0]
    t = TYPES[kind]
    for _ in range(50):
        name = f"{r.choice(FIRST)} {SUFFIX[kind]}"
        if name not in used_names:
            break
    lo, hi = t["ask"]
    ask = round(r.uniform(lo, hi) / 50_000) * 50_000
    return {"id": pid, "name": name, "fictional": True, "type": kind, "type_label": t["label"],
            "ask": ask, "priorities": t["wants"], "fee_sensitive": t["fee_sensitive"], "status": "prospect",
            "min_track_months": MIN_TRACK[kind], "diligence": DILIGENCE[kind]}


def score(prospect: dict, record: dict, reputation: float, seed: str) -> tuple[float, dict]:
    """0-1 fit score and the contribution of each factor, from the fund's real record."""
    months = record["months"]
    f = {
        "track": min(1.0, months / 36),
        "return": max(0.0, min(1.0, 0.5 + (record["ann_return"] - record["cash"]) / 0.10)),
        "sharpe": max(0.0, min(1.0, record["sharpe"] / 1.5)) if record["sharpe"] == record["sharpe"] else 0.3,
        "drawdown": max(0.0, min(1.0, 1 + record["max_drawdown"] / 0.20)),
        "diversify": max(0.0, min(1.0, 1 - abs(record["corr_xiu"]))) if record["corr_xiu"] == record["corr_xiu"] else 0.5,
        "reputation": max(0.0, min(1.0, reputation / 100)),
    }
    if months < 3:                                    # too short to mean much: lean on the published backtest, discounted
        f["sharpe"] = 0.5 * f["sharpe"] + 0.5 * max(0.0, min(1.0, record["backtest_sharpe"] / 1.5)) * 0.6
    w = prospect["priorities"]
    base = sum(w[k] * f[k] for k in w)
    chemistry = _rng(seed + ":meeting").gauss(0, 0.08)
    s = max(0.0, min(1.0, 0.15 + 0.85 * base + chemistry))
    return s, {"factors": {k: round(v, 3) for k, v in f.items()}, "weights": w, "chemistry": round(chemistry, 3),
               "score": round(s, 3)}


def decide(prospect: dict, s: float, aum: float, months: float = 99.0) -> dict:
    """Outcome from the score. Caps any one investor at 40% of the fund after the money arrives."""
    ask = prospect["ask"]
    cap = 0.4 * aum / 0.6                             # x / (aum + x) <= 40%
    need = prospect.get("min_track_months", 0)
    if months < need:
        wait = max(1, round(need - months))
        return {"outcome": "introduction only", "amount": 0,
                "note": (f"A good first meeting, but their minimum is {need} months of live results and the fund has "
                         f"{months:.0f}. They asked to stay in touch and revisit in about {wait} months."
                         + (" They liked the pitch." if s >= 0.6 else ""))}
    if s < 0.40:
        out = {"outcome": "declined", "amount": 0,
               "note": "Too early: they asked to revisit after more of a live track record."}
    elif s < 0.52:
        out = {"outcome": "test allocation", "amount": round(0.25 * ask, -4),
               "note": "A small test allocation while they watch the live record."}
    elif s < 0.70 and prospect["fee_sensitive"] and ask >= 500_000:
        out = {"outcome": "negotiation", "amount": 0,
               "note": "They will commit the full ask if the fees come down from 2% and 20% to 1.5% and 15%."}
    elif s < 0.70:
        share = 0.5 + (s - 0.52) / 0.18 * 0.25
        out = {"outcome": "partial allocation", "amount": round(share * ask, -4),
               "note": f"They committed about {share:.0%} of what they first discussed."}
    elif s < 0.85:
        out = {"outcome": "full allocation", "amount": ask, "note": "They committed the full amount discussed."}
    else:
        out = {"outcome": "upsized allocation", "amount": round(1.25 * ask, -4),
               "note": "Strong meeting: they raised the commitment by a quarter."}
    if out["amount"] > cap:
        out["amount"] = math.floor(cap / 10_000) * 10_000
        out["note"] += " Trimmed so no single investor is more than 40% of the fund."
    return out


def negotiate(pitch: dict, choice: str) -> dict:
    choice = choice.upper()
    if choice not in NEGOTIATION:
        raise ValueError("choice must be A, B, C or D")
    ask = pitch["prospect"]["ask"]
    r = _rng(pitch["id"] + ":negotiation")
    x = r.random()
    if choice == "A":
        amt, fees, rep, note = ask, "1.5% and 15%", 2, "They accepted and committed the full amount."
    elif choice == "B":
        if x < 0.5:
            amt, fees, rep, note = ask, "1.75% and 17.5%", 1, "They accepted the counter and committed the full amount."
        elif x < 0.8:
            amt, fees, rep, note = round(0.5 * ask, -4), "1.75% and 17.5%", 0, "They accepted the terms but halved the allocation."
        else:
            amt, fees, rep, note = 0, "", -1, "They walked away."
    elif choice == "C":
        if x < 0.35:
            amt, fees, rep, note = round(0.25 * ask, -4), "2% and 20%", 0, "They made a small test allocation at full fees."
        else:
            amt, fees, rep, note = 0, "", -1, "They declined at full fees."
    else:
        amt, fees, rep, note = round(0.75 * ask, -4), "1% and 10%, two-year lock-up", 2, \
            "They took the founders' class and committed about three quarters of the ask, locked up for two years."
    cap = 0.4 * pitch["aum_at_pitch"] / 0.6
    if amt > cap:
        amt, note = math.floor(cap / 10_000) * 10_000, note + " Trimmed so no single investor is more than 40% of the fund."
    pitch.update({"status": "committed" if amt else "declined", "choice": choice, "amount": amt, "fees": fees,
                  "reputation_change": rep, "note": note})
    return pitch

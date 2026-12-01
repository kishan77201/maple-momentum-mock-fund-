"""Trade rationales. The rules already made the decision; this only explains it.

The LLM sees ONLY the trade's fact record and must not add anything else.
If the API key is missing or a call fails, a template writes the rationale.
"""
from __future__ import annotations

import json
import os

import config

SYSTEM_PROMPT = (
    "You write trade rationales for the trade log of a rules-based paper hedge fund "
    f"({config.FUND_NAME}: four strategy books — global macro and trend-following quantitative "
    "trading across ETFs, a TSX 60 long/short equity book, and merger arbitrage). The fund's rules made "
    "this trade; the 'strategy' fact says which book it belongs to, and weights are shares of that book. "
    "you explain it. Use ONLY the facts in the JSON you are given. Do not mention news, "
    "earnings, company fundamentals, forecasts, or anything not in the facts. "
    "Write 2-3 plain sentences: what was done, which mandate rule triggered it, and "
    "the key numbers behind it (format percentages like 12.3%). No hype, no advice."
)


def _pct(x):
    return f"{x:.1%}" if isinstance(x, (int, float)) else "n/a"


def template(f: dict) -> str:
    text = _template(f)
    if f.get("strategy"):
        text = text.replace("of NAV", f"of the {f['strategy'].lower()} book")
    sc = None if f.get("strategy") in ("Global macro", "Quantitative trading", "Merger arbitrage") else f.get("exposure_scale")
    if sc is not None and sc < 0.999:
        text += (f" Sized at {sc:.0%} of a normal position because the volatility target cut exposure "
                 f"(estimated book volatility {_pct(f.get('book_vol_estimate'))} vs a "
                 f"{_pct(f.get('vol_target'))} target).")
    if f.get("note"):
        text += f" Note: {f['note']}."
    return text


def _template(f: dict) -> str:
    t, sh, px = f["ticker"], f.get("shares", 0), f.get("fill_price", 0)
    rule, act = f["rule"], f.get("action", f.get("side", ""))
    did = {"BUY": "Bought", "SELL": "Sold", "SHORT": "Shorted", "COVER": "Covered"}.get(act, act)
    head = f"{did} {sh:,} shares of {t} at ${px:,.2f}"
    if rule in ("new_long", "new_position"):
        return (f"{head} ({_pct(f.get('weight_after'))} of NAV). It ranked #{f.get('eligible_rank')} of the "
                f"{f.get('n_eligible')} stocks above their 200-day average on risk-adjusted momentum "
                f"(12-1 momentum {f.get('momentum_12_1', 0):+.1%}, volatility {_pct(f.get('volatility'))}, "
                f"score {f.get('score')}), filling an open long slot.")
    if rule == "new_short":
        return (f"{head} ({_pct(abs(f.get('weight_after') or 0))} of NAV short). It closed below its 200-day "
                f"average and ranked #{f.get('short_rank')} weakest of {f.get('n_short_candidates')} downtrend "
                f"stocks on risk-adjusted momentum (12-1 momentum {f.get('momentum_12_1', 0):+.1%}, score "
                f"{f.get('score')}), filling an open short slot.")
    if rule in ("exit_long", "exit", "cover_short"):
        return f"{head} at the monthly rebalance: {f.get('reason')}."
    if rule == "resize":
        side = "long" if f.get("position") == "long" else "short"
        return (f"{head} to move the {side} position from {_pct(abs(f.get('weight_before') or 0))} back toward "
                f"its {_pct(abs(f.get('target_weight') or 0))} target weight; it still qualifies, so it stays "
                f"in the book.")
    if rule == "hedge":
        if act == "COVER" and not f.get("hedge_weight"):
            return f"{head}, closing the index hedge: {f.get('reason')}."
        return (f"{head} as the index hedge. Before hedging, the book's net exposure would have been "
                f"{_pct(f.get('net_exposure_before_hedge'))}, above the {_pct(f.get('net_exposure_limit'))} "
                f"limit, so the fund holds a {_pct(abs(f.get('hedge_weight') or 0))} short in XIU.")
    if rule == "trailing_stop":
        return (f"{head}. Its previous close of ${f.get('prev_close'):,.2f} was {_pct(f.get('drop_from_peak'))} "
                f"below its ${f.get('peak_close_since_purchase'):,.2f} peak since purchase, breaching the "
                f"{_pct(f.get('stop_level'))} trailing stop.")
    if rule == "short_stop":
        return (f"{head}, closing the short. Its previous close of ${f.get('prev_close'):,.2f} was "
                f"{_pct(f.get('rise_from_low'))} above its ${f.get('low_close_since_short'):,.2f} low since "
                f"shorting, breaching the {_pct(f.get('stop_level'))} squeeze stop; it can be shorted again only "
                f"at the next rebalance.")
    if rule == "trim":
        return (f"{head} after the position drifted to {_pct(f.get('weight_before'))} of NAV, above the "
                f"{_pct(f.get('trim_trigger'))} trim trigger, bringing it back to {_pct(f.get('weight_after'))}.")
    if rule == "short_trim":
        return (f"{head} after the short grew to {_pct(abs(f.get('weight_before') or 0))} of NAV, above the "
                f"{_pct(f.get('short_trim_limit'))} short-size limit, bringing it back to "
                f"{_pct(abs(f.get('weight_after') or 0))}.")
    if rule.startswith(("trend_", "macro_")):
        head = f"{did} {sh:,} shares of {t} ({f.get('asset', t)}) at ${px:,.2f}"
    if rule.startswith("trend_"):
        sig = f.get("trend_signal", 0) or 0
        rets = ", ".join(f"{k.split('_')[1]} {f[k]:+.1%}" for k in ("return_1m", "return_3m", "return_6m", "return_12m")
                         if isinstance(f.get(k), (int, float)))
        if rule == "trend_close":
            return (f"{head}, closing the trend position: its trend signal moved to "
                    f"{sig:+.2f} on a -1 to +1 scale (returns {rets}), so the rules no longer hold it in that direction.")
        side = "long" if (f.get("target_weight") or 0) > 0 else "short"
        return (f"{head}. Its trend signal is {sig:+.2f} on a "
                f"-1 to +1 scale (returns {rets}), so the rules hold it {side} at {_pct(abs(f.get('target_weight') or 0))} "
                f"of the book (was {f.get('weight_before', 0):+.1%}), sized for a {_pct(f.get('vol_target'))} "
                f"volatility target (estimated book volatility {_pct(f.get('sleeve_vol_estimate'))}).")
    if rule.startswith("macro_"):
        g = f.get("signals") or {}
        sl = g.get("yield_curve_slope_pct")
        sig = (f"growth {g.get('growth', 0):+.2f}, inflation {g.get('inflation', 0):+.2f}, yield curve "
               f"{g.get('curve', 0):+.2f}" + (f" (10-year minus 3-month {sl:+.2f} pts)" if sl is not None else "")
               + f", US dollar {g.get('dollar', 0):+.2f}")
        if rule == "macro_close":
            return (f"{head}, closing the position: the economic signals ({sig}) set its tilt "
                    f"to {f.get('macro_tilt', 0):+.2f}, which no longer supports holding it.")
        return (f"{head}. The economic signals ({sig}, each -1 to +1) "
                f"set its tilt at {f.get('macro_tilt', 0):+.2f}, so the target is {f.get('target_weight', 0):+.1%} of the "
                f"book (was {f.get('weight_before', 0):+.1%}), sized for a {_pct(f.get('vol_target'))} volatility target.")
    if rule in ("deal_entry", "deal_resize"):
        if f.get("leg") == "hedge":
            return (f"{head} as the hedge leg of {f.get('deal')}: the offer is paid partly in the buyer's shares "
                    f"({f.get('stock_ratio')} per target share), so shorting them locks in the deal spread.")
        offer = f"${f.get('cash_per_share', 0):,.2f} cash" if f.get("cash_per_share") else ""
        if f.get("stock_ratio"):
            offer += (" plus " if offer else "") + f"{f.get('stock_ratio')} buyer shares"
        return (f"{head} for the merger arbitrage book: {f.get('deal')} ({offer} per share, announced "
                f"{f.get('announced')}, expected to close {f.get('expected_close') or 'date not given'}). The gross spread "
                f"to the offer was {_pct(f.get('gross_spread'))}; target size {_pct(f.get('target_weight'))} of the book.")
    if rule in ("deal_exit", "deal_break_stop"):
        what = f"exiting {f.get('deal')}" if f.get("deal") else "exiting the position"
        return f"{head}, {what}: {f.get('reason')}."
    if rule == "short_recall":
        return f"{head}, closing the short because {f.get('reason')}. It can be shorted again at a later rebalance."
    if rule == "gross_trim":
        return (f"{head}. Price moves took the book's long plus short positions to {f.get('gross_before', 0):.2f}x its "
                f"capital, above 110% of the {f.get('gross_limit', 0):g}x limit, so every position was scaled back "
                f"to the limit.")
    if rule == "arb_etf":
        return (f"{head} of the IQ Merger Arbitrage ETF, which holds the merger arbitrage book's capital not committed "
                f"to individual deals ({f.get('live_deals', 0)} live deals; target {_pct(f.get('target_weight'))} of the book).")
    return f"{head} under rule '{rule}'."


def _llm(f: dict) -> str:
    import anthropic

    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=config.LLM_MODEL, max_tokens=250, system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": json.dumps(f, default=float)}])
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def make_explainer(use_llm: bool):
    """Returns explain(facts) -> str."""
    use_llm = use_llm and bool(os.environ.get("ANTHROPIC_API_KEY"))

    def explain(f: dict) -> str:
        if use_llm:
            try:
                return _llm(f)
            except Exception as e:  # never let an API hiccup stop the fund
                return template(f) + f" [template used: AI call failed ({type(e).__name__})]"
        return template(f)

    return explain

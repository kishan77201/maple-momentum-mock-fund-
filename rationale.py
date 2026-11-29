"""Trade rationales. The rules already made the decision; this only explains it.

The LLM sees ONLY the trade's fact record and must not add anything else.
If the API key is missing or a call fails, a template writes the rationale.
"""
from __future__ import annotations

import json
import os

import config

SYSTEM_PROMPT = (
    "You write trade rationales for the trade log of a rules-based paper fund "
    f"({config.FUND_NAME}, benchmark S&P/TSX 60). The fund's rules made this trade; "
    "you explain it. Use ONLY the facts in the JSON you are given. Do not mention news, "
    "earnings, company fundamentals, forecasts, or anything not in the facts. "
    "Write 2-3 plain sentences: what was done, which mandate rule triggered it, and "
    "the key numbers behind it (format percentages like 12.3%). No hype, no advice."
)


def _pct(x):
    return f"{x:.1%}" if isinstance(x, (int, float)) else "n/a"


def template(f: dict) -> str:
    text = _template(f)
    sc = f.get("exposure_scale")
    if sc is not None and sc < 0.999:
        text += (f" Sized at {sc:.0%} of a normal position because the volatility target cut exposure "
                 f"(estimated portfolio volatility {_pct(f.get('portfolio_vol_estimate'))} vs a "
                 f"{_pct(f.get('vol_target'))} target).")
    if f.get("note"):
        text += f" Note: {f['note']}."
    return text


def _template(f: dict) -> str:
    t, sh, px = f["ticker"], f.get("shares", 0), f.get("fill_price", 0)
    rule = f["rule"]
    if rule == "new_position":
        return (f"Bought {sh:,} shares of {t} at ${px:,.2f} ({_pct(f.get('weight_after'))} of NAV). "
                f"It ranked #{f.get('eligible_rank')} of the {f.get('n_eligible')} stocks above their "
                f"200-day average on risk-adjusted momentum (12-1 momentum {f.get('momentum_12_1', 0):+.1%}, "
                f"volatility {_pct(f.get('volatility'))}, score {f.get('score')}), filling an open slot.")
    if rule == "exit":
        return (f"Sold all {sh:,} shares of {t} at ${px:,.2f} at the monthly rebalance: "
                f"{f.get('reason')}.")
    if rule == "resize":
        verb = "Bought" if f["side"] == "BUY" else "Sold"
        return (f"{verb} {sh:,} shares of {t} at ${px:,.2f} to move it from {_pct(f.get('weight_before'))} "
                f"back toward its {_pct(f.get('target_weight'))} target weight; it still ranks "
                f"#{f.get('eligible_rank')} among eligible stocks, inside the #{f.get('sell_buffer_rank')} "
                f"sell buffer, so it stays in the portfolio.")
    if rule == "trailing_stop":
        return (f"Sold all {sh:,} shares of {t} at ${px:,.2f}. Its previous close of "
                f"${f.get('prev_close'):,.2f} was {_pct(f.get('drop_from_peak'))} below its "
                f"${f.get('peak_close_since_purchase'):,.2f} peak since purchase, breaching the "
                f"{_pct(f.get('stop_level'))} trailing stop; it can re-enter only at the next rebalance.")
    if rule == "trim":
        return (f"Sold {sh:,} shares of {t} at ${px:,.2f} after it drifted to {_pct(f.get('weight_before'))} "
                f"of NAV, above the {_pct(f.get('trim_trigger'))} trim trigger, bringing it back to "
                f"{_pct(f.get('weight_after'))}.")
    return f"{f['side']} {sh:,} shares of {t} at ${px:,.2f} under rule '{rule}'."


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

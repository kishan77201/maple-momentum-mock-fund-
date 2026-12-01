"""The desk: simulated market shocks (events.py) and investor outreach (outreach.py).

Files (all in desk/, committed to the repo):
  state.json            reputation (0-100, starts at 50), when the last event and pitch happened
  events/<id>.json      a shock, its four choices, and, once decided, the choice and result
  pitches/<id>.json     a pitch meeting, the decision, and any negotiation

Commands (python run.py desk ...):
  status                       what is open, the reputation, money booked so far
  roll                         the weekly random draw: maybe a shock, maybe a pitch
  event [--kind K --severity S] start a shock now
  pitch                        hold a pitch meeting now with the next prospect
  choose <id> <A|B|C|D>        answer an open shock or fee negotiation

Results are BOOKED into the fund on the next trading day's open run (fund.py
calls book_pending): an event's gain or loss is added to the strategies' cash
as simulated "Event" P&L, and committed money arrives on the first trading day
of the next month as a subscription. Everything here is labelled simulated.
"""
from __future__ import annotations

import glob
import json
import math
import os

import numpy as np
import pandas as pd

import config
import events
import outreach
from ledger import Ledger
from universe import sector_of

DIR = "desk"


def _path(*p):
    return os.path.join(DIR, *p)


def _load(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path) as fh:
        return json.load(fh)


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(obj, fh, indent=1, default=float)


def _prices():
    from data import _read_cache
    return _read_cache()


def state() -> dict:
    return _load(_path("state.json"), {"reputation": 50.0, "last_event": None, "last_pitch": None, "prospects": []})


def all_events() -> list[dict]:
    return [_load(p) for p in sorted(glob.glob(_path("events", "*.json")))]


def all_pitches() -> list[dict]:
    return [_load(p) for p in sorted(glob.glob(_path("pitches", "*.json")))]


def today() -> pd.Timestamp:
    return pd.Timestamp.now(tz="America/Toronto").tz_localize(None).normalize()


def active() -> tuple[str, str] | None:
    """The ledger that is trading now: the live fund once it has a NAV, else the beta."""
    for name, path in (("live", config.DB_PATH), ("beta", config.BETA_DB)):
        if os.path.exists(path):
            led = Ledger(path)
            n = led.db.execute("SELECT COUNT(*) FROM nav").fetchone()[0]
            led.db.close()
            if n:
                return name, path
    return None


def _closed_date(led: Ledger) -> str:
    last = led.last_nav_date()
    if last and led.get("provisional") == last:
        r = led.db.execute("SELECT MAX(date) FROM nav WHERE date < ?", (last,)).fetchone()[0]
        return r or last
    return last


def snapshot(path: str) -> dict:
    """Positions and NAV at the latest close."""
    led = Ledger(path)
    d = _closed_date(led)
    h = pd.read_sql("SELECT ticker, value, sleeve, sector FROM holdings_daily WHERE date=?", led.db, params=(d,))
    nav = led.db.execute("SELECT nav FROM nav WHERE date=?", (d,)).fetchone()[0]
    led.db.close()
    return {"date": d, "nav": float(nav), "holdings": h.to_dict("records")}


def record(path: str) -> dict:
    """The fund's real record, as an investor would see it."""
    from report import load_series
    led = Ledger(path)
    nav = load_series(led.db)
    led.db.close()
    r = nav["nav"].pct_change().dropna()
    b = nav["benchmark"].pct_change().dropna()
    days = len(nav)
    ann = (nav["nav"].iloc[-1] / config.START_CAPITAL) ** (252 / max(days, 1)) - 1 if days > 20 else \
        nav["nav"].iloc[-1] / config.START_CAPITAL - 1
    vol = r.std() * math.sqrt(252) if len(r) > 5 else float("nan")
    try:
        import hqbuild
        bt = next((c["sharpe"] for c in hqbuild.comparison() if c.get("current")), 0.0) or 0.0
    except Exception:  # noqa: BLE001
        bt = 0.0
    cash = 0.03
    try:
        from data import _read_cache, add_canada_rate
        px = add_canada_rate(_read_cache())
        if px is not None and config.RATE_TICKER in px:
            cash = float(px[config.RATE_TICKER].dropna().iloc[-1]) / 100
    except Exception:  # noqa: BLE001
        pass
    return {"days": days, "months": round(days / 21, 1), "ann_return": float(ann), "cash": cash,
            "sharpe": float((r.mean() * 252 - cash) / vol) if vol and vol == vol else float("nan"),
            "max_drawdown": float((nav["nav"] / nav["nav"].cummax() - 1).min()),
            "corr_xiu": float(r.corr(b.reindex(r.index))) if len(r) > 5 else float("nan"),
            "aum": float(nav["aum"].iloc[-1]) if "aum" in nav else float(nav["nav"].iloc[-1]),
            "backtest_sharpe": float(bt)}


# ---------------------------------------------------------------- shocks
def start_event(kind=None, severity=None) -> dict:
    act = active()
    if not act:
        raise SystemExit("The fund has not started trading yet, so there is nothing for a shock to hit.")
    name, path = act
    snap = snapshot(path)
    eid = f"{today():%Y-%m-%d}-ev{len(all_events()) + 1}"
    ev = events.new_event(eid, snap["holdings"], sector_of, snap["nav"], kind, severity, px=_prices())
    ev.update({"ledger": name, "created": f"{today():%Y-%m-%d}", "positions_as_of": snap["date"]})
    _save(_path("events", f"{eid}.json"), ev)
    st = state()
    st["last_event"] = ev["created"]
    _save(_path("state.json"), st)
    return ev


def choose(item_id: str, choice: str) -> dict:
    st = state()
    p = _path("events", f"{item_id}.json")
    if os.path.exists(p):
        ev = _load(p)
        if ev["status"] != "open":
            raise SystemExit(f"{item_id} was already decided ({ev['choice']}).")
        ev = events.decide(ev, choice, px=_prices())
        ev["decided_on"] = f"{today():%Y-%m-%d}"
        _save(p, ev)
        st["reputation"] = max(0.0, min(100.0, st["reputation"] + ev["reputation_change"]))
        _save(_path("state.json"), st)
        return ev
    p = _path("pitches", f"{item_id}.json")
    if os.path.exists(p):
        pi = _load(p)
        if pi["status"] != "negotiation":
            raise SystemExit(f"{item_id} has no open negotiation.")
        pi = outreach.negotiate(pi, choice)
        pi["decided_on"] = f"{today():%Y-%m-%d}"
        pi["funding_date"] = _funding_date()
        _save(p, pi)
        st["reputation"] = max(0.0, min(100.0, st["reputation"] + pi["reputation_change"]))
        _save(_path("state.json"), st)
        return pi
    raise SystemExit(f"No event or negotiation called {item_id}.")


# ---------------------------------------------------------------- outreach
def _funding_date() -> str:
    return f"{(today() + pd.offsets.BMonthBegin(1)):%Y-%m-%d}"


def hold_pitch() -> dict:
    act = active()
    if not act:
        raise SystemExit("The fund has not started trading yet; outreach starts once it has a record to show.")
    name, path = act
    st = state()
    n = len(all_pitches()) + 1
    used = {pp["prospect"]["name"] for pp in all_pitches()}
    rec = record(path)
    live_months = rec["months"] if name == "live" else 0.0           # the beta is not a track record
    prospect = outreach.new_prospect(f"{today():%Y-%m-%d}-p{n}", used, live_months)
    s, why = outreach.score(prospect, rec, st["reputation"], prospect["id"])
    dec = outreach.decide(prospect, s, rec["aum"], live_months)
    pitch = {"id": prospect["id"], "simulated": True, "ledger": name, "created": f"{today():%Y-%m-%d}",
             "prospect": prospect, "record": rec, "scoring": why, "aum_at_pitch": rec["aum"],
             "questions": [outreach.QUESTIONS[k] for k, _ in sorted(prospect["priorities"].items(), key=lambda kv: -kv[1])],
             **dec}
    if dec["outcome"] == "negotiation":
        pitch["status"] = "negotiation"
        pitch["choices"] = [{"key": k, "name": a, "benefit": b, "flaw": c} for k, (a, b, c) in outreach.NEGOTIATION.items()]
    else:
        pitch["status"] = "committed" if dec["amount"] else "declined"
        pitch["funding_date"] = _funding_date() if dec["amount"] else None
        pitch["fees"] = "2% and 20%" if dec["amount"] else ""
        pitch["reputation_change"] = (1 if dec["amount"] else 0) + (1 if dec["outcome"] == "introduction only" and s >= 0.6 else 0)
        st["reputation"] = max(0.0, min(100.0, st["reputation"] + pitch["reputation_change"]))
    st["last_pitch"] = pitch["created"]
    _save(_path("pitches", f"{pitch['id']}.json"), pitch)
    _save(_path("state.json"), st)
    return pitch


# ---------------------------------------------------------------- weekly random draw
def roll() -> dict:
    """About one shock every three weeks and one pitch every two months, at random."""
    if not active():
        return {"event": None, "pitch": None, "note": "The fund has not started trading yet."}
    st = state()
    t = today()
    r = np.random.default_rng(int(t.strftime("%Y%m%d")))
    since = lambda k: (t - pd.Timestamp(st[k])).days if st.get(k) else 999
    out = {"event": None, "pitch": None}
    if not any(e["status"] == "open" for e in all_events()):
        if since("last_event") >= 28 or (since("last_event") >= 10 and r.random() < 0.35):
            out["event"] = start_event()["id"]
    if not any(p["status"] == "negotiation" for p in all_pitches()):
        if since("last_pitch") >= 70 or (since("last_pitch") >= 42 and r.random() < 0.3):
            out["pitch"] = hold_pitch()["id"]
    return out


# ---------------------------------------------------------------- booking into the ledger
def book_pending(base: Ledger, d: str, phase: str) -> list[str]:
    """Book decided events and arriving subscriptions for this ledger on trading day d (before trading)."""
    done = []
    shares = config.SLEEVES
    for ev in all_events():
        if ev.get("status") != "decided" or ev.get("ledger") != phase or base.get(f"booked:{ev['id']}"):
            continue
        if not ev.get("decided_on") or ev["decided_on"] >= d:
            continue
        amounts = {s: v for s, v in ev["by_sleeve"].items() if s in shares}
        rest = ev["result"] - sum(amounts.values())
        for s, w in shares.items():
            amounts[s] = amounts.get(s, 0.0) + rest * w
        for s, amt in amounts.items():
            led = base.sleeve(s)
            led.cash = led.cash + amt
            led.add_pnl(d, f"EVENT {ev['id']}", amt, "Event")
        base.set(f"booked:{ev['id']}", d)
        done.append(ev["id"])
    for pi in all_pitches():
        if pi.get("status") != "committed" or pi.get("ledger") != phase or not pi.get("amount"):
            continue
        if base.get(f"booked:{pi['id']}") or not pi.get("funding_date") or pi["funding_date"] > d:
            continue
        for s, w in shares.items():
            led = base.sleeve(s)
            led.cash = led.cash + pi["amount"] * w
            base.db.execute("INSERT INTO transfers VALUES (?,?,?)", (d, s, pi["amount"] * w))
        base.db.execute("INSERT INTO flows VALUES (?,?,?,?)", (d, "subscription", pi["amount"], pi["prospect"]["name"]))
        from fund import _perf_index
        idx = _perf_index(base, d)
        mg, pf = _fee_terms(pi.get("fees", ""))
        invs = json.loads(base.get("investors", "[]"))
        invs.append({"party": pi["prospect"]["name"], "amount": pi["amount"], "idx0": idx, "hwm": idx,
                     "mgmt": mg, "perf": pf, "since": d})
        base.set("investors", json.dumps(invs))
        base.set(f"booked:{pi['id']}", d)
        done.append(pi["id"])
    return done


def _fee_terms(text: str) -> tuple[float, float]:
    import re
    nums = [float(x) / 100 for x in re.findall(r"(\d+(?:\.\d+)?)%", text or "")]
    return (nums[0], nums[1]) if len(nums) >= 2 else (config.MGMT_FEE, config.PERF_FEE)


def summary() -> dict:
    st = state()
    evs, pis = all_events(), all_pitches()
    return {"reputation": round(st["reputation"], 1),
            "events": [{k: e.get(k) for k in ("id", "created", "headline", "severity", "status", "choice", "path",
                                                "result", "best_choice_in_hindsight", "ledger", "choices", "background",
                                                "revealed", "kind")}
                       for e in evs],
            "pitches": [{"id": p["id"], "created": p["created"], "name": p["prospect"]["name"],
                         "type": p["prospect"]["type_label"], "ask": p["prospect"]["ask"], "outcome": p["outcome"],
                         "status": p["status"], "amount": p.get("amount", 0), "fees": p.get("fees", ""),
                         "funding_date": p.get("funding_date"), "note": p.get("note", ""),
                         "score": p["scoring"]["score"], "ledger": p["ledger"]} for p in pis],
            "event_pnl": round(sum(e.get("result", 0) for e in evs if e.get("status") == "decided"), 2),
            "committed": round(sum(p.get("amount", 0) for p in pis if p.get("status") == "committed"), 2)}

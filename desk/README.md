# Event desk and investor outreach (simulated)

Everything in this folder is a simulation, not real news or real investors.

- `events/` — simulated market shocks applied to the fund's real positions. Each has four choices
  (stick to the rules, cut risk in half, hedge, lean in), the result of each if the move continues or
  rebounds, and, once decided, the manager's choice and what happened. The result is booked to the fund
  at the next trading day's open as "Event" P&L.
- `pitches/` — pitch meetings with fictional prospects, scored from the fund's real record and the
  desk's reputation. Committed money arrives on the first trading day of the next month and buys in at
  that day's NAV, so it never counts as performance.
- `state.json` — reputation (0-100) and when the last event and pitch happened.

Run `python run.py desk status | roll | event | pitch | choose <id> <A-D>`.

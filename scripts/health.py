"""Source health: how every company's source performs across runs, so broken fetching shows up on its own.

docs/data/health.json keeps, per company (reset whenever its source settings change):
  since            when tracking with the current source began
  runs / ok_runs / err_runs / consec_err
  last_listed_at   last run that listed at least one job (any country, any role)
  last_matched_at  last run with at least one job matching your filters
  last_india_at    last run with at least one job in India (any role)
  zero_since       when the current streak of "0 listed" began
  max_listed, last_listed, last_matched, last_error

and a short history of whole runs (to see the tool's performance over time).

Verdicts (after DAYS days with the current source):
  failing       errors on the last 3+ runs in a row
  never_listed  every run worked but the source has never returned a single job
  went_silent   it used to list jobs but has listed 0 for DAYS+ days
  no_india      lists jobs, but never one in India in 7+ days (wrong job board, or no India openings)
  no_matches    lists India jobs, but none for your roles in 7+ days (usually fine: sales/ops openings only)
  quiet         one of the last three, for a company checked by hand and marked `quiet:` in companies.yaml
  watch         0 jobs so far, but tracked for less than DAYS days
  healthy
"""
import datetime as dt

DAYS = 3
NO_MATCH_DAYS = 7
KEEP_RUNS = 240   # ~14 days at 17 runs a day

LABELS = {
    "failing": "Failing (errors every run)",
    "never_listed": "Never returned any job",
    "went_silent": "Went silent (was listing jobs, now 0)",
    "no_india": "Lists jobs, but none in India",
    "no_matches": "India jobs, but none for your roles",
    "quiet": "Checked: no openings for you right now",
    "watch": "0 jobs so far (watching)",
    "healthy": "Healthy",
}
NEEDS_LOOK = ("failing", "never_listed", "went_silent", "no_india", "no_matches")
BROKEN = ("failing", "never_listed", "went_silent")       # most likely a fetching problem
QUIETABLE = ("never_listed", "no_india", "no_matches")


def quiet_verdict(verdict, company):
    """A company checked by hand (companies.yaml `quiet: <reason>`) is not flagged for having nothing for you;
    errors and 'went silent' still are."""
    if verdict in QUIETABLE and (company or {}).get("quiet"):
        return "quiet"
    return verdict


def _t(iso):
    try:
        return dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except Exception:
        return None


def _days(a, b):
    a, b = _t(a), _t(b)
    return (b - a).total_seconds() / 86400 if a and b else 0.0


def update(prev, status, sigs, now):
    """prev: previous health.json dict. status: {name: this run's status entry} for companies read this run.
    sigs: {name: source signature}. Returns the new health dict."""
    comps = dict((prev or {}).get("companies") or {})
    for name, st in status.items():
        rec = comps.get(name)
        if not rec or rec.get("sig") != sigs.get(name):
            rec = {"sig": sigs.get(name), "since": now, "runs": 0, "ok_runs": 0, "err_runs": 0, "consec_err": 0,
                   "last_listed_at": None, "last_matched_at": None, "zero_since": None, "max_listed": 0}
        rec["runs"] += 1
        rec["last_run"] = now
        if st.get("ok"):
            listed, matched = st.get("listed") or 0, st.get("matched") or 0
            rec["ok_runs"] += 1
            rec["consec_err"] = 0
            rec["last_listed"], rec["last_matched"] = listed, matched
            rec["max_listed"] = max(rec.get("max_listed") or 0, listed)
            if listed:
                rec["last_listed_at"] = now
                rec["zero_since"] = None
            elif not rec.get("zero_since"):
                rec["zero_since"] = now
            if matched:
                rec["last_matched_at"] = now
            india = st.get("india")
            if india is None:
                india = matched           # data from before India counts existed
            rec["last_india"] = india
            if india:
                rec["last_india_at"] = now
            if st.get("sample"):
                rec["sample"] = st["sample"][:5]
            rec.pop("last_error", None)
        else:
            rec["err_runs"] += 1
            rec["consec_err"] += 1
            rec["last_error"] = str(st.get("error") or "")[:300]
        comps[name] = rec
    for name, rec in comps.items():
        rec["verdict"] = classify(rec, now)
    runs = list((prev or {}).get("runs") or [])
    if status:
        runs.append({"at": now, "companies": len(status), "ok": sum(1 for s in status.values() if s.get("ok")),
                     "listed": sum(s.get("listed") or 0 for s in status.values() if s.get("ok")),
                     "matched": sum(s.get("matched") or 0 for s in status.values() if s.get("ok"))})
    return {"generated_at": now, "days": DAYS, "companies": comps, "runs": runs[-KEEP_RUNS:]}


def classify(rec, now):
    age = _days(rec.get("since"), now)
    if rec.get("consec_err", 0) >= 3:
        return "failing"
    if not rec.get("ok_runs"):
        return "watch"
    if not rec.get("last_listed_at"):
        return "never_listed" if age >= DAYS else "watch"
    if rec.get("zero_since") and _days(rec["zero_since"], now) >= DAYS:
        return "went_silent"
    if not rec.get("last_matched_at") and age >= NO_MATCH_DAYS:
        return "no_matches" if rec.get("last_india_at") else "no_india"
    return "healthy"

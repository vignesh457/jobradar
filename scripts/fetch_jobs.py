"""Reads every company's careers source, keeps India software jobs, scores them against the resume, and updates
docs/data/jobs.json + docs/data/status.json for the dashboard.

  python scripts/fetch_jobs.py                       all companies
  python scripts/fetch_jobs.py --only "NVIDIA,Uber"  a few (for testing)
  python scripts/fetch_jobs.py --no-browser          skip sites that need the browser
Ctrl+C stops safely and still saves everything fetched so far.
"""
import os, sys, re, json, time, argparse, traceback, datetime as dt
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml
import common
from common import is_india, is_hyderabad, cities, now_iso, post, Blocked, STOP
from connectors import REGISTRY, BROWSER_ONLY
import profile as prof
from runner import run_all, hard_exit

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
COMPANIES = os.path.join(ROOT, "config", "companies.yaml")
DATA = os.path.join(ROOT, "docs", "data")
JOBS = os.path.join(DATA, "jobs.json")
STATUS = os.path.join(DATA, "status.json")
HEALTH = os.path.join(DATA, "health.json")

DETAIL_BUDGET = int(os.environ.get("DETAIL_BUDGET", "150"))   # job-description pages per company per run
KEEP_CLOSED_DAYS = 10
_AMBIG = re.compile(r"^\s*(\d+\s+locations?|multiple locations?|various( locations)?|remote|hybrid|anywhere)?\s*$", re.I)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def ambiguous_location(locs):
    return not locs or all(_AMBIG.match(l or "") for l in locs)


def fit_score(rec):
    """0-100: how well a job fits the resume (role family, skills, experience asked, title seniority)."""
    s = {"Backend": 40, "Full stack": 40, "Software engineering": 38, "AI / ML": 38, "FDE / Solutions": 36,
         "Frontend": 32, "Mobile": 26, "Data engineering": 24, "DevOps / Cloud": 22, "QA / SDET": 15}.get(rec["category"], 25)
    s += min(30, 5 * len(rec.get("skills") or []))
    e = rec.get("exp_min")
    s += 12 if e is None else 22 if e <= 2 else 18 if e <= 3 else 6 if e <= 4 else -6 if e <= 5 else -25
    if rec.get("senior"):
        s -= 22
    if rec.get("intern"):
        s -= 25          # internships are for the Entry-level view, not for your own best matches
    if rec.get("hyderabad"):
        s += 4
    return max(0, min(100, int(s)))


def annotate(rec, desc, exp=None):
    if exp and exp[0] is not None:
        lo, hi = float(exp[0]), (float(exp[1]) if exp[1] is not None else None)
        snip = f"Listed as {lo:g}{f'–{hi:g}' if hi is not None else '+'} years"
    else:
        lo, hi, snip = prof.parse_experience(desc or "")
    rec.update(exp_min=lo, exp_max=hi, exp_text=snip, skills=prof.matched_skills(f"{rec['title']} {desc or ''}"),
               category=prof.category(rec["title"]), senior=prof.is_senior(rec["title"]),
               intern=prof.is_intern(rec["title"]), entry=prof.is_entry(rec["title"], lo, desc or ""),
               detail_ok=desc is not None or (exp is not None and exp[0] is not None), pv=prof.PROFILE_VERSION)
    rec["score"] = fit_score(rec)


def _origin_for(src, c):
    """The page a browser opens before it reads a source. For job systems with their own API host (Workday,
    Darwinbox, Oracle, ...) that is the API's own site: from the company's marketing site the API refuses
    cross-site calls ('Failed to fetch' -- what broke DBS, eBay, Palo Alto and others)."""
    if src.get("type") == "workday" and src.get("host"):
        return f"https://{src['host']}/en-US/{src.get('site', '')}"
    if src.get("host"):
        return f"https://{src['host']}/"
    for u in (src.get("page_url"), src.get("found_on"), c.get("careers_url"), src.get("url"), src.get("base")):
        if u and u.startswith("http"):
            return u
    return f"https://{c.get('domain')}/" if c.get("domain") else None


BROWSER_HINT_HOURS = 24      # after a site refused a plain request, use the browser for it for this long, then retry plain


def _hours_since(iso):
    try:
        return (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))).total_seconds() / 3600
    except Exception:
        return 1e9


def run_source(c, existing, bridge, mode):
    src = c["source"]
    list_fn, detail_fn = REGISTRY[src["type"]]
    if mode == "browser" and src["type"] not in BROWSER_ONLY:
        common.use_browser(bridge, _origin_for(src, c))
    try:
        raw = list_fn(src, c)
        found, details_used = [], 0
        for j in raw:
            if STOP.is_set():
                break
            if not j["title"] or not j["url"] or not prof.title_matches(j["title"]):
                continue
            key = f"{c['name']}|{j['id']}"
            old = existing.get(key)
            if old and old.get("detail_ok", True) and old.get("pv") == prof.PROFILE_VERSION:
                rec = dict(old)
                rec.update(title=j["title"], url=j["url"])
                if not is_india(rec.get("locations") or []) and not is_india(j["locations"]):
                    continue
                rec.setdefault("cities", cities(rec["locations"]))
                found.append(rec)
                continue
            desc = j.get("desc")
            need_loc = ambiguous_location(j["locations"]) or (not is_india(j["locations"]) and detail_fn and
                                                               re.search(r"\d+\s+locations", " ".join(j["locations"]), re.I))
            if not need_loc and not is_india(j["locations"]):
                continue
            if (desc is None or need_loc) and detail_fn and details_used < DETAIL_BUDGET:
                details_used += 1
                try:
                    desc = detail_fn(src, j) or desc
                except KeyboardInterrupt:
                    raise
                except Exception:
                    pass
            if not is_india(j["locations"]):
                continue
            rec = {"key": key, "company": c["name"], "title": j["title"], "url": j["url"], "locations": j["locations"],
                   "hyderabad": is_hyderabad(j["locations"]), "cities": cities(j["locations"]),
                   "company_hyd_office": c.get("hyderabad_office", False), "posted": j.get("posted"), "source": src["type"]}
            if old:
                rec["first_seen"] = old.get("first_seen")
                rec["baseline"] = old.get("baseline", False)
            annotate(rec, desc, j.get("exp"))
            if desc is None and detail_fn and details_used >= DETAIL_BUDGET:
                rec["detail_ok"] = False      # fetch the description next run
            found.append(rec)
        return raw, found
    finally:
        common.use_browser(None, None)


def listing_summary(raw, found, src):
    """How many listed jobs are in India, and a few example titles -- lets the health report tell
    'this company has no India openings' (fine) from 'we read the wrong list' (broken) at a glance."""
    india = [j for j in raw if is_india(j.get("locations") or [])]
    n = max(len(found), len(india) if not src.get("assume_india") else len(raw))
    pool = india or raw
    sample = []
    for j in pool[:40]:
        t = re.sub(r"\s+", " ", str(j.get("title") or "")).strip()[:60]
        if t and t not in sample:
            sample.append(t if india else f"{t} ({'; '.join(l for l in (j.get('locations') or []) if l)[:30] or '?'})")
        if len(sample) >= 5:
            break
    return n, sample


def src_sig(src):
    """Fingerprint of a company's source settings. When it changes (a fixed or newly found source), that company's
    jobs on its first read are 'already open', not 'new' -- otherwise a fix like IBM's would flood NEW with 3,000 jobs."""
    import hashlib
    keep = {k: v for k, v in (src or {}).items() if k not in ("manual", "found_on", "checked")}
    return hashlib.md5(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:10]


def process_company(c, existing, bridge, hints, no_browser):
    """hints[name] = {"via": last run's mode, "blocked_at": when a plain request was last refused}.
    A refusal sends the company to the browser for BROWSER_HINT_HOURS only; then a plain request is tried again.
    (Before, one refusal kept a company in the slow browser forever: 48 Workday companies were stuck there,
    and the big ones -- Cisco, Barclays, GE Vernova, Hitachi -- ran out of time every run.)"""
    src = c["source"]
    t0 = time.time()
    hint = hints.get(c["name"]) or {}
    blocked_at = hint.get("blocked_at")
    recently_blocked = blocked_at and _hours_since(blocked_at) < BROWSER_HINT_HOURS
    forced = src["type"] in BROWSER_ONLY or src.get("browser")
    modes = ["browser"] if forced or recently_blocked else ["http", "browser"]
    lenient = hint.get("via") == "browser" and not forced    # used the browser before: any plain-request failure -> browser
    last_err, new_block = None, None
    for mode in modes:
        if mode == "browser" and (no_browser or not bridge or not bridge.available):
            if last_err:
                raise last_err
            raise RuntimeError("needs the browser (install Playwright, or don't use --no-browser)")
        try:
            raw, found = run_source(c, existing, bridge, mode)
            if mode == "http" and lenient and not raw and (hint.get("listed") or 0) > 0 and "browser" in modes:
                # the browser used to see jobs here and a plain request sees none: some sites answer bots with
                # an empty list instead of an error. Believe the browser, and keep using it for a day.
                last_err, new_block = RuntimeError("plain request returned an empty list"), now_iso()
                continue
            india, sample = listing_summary(raw, found, src)
            return {"jobs": found, "listed": len(raw), "india": india, "sample": sample,
                    "secs": round(time.time() - t0, 1), "via": mode,
                    "blocked_at": new_block or (blocked_at if recently_blocked else None)}
        except KeyboardInterrupt:
            raise
        except (Blocked, json.JSONDecodeError) as e:   # bot wall / login page / HTML instead of JSON -> try a real browser
            last_err, new_block = e, now_iso()
            continue
        except Exception as e:
            if mode == "http" and lenient:
                last_err, new_block = e, now_iso()
                continue
            raise
    raise last_err or RuntimeError("failed")


def send_telegram(new_jobs, max_years):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat or not new_jobs:
        return
    picks = [j for j in new_jobs if not j["senior"] and not j.get("intern")
             and (j["exp_min"] is None or j["exp_min"] <= max_years)]
    picks.sort(key=lambda j: (-j.get("score", 0), not j["hyderabad"]))
    if not picks:
        return
    dash = os.environ.get("DASHBOARD_URL", "")
    for i in range(0, min(len(picks), 60), 15):
        lines = [f"🆕 {len(picks)} new matching job(s)" + (f" — {dash}" if dash else "")] if i == 0 else []
        for j in picks[i:i + 15]:
            exp = "exp not stated" if j["exp_min"] is None else f"{j['exp_min']:g}+ yrs"
            pin = "📍Hyderabad" if j["hyderabad"] else (j["locations"][0] if j["locations"] else "India")
            lines.append(f"• <b>{j['company']}</b> — <a href=\"{j['url']}\">{j['title']}</a>\n   {pin} · {exp} · fit {j.get('score', '?')}")
        try:
            post(f"https://api.telegram.org/bot{token}/sendMessage",
                 json={"chat_id": chat, "text": "\n".join(lines), "parse_mode": "HTML", "disable_web_page_preview": True})
        except Exception as ex:
            print("telegram failed:", ex)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated company names to fetch (for testing)")
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--browser-workers", type=int, default=2)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--timeout", type=int, default=300, help="max seconds per company")
    args = ap.parse_args()

    companies = yaml.safe_load(open(COMPANIES, encoding="utf-8"))
    store = load_json(JOBS, {"jobs": []})
    first_run = not store.get("jobs")
    existing = {j["key"]: j for j in store["jobs"]}
    prev_status = {s["name"]: s for s in load_json(STATUS, {}).get("companies", [])}
    hints = {n: {"via": s.get("via"), "blocked_at": s.get("blocked_at"), "listed": s.get("listed")} for n, s in prev_status.items()}
    now = now_iso()

    tracked = [c for c in companies if (c.get("source") or {}).get("type") in REGISTRY]
    if args.only:
        wanted = {x.strip().lower() for x in args.only.split(",")}
        tracked = [c for c in tracked if c["name"].lower() in wanted]

    bridge = None
    need_b = any(c["source"]["type"] in BROWSER_ONLY or c["source"].get("browser") or (hints.get(c["name"]) or {}).get("via") == "browser"
                 for c in tracked)
    if not args.no_browser:
        from browser import get_bridge, HAVE_PLAYWRIGHT
        if HAVE_PLAYWRIGHT:
            bridge = get_bridge(args.browser_workers)        # starts lazily; idle if nothing needs it
        elif need_b:
            print("ℹ  Some companies need the browser: pip install playwright && python -m playwright install chromium\n")
    print(f"Fetching {len(tracked)} companies… (Ctrl+C stops safely)\n", flush=True)

    status, results = {}, {}
    counter = {"n": 0}

    def on_result(c, res, err):
        counter["n"] += 1
        if err is not None:
            msg = f"{type(err).__name__}: {str(err)[:200]}"
            ps = prev_status.get(c["name"]) or {}
            status[c["name"]] = {"ok": False, "error": msg, "last_ok": ps.get("last_ok")}
            for k in ("via", "blocked_at"):      # keep the browser hint across failed runs
                if ps.get(k):
                    status[c["name"]][k] = ps[k]
            if isinstance(err, Blocked):
                status[c["name"]]["blocked_at"] = now
            print(f"[{counter['n']}/{len(tracked)}] ✗ {c['name']}: {msg}", flush=True)
            if os.environ.get("DEBUG"):
                traceback.print_exception(type(err), err, err.__traceback__)
            return
        results[c["name"]] = res["jobs"]
        status[c["name"]] = {"ok": True, "listed": res["listed"], "india": res["india"], "matched": len(res["jobs"]),
                             "sample": res["sample"], "secs": res["secs"], "via": res["via"], "last_ok": now,
                             "sig": src_sig(c["source"])}
        if res.get("blocked_at"):
            status[c["name"]]["blocked_at"] = res["blocked_at"]
        print(f"[{counter['n']}/{len(tracked)}] ✓ {c['name']}: {res['listed']} listed, {len(res['jobs'])} match"
              f"{' (browser)' if res['via'] == 'browser' else ''} {res['secs']}s", flush=True)

    stats = run_all(tracked, lambda c: process_company(c, existing, bridge, hints, args.no_browser), workers=args.workers,
                    label=lambda c: c["name"], on_result=on_result, task_timeout=args.timeout)

    # ---- merge with what we had
    merged, new_jobs = {}, []
    sigs = {c["name"]: src_sig(c["source"]) for c in tracked}
    for name, jobs in results.items():
        ps = prev_status.get(name) or {}
        source_is_new = not (ps.get("ok") and ps.get("sig") and ps.get("sig") == sigs.get(name))
        for j in jobs:
            old = existing.get(j["key"])
            j["last_seen"] = now
            j["closed"] = None
            if not j.get("first_seen"):
                j["first_seen"] = (old or {}).get("first_seen") or now
            if not old:
                j["baseline"] = first_run or source_is_new
                if not j["baseline"]:
                    new_jobs.append(j)
            if "score" not in j:
                j["score"] = fit_score(j)
            merged[j["key"]] = j
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP_CLOSED_DAYS)).isoformat()
    for key, j in existing.items():
        if key in merged:
            continue
        if status.get(j["company"], {}).get("ok") and not j.get("closed"):
            j["closed"] = now            # gone from the careers site
        if j.get("closed") and j["closed"] < cutoff:
            continue
        merged[key] = j

    jobs = sorted(merged.values(), key=lambda j: (j.get("first_seen") or "", j.get("posted") or ""), reverse=True)
    os.makedirs(DATA, exist_ok=True)
    with open(JOBS + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"generated_at": now, "max_years_default": 3, "jobs": jobs}, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(JOBS + ".tmp", JOBS)

    # source health across runs (spots companies whose fetching is broken; see scripts/health.py)
    import health
    hl = health.update(load_json(HEALTH, {}), status, {c["name"]: src_sig(c["source"]) for c in tracked}, now)
    with open(HEALTH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(hl, f, indent=0, ensure_ascii=False)
    os.replace(HEALTH + ".tmp", HEALTH)

    comp_status = []
    for c in companies:
        src = c.get("source") or {}
        entry = {"name": c["name"], "type": src.get("type") or (f"unsupported:{c['careers_system']}" if c.get("careers_system") else None),
                 "hyderabad_office": c.get("hyderabad_office", False),
                 "careers_url": c.get("careers_url") or src.get("page_url") or src.get("found_on")
                 or (f"https://{c['domain']}/careers" if c.get("domain") else None), "note": c.get("note")}
        st = status.get(c["name"])
        if st:
            entry.update(st)
        elif c["name"] in prev_status and src.get("type") in REGISTRY:
            entry = dict(prev_status[c["name"]], **{k: v for k, v in entry.items() if v is not None})
        h = hl["companies"].get(c["name"])
        if h and src.get("type") in REGISTRY:
            entry["src"] = json.dumps({k: v for k, v in src.items() if k not in ("manual", "found_on", "checked")},
                                      ensure_ascii=False)[:400]
            entry["health"] = health.quiet_verdict(h.get("verdict"), c)
            entry["health_since"] = h.get("since")
            entry["last_listed_at"] = h.get("last_listed_at")
        comp_status.append(entry)
    with open(STATUS + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"generated_at": now, "companies": comp_status}, f, indent=0, ensure_ascii=False)
    os.replace(STATUS + ".tmp", STATUS)

    ok = sum(1 for s in status.values() if s.get("ok"))
    print(f"\n{'Stopped early. ' if stats['stopped'] else ''}Done in {stats['secs']}s: {ok}/{len(tracked)} companies OK, "
          f"{sum(1 for j in jobs if not j.get('closed'))} open jobs stored, {len(new_jobs)} new this run.")
    byname = {c["name"]: c for c in companies}
    look = [n for n, h in hl["companies"].items() if health.quiet_verdict(h.get("verdict"), byname.get(n, {})) in health.NEEDS_LOOK]
    if look:
        print(f"Health: {len(look)} companies need a look (failing, never returned a job, or went silent). "
              f"Run: python scripts\\health_report.py")
    if not stats["stopped"]:
        send_telegram(new_jobs, 3)


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            import browser as _b
            _b.shutdown(wait=10)   # close windows + Node drivers cleanly (prevents the EPIPE crash message)
        except Exception:
            pass
    hard_exit(0)   # don't wait for abandoned threads

"""Finds where each company's jobs can be read from, and saves it in config/companies.yaml.

For each company, cheapest first (stops at the first thing that works):
  1. careers pages we can guess (domain/careers, careers.domain, ...) -> look for a known careers system in the HTML
  2. a web search for "<company> careers" -> careers system links in the results, or the real careers page
  3. the company's name on public job-board APIs (Greenhouse, Lever, Ashby, SmartRecruiters, Workable)
  4. open the careers page in a real browser and watch its network traffic (like DevTools -> Network):
       a known careers system API  -> use that connector
       the site's own JSON job API -> learn how to call it again (fields + paging)
       otherwise job links on the page -> read the page each run
Every source found is tested by actually fetching jobs before it is saved.

Progress is saved as it goes, so you can stop (Ctrl+C) and run again: it continues where it left off.

  python scripts/discover.py                  companies not found yet
  python scripts/discover.py --retry          also retry companies that were "not found" before
  python scripts/discover.py --all            re-check every company (except sources you set by hand)
  python scripts/discover.py --only "Flipkart,Swiggy"
  python scripts/discover.py --no-browser     skip step 4 (faster, finds less)
"""
import os, sys, re, json, time, argparse, datetime as dt, threading
from urllib.parse import urlparse, unquote, quote_plus, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml
import common
from common import get, is_india, now_iso, Blocked, STOP, check_stop
from connectors import REGISTRY, BROWSER_ONLY
import sniff
from runner import run_all, hard_exit

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
COMPANIES = os.path.join(ROOT, "config", "companies.yaml")
REPORT = os.path.join(ROOT, "docs", "data", "discovery.json")

FINGERPRINTS = [
    ("workday", re.compile(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)", re.I)),
    ("workday_site", re.compile(r"(wd\d+)\.myworkdaysite\.com/(?:[a-z]{2}-[A-Z]{2}/)?recruiting/([\w-]+)/([\w-]+)", re.I)),
    ("greenhouse", re.compile(r"(?:boards|job-boards)(\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([\w-]+)", re.I)),
    ("greenhouse", re.compile(r"greenhouse\.io/embed/job_board(?:/js)?\?for=([\w-]+)", re.I)),
    ("lever", re.compile(r"jobs\.(eu\.)?lever\.co/([\w.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)", re.I)),
    ("smartrecruiters", re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([\w-]+)", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([\w-]+)", re.I)),
    ("recruitee", re.compile(r"([\w-]+)\.recruitee\.com", re.I)),
    ("eightfold", re.compile(r"([\w-]+\.eightfold\.ai)", re.I)),
    ("oracle_hcm", re.compile(r"([\w.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/[a-z]{2}/sites/([\w-]+)", re.I)),
    ("talentbrew", re.compile(r"(tbcdn\.talentbrew\.com|radancy)", re.I)),
    ("phenom", re.compile(r'"refNum"\s*:\s*"(\w+)"', re.I)),
    ("darwinbox", re.compile(r"([\w-]+)\.darwinbox\.in", re.I)),
    ("pinpoint", re.compile(r"([\w-]+)\.pinpointhq\.com", re.I)),
    ("hibob", re.compile(r"([\w-]+)\.careers\.hibob\.com", re.I)),
    ("jibe", re.compile(r"app\.jibecdn\.com", re.I)),
    # careers systems without a dedicated connector: the browser step (network sniffing) handles these
    ("unsupported:keka", re.compile(r"([\w-]+\.keka\.com/careers)", re.I)),
    ("unsupported:turbohire", re.compile(r"([\w-]+\.turbohire\.co[^\s\"'<>]*)", re.I)),
    ("unsupported:icims", re.compile(r"(careers-[\w-]+\.icims\.com|[\w-]+\.icims\.com/jobs)", re.I)),
    ("unsupported:taleo", re.compile(r"([\w-]+\.taleo\.net[^\s\"'<>]*)", re.I)),
    ("unsupported:jobvite", re.compile(r"(jobs\.jobvite\.com/[\w-]+)", re.I)),
    ("unsupported:zoho", re.compile(r"([\w-]+\.zohorecruit\.\w+[^\s\"'<>]*)", re.I)),
    ("unsupported:freshteam", re.compile(r"([\w-]+\.freshteam\.com[^\s\"'<>]*)", re.I)),
    ("unsupported:mynexthire", re.compile(r"([\w-]+\.mynexthire\.com[^\s\"'<>]*)", re.I)),
    ("unsupported:successfactors", re.compile(r"(career\d*\.successfactors\.\w+[^\"'\s<>]*)", re.I)),
    ("unsupported:avature", re.compile(r"([\w-]+\.avature\.net[^\s\"'<>]*)", re.I)),
    ("unsupported:rippling", re.compile(r"(ats\.rippling\.com/[\w-]+)", re.I)),
    ("unsupported:bamboohr", re.compile(r"([\w-]+\.bamboohr\.com[^\s\"'<>]*)", re.I)),
]
BAD_SLUGS = {"embed", "js", "jobs", "job", "careers", "v1", "api", "static", "assets", "wday", "en-us", "search", "login",
             "cxs", "recruiting", "home", "www", "favicon", "css", "images"}
AGGREGATORS = re.compile(r"naukri|linkedin\.com|glassdoor|indeed\.|ambitionbox|instahyre|foundit|monster|cutshort|wellfound|"
                         r"angel\.co|hirist|iimjobs|shine\.com|apna\.co|timesjobs|internshala|simplyhired|ziprecruiter|builtin|"
                         r"hirehire|jobrapido|careerjet|jooble|talent\.com|levels\.fyi|crunchbase|wikipedia|facebook|twitter|"
                         r"x\.com|instagram|youtube|reddit|quora|medium\.com|zaubacorp|tofler|economictimes|moneycontrol|"
                         r"freshersworld|freshersvoice|placementindia|jobsora|whatjobs|weekday\.works|uplers", re.I)


def fingerprint(text, page_url, c):
    """Return a source if a page (or the URLs it references) reveals the careers system behind it."""
    blob = (page_url or "") + "\n" + (text or "")
    for kind, rx in FINGERPRINTS:
        for m in rx.finditer(blob):
            g = m.groups()
            if kind == "workday" and g[2].lower() not in BAD_SLUGS:
                return {"type": "workday", "host": f"{g[0].lower()}.{g[1].lower()}.myworkdayjobs.com", "tenant": g[0].lower(), "site": g[2]}
            if kind == "workday_site":
                return {"type": "workday", "host": f"{g[0].lower()}.myworkdaysite.com", "tenant": g[1], "site": g[2]}
            if kind == "greenhouse":
                tok = g[-1]
                if tok.lower() not in BAD_SLUGS:
                    s = {"type": "greenhouse", "token": tok}
                    if len(g) == 2 and g[0]:
                        s["eu"] = True
                    return s
            if kind == "lever" and g[1].lower() not in BAD_SLUGS:
                s = {"type": "lever", "slug": g[1].rstrip(".")}
                if g[0]:
                    s["eu"] = True
                return s
            if kind == "ashby" and g[0].lower() not in BAD_SLUGS:
                return {"type": "ashby", "name": unquote(g[0])}
            if kind == "smartrecruiters" and g[0].lower() not in BAD_SLUGS:
                return {"type": "smartrecruiters", "id": g[0]}
            if kind == "workable" and g[0].lower() not in BAD_SLUGS:
                return {"type": "workable", "slug": g[0]}
            if kind == "hibob" and g[0].lower() not in {"www", "app", "api", "cdn"}:
                return {"type": "hibob", "slug": g[0].lower()}
            if kind == "pinpoint" and g[0].lower() not in {"www", "app", "api", "cdn"}:
                return {"type": "pinpoint", "base": f"https://{g[0].lower()}.pinpointhq.com"}
            if kind == "jibe":
                o = re.match(r"https?://[^/]+", page_url or "")
                return {"type": "jibe", "base": o.group(0)} if o else None
            if kind == "darwinbox" and g[0].lower() not in {"www", "app", "api", "cdn", "static"}:
                return {"type": "darwinbox", "host": f"{g[0].lower()}.darwinbox.in"}
            if kind == "recruitee" and g[0].lower() not in {"www", "app", "api", "cdn"}:
                return {"type": "recruitee", "slug": g[0]}
            if kind == "eightfold" and not g[0].lower().startswith(("static", "www", "app.")):
                return {"type": "eightfold", "host": g[0].lower(), "domain": c.get("domain") or ""}
            if kind == "oracle_hcm":
                return {"type": "oracle_hcm", "host": g[0].lower(), "site": g[1]}
            if kind == "talentbrew" and page_url.startswith("http"):
                host = urlparse(page_url).netloc
                if host and "talentbrew" not in host:
                    return {"type": "talentbrew", "base": f"https://{host}"}
            if kind == "phenom" and ("phenom" in blob.lower()) and page_url.startswith("http"):
                host = urlparse(page_url).netloc
                loc = re.search(r'"locale"\s*:\s*"([a-z]{2}_[a-z]+)"', text or "", re.I)
                return {"type": "phenom", "host": host, "refnum": g[0], "locale": loc.group(1) if loc else "en_global"}
            if kind.startswith("unsupported:"):
                return {"type": kind, "careers_url": g[0] if g[0].startswith("http") else "https://" + g[0]}
    return None


def careers_pages(c):
    d = c.get("domain")
    pages = [c["careers_url"]] if c.get("careers_url") else []
    if d:
        bare = d[4:] if d.startswith("www.") else d
        pages += [f"https://careers.{bare}", f"https://www.{bare}/careers", f"https://{bare}/careers", f"https://jobs.{bare}",
                  f"https://www.{bare}/jobs", f"https://www.{bare}/careers/jobs", f"https://www.{bare}/company/careers",
                  f"https://www.{bare}/about/careers", f"https://www.{bare}/join-us"]
    return list(dict.fromkeys(pages))


# ---------------------------------------------------------------- web search (finds the real careers page)
_search_lock = threading.Lock()
_last_search = [0.0]


_search_empty = [0]


def web_search(q):
    """DuckDuckGo (html) then Bing. Returns result URLs. Rate-limited to be polite.
    Both often answer scripts with a bot check; after a few empty answers in a row we stop asking (saves time)."""
    if _search_empty[0] >= 6:
        return []
    with _search_lock:
        wait = 1.6 - (time.monotonic() - _last_search[0])
        if wait > 0:
            time.sleep(wait)
        _last_search[0] = time.monotonic()
    urls = []
    try:
        r = get("https://html.duckduckgo.com/html/?q=" + quote_plus(q), timeout=20)
        for href in re.findall(r'class="result__a"[^>]+href="([^"]+)"', r.text):
            u = parse_qs(urlparse(href.replace("&amp;", "&")).query).get("uddg", [href])[0]
            urls.append(unquote(u))
    except Exception:
        pass
    if not urls:
        try:
            r = get("https://www.bing.com/search?q=" + quote_plus(q) + "&setlang=en", timeout=20)
            urls = [u.replace("&amp;", "&") for u in re.findall(r'<li class="b_algo".*?<a[^>]+href="(https?://[^"]+)"', r.text, re.S)]
        except Exception:
            pass
    _search_empty[0] = 0 if urls else _search_empty[0] + 1
    if _search_empty[0] == 6:
        print("ℹ  Web search is answering with bot checks, so it's skipped for the rest of this run.", flush=True)
    return urls[:10]


def search_candidates(c):
    """Careers-page candidates from a web search, best first."""
    urls = web_search(f"{c['name']} careers jobs India")
    dom = (c.get("domain") or "").replace("www.", "").split(".")[0].lower()
    name_words = [w for w in re.findall(r"[a-z0-9]+", c["name"].lower()) if len(w) > 2]
    out = []
    for u in urls:
        host = urlparse(u).netloc.lower()
        own = dom and dom in host
        if AGGREGATORS.search(host) and not own:
            continue
        careerish = re.search(r"career|jobs?|join|hiring|opening|position|recruit|talent|work-with|vacanc", u, re.I)
        known_ats = fingerprint("", u, c)
        if known_ats or own or (careerish and any(w in host for w in name_words + [dom] if w)):
            out.append(u)
    return out


# ---------------------------------------------------------------- cheap checks
def scan_static(urls, c, deadline):
    """Plain HTTP: look for a careers system in each page (and links from it). Returns (source, live_pages)."""
    live, unsupported = [], None
    queue_ = list(urls)
    seen = set()
    while queue_ and time.monotonic() < deadline:
        check_stop()
        url = queue_.pop(0)
        if url in seen:
            continue
        seen.add(url)
        hit = fingerprint("", url, c)              # the URL itself may be the careers system (jobs.lever.co/x)
        if hit and not hit["type"].startswith("unsupported"):
            return dict(hit, found_on=url), live
        try:
            r = get(url, timeout=15, max_bytes=2_500_000)
        except Exception:
            continue
        if r.status_code >= 400 and r.status_code not in (403,):
            continue
        live.append(r.url)
        hit = fingerprint(r.text, r.url, c)
        if hit and not hit["type"].startswith("unsupported"):
            return dict(hit, found_on=r.url), live
        if hit and not unsupported:
            unsupported = dict(hit, found_on=r.url)
        if len(seen) <= 4:      # follow "see open roles" style links one level deep
            dom = (c.get("domain") or "").replace("www.", "").split(".")[0]
            for href in re.findall(r'href="(https?://[^"]+)"', r.text)[:500]:
                h = href.lower()
                hit = fingerprint("", href, c)
                if hit and not hit["type"].startswith("unsupported"):
                    return dict(hit, found_on=r.url), live
                if dom and dom in urlparse(href).netloc and re.search(r"careers?|jobs|openings|positions|join", h) \
                        and href not in seen and len(queue_) < 12:
                    queue_.append(href)
    return unsupported, live


def slug_candidates(c):
    name = c["name"].lower()
    name = re.sub(r"\(.*?\)", " ", name)
    name = re.sub(r"\b(inc|ltd|llp|pvt|private|limited|corp|corporation|co|technologies|technology|group|india|"
                  r"the|solutions|services|software|global|labs?|platforms?|company|systems|\.com|\.ai|\.io)\b\.?", " ", name)
    words = re.findall(r"[a-z0-9]+", name)
    cands = []
    if words:
        cands += ["".join(words), "-".join(words), words[0]]
    d = c.get("domain") or ""
    if d:
        cands.append(d.replace("www.", "").split(".")[0])
    return [x for x in dict.fromkeys(cands) if len(x) >= 3]


def _india_count(jobs):
    return sum(1 for j in jobs if is_india(j["locations"]))


def probe_slugs(c, deadline):
    cands = slug_candidates(c)
    for slug in cands:
        for src in ({"type": "greenhouse", "token": slug}, {"type": "lever", "slug": slug}, {"type": "ashby", "name": slug},
                    {"type": "smartrecruiters", "id": slug}, {"type": "workable", "slug": slug},
                    {"type": "darwinbox", "host": f"{slug}.darwinbox.in"}):
            if time.monotonic() > deadline:
                return None
            check_stop()
            try:
                jobs = REGISTRY[src["type"]][0](src, c)
            except KeyboardInterrupt:
                raise
            except Exception:
                continue
            if not jobs:
                continue
            india = _india_count(jobs)
            jobby = sum(bool(sniff.JOBBY.search(j["title"])) for j in jobs[:40]) / max(1, min(40, len(jobs)))
            if india == 0 or jobby < 0.5:
                continue     # no India jobs or test data: very likely a different company with the same name
            return dict(src, found_on="name guess", india_jobs=india, total_jobs=len(jobs))
    return None


# ---------------------------------------------------------------- verification
def verify(src, c, bridge=None):
    """Fetch jobs from a source to prove it works. Tries plain HTTP, then the browser if the site blocks bots."""
    fn = REGISTRY[src["type"]][0]
    modes = ["browser"] if src["type"] in BROWSER_ONLY or src.get("browser") else ["http", "browser"]
    last = None
    for mode in modes:
        if mode == "browser" and (not bridge or not bridge.available):
            continue
        try:
            if mode == "browser" and src["type"] not in BROWSER_ONLY:
                common.use_browser(bridge, src.get("page_url") or src.get("found_on") or c.get("careers_url")
                                   or f"https://{urlparse(src.get('url') or 'https://' + (src.get('host') or c.get('domain') or '')).netloc}/")
            common.quick_check(True, deadline=time.monotonic() + 75)
            try:
                jobs = fn(src, c)
            except common.Enough:
                jobs = common.quick_jobs()
            finally:
                common.quick_check(False)
            if mode == "browser" and src["type"] not in BROWSER_ONLY:
                src["browser"] = True
            if src["type"] in ("api", "dom"):
                jobby = sum(bool(sniff.JOBBY.search(j["title"])) for j in jobs[:40]) / max(1, min(40, len(jobs)))
                if not jobs or jobby < 0.4:
                    last = {"ok": False, "error": "returned no job-like results"}
                    continue
            return {"ok": True, "total": len(jobs), "india": _india_count(jobs), "via": mode,
                    "sample": [j["title"] for j in jobs[:3]]}
        except KeyboardInterrupt:
            raise
        except Exception as e:
            last = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
        finally:
            common.use_browser(None, None)
    return last or {"ok": False, "error": "no way to test (browser not available)"}


# ---------------------------------------------------------------- browser step
def browser_discover(c, pages, bridge, deadline):
    tried = 0
    for url in pages:
        if tried >= 3 or time.monotonic() > deadline:
            break
        check_stop()
        tried += 1
        try:
            cap = bridge.sniff(url)
        except KeyboardInterrupt:
            raise
        except Exception:
            continue
        if cap.get("error"):
            continue
        k = sniff.known(cap, fingerprint, c)
        if k and not k["type"].startswith("unsupported"):
            k["found_on"] = cap.get("final_url")
            v = verify(k, c, bridge)
            if v["ok"]:
                return k, v, cap.get("final_url")
        api = sniff.infer_api(cap, c)
        if api:
            v = verify(api, c, bridge)
            if v["ok"] and v["total"]:
                return api, v, cap.get("final_url")
        dom = sniff.infer_dom(cap)
        if dom:
            if re.search(r"india|hyderabad|bengaluru|bangalore", dom["url"], re.I) or \
                    sum(is_india([a.get("ctx", "")]) for a in cap.get("anchors") or []) >= 0.5 * max(1, len(cap.get("anchors") or [])):
                dom["assume_india"] = True
            v = verify(dom, c, bridge)
            if v["ok"]:
                return dom, v, cap.get("final_url")
    return None, None, None


# ---------------------------------------------------------------- one company
def _safe_step(fn, *args, default=None):
    """One bad site (odd URL, broken HTML, crashed page) must not end the whole company's discovery."""
    try:
        return fn(*args)
    except KeyboardInterrupt:
        raise
    except Exception:
        return default


def try_suggested(c, bridge, notes):
    """Sources suggested by hand in companies.yaml ('try:'): checked first, kept only if they return India jobs."""
    for cand in c.get("try") or []:
        if cand.get("type") not in REGISTRY:
            continue
        check_stop()
        v = _safe_step(verify, dict(cand), c, bridge, default={"ok": False, "error": "check failed"}) or {}
        if v.get("ok") and (v.get("india") or cand.get("assume_india")):
            return dict(cand, found_on="suggested"), v
        notes.append(f"suggested {cand['type']} didn't work: {v.get('error') or 'no India jobs'}")
    return None, None


def discover_one(c, bridge, use_search=True, budget=150):
    deadline = time.monotonic() + budget
    notes = []
    src, v = try_suggested(c, bridge, notes)
    if src:
        return {"source": src, "verify": v, "via": "suggested", "careers_url": c.get("careers_url"), "notes": notes}
    pages = careers_pages(c)
    hit, live = _safe_step(scan_static, pages, c, deadline, default=(None, []))
    found_via = "careers page"
    search_pages = []
    if not hit or hit["type"].startswith("unsupported"):
        if use_search:
            search_pages = _safe_step(search_candidates, c, default=[]) or []
            if search_pages:
                notes.append(f"search: {len(search_pages)} candidate pages")
                h2, live2 = _safe_step(scan_static, search_pages, c, deadline, default=(None, []))
                live = list(dict.fromkeys(search_pages[:2] + live + live2))
                if h2 and (not hit or not h2["type"].startswith("unsupported")):
                    hit, found_via = h2, "web search"
    if not hit or hit["type"].startswith("unsupported"):
        g = _safe_step(probe_slugs, c, deadline)
        if g:
            hit, found_via = g, "name guess"
    if hit and not hit["type"].startswith("unsupported"):
        v = verify(hit, c, bridge)
        if v["ok"]:
            return {"source": hit, "verify": v, "via": found_via, "careers_url": hit.get("found_on"), "notes": notes}
        notes.append(f"{hit['type']} found but failed: {v.get('error')}")
    unsupported = hit if hit and hit["type"].startswith("unsupported") else None
    if bridge and bridge.available and time.monotonic() < deadline:
        order = ([unsupported["careers_url"]] if unsupported else []) + live + pages[:3]
        src, v, final = _safe_step(browser_discover, c, list(dict.fromkeys(order)), bridge, deadline, default=(None, None, None))
        if src:
            return {"source": src, "verify": v, "via": "browser", "careers_url": final, "notes": notes}
    best_page = (unsupported or {}).get("careers_url") or (search_pages[0] if search_pages else None) or (live[0] if live else None)
    return {"source": None, "unsupported": unsupported, "careers_url": best_page, "notes": notes}


# ---------------------------------------------------------------- main
def save_companies(companies):
    tmp = COMPANIES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Your target companies. 'source' = where jobs are read from (found by discover.py or set by hand).\n")
        f.write("# Add 'manual: true' inside a source you set by hand so discovery never changes it.\n")
        f.write("# 'quiet: <reason>' = checked by hand, the company simply has nothing for you now (health won't flag it).\n")
        yaml.safe_dump(companies, f, sort_keys=False, allow_unicode=True, width=220)
    os.replace(tmp, COMPANIES)


def main():
    ap = argparse.ArgumentParser(description="Find each company's careers system")
    ap.add_argument("--all", action="store_true", help="re-check every company (except hand-set sources)")
    ap.add_argument("--retry", action="store_true", help="also retry companies marked not found")
    ap.add_argument("--verify", action="store_true", help="also re-test companies that already have a source")
    ap.add_argument("--only", help="comma-separated company names")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--browser-workers", type=int, default=2, help="parallel browser windows (more = faster, more memory)")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--no-search", action="store_true")
    ap.add_argument("--budget", type=int, default=150, help="max seconds per company")
    args = ap.parse_args()

    companies = yaml.safe_load(open(COMPANIES, encoding="utf-8"))
    only = {x.strip().lower() for x in args.only.split(",")} if args.only else None
    today = dt.date.today().isoformat()
    todo = []
    for c in companies:
        src = c.get("source") or {}
        if only:
            if c["name"].lower() in only:
                todo.append(c)
            continue
        if src.get("manual") and not args.verify:
            continue
        if c.get("skip_discovery"):          # checked by hand: nothing to find (merged company, referral-only, ...)
            continue
        if src.get("type") in REGISTRY:
            if args.all or args.verify:
                todo.append(c)
            continue
        last = c.get("checked")
        if last and not (args.retry or args.all) and c.get("status") == "not_found" and not c.get("try"):
            continue
        todo.append(c)

    bridge = None
    if not args.no_browser:
        from browser import get_bridge, HAVE_PLAYWRIGHT
        if HAVE_PLAYWRIGHT:
            bridge = get_bridge(args.browser_workers)
        else:
            print("ℹ  Playwright isn't installed, so the browser step is skipped (fewer companies will be found).\n"
                  "   To enable it:  pip install playwright  &&  python -m playwright install chromium\n")

    print(f"Discovering {len(todo)} companies with {args.workers} workers"
          f"{'' if bridge else ' (no browser)'}. Ctrl+C stops safely; run again to continue.\n", flush=True)
    by_name = {c["name"]: c for c in companies}
    report = {}
    old = {}
    try:
        old = {r["name"]: r for r in json.load(open(REPORT, encoding="utf-8")).get("results", [])}
    except Exception:
        pass
    counter = {"n": 0, "found": 0}

    def work(c):
        src = c.get("source") or {}
        if src.get("type") in REGISTRY and not args.all and not only:
            v = verify(src, c, bridge)                     # --verify: test the existing source first
            if v["ok"] or src.get("manual"):
                return {"source": src, "verify": v, "via": "existing", "careers_url": c.get("careers_url")}
        clean = {k: v for k, v in c.items() if k != "source"}
        return discover_one(clean, bridge, use_search=not args.no_search, budget=args.budget)

    def on_result(c, res, err):
        counter["n"] += 1
        e = by_name[c["name"]]
        e["checked"] = today
        if err is not None:
            msg = f"{type(err).__name__}: {str(err)[:150]}"
            report[c["name"]] = {"name": c["name"], "error": msg}
            print(f"[{counter['n']}/{len(todo)}] ✗ {c['name']}: {msg}", flush=True)
        else:
            if res.get("source"):
                src = {k: v for k, v in res["source"].items() if k not in ("india_jobs", "total_jobs", "sample_titles", "found_count")}
                e["source"] = src
                e["status"] = "found"
                counter["found"] += 1
            else:
                e["status"] = "not_found"
                if e.get("source", {}).get("type") not in REGISTRY:
                    e.pop("source", None)
                if res.get("unsupported"):
                    e["careers_system"] = res["unsupported"]["type"].replace("unsupported:", "")
            if res.get("careers_url") and not e.get("careers_url_manual"):
                e["careers_url"] = res["careers_url"]
            report[c["name"]] = dict(res, name=c["name"])
            v = res.get("verify") or {}
            tag = (f"✓ {res['source']['type']}{' (browser)' if res['source'].get('browser') or res['source']['type'] == 'dom' else ''}"
                   f" via {res.get('via')} — {v.get('india', '?')} India jobs of {v.get('total', '?')}") if res.get("source") \
                else ("· not found" + (f" (uses {e.get('careers_system')})" if e.get("careers_system") else ""))
            print(f"[{counter['n']}/{len(todo)}] {tag:70.70s} {c['name']}", flush=True)
        if counter["n"] % 5 == 0:
            save_companies(companies)

    stats = run_all(todo, work, workers=args.workers, label=lambda c: c["name"], on_result=on_result,
                    task_timeout=args.budget + 60)
    save_companies(companies)
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    old.update(report)
    tracked = [c for c in companies if (c.get("source") or {}).get("type") in REGISTRY]
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump({"generated_at": now_iso(), "tracked": len(tracked), "total": len(companies),
                   "results": sorted(old.values(), key=lambda r: r["name"].lower())}, f, indent=1, default=str)
    print(f"\n{'Stopped early. ' if stats['stopped'] else ''}Checked {stats['done']} companies in {stats['secs']}s; "
          f"found {counter['found']}. Tracking {len(tracked)}/{len(companies)} companies automatically.")
    missing = [c["name"] for c in companies if (c.get("source") or {}).get("type") not in REGISTRY]
    if missing:
        print(f"Not automatic yet ({len(missing)}): " + ", ".join(missing[:80]) + (" …" if len(missing) > 80 else ""))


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

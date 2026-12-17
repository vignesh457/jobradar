"""Hackathons, hiring challenges and coding contests from public listings -> docs/data/events.json.

  python scripts/fetch_events.py            refresh (skipped if the file is less than 3 hours old)
  python scripts/fetch_events.py --force    refresh now

Sources (all public JSON that the sites' own pages use; checked by hand in Dec 2026):
  Unstop        hackathons + hiring challenges (India's biggest; company hiring challenges live here)
  HackerEarth   hackathons and hiring challenges it hosts
  Devfolio      Indian college / community hackathons
  Hack2skill    corporate hackathons in India (Google, AWS, ...)
  Devpost       online hackathons worldwide (only online ones are kept)
  CodeChef, Codeforces, LeetCode   coding contests (good practice for online coding rounds)
"""
import os, sys, re, json, html, argparse, datetime as dt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml
import common
from common import get_json, post_json, Blocked, html_to_text

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "docs", "data")
EVENTS = os.path.join(DATA, "events.json")
COMPANIES = os.path.join(ROOT, "config", "companies.yaml")
REFRESH_HOURS = 3
UTC = dt.timezone.utc

_HYD = re.compile(r"hyderabad|secunderabad|telangana|gachibowli|hitec", re.I)
_HIRING = re.compile(r"\bppi\b|\bppo\b|pre[\s-]placement|interview opportunit|hiring|job offer|recruit|placement|internship offer|full[\s-]time role", re.I)
_TECH = re.compile(r"code|coding|program|hack|develop|software|engineer|\bai\b|\bml\b|machine learning|data|cloud|web|app|cyber|"
                   r"security|blockchain|devops|algorithm|python|java|genai|llm|agent|tech", re.I)
_PROS = {"fresher", "freshers", "experienced professionals", "all", "everyone", "working professionals", "professionals"}


def now():
    return dt.datetime.now(UTC)


def iso(v):
    """Many date shapes -> ISO UTC string (or None)."""
    if v in (None, "", 0):
        return None
    try:
        if isinstance(v, (int, float)):
            return dt.datetime.fromtimestamp(v / 1000 if v > 1e12 else v, UTC).isoformat(timespec="minutes")
        s = str(v).strip().replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}", s):
            s = s.replace(" ", "T")
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=UTC)
        return d.astimezone(UTC).isoformat(timespec="minutes")
    except Exception:
        return None


def ev(source, id, kind, title, org, url, mode="online", location="", starts=None, ends=None, reg_ends=None,
       eligibility=None, prize="", skills=None, registrations=None, text=""):
    elig = [str(e) for e in (eligibility or []) if e]
    low = {e.lower() for e in elig}
    if not elig or low & {"all", "everyone"}:
        open_to = "everyone"
    elif low & {"fresher", "freshers"}:
        open_to = "freshers"            # graduates welcome (often alongside students / professionals)
    elif low & _PROS:
        open_to = "professionals"
    else:
        open_to = "students"
    return {"id": f"{source}:{id}", "source": source, "kind": kind,
            "title": re.sub(r"\s+", " ", html.unescape(str(title or ""))).strip(),
            "org": re.sub(r"\s+", " ", html.unescape(str(org or ""))).strip(), "url": url,
            "mode": mode, "location": location or "", "hyderabad": bool(_HYD.search(location or "")),
            "starts": iso(starts), "ends": iso(ends), "reg_ends": iso(reg_ends),
            "eligibility": elig[:6], "open_to": open_to, "fresher_ok": open_to in ("everyone", "freshers"),
            "prize": prize or "", "skills": [s for s in (skills or []) if s][:6], "registrations": registrations,
            "ppi": kind == "hiring" or bool(_HIRING.search(text or ""))}


# ---------------- sources ----------------
def unstop():
    out = []
    for kind, opp, pages in (("hiring", "hiring-challenges", 5), ("hackathon", "hackathons", 12)):
        for page in range(1, pages + 1):
            d = get_json(f"https://unstop.com/api/public/opportunity/search-result?opportunity={opp}"
                         f"&page={page}&per_page=30&oppstatus=open")
            block = d.get("data") or {}
            for x in block.get("data") or []:
                skills = [s.get("skill_name") or s.get("skill") for s in x.get("required_skills") or []]
                funcs = [w.get("name") for w in x.get("workfunction") or []]
                blob = " ".join([x.get("title") or "", x.get("subtype") or "", *skills, *funcs])
                if kind == "hiring" and x.get("subtype") != "online_coding_challenge" and not _TECH.search(blob):
                    continue           # Unstop's hiring list also has marketing / finance case competitions
                cash = {}
                for p in x.get("prizes") or []:
                    try:
                        if isinstance(p, dict) and p.get("cash"):
                            cur = p.get("currencyCode") or "INR"
                            cash[cur] = cash.get(cur, 0) + int(float(p["cash"]))
                    except (TypeError, ValueError):
                        pass
                addr = x.get("address_with_country_logo") or {}
                loc = ", ".join(filter(None, [addr.get("city"), addr.get("state")])) if isinstance(addr, dict) else ""
                reg = x.get("regnRequirements") if isinstance(x.get("regnRequirements"), dict) else {}
                out.append(ev("Unstop", x["id"], kind, x.get("title"), (x.get("organisation") or {}).get("name"),
                              x.get("seo_url") or f"https://unstop.com/{x.get('public_url')}",
                              mode=x.get("region") or "online", location=loc if x.get("region") != "online" else "",
                              starts=reg.get("start_regn_dt"), ends=x.get("end_date"), reg_ends=reg.get("end_regn_dt"),
                              eligibility=[f.get("name") for f in x.get("filters") or [] if f.get("type") == "eligible"],
                              prize=" + ".join(("₹" if c == "INR" else "$" if c == "USD" else c + " ") + f"{v:,}" for c, v in cash.items()), skills=skills, registrations=x.get("registerCount"),
                              text=html_to_text(x.get("details") or "")[:4000]))
            if page >= (block.get("last_page") or 1):
                break
    return out


def hackerearth():
    out = []
    for x in get_json("https://www.hackerearth.com/chrome-extension/events/").get("response") or []:
        u = x.get("url") or ""
        kind = "hiring" if "/hiring/" in u else "contest" if "/competitive/" in u else "hackathon"
        out.append(ev("HackerEarth", u.rstrip("/").split("/")[-1], kind, x.get("title"), "HackerEarth", u,
                      starts=x.get("start_utc_tz"), ends=x.get("end_utc_tz"), reg_ends=x.get("end_utc_tz"),
                      eligibility=["Students"] if x.get("college") else [], text=x.get("description") or ""))
    return out


def devfolio():
    out, seen = [], set()
    for typ in ("application_open", "upcoming"):
        d = post_json("https://api.devfolio.co/api/search/hackathons", {"type": typ, "from": 0, "size": 60})
        for h in (d.get("hits") or {}).get("hits") or []:
            s = h.get("_source") or {}
            if not s.get("slug") or s["slug"] in seen:
                continue
            seen.add(s["slug"])
            online = bool(s.get("is_online"))
            if not online and s.get("country") and str(s["country"]).lower() != "india":
                continue          # in person abroad
            loc = "" if online else ", ".join(str(v) for v in (s.get("city"), s.get("state")) if v) or \
                (s.get("location") if isinstance(s.get("location"), str) else "") or "India"
            host = s.get("hosted_by")
            host = host[0] if isinstance(host, list) and host else host
            host = host.get("name") if isinstance(host, dict) else host if isinstance(host, str) else None
            out.append(ev("Devfolio", s["slug"], "hackathon", s.get("name"), host or "Devfolio", f"https://{s['slug']}.devfolio.co",
                          mode="online" if online else "offline", location=loc, starts=s.get("starts_at"),
                          ends=s.get("ends_at"), reg_ends=(s.get("hackathon_setting") or {}).get("reg_ends_at"),
                          text=s.get("tagline") or s.get("desc") or ""))
    return out


def hack2skill():
    d = get_json("https://hack2skill.com/api/v1/innovator/public/event/list?page=1&records=100").get("data") or {}
    out = []
    for e in (d.get("flagshipEvents") or []) + (d.get("communityEvents") or []):
        mode = ((e.get("tags") or {}).get("mode") or {}).get("value") or ""
        url = e.get("customEventUrl") or f"https://hack2skill.com/event/{e.get('eventUrl')}"
        out.append(ev("Hack2skill", e.get("_id") or e.get("eventUrl"), "hackathon", e.get("title"), "Hack2skill",
                      re.sub(r"\?utm_[^#]*", "", url), mode={"VIRTUAL": "online", "IN_PERSON": "offline"}.get(mode, mode.lower() or "online"),
                      starts=e.get("registrationStart"), reg_ends=e.get("registrationEnd"), ends=e.get("registrationEnd")))
    return out


def devpost():
    out = []
    for page in range(1, 13):
        d = get_json(f"https://devpost.com/api/hackathons?status[]=upcoming&status[]=open&page={page}")
        items = d.get("hackathons") or []
        for h in items:
            loc = (h.get("displayed_location") or {}).get("location") or ""
            if loc.lower() != "online" and not common.is_india([loc]):
                continue          # in-person events abroad are not useful here
            prize = re.sub(r"<[^>]+>", "", h.get("prize_amount") or "")
            dates = h.get("submission_period_dates") or ""
            out.append(ev("Devpost", h.get("id"), "hackathon", h.get("title"), h.get("organization_name") or "Devpost",
                          h.get("url"), mode="online" if loc.lower() == "online" else "offline",
                          location="" if loc.lower() == "online" else loc, ends=_devpost_end(dates), reg_ends=_devpost_end(dates),
                          prize=prize if prize.strip("$0, ") else "", skills=[t.get("name") for t in h.get("themes") or []],
                          registrations=h.get("registrations_count"), eligibility=[]))
        if not items or page * len(items) >= ((d.get("meta") or {}).get("total_count") or 0):
            break
    return out


def _devpost_end(s):
    """'Oct 27 - Dec 22, 2026' / 'Nov 11, 2026 - Jan 11, 2027' -> the end date."""
    m = re.search(r"-\s*([A-Z][a-z]{2}) (\d{1,2}), (\d{4})\s*$", s or "")
    if not m:
        return None
    try:
        return dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)} 23:59", "%b %d %Y %H:%M").replace(tzinfo=UTC)\
            .isoformat(timespec="minutes")
    except ValueError:
        return None


def codechef():
    d = get_json("https://www.codechef.com/api/list/contests/all?sort_by=START&sorting_order=asc&offset=0&mode=all")
    out = []
    for c in (d.get("present_contests") or []) + (d.get("future_contests") or []):
        start = iso(c.get("contest_start_date_iso"))
        end = iso(c.get("contest_end_date_iso"))
        out.append(ev("CodeChef", c.get("contest_code"), "contest", c.get("contest_name"), "CodeChef",
                      f"https://www.codechef.com/{c.get('contest_code')}", starts=start, ends=end, reg_ends=end))
    return out


def codeforces():
    d = get_json("https://codeforces.com/api/contest.list?gym=false")
    out = []
    for c in d.get("result") or []:
        if c.get("phase") != "BEFORE":
            continue
        start = c.get("startTimeSeconds")
        end = start + (c.get("durationSeconds") or 0) if start else None
        out.append(ev("Codeforces", c.get("id"), "contest", c.get("name"), "Codeforces",
                      f"https://codeforces.com/contests/{c.get('id')}", starts=start, ends=end, reg_ends=end))
    return out


def leetcode():
    d = post_json("https://leetcode.com/graphql", {"query": "{ upcomingContests { title titleSlug startTime duration } }"},
                  headers={"Referer": "https://leetcode.com/contest/"})
    out = []
    for c in (d.get("data") or {}).get("upcomingContests") or []:
        start = c.get("startTime")
        end = start + (c.get("duration") or 0) if start else None
        out.append(ev("LeetCode", c.get("titleSlug"), "contest", c.get("title"), "LeetCode",
                      f"https://leetcode.com/contest/{c.get('titleSlug')}", starts=start, ends=end, reg_ends=end))
    return out


SOURCES = [("Unstop", unstop, "https://unstop.com/hackathons"), ("HackerEarth", hackerearth, "https://www.hackerearth.com/challenges/"),
           ("Devfolio", devfolio, "https://devfolio.co/hackathons"), ("Hack2skill", hack2skill, "https://hack2skill.com/"),
           ("Devpost", devpost, "https://devpost.com/hackathons"), ("CodeChef", codechef, "https://www.codechef.com/contests"),
           ("Codeforces", codeforces, "https://codeforces.com/contests"), ("LeetCode", leetcode, "https://leetcode.com/contest/")]


def _norm(s):
    return re.sub(r"\b(ltd|limited|inc|pvt|private|llc|llp|india|technologies|technology|solutions|corp|corporation|group|global)\b|[^a-z0-9 ]",
                  " ", (s or "").lower()).split()


def tracked_names():
    try:
        cos = yaml.safe_load(open(COMPANIES, encoding="utf-8")) or []
    except Exception:
        return []
    names = []
    for c in cos:
        w = _norm(re.sub(r"\(.*?\)", "", c["name"]))
        if w and len(" ".join(w)) >= 3:
            names.append((c["name"], " ".join(w)))
    return names


def is_tracked(org, names):
    o = " " + " ".join(_norm(org)) + " "
    for name, key in names:
        if f" {key} " in o:
            return name
    return None


def run_source(fn, origin):
    """Plain request first; if the site refuses (bot wall), try once through a real browser."""
    try:
        return fn()
    except Blocked:
        try:
            import browser
        except ImportError:
            raise
        if not browser.HAVE_PLAYWRIGHT:
            raise
        common.use_browser(browser.get_bridge(1), origin)
        try:
            return fn()
        finally:
            common.use_browser(None, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="refresh even if the file is fresh")
    args = ap.parse_args()
    prev = {}
    try:
        prev = json.load(open(EVENTS, encoding="utf-8"))
    except Exception:
        pass
    if not args.force and prev.get("generated_at"):
        age = (now() - dt.datetime.fromisoformat(prev["generated_at"])).total_seconds() / 3600
        if age < REFRESH_HOURS:
            print(f"Events are {age:.1f} h old (refresh every {REFRESH_HOURS} h): skipping. Use --force to refresh now.")
            return
    old = {e["id"]: e for e in prev.get("events") or []}
    names = tracked_names()
    t = now().isoformat(timespec="minutes")
    events, status = {}, {}
    for name, fn, origin in SOURCES:
        try:
            got = run_source(fn, origin)
            status[name] = {"ok": True, "count": len(got)}
        except Exception as e:
            got = []
            status[name] = {"ok": False, "count": 0, "error": f"{type(e).__name__}: {str(e)[:160]}"}
            # keep that source's still-open events from last time rather than dropping them
            got = [e2 for e2 in old.values() if e2.get("source") == name]
        for e in got:
            events.setdefault(e["id"], e)
        print(f"{'✓' if status[name]['ok'] else '✗'} {name}: {status[name]['count']} {status[name].get('error', '')}", flush=True)
    keep = []
    for e in events.values():
        deadline = e.get("reg_ends") or e.get("ends") or e.get("starts")
        if deadline and deadline < t:
            continue                                   # closed
        e["first_seen"] = (old.get(e["id"]) or {}).get("first_seen") or t
        e["tracked_company"] = is_tracked(e.get("org"), names) or \
            (is_tracked(e.get("title"), names) if e["kind"] == "hiring" else None)   # "Zeta Hiring Challenge" on HackerEarth
        keep.append(e)
    keep.sort(key=lambda e: (e.get("reg_ends") or e.get("ends") or e.get("starts") or "9999"))
    os.makedirs(DATA, exist_ok=True)
    with open(EVENTS + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"generated_at": t, "sources": status, "events": keep}, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(EVENTS + ".tmp", EVENTS)
    kinds = {k: sum(1 for e in keep if e["kind"] == k) for k in ("hiring", "hackathon", "contest")}
    print(f"\n{len(keep)} open events: {kinds['hiring']} hiring challenges, {kinds['hackathon']} hackathons, "
          f"{kinds['contest']} coding contests ({sum(1 for e in keep if e['tracked_company'])} from companies you track).")


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            import browser as _b
            _b.shutdown(wait=5)
        except Exception:
            pass

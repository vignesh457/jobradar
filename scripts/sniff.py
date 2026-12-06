"""Turns what a careers page did in the browser (its network requests, frames, links) into a job source.

1. known():   the page called a careers system we already have a connector for (Workday, Greenhouse, ...)
2. infer_api(): the page loaded jobs from its own JSON API -> learn how to call it again (fields + paging)
3. infer_dom(): no usable API, but the rendered page has job links -> read the links each run
"""
import re, json
from urllib.parse import urlparse, parse_qs, urljoin, unquote

TITLE_KEYS = ["title", "jobtitle", "job_title", "postingtitle", "positionname", "position_name", "designation", "requisitiontitle",
              "positiontitle", "jobname", "job_name", "rolename", "externaltitle", "name", "displayname", "role", "text", "position"]
ID_KEYS = ["id", "jobid", "job_id", "requisitionid", "requisition_id", "reqid", "req_id", "postingid", "positionid", "jobpostingid",
           "uuid", "jobcode", "refnum", "referencecode", "jobreqid", "shortcode", "slug", "code", "key", "reference", "_id", "jobseqno"]
URL_KEYS = ["applyurl", "apply_url", "joburl", "job_url", "absolute_url", "hostedurl", "canonicalpositionurl", "positionurl",
            "detailurl", "jobdetailurl", "shareurl", "publicurl", "careersurl", "careers_url", "jobpath", "job_path", "applylink",
            "externalpath", "permalink", "externalurl", "url", "link", "href", "urls"]
LOC_KEYS = ["locations", "location", "joblocations", "joblocation", "job_location", "worklocation", "work_location", "locationname",
            "primarylocation", "locationstext", "multi_location", "multilocation", "offices", "office", "city", "cityname",
            "city_name", "address", "place", "branch", "country", "state"]
POSTED_KEYS = ["posteddate", "posted_date", "postedon", "posted_on", "publishedat", "published_at", "dateposted", "date_posted",
               "postingdate", "createdat", "created_at", "creationdate", "displaydate", "releaseddate", "publishdate",
               "publish_date", "opendate", "postdate", "postedts", "datecreated", "created", "updatedat", "updated_at", "date"]
DESC_KEYS = ["description", "jobdescription", "job_description", "descriptionplain", "descriptionhtml", "requirements",
             "qualifications", "summary", "jobsummary", "content", "rolesresponsibilities", "responsibilities", "details",
             "overview", "keyskills", "skills", "about", "body"]
EXPMIN_KEYS = ["minexperiencelevel", "minexperience", "min_experience", "experiencemin", "experience_min", "minexp", "min_exp",
               "experiencefrom", "exp_from", "yearsofexperiencemin", "minimumexperience"]
EXPMAX_KEYS = ["maxexperiencelevel", "maxexperience", "max_experience", "experiencemax", "experience_max", "maxexp", "max_exp",
               "experienceto", "exp_to", "yearsofexperiencemax", "maximumexperience"]
EXP_TEXT_KEYS = ["experience", "experiencelevel", "experience_level", "workexperience", "yearsofexperience", "exp"]

PAGE_KEYS = ["page", "pageno", "pagenumber", "page_number", "currentpage", "pageindex", "pg", "p", "pagenum"]
OFFSET_KEYS = ["offset", "start", "from", "skip", "startindex", "startrow", "begin"]
SIZE_KEYS = ["size", "limit", "pagesize", "page_size", "rows", "count", "per_page", "perpage", "num", "recordsperpage",
             "pgsz", "hitsperpage", "max", "maxresults", "length", "take", "results", "first", "items"]

NOT_JOB_SOURCE = re.compile(r"unpkg\.com|jsdelivr|cdnjs|growthbook|launchdarkly|optimizely|statsig|split\.io|contentful|"
                            r"sanity\.io|storyblok|prismic|algolia\.net/1/indexes/[^/]*(?:blog|post|product)|/i18n|/translations?|"
                            r"/locales?/|/menu|/navigation|/products?\b|/categories|/departments\b|/teams\b|/offices\b|emoji", re.I)
JOBBY = re.compile(r"\b(engineers?|developers?|managers?|analysts?|leads?|associates?|interns?|internship|specialists?|"
                   r"executives?|consultants?|designers?|scientists?|architects?|officers?|director|administrator|sde|"
                   r"sdet|programmer|technician|coordinator|head of|representative|accountant|trainee|operator|tester|"
                   r"recruiter|writer|partner|vp|president|counsel|advisor|strategist|owner|researcher|fellow)\b", re.I)


def _kmap(d):
    return {k.lower(): k for k in d.keys()} if isinstance(d, dict) else {}


def _pick(items, candidates, want=lambda v: v not in (None, "", [], {})):
    """Key (original case) present & non-empty in most items, first by preference order."""
    n = len(items)
    for c in candidates:
        hits = 0
        orig = None
        for it in items:
            km = _kmap(it)
            if c in km and want(it[km[c]]):
                hits += 1
                orig = km[c]
        if orig and hits >= max(1, n * 0.6):
            return orig
    return None


def _is_title(v):
    return isinstance(v, str) and 3 <= len(v.strip()) <= 200 and not v.strip().startswith("http")


def _walk_lists(obj, path=(), depth=0):
    if depth > 7:
        return
    if isinstance(obj, list):
        if obj and sum(isinstance(x, dict) for x in obj) >= max(1, 0.6 * len(obj)):
            yield path, obj
        for i, x in enumerate(obj[:3]):
            if isinstance(x, (dict, list)):
                yield from _walk_lists(x, path + (i,), depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                yield from _walk_lists(v, path + (k,), depth + 1)
        # some APIs return {"<id>": {...job...}, ...}
        vals = list(obj.values())
        if len(vals) >= 3 and all(isinstance(v, dict) for v in vals) and _pick(vals[:10], TITLE_KEYS, _is_title):
            yield path + ("*values*",), vals


def get_path(obj, path):
    for p in path:
        if p == "*values*":
            obj = list(obj.values()) if isinstance(obj, dict) else []
        elif isinstance(obj, list):
            obj = obj[p] if isinstance(p, int) and p < len(obj) else None
        elif isinstance(obj, dict):
            obj = obj.get(p)
        else:
            return None
        if obj is None:
            return None
    return obj


def describe_items(items):
    sample = [x for x in items if isinstance(x, dict)][:15]
    if not sample:
        return None
    title = _pick(sample, TITLE_KEYS, _is_title)
    if not title:
        return None
    titles = [str(x.get(title, "")) for x in sample]
    if not any(JOBBY.search(t) for t in titles) and len(items) < 5:
        return None
    return {"title": title,
            "id": _pick(sample, ID_KEYS, lambda v: isinstance(v, (str, int)) and str(v) != ""),
            "url": _pick(sample, URL_KEYS, lambda v: bool(v) and (isinstance(v, (str, list)))),
            "location": _pick(sample, LOC_KEYS),
            "posted": _pick(sample, POSTED_KEYS),
            "desc": _pick(sample, DESC_KEYS, lambda v: isinstance(v, str) and len(v) > 40),
            "exp_min": _pick(sample, EXPMIN_KEYS, lambda v: isinstance(v, (int, float, str)) and str(v) != ""),
            "exp_max": _pick(sample, EXPMAX_KEYS, lambda v: isinstance(v, (int, float, str)) and str(v) != ""),
            "exp_text": _pick(sample, EXP_TEXT_KEYS, lambda v: isinstance(v, (str, int, float)) and str(v) != ""),
            "_jobby": sum(bool(JOBBY.search(t)) for t in titles)}


def _find_key(obj, names, depth=0, path=()):
    """Find a paging key in a query dict or JSON body (nested up to 3 levels). Returns (path, value)."""
    if depth > 3 or not isinstance(obj, dict):
        return None
    for k, v in obj.items():
        if k.lower() in names and (isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit())):
            return path + (k,), int(v)
    for k, v in obj.items():
        if isinstance(v, dict):
            r = _find_key(v, names, depth + 1, path + (k,))
            if r:
                return r
    return None


def paging_spec(url, post):
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query, keep_blank_values=True).items()}
    body, body_kind = None, None
    if post:
        try:
            body, body_kind = json.loads(post), "json"
        except Exception:
            if "=" in post and not post.strip().startswith("<"):
                body, body_kind = {k: v[0] for k, v in parse_qs(post, keep_blank_values=True).items()}, "form"
    for where, src in (("query", q), ("body", body if isinstance(body, dict) else None)):
        if src is None:
            continue
        size = _find_key(src, SIZE_KEYS)
        p = _find_key(src, PAGE_KEYS)
        if p:
            return {"where": where, "path": list(p[0]), "kind": "page", "start": p[1],
                    "size": size[1] if size else None}
        o = _find_key(src, OFFSET_KEYS)
        if o:
            return {"where": where, "path": list(o[0]), "kind": "offset", "start": o[1],
                    "size": size[1] if size else None, "size_path": list(size[0]) if size else None}
    return None


def infer_api(capture, company=None):
    """Pick the network response that looks most like a list of jobs and describe how to call it again."""
    best = None
    for n in capture.get("net") or []:
        body = n.get("body")
        if not body or body.lstrip()[:1] not in "[{":
            continue
        try:
            data = json.loads(body)
        except Exception:
            continue
        if NOT_JOB_SOURCE.search(n["url"]):
            continue
        for path, items in _walk_lists(data):
            d = describe_items(items)
            if not d:
                continue
            titles = [str(it.get(d["title"], "")) for it in items[:30] if isinstance(it, dict)]
            ratio = sum(bool(JOBBY.search(t)) for t in titles) / max(1, len(titles))
            if ratio < 0.4:          # product categories, emoji groups, department names, menu items...
                continue
            score = len(items) + 6 * bool(d["id"]) + 6 * bool(d["url"]) + 8 * bool(d["location"]) + 3 * bool(d["posted"]) \
                + 4 * d["_jobby"] + 3 * bool(d["desc"])
            if re.search(r"job|career|position|opening|requisition|vacanc|posting|search|role", n["url"], re.I):
                score += 10
            if re.search(r"analytics|track|consent|cookie|translation|i18n|menu|nav|config|cms|blog|news|testimon", n["url"], re.I):
                score -= 25
            if best is None or score > best[0]:
                best = (score, n, list(path), d, items)
    if not best or best[0] < 12:
        return None
    score, n, path, d, items = best
    fields = {k: v for k, v in d.items() if v and not k.startswith("_")}
    src = {"type": "api", "url": n["url"], "method": n["method"], "items_path": path, "fields": fields,
           "headers": n.get("headers") or {}, "page_url": capture.get("final_url") or capture.get("url")}
    if n.get("post"):
        src["body"] = n["post"]
    pg = paging_spec(n["url"], n.get("post"))
    if pg:
        src["paging"] = pg
    # job links: API field, else find the job's id inside a link on the page
    if not d.get("url") and d.get("id"):
        tmpl = url_template(capture.get("anchors") or [], [it.get(d["id"]) for it in items[:20] if isinstance(it, dict)])
        if tmpl:
            src["url_template"] = tmpl
    src["sample_titles"] = [str(it.get(d["title"]))[:80] for it in items[:5] if isinstance(it, dict)]
    src["found_count"] = len(items)
    return src


def url_template(anchors, ids):
    for i in ids:
        if i in (None, ""):
            continue
        s = str(i)
        if len(s) < 3:
            continue
        for a in anchors:
            h = a.get("href", "")
            if s in h:
                return h.replace(s, "{id}", 1)
    return None


GENERIC_LINK = re.compile(r"^(apply( now| here)?|view( job| details| more| role| position)?|learn more|read more|details|"
                          r"see (details|more|job)|more info|know more|explore|open|job details|→|›|>|»|show more)$", re.I)


def anchor_to_job(a):
    lines = [l.strip() for l in (a.get("text") or "").split("\n") if l.strip()]
    ctx = [l.strip() for l in (a.get("ctx") or "").split("\n") if l.strip()]
    title = next((l for l in lines if 3 <= len(l) <= 160 and not GENERIC_LINK.match(l)), None) \
        or next((l for l in ctx if 3 <= len(l) <= 160 and not GENERIC_LINK.match(l)), None)
    if not title:
        return None
    locs = [l for l in (lines + ctx) if l != title and len(l) <= 120][:12]
    return {"title": title, "url": a["href"], "locations": locs}


def infer_dom(capture):
    jobs = [j for j in (anchor_to_job(a) for a in capture.get("anchors") or []) if j]
    titles = {j["title"].lower() for j in jobs}
    if len(titles) < 3 or sum(bool(JOBBY.search(t)) for t in titles) < 2:
        return None
    url = capture.get("final_url") or capture.get("url")
    return {"type": "dom", "url": url, "found_count": len(jobs), "sample_titles": [j["title"][:80] for j in jobs[:5]]}


# ---------- known careers systems, recognised from the URLs a page requested ----------
KNOWN_API = [
    (re.compile(r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/wday/cxs/([\w-]+)/([\w-]+)/jobs"),
     lambda m: {"type": "workday", "host": f"{m[1]}.{m[2]}.myworkdayjobs.com", "tenant": m[3], "site": m[4]}),
    (re.compile(r"https://(wd\d+)\.myworkdaysite\.com/wday/cxs/([\w-]+)/([\w-]+)/jobs"),
     lambda m: {"type": "workday", "host": f"{m[1]}.myworkdaysite.com", "tenant": m[2], "site": m[3]}),
    (re.compile(r"boards-api(\.eu)?\.greenhouse\.io/v1/boards/([\w-]+)"),
     lambda m: dict({"type": "greenhouse", "token": m[2]}, **({"eu": True} if m[1] else {}))),
    (re.compile(r"api(\.eu)?\.lever\.co/v0/postings/([\w.-]+)"),
     lambda m: dict({"type": "lever", "slug": m[2]}, **({"eu": True} if m[1] else {}))),
    (re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([\w.%-]+)"), lambda m: {"type": "ashby", "name": unquote(m[1])}),
    (re.compile(r"api\.smartrecruiters\.com/v1/companies/([\w-]+)/postings"), lambda m: {"type": "smartrecruiters", "id": m[1]}),
    (re.compile(r"https://([\w.-]+)/api/pcsx/search\?.*?domain=([\w.-]+)"),
     lambda m: {"type": "eightfold", "host": m[1], "domain": m[2]}),
    (re.compile(r"https://([\w.-]+)/api/apply/v2/jobs\?.*?domain=([\w.-]+)"),
     lambda m: {"type": "eightfold", "host": m[1], "domain": m[2]}),
    (re.compile(r"https://([\w.-]+\.oraclecloud\.com)/hcmRestApi/resources/[\w.]+/recruitingCEJobRequisitions.*?siteNumber=([\w-]+)"),
     lambda m: {"type": "oracle_hcm", "host": m[1], "site": m[2]}),
    (re.compile(r"https://([\w.-]+)/search-jobs/results\?"), lambda m: {"type": "talentbrew", "base": f"https://{m[1]}"}),
    (re.compile(r"apply\.workable\.com/api/v\d/accounts/([\w-]+)/jobs"), lambda m: {"type": "workable", "slug": m[1]}),
    (re.compile(r"https://([\w-]+)\.recruitee\.com/api/offers"), lambda m: {"type": "recruitee", "slug": m[1]}),
]


def known(capture, fingerprint_fn, company):
    urls = list(capture.get("requests") or []) + [n["url"] for n in capture.get("net") or []]
    for u in urls:
        for rx, mk in KNOWN_API:
            m = rx.search(u)
            if m:
                return mk(m)
    # Phenom: POST /widgets with refNum
    for n in capture.get("net") or []:
        if n["url"].endswith("/widgets") and n.get("post") and "refNum" in n["post"]:
            try:
                b = json.loads(n["post"])
                return {"type": "phenom", "host": urlparse(n["url"]).netloc, "refnum": b["refNum"],
                        "locale": f"{b.get('lang', 'en')}_{b.get('country', 'global')}"}
            except Exception:
                pass
    blob = "\n".join(urls + (capture.get("frames") or []) + [capture.get("final_url") or ""]) + "\n" + (capture.get("html") or "")[:1_500_000]
    return fingerprint_fn(blob, capture.get("final_url") or "", company)

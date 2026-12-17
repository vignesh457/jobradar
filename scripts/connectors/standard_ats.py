"""Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee: public job-board APIs."""
from common import get, get_json, post_json, job, html_to_text, is_india, check_stop


# ---------- Greenhouse ----------
def _gh_base(src):
    return "https://boards-api.eu.greenhouse.io" if src.get("eu") else "https://boards-api.greenhouse.io"


def greenhouse_list(src, company):
    """Whole board with descriptions in one request; big boards (DoorDash, Coupang: 400-700 jobs) can be 10-40 MB,
    so the size cap is raised here. If even that is too much, list without descriptions and fetch them per job."""
    token, base = src["token"], _gh_base(src)
    from common import TooBig
    try:
        data = get_json(f"{base}/v1/boards/{token}/jobs?content=true", max_bytes=60_000_000, timeout=120)
        with_desc = True
    except (TooBig, TimeoutError):
        data = get_json(f"{base}/v1/boards/{token}/jobs", max_bytes=20_000_000, timeout=90)
        with_desc = False
    out = []
    for j in data.get("jobs", []):
        locs = [(j.get("location") or {}).get("name", "")]
        for o in j.get("offices") or []:
            locs += [o.get("name") or "", o.get("location") or ""]
        out.append(job(j["id"], j.get("title"), j.get("absolute_url"), locs,
                       posted=j.get("first_published") or j.get("updated_at"),
                       desc=html_to_text(j.get("content")) if with_desc else None, ref=j["id"]))
    return out


def greenhouse_detail(src, j):
    d = get_json(f"{_gh_base(src)}/v1/boards/{src['token']}/jobs/{j['ref']}")
    return html_to_text(d.get("content"))


# ---------- Lever ----------
def lever_list(src, company):
    slug = src["slug"]
    base = "https://api.eu.lever.co" if src.get("eu") else "https://api.lever.co"
    out, skip = [], 0
    while True:
        data = get_json(f"{base}/v0/postings/{slug}?mode=json&skip={skip}&limit=250")
        if not data:
            break
        for j in data:
            c = j.get("categories") or {}
            locs = [c.get("location") or ""] + list(c.get("allLocations") or [])
            if j.get("country"):
                locs.append("India" if j["country"] == "IN" else j["country"])
            desc = " ".join([j.get("descriptionPlain") or ""] +
                            [f"{l.get('text','')}: {html_to_text(l.get('content'))}" for l in j.get("lists") or []] +
                            [j.get("additionalPlain") or ""])
            out.append(job(j["id"], j.get("text"), j.get("hostedUrl"), locs, posted=j.get("createdAt"), desc=desc))
        if len(data) < 250:
            break
        skip += 250
    return out


# ---------- Ashby ----------
def ashby_list(src, company):
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{src['name']}?includeCompensation=false")
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""]
        for s in j.get("secondaryLocations") or []:
            locs.append(s.get("location") or "")
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        locs += [addr.get("addressLocality") or "", addr.get("addressCountry") or ""]
        out.append(job(j.get("id"), j.get("title"), j.get("jobUrl"), locs, posted=j.get("publishedAt"),
                       desc=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml"))))
    return out


# ---------- SmartRecruiters ----------
def smartrecruiters_list(src, company):
    cid = src["id"]
    out, offset = [], 0
    while offset < 2000:
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{cid}/postings?limit=100&offset={offset}&country=in")
        items = data.get("content") or []
        for j in items:
            loc = j.get("location") or {}
            locs = [loc.get("fullLocation") or "", ", ".join(x for x in [loc.get("city"), loc.get("region")] if x),
                    "India" if (loc.get("country") or "").lower() == "in" else (loc.get("country") or "")]
            out.append(job(j["id"], j.get("name"), f"https://jobs.smartrecruiters.com/{cid}/{j['id']}", locs,
                           posted=j.get("releasedDate"), ref=j.get("ref")))
        offset += 100
        if offset >= (data.get("totalFound") or 0) or not items:
            break
    return out


def smartrecruiters_detail(src, j):
    if not j.get("ref"):
        return None
    d = get_json(j["ref"])
    secs = ((d.get("jobAd") or {}).get("sections") or {})
    return " ".join(html_to_text((secs.get(k) or {}).get("text")) for k in
                    ("jobDescription", "qualifications", "additionalInformation"))


# ---------- Workable ----------
def _workable_widget(slug):
    """GET /api/v1/widget/accounts/{slug}: every job in one request (the v3 search API rate-limits hard, 429)."""
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
    out = []
    for j in data.get("jobs") or []:
        locs = [", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x)]
        for l in j.get("locations") or []:
            locs.append(", ".join(x for x in [l.get("city"), l.get("region") or l.get("state"), l.get("country")] if x))
        code = j.get("shortcode") or j.get("code")
        out.append(job(code, j.get("title"), j.get("url") or f"https://apply.workable.com/{slug}/j/{code}/",
                       locs, posted=j.get("published_on") or j.get("created_at"), ref=code))
    return out


def workable_list(src, company):
    slug = src["slug"]
    try:
        return _workable_widget(slug)
    except Exception:
        pass
    out, token = [], None
    for _ in range(20):
        body = {"query": "", "location": [], "department": [], "worktype": [], "remote": []}
        if token:
            body["token"] = token
        data = post_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", body)
        for j in data.get("results", []):
            loc = j.get("location") or {}
            locs = [", ".join(x for x in [loc.get("city"), loc.get("region"), loc.get("country")] if x)]
            for l in j.get("locations") or []:
                locs.append(", ".join(x for x in [l.get("city"), l.get("region"), l.get("country")] if x))
            out.append(job(j["shortcode"], j.get("title"), f"https://apply.workable.com/{slug}/j/{j['shortcode']}/",
                           locs, posted=j.get("published"), ref=j["shortcode"]))
        token = data.get("nextPage")
        if not token:
            break
    return out


def workable_detail(src, j):
    d = get_json(f"https://apply.workable.com/api/v2/accounts/{src['slug']}/jobs/{j['ref']}")
    return " ".join(html_to_text(d.get(k)) for k in ("description", "requirements", "benefits"))


# ---------- Recruitee ----------
def recruitee_list(src, company):
    data = get_json(f"https://{src['slug']}.recruitee.com/api/offers/")
    out = []
    for j in data.get("offers", []):
        locs = [j.get("location") or "", j.get("city") or "", j.get("country") or ""]
        for l in j.get("locations") or []:
            locs.append(", ".join(x for x in [l.get("city"), l.get("country")] if x))
        out.append(job(j["id"], j.get("title"), j.get("careers_url"), locs, posted=j.get("published_at"),
                       desc=html_to_text((j.get("description") or "") + " " + (j.get("requirements") or ""))))
    return out


# ---------- Darwinbox (many Indian companies: {company}.darwinbox.in) ----------
def darwinbox_list(src, company):
    """POST /ms/candidateapi/job/alljobs?companyId=main with {"page": n} -> {status, data: [...], job_counts}. 10 per page."""
    host = src["host"]
    cid = src.get("company_id", "main")
    api = f"https://{host}/ms/candidateapi/job/alljobs?companyId={cid}"
    out, seen = [], set()
    for page in range(1, 80):
        check_stop()
        d = post_json(api, {"page": page})
        if not isinstance(d, dict) or d.get("status") not in (None, "success"):
            raise RuntimeError(f"Darwinbox answered: {str(d)[:120]}")
        new = 0
        for x in d.get("data") or []:
            jid = x.get("id") or x.get("_id")
            if not jid or jid in seen:
                continue
            seen.add(jid)
            new += 1
            exp = None
            try:
                lo = float(x.get("experience_from"))
                hi = x.get("experience_to")
                exp = (lo, float(hi) if hi not in (None, "") else None)
            except (TypeError, ValueError):
                pass
            posted = x.get("posted_on") or x.get("created_on")
            if isinstance(posted, str) and posted.isdigit():
                posted = int(posted)
            out.append(job(jid, x.get("title") or x.get("designation_name"),
                           f"https://{host}/ms/candidatev2/{cid}/careers/jobDetails/{jid}",
                           [x.get("locations") or x.get("officelocation_show_arr") or x.get("country") or ""],
                           posted=posted, exp=exp))
        total = d.get("job_counts") or 0
        if not new or len(out) >= total:
            break
    return out


# ---------- Zwayam (Indian ATS: Coforge and others; public.zwayam.com) ----------
def zwayam_list(src, company):
    """POST public.zwayam.com/jobs/search (form fields filterCri / domain / companyId=base64(id)); 10 per page, row offset."""
    import base64, json as _json
    from common import post
    dom = src["domain"]
    cid = base64.b64encode(str(src["company_id"]).encode()).decode()
    base = f"https://{dom}{src.get('path', '')}"
    out, seen = [], set()
    for start in range(0, 3000, 10):
        check_stop()
        crit = _json.dumps({"paginationStartNo": start, "selectedCall": "sort",
                            "sortCriteria": {"name": "modifiedDate", "isAscending": False}, "anyOfTheseWords": ""})
        r = post("https://public.zwayam.com/jobs/search", data={"filterCri": crit, "domain": dom, "companyId": cid})
        r.raise_for_status()
        d = (_json.loads(r.text or "{}").get("data")) or {}
        new = 0
        for it in d.get("data") or []:
            s = it.get("_source") or {}
            jid = s.get("id")
            if jid is None or jid in seen:
                continue
            seen.add(jid)
            new += 1
            exp = None
            try:
                lo = s.get("minYrsOfExperience") or s.get("minYearOfExperience")
                hi = s.get("maxYrsOfExperience") or s.get("maxYearOfExperience")
                exp = (float(lo), float(hi) if hi not in (None, "") else None) if lo not in (None, "") else None
            except (TypeError, ValueError):
                pass
            slug = s.get("jobUrl")
            url = f"{base}/jobview/{slug}" if slug else base
            if slug and src.get("url_id"):          # e.g. Persistent: /jobview/<slug>?id=<id>
                url += f"?id={jid}"
            locs = [s.get("locationSeparatedbySlash") or s.get("location") or s.get("city") or ""]
            out.append(job(jid, s.get("jobTitle"), url, locs, posted=s.get("createdDate"), exp=exp))
        if not new or not d.get("hasMoreData"):
            break
    return out


# ---------- Pinpoint (company.pinpointhq.com or a custom domain; GET /postings.json) ----------
def pinpoint_list(src, company):
    base = src["base"].rstrip("/")
    d = get_json(f"{base}/postings.json", max_bytes=30_000_000, timeout=90)
    out = []
    for x in d.get("data") or []:
        loc = x.get("location") or {}
        locs = [", ".join(v for v in [loc.get("city"), loc.get("province"), loc.get("name")] if v)]
        desc = " ".join(html_to_text(x.get(k)) for k in ("description", "key_responsibilities", "skills_knowledge_expertise") if x.get(k))
        out.append(job(x.get("id"), x.get("title"), x.get("url") or f"{base}{x.get('path', '')}", locs, desc=desc or None))
    return out


# ---------- HiBob careers sites ({company}.careers.hibob.com; GET /api/job-ad) ----------
def hibob_list(src, company):
    base = src.get("base") or f"https://{src['slug']}.careers.hibob.com"
    d = get_json(f"{base.rstrip('/')}/api/job-ad", max_bytes=30_000_000, timeout=90)
    out = []
    for x in d.get("jobAdDetails") or []:
        locs = [x.get("site") or "", x.get("country") or ""]
        for p in x.get("postingLocations") or []:
            if isinstance(p, dict):
                locs.append(", ".join(str(v) for v in p.values() if isinstance(v, str)))
        desc = " ".join(html_to_text(x.get(k)) for k in ("description", "responsibilities", "requirements") if x.get(k))
        out.append(job(x.get("id"), x.get("title"), f"{base.rstrip('/')}/jobs/{x.get('id')}", [l for l in locs if l],
                       posted=x.get("publishedAt"), desc=desc or None))
    return out


# ---------- TurboHire (Flipkart, Cleartrip, ...: <org>.turbohire.co/careerpage/<orgId>) ----------
def turbohire_list(src, company):
    """GET /api/token/noauth (anonymous token) -> POST /api/careerpagev2/jobids (all ids)
    -> POST /api/careerpagev2/publicjobsbyids in batches. Verified live on Flipkart, Dec 2026."""
    import json as _json
    api = src.get("api", "https://thapi.azurewebsites.net")
    org, page_type = src["org"], str(src.get("page_type", 0))
    tok = get_json(f"{api}/api/token/noauth").get("access_token")
    if not tok:
        raise RuntimeError("TurboHire gave no access token")
    h = {"Authorization": f"Bearer {tok}"}
    ids = post_json(f"{api}/api/careerpagev2/jobids", {
        "Filter": None, "ResumeId": "00000000-0000-0000-0000-000000000000", "OrgId": org, "PageType": page_type,
        "Skip": 0, "Top": 1000, "SortByScore": False, "IsQnA": False, "UseCache": False}, headers=h).get("JobIds") or []
    out, host = [], src.get("host") or "app.turbohire.co"
    client = (src.get("client") or "").lower()
    for i in range(0, len(ids), 50):
        check_stop()
        d = post_json(f"{api}/api/careerpagev2/publicjobsbyids?orgId={org}&pageType={page_type}",
                      {"JobIds": ids[i:i + 50]}, headers=h)
        for x in d.get("Result") or []:
            if client and client not in str(x.get("ClientName") or "").lower():
                continue
            locs = []
            try:
                locs = [l.get("Address") or "" for l in _json.loads(x.get("Location") or "[]")]
            except (ValueError, TypeError, AttributeError):
                locs = [str(x.get("Location") or "")]
            exp = None
            e = x.get("Experience") or {}
            if e.get("Min") is not None:
                exp = (float(e["Min"]), float(e["Max"]) if e.get("Max") is not None else None)
            from urllib.parse import quote
            url = f"https://{host}/job/publicjobs/{quote(str(x.get('JobIdObfuscated') or x['JobId']), safe='')}"
            out.append(job(x["JobId"], x.get("JobTitle"), url, locs, posted=x.get("PublishedDate"),
                           desc=html_to_text(x.get("JobDescV2")) or None, exp=exp))
    return out


# ---------- spire2grow (Myntra: jobs.myntra.com is a Flutter app; its data comes from io.spire2grow.com) ----------
def spire2grow_list(src, company):
    """GET io.spire2grow.com/ies/v1/p/requisition/_search?page=N&size=100 with header workspaceId."""
    api = src.get("api", "https://io.spire2grow.com/ies/v1/p")
    h = {"workspaceId": src["workspace"]}
    out, seen = [], set()
    for page in range(1, 30):
        check_stop()
        d = get_json(f"{api}/requisition/_search?page={page}&size=100&selectedSortOrder=desc&selectedSortField=postedOn",
                     headers=h)
        items = d.get("entities") or []
        new = 0
        for x in items:
            jid = x.get("displayId") or x.get("id")
            if not jid or jid in seen:
                continue
            seen.add(jid)
            new += 1
            locs = [l.get("fqLocationName") or ", ".join(filter(None, [l.get("city"), l.get("country")]))
                    for l in x.get("jobLocation") or []]
            exp = None
            m = x.get("requiredExperienceInMonths") or {}
            if m.get("from") is not None:
                exp = (round(float(m["from"]) / 12, 1), round(float(m["to"]) / 12, 1) if m.get("to") is not None else None)
            posted = (x.get("jobPosting") or {}).get("startDate") or x.get("createdOn")
            out.append(job(jid, x.get("jobTitle"), f"https://{src['domain']}/jobs/{jid}", locs, posted=posted,
                           desc=html_to_text(x.get("jobDescription")) or None, exp=exp))
        if not new or len(seen) >= (d.get("total") or 0):
            break
    return out

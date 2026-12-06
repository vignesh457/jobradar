"""Companies with their own careers sites. Formats checked live in Dec 2026 unless noted."""
import re, json, html
from common import get, get_json, get_text, job, html_to_text, slugify, check_stop, is_india


# ---------- Amazon / AWS (amazon.jobs search.json) ----------
def amazon_list(src, company):
    out, offset = [], 0
    while offset < 3000:
        check_stop()
        d = get_json("https://www.amazon.jobs/en/search.json?normalized_country_code[]=IND&result_limit=100"
                     f"&offset={offset}&sort=recent")
        items = d.get("jobs") or []
        for j in items:
            desc = " ".join(html_to_text(j.get(k)) for k in ("description", "basic_qualifications", "preferred_qualifications"))
            locs = [j.get("normalized_location") or "", j.get("location") or ""]
            out.append(job(j.get("id_icims") or j.get("id"), j.get("title"), "https://www.amazon.jobs" + (j.get("job_path") or ""),
                           locs, posted=j.get("posted_date"), desc=desc))
        offset += 100
        if not items or offset >= (d.get("hits") or 0):
            break
    return out


# ---------- Google (search page embeds the results as AF_initDataCallback 'ds:1') ----------
def _google_ds1(text):
    s = text.find("AF_initDataCallback({key: 'ds:1'")
    if s < 0:
        return None
    a = text.find("data:", s) + 5
    e = text.find(", sideChannel", a)
    return json.loads(text[a:e])


def google_list(src, company):
    out, seen = [], set()
    for page in range(1, 31):
        check_stop()
        t = get_text(f"https://www.google.com/about/careers/applications/jobs/results?location=India&sort_by=date&page={page}")
        data = _google_ds1(t)
        rows = (data or [[]])[0] or []
        new = 0
        for r in rows:
            try:
                jid, title = r[0], r[1]
            except Exception:
                continue
            if jid in seen:
                continue
            seen.add(jid)
            new += 1
            locs = [l[0] for l in (r[9] or []) if l and isinstance(l[0], str)] if len(r) > 9 else []
            desc = " ".join(html_to_text(x[1]) for x in (r[3], r[4], r[19] if len(r) > 19 else None)
                            if isinstance(x, list) and len(x) > 1 and x[1])
            posted = r[12][0] if len(r) > 12 and isinstance(r[12], list) and r[12] else None
            url = f"https://www.google.com/about/careers/applications/jobs/results/{jid}-{slugify(title)}"
            out.append(job(jid, title, url, locs or ["India"], posted=posted, desc=desc))
        total = data[2] if data and len(data) > 2 and isinstance(data[2], int) else None
        if not new or (total and len(seen) >= total):
            break
    return out


# ---------- Apple (search page embeds __staticRouterHydrationData) ----------
def _apple_data(text):
    m = re.search(r'window\.__staticRouterHydrationData\s*=\s*JSON\.parse\("(.*?)"\);', text, re.S)
    if not m:
        return {}
    d = json.loads(json.loads('"' + m.group(1) + '"'))
    ld = d.get("loaderData") or {}
    return next((v for v in ld.values() if isinstance(v, dict) and "searchResults" in v), {})


def apple_list(src, company):
    out, seen = [], set()
    for page in range(1, 31):
        check_stop()
        sr = _apple_data(get_text(f"https://jobs.apple.com/en-in/search?location=india-INDC&sort=newest&page={page}"))
        rows = sr.get("searchResults") or []
        new = 0
        for r in rows:
            jid = r.get("positionId") or r.get("id")
            if not jid or jid in seen:
                continue
            seen.add(jid)
            new += 1
            locs = [", ".join(x for x in [l.get("name"), l.get("countryName")] if x) for l in r.get("locations") or []]
            slug = r.get("transformedPostingTitle") or slugify(r.get("postingTitle"))
            team = (r.get("team") or {}).get("teamCode")
            url = f"https://jobs.apple.com/en-in/details/{r.get('id') or jid}/{slug}" + (f"?team={team}" if team else "")
            out.append(job(jid, r.get("postingTitle"), url, locs or ["India"], posted=r.get("postDateInGMT") or r.get("postingDate"),
                           desc=r.get("jobSummary"), ref=url))
        if not new or len(seen) >= (sr.get("totalRecords") or 0):
            break
    return out


def apple_detail(src, j):
    t = get_text(j["ref"])
    m = re.search(r'window\.__staticRouterHydrationData\s*=\s*JSON\.parse\("(.*?)"\);', t, re.S)
    if not m:
        return None
    d = json.loads(json.loads('"' + m.group(1) + '"'))
    blob = json.dumps(d.get("loaderData") or {})
    q = re.findall(r'"(?:minimumQualifications|keyQualifications|preferredQualifications|description|responsibilities)"\s*:\s*"((?:[^"\\]|\\.)*)"', blob)
    return html_to_text(" ".join(json.loads('"' + x + '"') for x in q)) or None


# ---------- Uber (jobs.uber.com, moved in 2026; location filter is by city name, so page through all) ----------
def uber_list(src, company):
    out, seen = [], set()
    for page in range(1, 160):
        check_stop()
        d = get_json(f"https://jobs.uber.com/api/jobs/search/?page={page}")
        rows = d.get("jobs") or []
        new = 0
        for r in rows:
            jid = str(r.get("Id") or r.get("Reference"))
            if jid in seen:
                continue
            seen.add(jid)
            new += 1
            locs = [", ".join(x for x in [l.get("City"), l.get("Region"), l.get("Country")] if x) for l in r.get("Locations") or []]
            if not is_india(locs):
                continue
            path = next((u.get("Url") for u in r.get("Urls") or [] if u.get("IsDefault")), None) or f"/en/jobs/{jid}/"
            desc = " ".join(html_to_text(r.get(k)) for k in ("Description", "Summary", "AdditionalText") if r.get(k))
            out.append(job(jid, r.get("Title"), "https://jobs.uber.com" + path, locs, posted=r.get("DisplayDate"), desc=desc))
        if not new or page >= (d.get("totalPages") or 0):
            break
    return out


# ---------- Infosys (the careers site's "hot jobs" API carries experience as data) ----------
def infosys_list(src, company):
    d = get_json("https://intapgateway.infosysapps.com/careersci/search/intapjbsrch/getHotJobsDetails?location=All%20locations&sourceId=1,21",
                 headers={"Origin": "https://career.infosys.com", "Referer": "https://career.infosys.com/"})
    out = []
    for r in d.get("hotJobsLists") or []:
        jid = r.get("referenceCode") or r.get("postingId")
        desc = " ".join(str(r.get(k) or "") for k in ("rolesResponsibilities", "educationalRequirement", "preferredSkills",
                                                       "genericSkills", "postingDescription"))
        url = f"https://career.infosys.com/jobdesc?jobReferenceCode={jid}&sourceId=1"
        out.append(job(jid, r.get("postingTitle"), url, [f"{(r.get('location') or '').title()}, India"],
                       desc=html_to_text(desc), exp=(r.get("minExperienceLevel"), r.get("maxExperienceLevel"))))
    return out


# ---------- Atlassian (not re-checked live) ----------
def atlassian_list(src, company):
    data = get_json("https://www.atlassian.com/endpoint/careers/listings")
    out = []
    for j in data if isinstance(data, list) else data.get("listings", []):
        portal = j.get("portalJobPost") or {}
        url = j.get("applyUrl") or portal.get("portalUrl") or f"https://www.atlassian.com/company/careers/details/{j.get('id')}"
        desc = " ".join(html_to_text(j.get(k)) for k in ("overview", "responsibilities", "qualifications"))
        out.append(job(j.get("id"), j.get("title"), url, j.get("locations") or [], posted=portal.get("updatedDate"), desc=desc))
    return out


# ---------- LinkedIn's own jobs, via the public guest job search (not re-checked live) ----------
_LI_CARD = re.compile(r'<li>.*?</li>', re.S)


def linkedin_company_list(src, company):
    out = []
    for start in range(0, 250, 25):
        check_stop()
        r = get("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                f"?f_C={src['company_id']}&location=India&sortBy=DD&start={start}")
        if r.status_code != 200 or not r.text.strip():
            break
        cards = _LI_CARD.findall(r.text)
        if not cards:
            break
        for c in cards:
            jid = re.search(r'jobPosting:(\d+)', c)
            link = re.search(r'href="(https://[^"]*linkedin\.com/jobs/view/[^"?]+)', c)
            title = re.search(r'base-search-card__title[^>]*>(.*?)<', c, re.S)
            loc = re.search(r'job-search-card__location[^>]*>(.*?)<', c, re.S)
            date = re.search(r'datetime="([\d-]+)"', c)
            if jid and link:
                out.append(job(jid.group(1), html_to_text(title.group(1)) if title else "", link.group(1),
                               [html_to_text(loc.group(1)) if loc else "India"], posted=date.group(1) if date else None))
    return out


# ---------- IBM (www.ibm.com/careers/search -> www-api.ibm.com/search/api/v2) ----------
def ibm_list(src, company):
    """IBM's careers search API: POST with a country filter, 100 per page. field_keyword_19 = city ("Bangalore, IN"),
    field_keyword_18 = level ("Entry Level", "Professional", "Internship")."""
    import re as _re
    from common import post_json, job, check_stop, html_to_text
    country = src.get("country", "India")
    out, seen = [], set()
    for page in range(0, 60):
        check_stop()
        body = {"appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}},
                "post_filter": {"term": {"field_keyword_05": country}}, "size": 100, "from": page * 100,
                "sort": [{"_score": "desc"}, {"pageviews": "desc"}], "lang": "zz", "localeSelector": {}, "p": page + 1,
                "sm": {"query": "", "lang": "zz"},
                "_source": ["_id", "title", "url", "description", "field_keyword_17", "field_keyword_08", "field_keyword_18", "field_keyword_19"]}
        d = post_json("https://www-api.ibm.com/search/api/v2", body)
        hits = ((d.get("hits") or {}).get("hits")) or []
        new = 0
        for h in hits:
            x = h.get("_source") or {}
            url = x.get("url") or ""
            m = _re.search(r"jobId=(\d+)", url)
            jid = m.group(1) if m else (h.get("_id") or url)
            if not jid or jid in seen:
                continue
            seen.add(jid)
            new += 1
            level = x.get("field_keyword_18") or ""
            desc = html_to_text(x.get("description") or "") + (f" Experience level: {level}." if level else "")
            out.append(job(jid, x.get("title"), url, [x.get("field_keyword_19") or "", country], desc=desc or None))
        total = ((d.get("hits") or {}).get("total") or {}).get("value") or 0
        if not new or len(out) >= total:
            break
    return out

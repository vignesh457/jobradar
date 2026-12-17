"""Eightfold, Oracle Recruiting Cloud, SuccessFactors career sites, Phenom career sites."""
import re, json
from urllib.parse import urljoin, quote
from common import get, get_json, post_json, job, html_to_text, INDIA_PLACES, check_stop


# ---------- Eightfold (Microsoft, Qualcomm, PayPal, Morgan Stanley, Amex ...) ----------
def eightfold_list(src, company):
    host, domain = src["host"], src["domain"]
    out = []
    try:  # newer "PCSX" career sites
        start = 0
        while start < 2000:
            check_stop()
            d = get_json(f"https://{host}/api/pcsx/search?domain={domain}&query=&location=India&start={start}&sort_by=timestamp")
            data = d.get("data") or {}
            items = data.get("positions") or []
            for p in items:
                url = p.get("positionUrl") or f"/careers/job/{p['id']}"
                if url.startswith("/"):
                    url = f"https://{host}{url}"
                locs = list(p.get("locations") or []) + list(p.get("standardizedLocations") or [])
                out.append(job(p["id"], p.get("name"), url, locs, posted=p.get("postedTs") or p.get("creationTs"),
                               ref=("pcsx", p["id"])))
            start += len(items) or 10
            if not items or start >= (data.get("count") or 0):
                break
        if out:
            return out
    except Exception:
        out = []
    start = 0  # classic Eightfold API
    while start < 2000:
        d = get_json(f"https://{host}/api/apply/v2/jobs?domain={domain}&start={start}&num=10&location=India&sort_by=timestamp")
        items = d.get("positions") or []
        for p in items:
            url = p.get("canonicalPositionUrl") or f"https://{host}/careers?pid={p['id']}&domain={domain}"
            locs = p.get("locations") or [p.get("location") or ""]
            out.append(job(p["id"], p.get("name"), url, locs, posted=p.get("t_create"),
                           desc=html_to_text(p.get("job_description")) or None, ref=("v2", p["id"])))
        start += len(items) or 10
        if not items or start >= (d.get("count") or 0):
            break
    return out


def eightfold_detail(src, j):
    kind, pid = j["ref"]
    host, domain = src["host"], src["domain"]
    if kind == "pcsx":
        d = get_json(f"https://{host}/api/pcsx/position_details?position_id={pid}&domain={domain}&hl=en")
        data = d.get("data") or {}
        return html_to_text(data.get("jobDescription") or data.get("job_description"))
    d = get_json(f"https://{host}/api/apply/v2/jobs/{pid}?domain={domain}")
    return html_to_text(d.get("job_description"))


# ---------- Oracle Recruiting Cloud (JPMorganChase, Oracle, TI, ...) ----------
def _oracle_url(src, finder):
    return (f"https://{src['host']}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
            f"&expand=requisitionList.secondaryLocations&finder=findReqs;{finder}")


def oracle_hcm_list(src, company):
    site = src["site"]
    base = f"siteNumber={site},facetsList=LOCATIONS,limit=25,sortBy=POSTING_DATES_DESC"
    first = get_json(_oracle_url(src, base + ",offset=0"))
    item = (first.get("items") or [{}])[0]
    facets = item.get("locationsFacet") or []
    india_ids = [str(f["Id"]) for f in facets if (f.get("Name") or "").strip().lower() == "india"] or \
                [str(f["Id"]) for f in facets if (f.get("Name") or "").lower().endswith(", india")][:1]
    sel = f",selectedLocationsFacet={';'.join(india_ids)}" if india_ids else ""
    out, offset = [], 0
    while offset < 2500:
        d = get_json(_oracle_url(src, base + sel + f",offset={offset}"))
        it = (d.get("items") or [{}])[0]
        reqs = it.get("requisitionList") or []
        for r in reqs:
            locs = [r.get("PrimaryLocation") or ""] + [s.get("Name") or "" for s in r.get("secondaryLocations") or []]
            if india_ids and r.get("PrimaryLocationCountry") == "IN":
                locs.append("India")
            url = (f"{src['job_base'].rstrip('/')}/job/{r['Id']}" if src.get("job_base")     # company's own domain
                   else f"https://{src['host']}/hcmUI/CandidateExperience/en/sites/{site}/job/{r['Id']}")
            out.append(job(r["Id"], r.get("Title"), url, locs, posted=r.get("PostedDate"), ref=r["Id"]))
        offset += 25
        if not reqs or offset >= (it.get("TotalJobsCount") or 0):
            break
    return out


def oracle_hcm_detail(src, j):
    url = (f"https://{src['host']}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true"
           f"&finder=ById;Id=%22{j['ref']}%22,siteNumber={src['site']}")
    d = get_json(url)
    it = (d.get("items") or [{}])[0]
    return " ".join(html_to_text(it.get(k)) for k in
                    ("ExternalDescriptionStr", "ExternalQualificationsStr", "ExternalResponsibilitiesStr"))


# ---------- SuccessFactors career sites (jobs.sap.com, careers.ey.com, ...) ----------
_SF_ROW = re.compile(r'<tr class="data-row".*?</tr>', re.S)
_SF_LINK = re.compile(r'<a[^>]+class="jobTitle-link"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_SF_LOC = re.compile(r'<span class="jobLocation">(.*?)</span>', re.S)
_SF_DATE = re.compile(r'<span class="jobDate">(.*?)</span>', re.S)


def sf_rmk_list(src, company):
    base = src["base"].rstrip("/")
    out, start, seen = [], 0, set()
    while start < 1500:
        r = get(f"{base}/search/?q=&locationsearch=India&sortColumn=referencedate&sortDirection=desc&startrow={start}")
        r.raise_for_status()
        rows = _SF_ROW.findall(r.text)
        new = 0
        for row in rows:
            m = _SF_LINK.search(row)
            if not m:
                continue
            href = m.group(1)
            if href in seen:
                continue
            seen.add(href)
            new += 1
            loc = _SF_LOC.search(row)
            date = _SF_DATE.search(row)
            jid = re.search(r"/(\d+)/?$", href)
            full = urljoin(base + "/", href)
            out.append(job(jid.group(1) if jid else href, html_to_text(m.group(2)), full,
                           [html_to_text(loc.group(1)) if loc else "India"],
                           posted=html_to_text(date.group(1)) if date else None, ref=full))
        if not new:
            break
        start += len(rows)
    return out


def sf_rmk_detail(src, j):
    r = get(j["ref"])
    m = re.search(r'<span class="jobdescription">(.*?)</span>\s*</div>', r.text, re.S) or \
        re.search(r'itemprop="description"[^>]*>(.*?)</(?:span|div)>\s*</div>', r.text, re.S)
    return html_to_text(m.group(1)) if m else None


# ---------- Phenom career sites ----------
def _phenom_refnum(host, locale):
    lang, country = locale.split("_", 1)
    for path in (f"/{country}/{lang}/search-results", f"/{lang}/{country}/search-results", "/search-results", "/"):
        try:
            r = get(f"https://{host}{path}")
            m = re.search(r'"refNum"\s*:\s*"(\w+)"', r.text)
            if m:
                return m.group(1)
        except Exception:
            continue
    raise RuntimeError(f"could not find Phenom refNum on {host}")


def _phenom_india_value(host, lang, country, ref_num):
    """Sites label the country facet differently: "India", "IND" (OpenText) or "IN". Ask for the facet list once."""
    body = {"lang": lang, "deviceType": "desktop", "country": country, "pageName": "search-results",
            "ddoKey": "refineSearch", "from": 0, "jobs": False, "counts": True, "all_fields": ["country"], "size": 1,
            "clearAll": False, "jdsource": "facets", "keywords": "", "global": True, "selected_fields": {},
            "refNum": ref_num, "locationData": {}}
    try:
        d = post_json(f"https://{host}/widgets", body)
        aggs = ((d.get("refineSearch") or {}).get("data") or {}).get("aggregations") or []
        for a in aggs:
            if a.get("field") == "country":
                for k in (a.get("value") or {}):
                    if str(k).strip().lower() in ("india", "ind", "in"):
                        return k
    except Exception:
        pass
    return "India"


def phenom_list(src, company):
    host = src["host"]
    ref_num = src.get("refnum") or _phenom_refnum(host, src.get("locale", "en_global"))
    locale = src.get("locale", "en_global")
    lang, country = locale.split("_", 1)
    india = src.get("india_value") or _phenom_india_value(host, lang, country, ref_num)
    out, frm = [], 0
    while frm < 2000:
        body = {"lang": lang, "deviceType": "desktop", "country": country, "pageName": "search-results",
                "ddoKey": "refineSearch", "sortBy": "Most recent", "subsearch": "", "from": frm, "jobs": True,
                "counts": True, "all_fields": ["country", "city"], "size": 50, "clearAll": False,
                "jdsource": "facets", "isSliderEnable": False, "keywords": "", "global": True,
                "selected_fields": {"country": [india]}, "refNum": ref_num, "locationData": {}}
        d = post_json(f"https://{host}/widgets", body)
        rs = d.get("refineSearch") or {}
        jobs = ((rs.get("data") or {}).get("jobs")) or []
        for p in jobs:
            locs = [p.get("location") or "", p.get("cityStateCountry") or "", p.get("city") or "",
                    p.get("country") or ""] + list(p.get("multi_location") or [])
            jid = p.get("jobId") or p.get("reqId") or p.get("jobSeqNo")
            url = f"https://{host}{src.get('url_prefix') or f'/{lang}/{country}'}/job/{p.get('jobSeqNo') or jid}"
            out.append(job(jid, p.get("title"), url, locs, posted=p.get("postedDate") or p.get("dateCreated"),
                           desc=html_to_text(p.get("descriptionTeaser")) or None))
        frm += 50
        if not jobs or frm >= (rs.get("totalHits") or rs.get("hits") or 0):
            break
    return out


# ---------- Radancy TalentBrew career sites (Synopsys and many large companies; verified live Dec 2026) ----------
_TB_ITEM = re.compile(r'<li[^>]*>(.*?)</li>', re.S)
_TB_LINK = re.compile(r'<a[^>]+href="((?:/[a-z]{2}(?:-[a-z]{2})?)?/job/[^"]+)"[^>]*>(.*?)</a>', re.S)   # /job/… or /en/job/…


def talentbrew_list(src, company):
    """GET /search-jobs/results returns JSON whose 'results' is an HTML list. Without SearchFiltersModuleName the
    reply skips the (huge, up to 9 MB) filter panel. With src["facet"] = {"id": ..., "type": 2} only that
    country is listed (TalentBrew's own India facet); otherwise everything is paged and India kept by location text."""
    base = src["base"].rstrip("/")
    fc = src.get("facet") or {}
    ftxt = ""
    if fc:
        fid, ft = fc["id"], fc.get("type", 2)
        ftxt = (f"&FacetTerm={fid}&FacetType={ft}&FacetFilters%5B0%5D.ID={fid}&FacetFilters%5B0%5D.FacetType={ft}"
                f"&FacetFilters%5B0%5D.Count=1&FacetFilters%5B0%5D.Display={fc.get('name', 'India')}"
                f"&FacetFilters%5B0%5D.IsApplied=true&FacetFilters%5B0%5D.FieldName=")
    out, seen = [], set()
    for page in range(1, 61):
        check_stop()
        q = (f"{base}/search-jobs/results?ActiveFacetID={fc.get('id', 0)}&CurrentPage={page}&RecordsPerPage=100&Distance=50"
             "&RadiusUnitType=0&Keywords=&Location=&ShowRadius=False&IsPagination=False&CustomFacetName="
             + (ftxt or "&FacetTerm=&FacetType=0") +
             "&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=&SortCriteria=0"
             "&SortDirection=0&SearchType=5&ResultsType=0")
        d = get_json(q, headers={"X-Requested-With": "XMLHttpRequest"}, max_bytes=20_000_000, timeout=90)
        html_list = d.get("results") or ""
        new = 0
        for li in _TB_ITEM.findall(html_list):
            m = _TB_LINK.search(li)
            if not m or m.group(1) in seen:
                continue
            seen.add(m.group(1))
            new += 1
            title = re.search(r"<h2[^>]*>(.*?)</h2>", li, re.S)
            loc = re.search(r'class="job-location[^"]*"[^>]*>(.*?)</span>', li, re.S)
            date = re.search(r'class="job-date-posted[^"]*"[^>]*>(.*?)</span>', li, re.S)
            jid = re.search(r"/(\d+)/?$", m.group(1))
            locs = [html_to_text(loc.group(1))] if loc else []
            if fc:
                locs.append(fc.get("name", "India"))
            out.append(job(jid.group(1) if jid else m.group(1), html_to_text(title.group(1) if title else m.group(2)),
                           base + m.group(1), locs,
                           posted=html_to_text(date.group(1)) if date else None, ref=base + m.group(1)))
        if not new:
            break
    return out


def talentbrew_detail(src, j):
    r = get(j["ref"])
    m = re.search(r'class="ats-description[^"]*"[^>]*>(.*?)</div>\s*</section>', r.text, re.S) or \
        re.search(r'<div class="job-description[^"]*"[^>]*>(.*?)</section>', r.text, re.S)
    return html_to_text(m.group(1) if m else r.text[:60000])


# ---------- Jibe (iCIMS Jibe careers sites: AMD and others; page loads app.jibecdn.com) ----------
def jibe_list(src, company):
    """GET {base}/api/jobs?location=India&page=N&limit=100 -> {jobs: [{data: {...}}], totalCount}."""
    from urllib.parse import quote
    from common import flatten_text
    base = src["base"].rstrip("/")
    path = src.get("path", "/careers-home/jobs")
    loc = quote(src.get("location", "India"))
    out, seen = [], set()
    for page in range(1, 40):
        check_stop()
        d = get_json(f"{base}/api/jobs?location={loc}&page={page}&limit=100&sortBy=posted_date&descending=true&internal=false")
        new = 0
        for it in d.get("jobs") or []:
            x = it.get("data") or it
            jid = str(x.get("slug") or x.get("req_id") or "")
            if not jid or jid in seen:
                continue
            seen.add(jid)
            new += 1
            locs = [x.get("full_location") or "", x.get("short_location") or "", x.get("location_name") or "", x.get("country") or ""]
            locs += flatten_text(x.get("multipleLocations"))
            desc = html_to_text(f"{x.get('description') or ''} {x.get('qualifications') or ''}")
            out.append(job(jid, x.get("title"), f"{base}{path}/{jid}", [l for l in locs if l],
                           posted=x.get("posted_date") or x.get("create_date"), desc=desc))
        if not new or len(out) >= (d.get("totalCount") or 0):
            break
    return out


# ---------- SuccessFactors career sites, newer job-search app (POST /services/recruiting/v1/jobs): HCLTech ----------
def sf_jobs_list(src, company):
    """10 jobs per page, newest first. Big sites (HCLTech: 11k India jobs) are capped at max_pages per run, which is
    plenty when the tracker runs every 3 hours: new postings are always on the first pages."""
    import datetime as _dt
    from urllib.parse import quote
    base = src["base"].rstrip("/")
    field = src.get("country_field", "custCountryRegion")
    out, seen = [], set()
    for page in range(0, int(src.get("max_pages", 30))):
        check_stop()
        body = {"locale": "en_US", "pageNumber": page, "sortBy": "date", "keywords": "", "location": "",
                "facetFilters": {field: [src.get("country", "India")]}, "brand": "", "skills": [], "categoryId": 0,
                "alertId": "", "rcmCandidateId": ""}
        d = post_json(f"{base}/services/recruiting/v1/jobs", body)
        new = 0
        for it in d.get("jobSearchResult") or []:
            x = it.get("response") or {}
            jid = x.get("id")
            if not jid or jid in seen:
                continue
            seen.add(jid)
            new += 1
            posted = None
            m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})$", str(x.get("unifiedStandardStart") or ""))
            if m:
                mo, dy, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
                try:
                    posted = _dt.date(yr + 2000 if yr < 100 else yr, mo, dy).isoformat()
                except ValueError:
                    pass
            city = x.get("custprimecity") or ""
            ctry = ", ".join(x.get(field) or []) if isinstance(x.get(field), list) else (x.get(field) or "")
            slug = x.get("urlTitle") or quote(str(x.get("unifiedStandardTitle") or "job"))
            out.append(job(jid, x.get("unifiedStandardTitle"), f"{base}/job/{slug}/{jid}-en_US",
                           [", ".join(v for v in [city, ctry] if v)], posted=posted))
        if not new or len(out) >= (d.get("totalJobs") or 0):
            break
    return out

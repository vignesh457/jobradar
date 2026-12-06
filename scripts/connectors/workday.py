"""Workday: the JSON API every *.myworkdayjobs.com careers site uses (verified live on NVIDIA, Dec 2026)."""
import re
from common import post_json, get_json, job, html_to_text, INDIA_PLACES, check_stop

PAGE = 20
MAX_JOBS = 2000


def _base(src):
    host = src["host"]
    if "myworkdaysite.com" in host:  # e.g. wd3.myworkdaysite.com/recruiting/<tenant>/<site>
        return f"https://{host}/wday/cxs/{src['tenant']}/{src['site']}", f"https://{host}/recruiting/{src['tenant']}/{src['site']}"
    return f"https://{host}/wday/cxs/{src['tenant']}/{src['site']}", f"https://{host}/en-US/{src['site']}"


def _walk_facets(facets, parent=None):
    """Yield (facetParameter, value) for every leaf facet value (facets nest: locationMainGroup -> locationHierarchy1 ...)."""
    for f in facets or []:
        param = f.get("facetParameter") or parent
        for v in f.get("values") or []:
            if v.get("values"):
                yield from _walk_facets([v], v.get("facetParameter") or param)
            else:
                yield param, v


def india_facets(facets):
    """Facet ids that restrict results to India: a value named exactly 'India' (country / locationHierarchy1 /
    Location_Country ...), otherwise every Indian city in a locations facet."""
    exact, cities = {}, {}
    for param, v in _walk_facets(facets):
        d = (v.get("descriptor") or "").strip().lower()
        if not param or not v.get("id"):
            continue
        if d == "india":
            exact.setdefault(param, []).append(v["id"])
        elif "location" in param.lower() and any(p in d for p in INDIA_PLACES):
            cities.setdefault(param, []).append(v["id"])
    if exact:
        # one country facet is enough (prefer a country/hierarchy one over a plain 'locations' one)
        key = sorted(exact, key=lambda p: (p == "locations", p))[0]
        return {key: exact[key]}
    if cities:
        key = max(cities, key=lambda p: len(cities[p]))
        return {key: cities[key]}
    return {}


def workday_list(src, company):
    api, site_url = _base(src)
    body = {"appliedFacets": {}, "limit": PAGE, "offset": 0, "searchText": ""}
    first = post_json(f"{api}/jobs", body)
    applied = india_facets(first.get("facets"))
    if applied:
        first = post_json(f"{api}/jobs", dict(body, appliedFacets=applied))
    total = first.get("total") or 0           # Workday only reports total on the first page
    postings = list(first.get("jobPostings") or [])
    offset = PAGE
    while offset < min(total, MAX_JOBS):
        check_stop()
        items = post_json(f"{api}/jobs", dict(body, appliedFacets=applied, offset=offset)).get("jobPostings") or []
        if not items:
            break
        postings += items
        offset += PAGE
    out = []
    for p in postings:
        path = p.get("externalPath")
        if not path:
            continue
        locs = [p.get("locationsText") or ""]
        if applied and not any(x in locs[0].lower() for x in INDIA_PLACES):
            locs.append("India")  # results were filtered to India ("2 Locations" etc.)
        rid = (p.get("bulletFields") or [path])[0]
        out.append(job(rid, p.get("title"), site_url + path, locs, posted=p.get("postedOn"), ref=path))
    return out


def workday_detail(src, j):
    api, _ = _base(src)
    info = get_json(f"{api}{j['ref']}").get("jobPostingInfo") or {}
    locs = [info.get("location") or ""] + list(info.get("additionalLocations") or [])
    j["locations"] = list(dict.fromkeys(l for l in j["locations"] + locs if l and "Locations" not in l))
    if info.get("startDate"):
        j["posted"] = info["startDate"][:10]
    return html_to_text(info.get("jobDescription"))

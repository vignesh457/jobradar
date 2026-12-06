"""Sources learned automatically from a careers page:
  api: replay the JSON request the page itself makes (with paging), map its fields to jobs
  dom: open the page in a browser and read the job links
"""
import copy, json, re
from urllib.parse import urlparse, urlencode, parse_qs, urljoin
from common import request, job, html_to_text, flatten_text, is_india, STOP
from sniff import get_path, anchor_to_job

MAX_PAGES = 40


def _set_path(obj, path, value):
    cur = obj
    for p in path[:-1]:
        cur = cur.setdefault(p, {})
    cur[path[-1]] = value


def _build(src, page_value):
    url, body = src["url"], src.get("body")
    pg = src.get("paging")
    if pg and page_value is not None:
        if pg["where"] == "query":
            u = urlparse(url)
            q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
            q[pg["path"][-1]] = str(page_value)
            url = u._replace(query=urlencode(q)).geturl()
        elif body:
            try:
                b = json.loads(body)
                _set_path(b, pg["path"], page_value)
                body = json.dumps(b)
            except Exception:
                q = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
                q[pg["path"][-1]] = str(page_value)
                body = urlencode(q)
    return url, body


def _num(v):
    try:
        return float(re.search(r"\d+(\.\d+)?", str(v)).group(0))
    except Exception:
        return None


def map_item(src, it):
    f = src["fields"]
    title = it.get(f["title"])
    if not isinstance(title, str):
        return None
    jid = it.get(f["id"]) if f.get("id") else None
    url = None
    if f.get("url"):
        u = it.get(f["url"])
        if isinstance(u, list):  # e.g. Uber-style [{"Url": "/en/jobs/1/"}]
            u = next((x for x in flatten_text(u) if "/" in x), None) or (u[0].get("Url") if u and isinstance(u[0], dict) else None)
        if isinstance(u, dict):
            u = u.get("url") or u.get("href") or u.get("Url")
        if isinstance(u, str) and u:
            url = urljoin(src.get("page_url") or src["url"], u)
    if not url and jid is not None and src.get("url_template"):
        url = src["url_template"].replace("{id}", str(jid))
    if not url:
        url = src.get("page_url") or src["url"]
    locs = flatten_text(it.get(f["location"])) if f.get("location") else []
    if not locs:  # look for any location-ish strings in the item
        for k, v in it.items():
            if re.search(r"loc|city|office|country|address|place", k, re.I):
                locs += flatten_text(v)
    desc = html_to_text(it.get(f["desc"])) if f.get("desc") else None
    exp = None
    if f.get("exp_min"):
        exp = (_num(it.get(f["exp_min"])), _num(it.get(f["exp_max"])) if f.get("exp_max") else None)
    elif f.get("exp_text"):
        t = str(it.get(f["exp_text"]))
        desc = (desc or "") + f" Experience: {t} years" if re.fullmatch(r"[\d\s.+-]+", t) else (desc or "") + f" Experience: {t}"
    if src.get("assume_india") and not is_india(locs):
        locs = locs + ["India"]
    return job(jid if jid is not None else url, title, url, locs, posted=it.get(f["posted"]) if f.get("posted") else None,
               desc=desc, exp=exp)


def api_list(src, company):
    out, seen = [], set()
    pg = src.get("paging")
    value = pg["start"] if pg else None
    for _ in range(MAX_PAGES if pg else 1):
        if STOP.is_set():
            break
        url, body = _build(src, value)
        headers = dict(src.get("headers") or {})
        r = request(src.get("method", "GET"), url, data=body.encode("utf-8") if isinstance(body, str) else body, headers=headers)
        r.raise_for_status()
        data = r.json()
        items = get_path(data, src.get("items_path") or []) or []
        new = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            j = map_item(src, it)
            if not j or (j["id"], j["title"]) in seen:
                continue
            seen.add((j["id"], j["title"]))
            out.append(j)
            new += 1
        if not pg or not items or not new:
            break
        value = value + (1 if pg["kind"] == "page" else (pg.get("size") or len(items)))
    return out


def dom_list(src, company):
    from browser import get_bridge
    b = get_bridge()
    out, seen = [], set()
    anchors = []
    if src.get("page_param"):      # e.g. Goldman Sachs: ...&page=1, &page=2 ...
        u = urlparse(src["url"])
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        start = int(q.get(src["page_param"], "1") or 1)
        for p in range(start, start + src.get("max_pages", 15)):
            if STOP.is_set():
                break
            q[src["page_param"]] = str(p)
            page_anchors = b.dom(u._replace(query=urlencode(q, safe="|")).geturl(), max_more=0).get("anchors") or []
            fresh = [a for a in page_anchors if a["href"] not in {x["href"] for x in anchors}]
            if not fresh:
                break
            anchors += fresh
    else:
        anchors = b.dom(src["url"], max_more=src.get("max_more", 8)).get("anchors") or []
    for a in anchors:
        j = anchor_to_job(a)
        if not j or j["url"] in seen:
            continue
        seen.add(j["url"])
        jid = re.sub(r"[?#].*$", "", j["url"]) if not re.search(r"[?&](job|id|jobid|gh_jid|pid|req)=", j["url"], re.I) else j["url"]
        locs = [l for l in j["locations"] if is_india([l]) or re.search(r"remote|,|·", l, re.I)][:6]
        if not is_india(locs) and src.get("assume_india"):
            locs.append("India")
        out.append(job(jid, j["title"], j["url"], locs))
    return out

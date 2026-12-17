"""Server-rendered careers pages (no browser needed): Avature sites (EA, Deloitte USI), Cognizant, and any page whose
HTML lists job links. Each job's title is its link text; its location is read from the text right after the link."""
import re
from urllib.parse import urljoin
from common import get, job, html_to_text, is_india, check_stop

_A = re.compile(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_ACRO = {"sde", "sdet", "ai", "ml", "ui", "ux", "qa", "ii", "iii", "iv", "api", "ios", "soc", "llm", "nlp", "devops", "sre"}
_GENERIC = re.compile(r"^(apply( now)?|view( job| details)?|learn more|read more|details|more|save|share|share this job)$", re.I)


def parse_links(page_html, base_url, link_rx, max_ctx=900):
    """Return [(url, title, context_lines)] for every link whose href matches link_rx."""
    rx = re.compile(link_rx, re.I)
    hits = [(m.start(), m.end(), m.group(1), m.group(2)) for m in _A.finditer(page_html) if rx.search(m.group(1))]
    out, seen = [], set()
    for i, (s, e, href, inner) in enumerate(hits):
        url = urljoin(base_url, href.replace("&amp;", "&"))
        tl = [l.strip() for l in html_to_text(inner).split("\n") if l.strip()]
        tl = [l for l in tl if not re.fullmatch(r"(job title|title|position|role)\s*:?", l, re.I)]   # iCIMS label
        title = tl[0] if tl else ""
        nxt = hits[i + 1][0] if i + 1 < len(hits) else len(page_html)
        ctx = html_to_text(page_html[e:min(nxt, e + max_ctx * 4)])
        lines = [l.strip(" •|·-") for l in ctx.split("\n") if l.strip(" •|·-")][:12]
        if (not title or _GENERIC.match(title)) and lines:
            title = lines[0]
        if not title or url in seen:
            continue
        seen.add(url)
        out.append((url, title, lines))
    return out


def html_list(src, company):
    """src: url (with {offset} or {page}), start, step, max_pages, link (regex for job hrefs), india_only_url (bool)."""
    out, seen = [], set()
    start, step = src.get("start", 0), src.get("step", 1)
    for n in range(src.get("max_pages", 60)):
        check_stop()
        v = start + n * step
        url = src["url"].replace("{offset}", str(v)).replace("{page}", str(v))
        r = get(url)
        r.raise_for_status()
        links = parse_links(r.text, url, src["link"])
        new = 0
        for u, title, lines in links:
            if u in seen:
                continue
            if src.get("title_from_slug"):          # e.g. /job-details/2026-166102-1081027-senior-associate-python-hyderabad
                slug = re.sub(r"[?#].*$", "", u).rstrip("/").split("/")[-1]
                words = [w for w in slug.split("-") if w and not w.isdigit()]
                if src["title_from_slug"] == "full":  # e.g. Tanla: /job-info/sde-ii-iii-voice (links only say "Apply")
                    title = " ".join(w.upper() if w in _ACRO else w.title() for w in words) or title
                    lines = []                    # the text after an "Apply" link belongs to the next job
                else:
                    city = words[-1].title() if words else ""
                    title = " ".join(words[:-1]).title() if len(words) > 1 else title
                    lines = [city] + lines
            seen.add(u)
            new += 1
            locs = [l for l in lines if is_india([l]) or re.search(r",|remote", l, re.I)][:5]
            if not locs and src.get("assume_india"):
                locs = ["India"]
            jid = re.search(r"(\d{4,})", u)
            out.append(job(jid.group(1) if jid else u, title, u, locs, ref=u))
        if not new or "{" not in src["url"]:
            break
    return out


def html_detail(src, j):
    r = get(j["ref"])
    t = html_to_text(r.text)
    return t[:30000]


def avature(src, company):
    """Avature career sites: <base>/SearchJobs/?jobRecordsPerPage=50&jobOffset=N, job links .../JobDetail/<slug>/<id>."""
    base = src["base"].rstrip("/")
    s = {"url": base + "/SearchJobs/?jobRecordsPerPage=50&jobOffset={offset}", "start": 0, "step": 50,
         "max_pages": src.get("max_pages", 40), "link": src.get("link", r"/JobDetail/"), "assume_india": src.get("assume_india", False)}
    if src.get("search"):
        s["url"] += "&" + src["search"]
    return html_list(s, company)

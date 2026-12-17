"""Real headless-browser test against a mock careers site on localhost (skipped if Playwright/Chromium missing).
Checks the whole 'network tab' path: open page -> capture its job API -> learn fields + paging -> replay -> jobs."""
import os, sys, json, threading, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import pytest

browser = pytest.importorskip("browser")
if not browser.HAVE_PLAYWRIGHT:
    pytest.skip("playwright not installed", allow_module_level=True)

SPA = """<!doctype html><html><body><h1>Careers</h1><a id=open href="#" onclick="load();return false">View open positions</a><ul id=list></ul>
<script>
async function load(){
  const r = await fetch('/api/careers/search?page=1&size=3&country=IN', {headers:{'Accept':'application/json'}});
  const d = await r.json();
  document.getElementById('list').innerHTML = d.payload.jobs.map(j =>
     `<li><a href="/careers/job/${j.reqId}">${j.jobTitle}</a><span>${j.workLocation.city}, India</span></li>`).join('');
}
</script></body></html>"""

DOMONLY = """<!doctype html><html><body><div id=app></div><script>
const jobs = [["Software Engineer","Hyderabad, India"],["Backend Developer","Bengaluru, India"],["Data Analyst","Pune, India"],["Product Designer","Hyderabad, India"]];
document.getElementById('app').innerHTML = jobs.map((j,i)=>`<div class="job-card"><a href="/positions/${1000+i}">${j[0]}</a><p>${j[1]}</p></div>`).join('');
</script></body></html>"""

ALL = [{"reqId": f"REQ10{i}", "jobTitle": f"Software Engineer {i}", "workLocation": {"city": "Hyderabad", "country": "India"},
        "postedDate": "2026-12-0%d" % (i % 9 + 1)} for i in range(7)]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/careers/search":
            q = parse_qs(u.query)
            p, s = int(q["page"][0]), int(q["size"][0])
            body = json.dumps({"payload": {"total": len(ALL), "jobs": ALL[(p - 1) * s: p * s]}}).encode()
            ctype = "application/json"
        elif u.path == "/redirecting":   # like Microsoft: the page navigates again right after loading
            body, ctype = b"<script>setTimeout(()=>location.replace('/careers?pid=1'), 300)</script>", "text/html"
        elif u.path == "/domonly":
            body, ctype = DOMONLY.encode(), "text/html"
        else:
            body, ctype = SPA.encode(), "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def site():
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_sniff_learns_api_and_dom(site):
    import sniff, discover, common
    from connectors import REGISTRY
    common.STOP.clear()
    b = browser.BrowserBridge(workers=1)
    try:
        cap = b.sniff(site + "/careers")
        assert cap["clicked"], "should click 'View open positions'"
        src = sniff.infer_api(cap)
        assert src and src["fields"]["title"] == "jobTitle" and src["items_path"] == ["payload", "jobs"]
        assert src["paging"]["kind"] == "page" and src.get("url_template", "").endswith("/careers/job/{id}")
        v = discover.verify(src, {"name": "Mock"}, b)
        assert v["ok"] and v["total"] == 7 and v["india"] == 7, v
        # same API but only reachable from inside the page (browser mode)
        common.use_browser(b, site + "/careers")
        try:
            jobs = REGISTRY["api"][0](src, {})
        finally:
            common.use_browser(None, None)
        assert len(jobs) == 7
        r = b.fetch(site + "/api/careers/search?page=1&size=3", origin=site + "/redirecting")
        assert r["status"] == 200 and len(json.loads(r["text"])["payload"]["jobs"]) == 3

        cap2 = b.sniff(site + "/domonly")
        d = sniff.infer_dom(cap2)
        assert d and d["found_count"] == 4
        jobs = REGISTRY["dom"][0](dict(d), {})
        assert {j["title"] for j in jobs} >= {"Software Engineer", "Backend Developer"} and common.is_india(jobs[0]["locations"])
    finally:
        b.close()


def test_browser_fetch_moves_to_the_api_site_when_cross_site_calls_fail(site):
    """Like DBS / eBay on Workday: the careers page is on one site, the job API on another without CORS.
    The browser must read the API from a page on the API's own site instead of failing with 'Failed to fetch'."""
    import common
    common.STOP.clear()
    other = site.replace("127.0.0.1", "localhost")          # a different origin, same server (no CORS headers)
    b = browser.BrowserBridge(workers=1)
    try:
        r = b.fetch(other + "/api/careers/search?page=1&size=3&country=IN", origin=site + "/careers")
        assert r["status"] == 200 and len(json.loads(r["text"])["payload"]["jobs"]) == 3
    finally:
        b.close()

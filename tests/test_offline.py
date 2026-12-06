"""Offline tests: fake careers-site responses -> connectors -> filters -> jobs.json.   Run: python -m pytest tests -q"""
import os, sys, json, re, time, shutil, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import pytest
import common
import profile as prof


# ---------------- fake HTTP layer (patches the lowest level, so every connector uses it) ----------------
class _Raw:
    def __init__(self, status, body, url):
        self.status_code, self.url, self.headers = status, url, {"content-type": "application/json"}
        self._b = body.encode("utf-8") if isinstance(body, str) else body

    def iter_content(self, n):
        for i in range(0, len(self._b), n):
            yield self._b[i:i + n]

    def close(self):
        pass


class Resp:
    def __init__(self, data=None, text=None, status=200):
        self.data, self.text, self.status = data, text, status


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def request(self, method, url, json=None, data=None, **kw):
        body = json
        if body is None and data:
            try:
                body = __import__("json").loads(data)
            except Exception:
                body = data
        self.calls.append((method, url, body))
        for rx, fn in self.routes:
            if re.search(rx, url):
                r = fn(url, body)
                payload = r.text if r.text is not None else __import__("json").dumps(r.data)
                return _Raw(r.status, payload, url)
        return _Raw(404, "{}", url)


def use(routes):
    fs = FakeSession(routes)
    common._session = lambda: fs
    common.STOP.clear()
    return fs


# ---------------- resume filters ----------------
def test_experience_smallest_required_and_preferred_ignored():
    P = prof.parse_experience
    assert P("We need 2-4 years of experience in Java")[0] == 2
    assert P("3+ years of professional experience. 5+ years preferred.")[0] == 3
    assert P("Minimum 5+ years of professional experience; 2+ years with React")[0] == 2   # recall over precision
    assert P("3+ yrs hands-on experience with Spring Boot")[0] == 3
    assert P("Bachelor's degree. Great team!")[0] is None
    assert P("Freshers welcome! Graduates of 2025")[0] == 0
    assert P("Minimum of three years of relevant work experience")[0] == 3
    assert P("must be 18 years old")[0] is None


def test_titles_cover_sde_fde_ai():
    T = prof.title_matches
    for t in ["Software Engineer II, Backend", "SDE-1", "Full Stack Developer (Java + React)", "Member of Technical Staff",
              "Associate Software Engineer", "AI Engineer - GenAI", "Forward Deployed Engineer", "Solutions Engineer",
              "Founding Engineer", "Python Developer", "Golang Engineer", "Platform Engineer", "Engineer II"]:
        assert T(t), t
    for t in ["Account Executive", "ASIC Design Verification Engineer", "Technical Support Engineer",
              "Embedded Software Engineer", "Mechanical Engineer", "SAP ABAP Consultant"]:
        assert not T(t), t
    assert prof.category("Forward Deployed Engineer") == "FDE / Solutions"
    assert prof.category("Senior Backend Engineer (Java)") == "Backend"
    assert prof.is_senior("Senior Software Engineer") and prof.is_senior("SDE III") and prof.is_senior("Staff Engineer") and not prof.is_senior("Software Engineer II") and not prof.is_senior("Associate Member of Technical Staff")


def test_locations():
    assert common.is_india(["Hyderabad, Telangana, IND"]) and common.is_india(["Bengaluru"]) and common.is_india(["Remote - India"])
    assert common.is_india(["IND - Pune"])
    assert not common.is_india(["Indianapolis, IN"]) and not common.is_india(["Fort Wayne, IN"]) and not common.is_india(["Remote - US"])
    assert common.is_hyderabad(["Hyderabad, India"]) and not common.is_hyderabad(["Pune"])
    assert common.cities(["Gurugram, Haryana", "Bengaluru"]) == ["Bengaluru", "Delhi NCR"]


def test_dates():
    assert common.to_iso("December  4, 2026") == "2026-12-04"
    assert common.to_iso(1796401172) == common.to_iso(1796401172000)
    assert common.to_iso("Posted Yesterday") is not None and common.to_iso("12/03/2026") == "2026-12-03"


def test_http_caps_size():
    use([(r"big", lambda u, b: Resp(text="x" * 9_000_000))])
    with pytest.raises(common.TooBig):         # never returned cut off (that used to look like broken JSON)
        common.get("https://x/big", max_bytes=1_000_000)


def test_blocked_detection():
    use([(r"wall", lambda u, b: Resp(text="Please try again later", status=200)),
         (r"403", lambda u, b: Resp(text="denied", status=403))])
    with pytest.raises(common.Blocked):
        common.get_json("https://x/wall")
    with pytest.raises(common.Blocked):
        common.get_json("https://x/403")


# ---------------- connectors ----------------
from connectors import REGISTRY


def test_greenhouse_lever_ashby():
    use([(r"boards-api\.greenhouse\.io/v1/boards/acme/jobs", lambda u, b: Resp({"jobs": [
            {"id": 1, "title": "Software Engineer", "absolute_url": "https://x/1", "location": {"name": "Hyderabad, India"},
             "updated_at": "2026-12-01T10:00:00-05:00", "content": "&lt;p&gt;2+ years experience with Java&lt;/p&gt;", "offices": []}]})),
         (r"api\.lever\.co/v0/postings/acme", lambda u, b: Resp([
            {"id": "a1", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acme/a1", "createdAt": 1764900000000,
             "categories": {"location": "Bangalore", "allLocations": ["Bangalore", "Hyderabad"]}, "descriptionPlain": "1-3 years experience",
             "lists": [{"text": "Requirements", "content": "<li>Java</li>"}]}])),
         (r"api\.ashbyhq\.com/posting-api/job-board/acme", lambda u, b: Resp({"jobs": [
            {"id": "z", "title": "AI Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/z", "location": "Remote",
             "secondaryLocations": [{"location": "Hyderabad"}], "publishedAt": "2026-12-04T00:00:00Z", "descriptionPlain": "LLM RAG"}]}))])
    g = REGISTRY["greenhouse"][0]({"token": "acme"}, {})
    assert "2+ years" in g[0]["desc"] and g[0]["posted"] == "2026-12-01"
    assert "Hyderabad" in REGISTRY["lever"][0]({"slug": "acme"}, {})[0]["locations"]
    assert common.is_hyderabad(REGISTRY["ashby"][0]({"name": "acme"}, {})[0]["locations"])


def test_workday_nvidia_shape():
    # exactly the facet shape NVIDIA returned live: India lives under locationHierarchy1
    facets = [{"facetParameter": "locationMainGroup", "values": [
        {"facetParameter": "locationHierarchy1", "descriptor": "Locations", "values": [
            {"descriptor": "United States", "id": "us1", "count": 900}, {"descriptor": "India", "id": "in1", "count": 227}]},
        {"facetParameter": "locations", "values": [{"descriptor": "India, Hyderabad", "id": "hyd", "count": 31}]}]}]
    bodies = []

    def jobs(u, b):
        bodies.append(b)
        if not b["appliedFacets"]:
            return Resp({"total": 2000, "facets": facets, "jobPostings": []})
        if b["offset"] == 0:
            return Resp({"total": 21, "jobPostings": [{"title": f"Software Engineer {i}", "externalPath": f"/job/India-Hyderabad/SE_{i}",
                                                        "locationsText": "India, Hyderabad", "postedOn": "Posted Today",
                                                        "bulletFields": [f"JR{i}"]} for i in range(20)]})
        return Resp({"total": 0, "jobPostings": [{"title": "Developer", "externalPath": "/job/x/D", "locationsText": "3 Locations",
                                                   "postedOn": "Posted 3 Days Ago", "bulletFields": ["JR99"]}]})
    use([(r"/wday/cxs/nvidia/Ext/jobs$", jobs),
         (r"/wday/cxs/nvidia/Ext/job/", lambda u, b: Resp({"jobPostingInfo": {"jobDescription": "<p>3+ years of experience</p>",
                                                                               "location": "India, Bengaluru", "additionalLocations": ["India, Pune"],
                                                                               "startDate": "2026-12-04"}}))])
    src = {"host": "nvidia.wd5.myworkdayjobs.com", "tenant": "nvidia", "site": "Ext"}
    js = REGISTRY["workday"][0](src, {})
    assert len(js) == 21 and bodies[1]["appliedFacets"] == {"locationHierarchy1": ["in1"]}
    assert REGISTRY["workday"][1](src, js[-1]).startswith("3+ years") and "India, Pune" in js[-1]["locations"]


def test_google_apple_uber_infosys_talentbrew():
    g_row = ["127964514711675590", "Software Engineer III, Networking", "https://signin", [None, "<li>Write code</li>"],
             [None, "<h3>Minimum qualifications:</h3><li>2 years of experience with software development</li>"], "x", None, "Google", "en-US",
             [["Bengaluru, Karnataka, India", ["addr"], "Bengaluru"]], [None, "desc"], [3], [1796223982, 0]]
    g_html = "<script>AF_initDataCallback({key: 'ds:1', hash: '2', data:" + json.dumps([[g_row], None, 237, 20]) + ", sideChannel: {}});</script>"
    a_data = {"loaderData": {"root": {}, "search": {"totalRecords": 1, "searchResults": [
        {"id": "200694886-0321", "positionId": "200694886", "postingTitle": "Junior Software Development Engineer",
         "transformedPostingTitle": "junior-sde", "postDateInGMT": "2026-11-20T09:23:58.369Z", "team": {"teamCode": "SFTWR"},
         "locations": [{"name": "Bengaluru", "countryName": "India"}], "jobSummary": "Build services"}]}}}
    a_html = '<script>window.__staticRouterHydrationData = JSON.parse(' + json.dumps(json.dumps(a_data)) + ');</script>'
    uber_p1 = {"totalPages": 2, "jobs": [
        {"Id": "305752", "Title": "Software Engineer II", "DisplayDate": "2026-12-03T09:33:18Z", "Urls": [{"Url": "/en/jobs/305752/", "IsDefault": True}],
         "Locations": [{"City": "Hyderabad", "Region": "Telangana", "Country": "India"}], "Description": "<p>2+ years of experience</p>"},
        {"Id": "1", "Title": "Software Engineer", "Locations": [{"City": "Stockholm", "Country": "Sweden"}]}]}
    tb = {"results": '<ul><li><a href="/job/hyderabad/software-engineer-ii/44408/1042"><h2>Software Engineer II</h2>'
                     '<span class="job-location">Hyderabad, Telangana, India</span><span class="job-date-posted">12/03/2026</span></a></li></ul>'}
    use([(r"careers/applications/jobs/results\?.*page=1$", lambda u, b: Resp(text=g_html)),
         (r"careers/applications/jobs/results\?", lambda u, b: Resp(text="<html></html>")),
         (r"jobs\.apple\.com/en-in/search", lambda u, b: Resp(text=a_html)),
         (r"jobs\.uber\.com/api/jobs/search/\?page=1$", lambda u, b: Resp(uber_p1)),
         (r"jobs\.uber\.com/api/jobs/search/", lambda u, b: Resp({"totalPages": 2, "jobs": []})),
         (r"getHotJobsDetails", lambda u, b: Resp({"hotJobsLists": [{"postingTitle": "Java Developer", "location": "HYDERABAD",
                                                                    "referenceCode": "INFSYS-1", "minExperienceLevel": 2, "maxExperienceLevel": 5}]})),
         (r"search-jobs/results\?.*CurrentPage=1&", lambda u, b: Resp(tb)),
         (r"search-jobs/results", lambda u, b: Resp({"results": ""}))])
    g = REGISTRY["google"][0]({}, {})
    assert g[0]["title"].startswith("Software Engineer III") and g[0]["locations"] == ["Bengaluru, Karnataka, India"]
    assert prof.parse_experience(g[0]["desc"])[0] == 2 and g[0]["url"].endswith("127964514711675590-software-engineer-iii-networking")
    a = REGISTRY["apple"][0]({}, {})
    assert a[0]["url"] == "https://jobs.apple.com/en-in/details/200694886-0321/junior-sde?team=SFTWR" and common.is_india(a[0]["locations"])
    u = REGISTRY["uber"][0]({}, {})
    assert len(u) == 1 and u[0]["url"] == "https://jobs.uber.com/en/jobs/305752/"
    inf = REGISTRY["infosys"][0]({}, {})
    assert inf[0]["exp"] == (2, 5) and common.is_hyderabad(inf[0]["locations"])
    t = REGISTRY["talentbrew"][0]({"base": "https://careers.synopsys.com"}, {})
    assert t[0]["title"] == "Software Engineer II" and t[0]["posted"] == "2026-12-03"


# ---------------- network sniffing -> learned sources ----------------
import sniff


def _capture(body, url="https://careers.acme.com/api/v2/search?page=1&size=2&country=IN", post=None, anchors=None):
    return {"final_url": "https://careers.acme.com/jobs", "anchors": anchors or [],
            "net": [{"url": "https://www.google-analytics.com/collect", "method": "GET", "body": "{}"},
                    {"url": "https://careers.acme.com/api/menu", "method": "GET", "body": json.dumps({"items": [{"name": "Home"}, {"name": "About"}]})},
                    {"url": url, "method": "POST" if post else "GET", "post": post, "headers": {"content-type": "application/json"},
                     "body": json.dumps(body)}]}


def test_infer_api_and_replay_with_paging():
    page = lambda n: {"data": {"total": 3, "results": [
        {"jobId": f"J{n}{i}", "jobTitle": f"Software Engineer {n}{i}", "city": {"name": "Hyderabad"}, "country": "India",
         "postedOn": "2026-12-0{}".format(n), "slug": f"se-{n}{i}"} for i in range(2 if n < 2 else 1)]}}
    cap = _capture(page(1), anchors=[{"href": "https://careers.acme.com/job/J10/se", "text": "Software Engineer 10"}])
    src = sniff.infer_api(cap)
    assert src["type"] == "api" and src["items_path"] == ["data", "results"] and src["fields"]["title"] == "jobTitle"
    assert src["paging"]["kind"] == "page" and src["paging"]["where"] == "query"
    assert src["url_template"] == "https://careers.acme.com/job/{id}/se"
    use([(r"careers\.acme\.com/api/v2/search", lambda u, b: Resp(page(int(re.search(r"page=(\d+)", u).group(1)))
                                                                  if int(re.search(r"page=(\d+)", u).group(1)) <= 2 else {"data": {"results": []}}))])
    jobs = REGISTRY["api"][0](src, {})
    assert [j["id"] for j in jobs] == ["J10", "J11", "J20"] and common.is_hyderabad(jobs[0]["locations"])
    assert jobs[2]["url"] == "https://careers.acme.com/job/J20/se"


def test_infer_api_offset_in_post_body():
    body = {"from": 0, "size": 2, "filters": {"country": "India"}}
    resp = {"hits": [{"id": 1, "title": "Backend Developer", "location": "Pune, India", "url": "/jobs/1"},
                     {"id": 2, "title": "Data Engineer", "location": "Pune, India", "url": "/jobs/2"}]}
    src = sniff.infer_api(_capture(resp, url="https://acme.com/api/jobs", post=json.dumps(body)))
    assert src["paging"] == {"where": "body", "path": ["from"], "kind": "offset", "start": 0, "size": 2, "size_path": ["size"]}

    def handler(u, b):
        f = b["from"]
        return Resp({"hits": [{"id": i, "title": f"Engineer {i}", "location": "Pune, India", "url": f"/jobs/{i}"} for i in range(f, min(f + 2, 5))]})
    use([(r"acme\.com/api/jobs", handler)])
    jobs = REGISTRY["api"][0](src, {})
    assert len(jobs) == 5 and jobs[4]["url"] == "https://careers.acme.com/jobs/4"


def test_known_and_dom():
    cap = {"requests": ["https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs"], "net": [], "final_url": "https://acme.com/careers"}
    import discover
    assert sniff.known(cap, discover.fingerprint, {}) == {"type": "workday", "host": "acme.wd3.myworkdayjobs.com", "tenant": "acme", "site": "AcmeCareers"}
    cap = {"net": [{"url": "https://careers.x.com/widgets", "method": "POST", "post": json.dumps({"refNum": "XGLOBAL", "lang": "en", "country": "in"})}]}
    assert sniff.known(cap, discover.fingerprint, {})["refnum"] == "XGLOBAL"
    anchors = [{"href": f"https://www.metacareers.com/profile/job_details/{i}", "text": f"Software Engineer {i}\nBangalore, India\nInfrastructure"}
               for i in range(4)] + [{"href": "https://x/jobs/apply", "text": "Apply now", "ctx": "Product Manager\nHyderabad"}]
    d = sniff.infer_dom({"anchors": anchors, "final_url": "https://www.metacareers.com/jobsearch/"})
    assert d and d["found_count"] == 5
    assert sniff.anchor_to_job(anchors[-1])["title"] == "Product Manager"


def test_fingerprints():
    import discover as d
    c = {"name": "Acme", "domain": "acme.com"}
    assert d.fingerprint('<a href="https://acme.wd3.myworkdayjobs.com/en-US/AcmeCareers/job/123">', "https://acme.com/careers", c)["site"] == "AcmeCareers"
    assert d.fingerprint('<script src="https://boards.greenhouse.io/embed/job_board/js?for=acmeinc">', "u", c)["token"] == "acmeinc"
    assert d.fingerprint('href="https://jobs.lever.co/acme-2/abc"', "u", c) == {"type": "lever", "slug": "acme-2"}
    assert d.fingerprint('https://careers.smartrecruiters.com/AcmeGroup', "u", c)["id"] == "AcmeGroup"
    assert d.fingerprint('<script src="https://tbcdn.talentbrew.com/x.js">', "https://careers.acme.com/search-jobs", c) == \
        {"type": "talentbrew", "base": "https://careers.acme.com"}
    assert d.fingerprint('https://flipkart.turbohire.co/careerpage/4d75', "u", c)["type"] == "unsupported:turbohire"
    assert "acme" in d.slug_candidates({"name": "Acme Technologies Pvt. Ltd.", "domain": "acme.io"})


# ---------------- runner: timeouts and stop ----------------
def test_runner_abandons_stuck_tasks():
    from runner import run_all
    common.STOP.clear()
    res = {}
    t0 = time.time()
    st = run_all([1, 2, 3], lambda x: time.sleep(30) if x == 2 else x, workers=3, task_timeout=1,
                 on_result=lambda it, r, e: res.__setitem__(it, (r, type(e).__name__ if e else None)))
    assert time.time() - t0 < 5 and res[1] == (1, None) and res[2][1] == "TaskTimeout" and st["done"] == 3


# ---------------- end to end, incl. browser fallback ----------------
class FakeBridge:
    available = True

    def __init__(self):
        self.calls = []

    def fetch(self, url, method="GET", headers=None, body=None, origin=None, timeout=60):
        self.calls.append((url, origin))
        return {"status": 200, "url": url, "text": json.dumps({"data": {"count": 1, "positions": [
            {"id": 7, "name": "Software Engineer", "locations": ["India, Telangana, Hyderabad"], "positionUrl": "/careers/job/7", "postedTs": 1796401172}]}})}


def test_fetch_end_to_end(monkeypatch):
    import fetch_jobs as fj
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, "data"))
    cfg = os.path.join(tmp, "companies.yaml")
    with open(cfg, "w") as f:
        f.write("- name: Acme\n  hyderabad_office: true\n  domain: acme.com\n  source: {type: greenhouse, token: acme}\n"
                "- name: Broken\n  hyderabad_office: false\n  domain: broken.com\n  source: {type: lever, slug: broken}\n"
                "- name: Walled\n  hyderabad_office: true\n  domain: walled.com\n  source: {type: eightfold, host: apply.walled.com, domain: walled.com}\n"
                "- name: Manual Co\n  hyderabad_office: false\n  domain: manual.com\n")
    for k, v in {"COMPANIES": cfg, "JOBS": os.path.join(tmp, "data", "jobs.json"), "STATUS": os.path.join(tmp, "data", "status.json")}.items():
        monkeypatch.setattr(fj, k, v)
    monkeypatch.setattr(sys, "argv", ["fetch_jobs.py"])
    fb = FakeBridge()
    import browser
    monkeypatch.setattr(browser, "get_bridge", lambda n=2: fb)
    monkeypatch.setattr(browser, "HAVE_PLAYWRIGHT", True)
    board = [
        {"id": 1, "title": "Software Engineer", "absolute_url": "https://x/1", "location": {"name": "Hyderabad"}, "content": "1-3 years of experience. Java, Spring Boot, React"},
        {"id": 2, "title": "Senior Software Engineer", "absolute_url": "https://x/2", "location": {"name": "Bengaluru, India"}, "content": "6+ years of experience"},
        {"id": 3, "title": "Software Engineer", "absolute_url": "https://x/3", "location": {"name": "San Francisco, CA"}, "content": ""},
        {"id": 4, "title": "Account Executive", "absolute_url": "https://x/4", "location": {"name": "Mumbai"}, "content": ""},
        {"id": 6, "title": "Forward Deployed Engineer", "absolute_url": "https://x/6", "location": {"name": "Bengaluru"}, "content": "3+ years of experience"},
    ]
    use([(r"greenhouse\.io/v1/boards/acme/jobs", lambda u, b: Resp({"jobs": board})),
         (r"apply\.walled\.com", lambda u, b: Resp(text="Please try again", status=403))])
    fj.main()
    data = json.load(open(fj.JOBS))
    keys = {j["key"]: j for j in data["jobs"]}
    assert set(keys) == {"Acme|1", "Acme|2", "Acme|6", "Walled|7"}
    j1 = keys["Acme|1"]
    assert j1["hyderabad"] and j1["exp_min"] == 1 and "Spring Boot" in j1["skills"] and j1["baseline"] and j1["score"] > keys["Acme|2"]["score"]
    assert keys["Acme|6"]["category"] == "FDE / Solutions" and keys["Acme|6"]["exp_min"] == 3
    assert fb.calls and keys["Walled|7"]["url"] == "https://apply.walled.com/careers/job/7"
    st = {s["name"]: s for s in json.load(open(fj.STATUS))["companies"]}
    assert st["Acme"]["ok"] and not st["Broken"]["ok"] and st["Walled"]["via"] == "browser" and st["Manual Co"].get("ok") is None
    board.append({"id": 5, "title": "Backend Developer", "absolute_url": "https://x/5", "location": {"name": "Hyderabad"}, "content": ""})
    del board[1]
    fj.main()
    keys = {j["key"]: j for j in json.load(open(fj.JOBS))["jobs"]}
    assert not keys["Acme|5"]["baseline"] and keys["Acme|5"]["exp_min"] is None
    assert keys["Acme|2"]["closed"] and keys["Acme|1"]["closed"] is None
    # source settings changed (a fixed source): its first read is "already open", not a flood of NEW
    with open(cfg) as f:
        txt = f.read().replace("source: {type: greenhouse, token: acme}", "source: {type: greenhouse, token: acme, eu: false}")
    with open(cfg, "w") as f:
        f.write(txt)
    board.append({"id": 8, "title": "Backend Engineer", "absolute_url": "https://x/8", "location": {"name": "Hyderabad"}, "content": ""})
    fj.main()
    keys = {j["key"]: j for j in json.load(open(fj.JOBS))["jobs"]}
    assert keys["Acme|8"]["baseline"]
    board.append({"id": 9, "title": "Java Developer", "absolute_url": "https://x/9", "location": {"name": "Hyderabad"}, "content": ""})
    fj.main()                                    # same source again: real new postings are NEW
    keys = {j["key"]: j for j in json.load(open(fj.JOBS))["jobs"]}
    assert not keys["Acme|9"]["baseline"]
    shutil.rmtree(tmp)


# ---------------- v2.1: researched sources, junk rejection ----------------
def test_avature_and_html_list():
    page0 = '''<ul><li><a href="/en_US/careers/JobDetail/Software-Engineer-I/213038">Software Engineer I</a>
               <span>Hyderabad, Telangana, India</span></li>
               <li><a href="/en_US/careers/JobDetail/Animator/216577">Senior Animator</a><span>Vancouver, Canada</span></li></ul>'''
    use([(r"jobs\.ea\.com/en_US/careers/SearchJobs/\?jobRecordsPerPage=50&jobOffset=0", lambda u, b: Resp(text=page0)),
         (r"jobs\.ea\.com/en_US/careers/SearchJobs/", lambda u, b: Resp(text="<p>no more</p>")),
         (r"publicissapient\.com/job-details-sitemap", lambda u, b: Resp(text=
             '<a href="https://careers.publicissapient.com/job-details/2026-166102-1081027-senior-associate-technology-l1-python-hyderabad?trid=x">x</a>'))])
    jobs = REGISTRY["avature"][0]({"base": "https://jobs.ea.com/en_US/careers"}, {})
    assert [j["title"] for j in jobs] == ["Software Engineer I", "Senior Animator"]
    assert common.is_hyderabad(jobs[0]["locations"]) and not common.is_india(jobs[1]["locations"])
    assert jobs[0]["url"] == "https://jobs.ea.com/en_US/careers/JobDetail/Software-Engineer-I/213038"
    ps = REGISTRY["html_list"][0]({"url": "https://careers.publicissapient.com/job-details-sitemap", "link": r"/job-details/\d{4}-",
                                   "title_from_slug": True}, {})
    assert ps[0]["title"] == "Senior Associate Technology L1 Python" and common.is_hyderabad(ps[0]["locations"])


def test_sniff_rejects_junk_lists():
    emoji = {"categories": [{"id": "people", "name": "People & Body"}, {"id": "nature", "name": "Animals & Nature"},
                            {"id": "food", "name": "Food & Drink"}, {"id": "act", "name": "Activities"}]}
    depts = [{"id": i, "title": t} for i, t in enumerate(["Business Operations", "Business Planning", "Design", "Digital Marketing", "Finance"])]
    cats = {"componentInfoList": [{"items": [{"id": i, "title": t} for i, t in enumerate(["Milk & Coconut Water", "Fresh Fruits", "Ghee & Oils", "Bread"])]}]}
    for body, url in ((emoji, "https://unpkg.com/emoji-mart/data/google.json"), (depts, "https://api.pyjamahr.com/api/career/jobs/departments/?x=1"),
                      (cats, "https://websiteapi.example.in/website/getComponentData")):
        assert sniff.infer_api(_capture(body, url=url)) is None, url


def test_browser_bridge_survives_frozen_page(tmp_path):
    browser = pytest.importorskip("browser")
    if not browser.HAVE_PLAYWRIGHT:
        pytest.skip("no playwright")
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            body = (b"<script>setTimeout(()=>{while(true){}}, 200)</script><p>frozen</p>" if "freeze" in self.path
                    else b'<a href="/jobs/123456">Software Engineer</a><span>Hyderabad, India</span>')
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{srv.server_address[1]}"
    common.STOP.clear()
    b = browser.BrowserBridge(workers=1)
    try:
        with pytest.raises(Exception):
            b.dom(site + "/freeze", timeout=20)          # this window locks up forever
        res = b.dom(site + "/ok", timeout=60)          # a fresh window takes over
        assert any("123456" in a["href"] for a in res["anchors"])
        assert len(b.workers) >= 2
    finally:
        b.close(); srv.shutdown()


# ---------------- v2.2: discovery can't cascade into timeouts ----------------
def test_runner_stuck_tasks_never_block_the_rest():
    """The v2.1 bug: hung companies kept their worker threads, so every company after them 'timed out' unchecked."""
    from runner import run_all
    common.STOP.clear()
    res = {}
    items = ["stuck1", "stuck2"] + [f"ok{i}" for i in range(8)]
    st = run_all(items, lambda x: time.sleep(60) if x.startswith("stuck") else x, workers=2, task_timeout=1,
                 on_result=lambda it, r, e: res.__setitem__(it, type(e).__name__ if e else r))
    assert st["done"] == 10 and st["abandoned"] == 2
    assert all(res[f"ok{i}"] == f"ok{i}" for i in range(8)), res      # all ran, none timed out


def test_runner_clock_starts_when_task_starts():
    from runner import run_all
    common.STOP.clear()
    res = {}
    # 6 tasks of 0.6s with 2 workers = 1.8s total; each task alone is well under the 1s limit
    run_all(list(range(6)), lambda x: time.sleep(0.6) or x, workers=2, task_timeout=1,
            on_result=lambda it, r, e: res.__setitem__(it, type(e).__name__ if e else r))
    assert res == {i: i for i in range(6)}


def test_quick_check_stops_paging_early():
    import discover
    use([(r"/wday/cxs/big/Ext/jobs", lambda u, b: Resp({"total": 5000, "facets": [], "jobPostings": [
        {"title": f"Software Engineer {b.get('offset', 0) + i}", "externalPath": f"/job/x_{b.get('offset', 0) + i}",
         "locationsText": "Hyderabad, India", "postedOn": "Posted Today", "bulletFields": [str(i)]} for i in range(20)]}))])
    src = {"type": "workday", "host": "big.wd1.myworkdayjobs.com", "tenant": "big", "site": "Ext"}
    t0 = time.time()
    v = discover.verify(src, {"name": "Big"}, None)
    calls = len(common._session().calls)
    assert v["ok"] and v["india"] > 0 and calls <= 10 and time.time() - t0 < 10, (v, calls)
    assert not getattr(common._local, "quick", False)          # quick mode switched off afterwards


def test_jobby_rejects_page_furniture_and_name_guess_needs_india():
    import sniff, discover
    assert not any(sniff.JOBBY.search(t) for t in ["DEFAULT HEADER", "Popular Search and Products", "DEFAULT FOOTER", "HOME"])
    assert all(sniff.JOBBY.search(t) for t in ["Senior Software Engineer", "SDE II", "Associate Product Manager", "Head of Sales"])
    # a same-named US company with no India jobs must not be accepted as a name guess
    use([(r"boards-api.greenhouse.io/v1/boards/pine/", lambda u, b: Resp({"jobs": [
        {"id": 1, "title": "Licensed Real Estate Agent", "absolute_url": "https://x/1", "location": {"name": "Austin, TX"}, "updated_at": "2026-12-01T00:00:00Z"}]}))])
    assert discover.probe_slugs({"name": "Pine Labs", "domain": "pine.com"}, time.monotonic() + 30) is None


def test_suggested_sources_are_tried_first():
    import discover
    use([(r"boards-api.greenhouse.io/v1/boards/goodco/", lambda u, b: Resp({"jobs": [
        {"id": 1, "title": "Backend Engineer", "absolute_url": "https://x/1", "location": {"name": "Hyderabad, India"}, "updated_at": "2026-12-01T00:00:00Z"}]}))])
    c = {"name": "GoodCo", "domain": "goodco.example", "try": [{"type": "greenhouse", "token": "wrongco"}, {"type": "greenhouse", "token": "goodco"}]}
    r = discover.discover_one(c, None, use_search=False, budget=20)
    assert r["via"] == "suggested" and r["source"]["token"] == "goodco", r


# ---------------- v2.2: Darwinbox, Zwayam, Workable widget ----------------
def test_darwinbox_pages_and_fields():
    from connectors import REGISTRY
    def page(u, b):
        p = (b or {}).get("page", 1)
        rows = [{"id": f"a{p}{i}", "title": f"Backend Engineer {p}{i}", "locations": "Hyderabad, Telangana\r, India",
                 "posted_on": "1796236200", "experience_from": "1", "experience_to": "3"} for i in range(10 if p == 1 else 3)]
        return Resp({"status": "success", "data": rows, "job_counts": 13})
    fs = use([(r"leadsquaredhrms\.darwinbox\.in/ms/candidateapi/job/alljobs", page)])
    jobs = REGISTRY["darwinbox"][0]({"type": "darwinbox", "host": "leadsquaredhrms.darwinbox.in"}, {"name": "LeadSquared"})
    assert len(jobs) == 13 and len(fs.calls) == 2
    j = jobs[0]
    assert j["url"].endswith("/ms/candidatev2/main/careers/jobDetails/a10") and common.is_hyderabad(j["locations"])
    assert j["exp"] == (1.0, 3.0) and j["posted"].startswith("2026")


def test_zwayam_form_post_and_paging():
    from connectors import REGISTRY
    import json as _j
    seen = []
    def search(u, b):
        crit = _j.loads(b["filterCri"]) if isinstance(b, dict) else _j.loads(dict(x.split("=", 1) for x in b.split("&"))["filterCri"])
        start = crit["paginationStartNo"]
        seen.append(start)
        rows = [{"_source": {"id": start + i, "jobTitle": "Java Developer", "locationSeparatedbySlash": "Hyderabad",
                             "minYrsOfExperience": "2.0", "maxYrsOfExperience": "5.0", "jobUrl": f"java-dev-{start + i}",
                             "createdDate": 1792693800000}} for i in range(10 if start == 0 else 4)]
        return Resp({"code": 200, "data": {"data": rows, "totalCount": 14, "hasMoreData": start == 0}})
    use([(r"public\.zwayam\.com/jobs/search", search)])
    jobs = REGISTRY["zwayam"][0]({"type": "zwayam", "domain": "careers.coforge.com", "company_id": "15173", "path": "/coforge"}, {"name": "Coforge"})
    assert len(jobs) == 14 and seen == [0, 10]
    assert jobs[0]["url"] == "https://careers.coforge.com/coforge/jobview/java-dev-0" and jobs[0]["exp"] == (2.0, 5.0)


def test_workable_uses_widget_feed():
    from connectors import REGISTRY
    fs = use([(r"apply\.workable\.com/api/v1/widget/accounts/pricelabs", lambda u, b: Resp({"name": "PriceLabs", "jobs": [
        {"title": "Software Engineer", "shortcode": "ABC1", "url": "https://apply.workable.com/j/ABC1", "city": "Hyderabad",
         "state": "Telangana", "country": "India", "published_on": "2026-12-01", "locations": []}]}))])
    jobs = REGISTRY["workable"][0]({"type": "workable", "slug": "pricelabs"}, {"name": "PriceLabs"})
    assert len(jobs) == 1 and common.is_hyderabad(jobs[0]["locations"]) and len(fs.calls) == 1


# ---------------- v2.3: new sources, size cap, matching, entry level ----------------
def test_oversized_response_is_an_error_not_cut_off_json():
    import pytest
    use([(r"big\.example/feed", lambda u, b: Resp(text='{"jobs": [' + ",".join(['{"t": "x"}'] * 50) + "]}"))])
    with pytest.raises(common.TooBig):
        common.get_json("https://big.example/feed", max_bytes=100)


def test_greenhouse_big_board_falls_back_to_list_plus_details():
    from connectors import REGISTRY
    big = '{"jobs": [' + ",".join(['{"id": %d, "title": "Backend Engineer", "absolute_url": "https://x/%d", "location": {"name": "Hyderabad, India"}, "content": "%s"}' % (i, i, "x" * 2000) for i in range(40)]) + "]}"
    small = {"jobs": [{"id": i, "title": "Backend Engineer", "absolute_url": f"https://x/{i}", "location": {"name": "Hyderabad, India"}} for i in range(40)]}
    use([(r"boards/bigco/jobs\?content=true", lambda u, b: Resp(text=big)),
         (r"boards/bigco/jobs/7$", lambda u, b: Resp({"content": "<p>Java and Spring Boot, 2+ years</p>"})),
         (r"boards/bigco/jobs$", lambda u, b: Resp(small))])
    import connectors.standard_ats as sa
    orig = common.get_json
    sa.get_json = lambda url, **kw: orig(url, **dict(kw, max_bytes=50_000) if "content=true" in url else kw)
    try:
        jobs = REGISTRY["greenhouse"][0]({"type": "greenhouse", "token": "bigco"}, {"name": "BigCo"})
    finally:
        sa.get_json = orig
    assert len(jobs) == 40 and jobs[0]["desc"] is None
    assert "Spring Boot" in REGISTRY["greenhouse"][1]({"token": "bigco"}, {"ref": 7})


def test_jibe_ibm_pinpoint_hibob_sfjobs():
    from connectors import REGISTRY
    use([
        (r"careers\.amd\.com/api/jobs", lambda u, b: Resp({"totalCount": 2, "jobs": [
            {"data": {"slug": "1", "title": "Software Engineer", "full_location": "Telangana, India", "country": "India", "posted_date": "2026-12-05T06:10:00+0000", "description": "Java"}},
            {"data": {"slug": "2", "title": "Backend Developer", "full_location": "Karnataka, India", "country": "India", "posted_date": "2026-12-04T06:10:00+0000"}}]})),
        (r"www-api\.ibm\.com/search/api/v2", lambda u, b: Resp({"hits": {"total": {"value": 1}, "hits": [
            {"_source": {"title": "Software Developer", "url": "https://careers.ibm.com/careers/JobDetail?jobId=123", "field_keyword_19": "Hyderabad, IN", "field_keyword_18": "Entry Level"}}]}})),
        (r"careers\.infor\.com/postings\.json", lambda u, b: Resp({"data": [{"id": "9", "title": "Java Developer", "url": "https://careers.infor.com/en/postings/9", "location": {"city": "Hyderabad", "name": "Hyderabad"}, "description": "Spring"}]})),
        (r"sapiens\.careers\.hibob\.com/api/job-ad", lambda u, b: Resp({"jobAdDetails": [{"id": "a1", "title": "Azure Cloud Engineer", "site": "India", "country": "India", "publishedAt": "2026-11-12T18:10:50Z"}]})),
        (r"careers\.hcltech\.com/services/recruiting/v1/jobs", lambda u, b: Resp({"totalJobs": 1, "jobSearchResult": [{"response": {"id": "169011", "unifiedStandardTitle": "Java Developer", "custprimecity": "Hyderabad", "custCountryRegion": ["India"], "unifiedStandardStart": "12/6/26", "urlTitle": "Java-Developer"}}]})),
    ])
    amd = REGISTRY["jibe"][0]({"type": "jibe", "base": "https://careers.amd.com"}, {"name": "AMD"})
    assert len(amd) == 2 and amd[0]["url"] == "https://careers.amd.com/careers-home/jobs/1" and common.is_india(amd[0]["locations"])
    ibm = REGISTRY["ibm"][0]({"type": "ibm"}, {"name": "IBM"})
    assert ibm[0]["id"] == "123" and common.is_hyderabad(ibm[0]["locations"]) and "Entry Level" in ibm[0]["desc"]
    assert common.is_hyderabad(REGISTRY["pinpoint"][0]({"base": "https://careers.infor.com"}, {})[0]["locations"])
    hb = REGISTRY["hibob"][0]({"slug": "sapiens"}, {})
    assert hb[0]["url"].endswith("/jobs/a1") and common.is_india(hb[0]["locations"])
    hcl = REGISTRY["sf_jobs"][0]({"base": "https://careers.hcltech.com", "max_pages": 3}, {})
    assert hcl[0]["posted"] == "2026-12-06" and hcl[0]["url"].endswith("/job/Java-Developer/169011-en_US") and common.is_hyderabad(hcl[0]["locations"])


def test_talentbrew_language_prefixed_links_and_facet():
    from connectors import REGISTRY
    html = ('<section><ul><li><a href="/en/job/hyderabad/software-engineer/38735/111"><h2>Software Engineer</h2>'
            '<span class="job-location">Hyderabad, Telangana</span></a></li></ul></section>')
    seen = []
    def res(u, b):
        seen.append(u)
        return Resp({"filters": "", "results": html if "CurrentPage=1&" in u else ""})
    use([(r"careers\.example\.com/search-jobs/results", res)])
    jobs = REGISTRY["talentbrew"][0]({"base": "https://careers.example.com", "facet": {"id": "1269750", "type": 2}}, {})
    assert len(jobs) == 1 and jobs[0]["url"].endswith("/en/job/hyderabad/software-engineer/38735/111")
    assert "SearchFiltersModuleName=&" in seen[0] and "FacetTerm=1269750" in seen[0]


def test_phenom_detects_country_code():
    from connectors import REGISTRY
    bodies = []
    def widgets(u, b):
        bodies.append(b)
        if not b.get("jobs"):
            return Resp({"refineSearch": {"data": {"aggregations": [{"field": "country", "value": {"CAN": 5, "IND": 2}}]}}})
        assert b["selected_fields"]["country"] == ["IND"]
        return Resp({"refineSearch": {"totalHits": 1, "data": {"jobs": [{"jobId": "1", "title": "Java Developer", "location": "Hyderabad, Telangana, India", "jobSeqNo": "OT1"}]}}})
    use([(r"careers\.opentext\.com/widgets", widgets)])
    jobs = REGISTRY["phenom"][0]({"host": "careers.opentext.com", "refnum": "OPJOPEUS", "locale": "en_us"}, {})
    assert len(jobs) == 1


def test_icims_job_title_label_is_stripped():
    from connectors.htmllist import parse_links
    page = '<a href="/jobs/5236/software-engineer/job"><span>Job Title</span><br>Software Engineer</a> Hyderabad, India'
    hits = parse_links(page, "https://careers-x.icims.com/", r"/jobs/\d+/")
    assert hits[0][1] == "Software Engineer"


def test_matching_rules_v3():
    keep = prof.title_matches
    assert not keep("Embedded SW Developer") and not keep("Supply Chain Technical Analyst") and not keep("Firmware Engineer")
    assert keep("Software Engineering Intern") and not keep("Marketing Intern") and keep("Associate Software Engineer")
    assert prof.is_entry("SDE I") and prof.is_entry("Graduate Engineer Trainee") and not prof.is_entry("Senior Software Engineer")
    assert prof.is_entry("Backend Engineer", 0) and not prof.is_entry("Backend Engineer", 3)
    assert prof.is_entry("Backend Engineer", None, "Freshers can apply") and prof.is_intern("Software Engineering Intern")
    sk = prof.matched_skills("We work on the 3nm process node. Please express interest. Spring internships. Python, SQL.")
    assert "Node.js" not in sk and "Spring Boot" not in sk and {"Python", "SQL"} <= set(sk)
    assert "Node.js" in prof.matched_skills("Experience with Node.js and Express.js")


# ---------------- v2.4: source health over time ----------------
def test_health_verdicts_over_days():
    import health
    T = lambda d, h=0: f"2026-12-{d:02d}T{h:02d}:00:00+00:00"
    sig = {"Ghost": "s1", "Busy": "s1", "Quiet": "s1", "Broken": "s1", "Elsewhere": "s1"}
    hl = {}
    for day in range(6, 11):                        # 5 days, one run a day
        quiet_listed = 5 if day < 7 else 0
        st = {"Ghost": {"ok": True, "listed": 0, "matched": 0},
              "Busy": {"ok": True, "listed": 40, "matched": 6},
              "Quiet": {"ok": True, "listed": quiet_listed, "matched": 1 if quiet_listed else 0},
              "Broken": {"ok": False, "error": "HTTP 404"},
              "Elsewhere": {"ok": True, "listed": 30, "matched": 0}}
        hl = health.update(hl, st, sig, T(day))
    v = {n: r["verdict"] for n, r in hl["companies"].items()}
    assert v["Ghost"] == "never_listed" and v["Busy"] == "healthy" and v["Quiet"] == "went_silent" and v["Broken"] == "failing"
    assert v["Elsewhere"] == "healthy"            # no matches yet, but only 4 days (flagged after 7)
    assert len(hl["runs"]) == 5 and hl["runs"][-1]["listed"] == 70
    hl = health.update(hl, {"Ghost": {"ok": True, "listed": 0, "matched": 0}}, {"Ghost": "s2"}, T(10, 6))   # source fixed
    assert hl["companies"]["Ghost"]["verdict"] == "watch" and hl["companies"]["Ghost"]["runs"] == 1


def test_health_report_file(monkeypatch, tmp_path):
    import health, health_report
    data = tmp_path / "docs" / "data"; data.mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "companies.yaml").write_text(
        "- name: Ghost\n  hyderabad_office: true\n  careers_url: https://ghost.example/careers\n  source: {type: greenhouse, token: ghost}\n")
    hl = {}
    for d in (6, 7, 8, 9):
        hl = health.update(hl, {"Ghost": {"ok": True, "listed": 0, "matched": 0}}, {"Ghost": "s"}, f"2026-12-0{d}T00:00:00+00:00")
    (data / "health.json").write_text(json.dumps(hl))
    monkeypatch.setattr(health_report, "ROOT", str(tmp_path)); monkeypatch.setattr(health_report, "DATA", str(data))
    monkeypatch.setattr(sys, "argv", ["health_report.py"])
    health_report.main()
    rep = (data / "health_report.md").read_text()
    assert "Never returned any job: 1" in rep and "**Ghost** (Hyderabad)" in rep and '"token": "ghost"' in rep

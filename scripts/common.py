"""Shared helpers: safe HTTP (time- and size-capped, never hangs), optional browser routing, text/location/date utils."""
import html, json as _json, re, time, threading, datetime as dt
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

CONNECT_TIMEOUT = 8        # seconds to connect
READ_TIMEOUT = 20          # seconds of silence before giving up
TOTAL_TIMEOUT = 45         # hard cap for one request, however slowly the server drips data
MAX_BYTES = 6_000_000      # never hold more than this per response (protects memory)

STOP = threading.Event()   # set on Ctrl+C: every request after that fails fast
_local = threading.local()


class Enough(Exception):
    """Raised inside a quick check once enough jobs were seen; the caller uses the jobs collected so far."""


def quick_check(on=True, deadline=None, max_requests=4):
    """Quick-check mode for this thread (used by discovery's verify): stop paging after a few requests."""
    _local.quick = on
    _local.sink = []
    _local.reqs = 0
    _local.max_requests = max_requests
    _local.deadline = deadline


def quick_jobs():
    return list(getattr(_local, "sink", None) or [])


def _quick_guard():
    """In quick-check mode: stop once enough jobs were seen; after a few requests answer with an empty page,
    which ends any connector's paging loop on its own. Returns True when the request should get that empty page."""
    if not getattr(_local, "quick", False):
        return False
    _local.reqs += 1
    sink = _local.sink
    if _local.deadline and time.monotonic() > _local.deadline:
        if sink:
            raise Enough()
        raise TimeoutError("time budget for this company used up")
    if len(sink) >= 10 and _local.reqs > _local.max_requests:
        raise Enough()
    return _local.reqs > _local.max_requests * 2


class TooBig(Exception):
    """A response was larger than the size cap (it is never returned cut off, which would look like broken JSON)."""


class Blocked(Exception):
    """The site refused a plain HTTP client (bot protection, login wall, non-JSON reply). A browser may work."""


class Resp:
    __slots__ = ("status_code", "url", "headers", "content", "_text")

    def __init__(self, status_code, url, headers, content):
        self.status_code, self.url, self.headers, self.content = status_code, url, headers or {}, content or b""
        self._text = None

    @property
    def text(self):
        if self._text is None:
            self._text = self.content.decode("utf-8", errors="replace")
        return self._text

    def json(self):
        t = self.text.lstrip()
        if not t or t[0] not in "[{":
            raise Blocked(f"not JSON from {self.url[:80]}: {t[:60]!r}")
        return _json.loads(t)

    def raise_for_status(self):
        if self.status_code in (401, 403, 406, 429, 451) or (self.status_code == 503 and b"captcha" in self.content.lower()):
            raise Blocked(f"HTTP {self.status_code} from {self.url[:100]}")
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code} from {self.url[:100]}")


def _session():
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        retry = Retry(total=2, connect=2, read=1, backoff_factor=0.8, status_forcelist=(500, 502, 504),
                      allowed_methods=frozenset(["GET", "POST"]), respect_retry_after_header=False)
        ad = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
        s.mount("https://", ad)
        s.mount("http://", ad)
        s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
                          "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"})
        _local.s = s
    return s


# ---- optional browser routing: fetch_jobs/discover can make a thread send its requests through a real browser ----
def check_stop():
    if STOP.is_set():
        raise KeyboardInterrupt("stopping")


def use_browser(bridge, origin):
    _local.browser = (bridge, origin) if bridge else None


def browser_mode():
    return getattr(_local, "browser", None)


def request(method, url, *, json=None, data=None, headers=None, timeout=None, max_bytes=MAX_BYTES, allow_redirects=True):
    if STOP.is_set():
        raise KeyboardInterrupt("stopping")
    if _quick_guard():
        return Resp(200, url, {"content-type": "application/json"}, b"{}")
    bm = browser_mode()
    if bm:
        bridge, origin = bm
        body = _json.dumps(json) if json is not None else data
        h = dict(headers or {})
        if json is not None:
            h.setdefault("Content-Type", "application/json")
        r = bridge.fetch(url, method=method, headers=h, body=body, origin=origin)
        return Resp(r["status"], r.get("url") or url, r.get("headers"), r["text"].encode("utf-8"))
    for attempt in range(3):
        resp = _http(method, url, json, data, headers, timeout, max_bytes, allow_redirects)
        # 429 = "slow down" (Workday & co. say this when many companies on the same host are read at once).
        # Waiting a little works; jumping to the browser (the old behaviour) made those companies slow for good.
        if resp.status_code != 429 or attempt == 2:
            return resp
        wait = 2 + attempt * 4
        try:
            wait = min(15, max(wait, float(resp.headers.get("Retry-After") or resp.headers.get("retry-after") or 0)))
        except (TypeError, ValueError):
            pass
        for _ in range(int(wait * 4)):
            if STOP.is_set():
                raise KeyboardInterrupt("stopping")
            time.sleep(0.25)
    return resp


def _http(method, url, json, data, headers, timeout, max_bytes, allow_redirects):
    deadline = time.monotonic() + (timeout or TOTAL_TIMEOUT)
    r = _session().request(method, url, json=json, data=data, headers=headers, stream=True,
                           timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=allow_redirects)
    try:
        buf, size = [], 0
        for chunk in r.iter_content(65536):
            buf.append(chunk)
            size += len(chunk)
            if STOP.is_set():
                raise KeyboardInterrupt("stopping")
            if size > max_bytes:
                raise TooBig(f"response from {url[:80]} is over {max_bytes // 1_000_000} MB")
            if time.monotonic() > deadline:
                raise TimeoutError(f"{url[:80]} was still sending data after {timeout or TOTAL_TIMEOUT}s")
        return Resp(r.status_code, r.url, dict(r.headers), b"".join(buf))
    finally:
        r.close()


def get(url, **kw):
    return request("GET", url, **kw)


def post(url, **kw):
    return request("POST", url, **kw)


def get_json(url, headers=None, **kw):
    r = get(url, headers={"Accept": "application/json, text/plain, */*", **(headers or {})}, **kw)
    r.raise_for_status()
    return r.json()


def post_json(url, body, headers=None, **kw):
    r = post(url, json=body, headers={"Accept": "application/json, text/plain, */*", **(headers or {})}, **kw)
    r.raise_for_status()
    return r.json()


def get_text(url, **kw):
    r = get(url, **kw)
    r.raise_for_status()
    return r.text


# ---------------- text ----------------
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v\xa0]+")


def html_to_text(s):
    if not s:
        return ""
    s = html.unescape(str(s))          # Greenhouse double-escapes
    s = re.sub(r"(?i)<\s*(br|/p|/li|/div|/h\d|/tr)\s*/?>", "\n", s)
    s = re.sub(r"(?i)<\s*li[^>]*>", "\n• ", s)
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = _TAG.sub(" ", s)
    s = html.unescape(s)
    s = _WS.sub(" ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def flatten_text(v, limit=12):
    """Turn str / list / dict location-ish values into a list of strings."""
    out = []
    def walk(x, depth=0):
        if len(out) >= limit or depth > 4 or x is None:
            return
        if isinstance(x, str):
            x = x.strip()
            if x:
                out.append(x)
        elif isinstance(x, (int, float)):
            return
        elif isinstance(x, list):
            for y in x:
                walk(y, depth + 1)
        elif isinstance(x, dict):
            keys = ("name", "label", "city", "cityName", "City", "state", "region", "country", "countryName", "Country",
                    "location", "locationName", "fullLocation", "address", "Address", "displayName", "descriptor", "value", "text")
            parts = [x[k] for k in keys if isinstance(x.get(k), str) and x.get(k).strip()]
            if parts:
                out.append(", ".join(dict.fromkeys(p.strip() for p in parts)))
            else:
                for y in x.values():
                    walk(y, depth + 1)
    walk(v)
    return out


INDIA_PLACES = [
    "india", "hyderabad", "secunderabad", "telangana", "bengaluru", "bangalore", "karnataka", "chennai", "tamil nadu",
    "pune", "mumbai", "maharashtra", "navi mumbai", "thane", "gurgaon", "gurugram", "haryana", "noida", "greater noida",
    "delhi", "new delhi", "ncr", "kolkata", "west bengal", "ahmedabad", "gujarat", "gandhinagar", "vadodara", "kochi",
    "cochin", "kerala", "trivandrum", "thiruvananthapuram", "coimbatore", "jaipur", "rajasthan", "chandigarh", "mohali",
    "mysore", "mysuru", "visakhapatnam", "vizag", "andhra pradesh", "indore", "bhopal", "bhubaneswar", "odisha",
    "nagpur", "lucknow", "goa", "mangalore", "mangaluru", "hubli", "madurai", "surat", "vijayawada", "warangal",
    "bengaluru urban", "hitec city", "gachibowli", "whitefield", "electronic city",
]
_INDIA_RE = re.compile(r"\b(" + "|".join(re.escape(p) for p in INDIA_PLACES) + r")\b", re.I)
_INDIA_CODE = re.compile(r"(?:^|[,\s(|-])IND(?:$|[,\s)|-])")     # "IND - Pune" (bare "IN" is also Indiana, so not used)
_NOT_INDIA = re.compile(r"\bindiana\b|\bindianapolis\b|\bwest indies\b|\bindian (ocean|wells|river|trail|land)\b", re.I)
_HYD_RE = re.compile(r"\b(hyderabad|secunderabad|telangana|hitec city|gachibowli|madhapur|kondapur|hitech city)\b", re.I)

CITY_GROUPS = {
    "Hyderabad": r"hyderabad|secunderabad|telangana|gachibowli|hitec",
    "Bengaluru": r"bengaluru|bangalore|karnataka|whitefield|electronic city",
    "Pune": r"\bpune\b",
    "Chennai": r"chennai|tamil nadu",
    "Delhi NCR": r"gurgaon|gurugram|noida|delhi|\bncr\b|haryana",
    "Mumbai": r"mumbai|thane|navi mumbai|maharashtra(?!.*pune)",
    "Remote": r"remote|work from home|anywhere",
}


def is_india(locs):
    text = " | ".join(l for l in locs if l)
    if not text:
        return False
    cleaned = _NOT_INDIA.sub(" ", text)
    return bool(_INDIA_RE.search(cleaned) or _INDIA_CODE.search(cleaned))


def is_hyderabad(locs):
    return bool(_HYD_RE.search(" | ".join(l for l in locs if l)))


def cities(locs):
    text = " | ".join(l for l in locs if l)
    return [c for c, rx in CITY_GROUPS.items() if re.search(rx, text, re.I)]


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def to_iso(v):
    """Best-effort conversion of the many date formats careers sites use to an ISO date string."""
    if v is None or v == "" or v is False:
        return None
    try:
        if isinstance(v, list) and v and isinstance(v[0], (int, float)):
            v = v[0]
        if isinstance(v, (int, float)):
            if v > 1e12:
                v = v / 1000
            if v < 946684800:     # before 2000: not a timestamp
                return None
            return dt.datetime.fromtimestamp(v, dt.timezone.utc).date().isoformat()
        s = re.sub(r"\s+", " ", str(v)).strip()
        if re.fullmatch(r"\d{10,13}", s):
            return to_iso(int(s))
        m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
        if m:
            return m.group(1)
        m = re.search(r"/Date\((\d+)", s)
        if m:
            return to_iso(int(m.group(1)))
        s2 = re.sub(r"^(posted|posted on|date posted)\s*:?\s*", "", s, flags=re.I)
        for fmt in ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%m/%d/%Y", "%d/%m/%Y", "%b %d %Y", "%d-%b-%Y",
                    "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y", "%B %Y"):
            try:
                return dt.datetime.strptime(s2, fmt).date().isoformat()
            except ValueError:
                pass
        low = s.lower()
        today = dt.datetime.now(dt.timezone.utc).date()
        if "today" in low or "just" in low or "hour" in low or "minute" in low:
            return today.isoformat()
        if "yesterday" in low:
            return (today - dt.timedelta(days=1)).isoformat()
        m = re.search(r"(\d+)\+?\s*days?\s*ago", low)
        if m:
            return (today - dt.timedelta(days=int(m.group(1)))).isoformat()
        m = re.search(r"(\d+)\+?\s*(weeks?|months?)\s*ago", low)
        if m:
            n = int(m.group(1)) * (7 if m.group(2).startswith("week") else 30)
            return (today - dt.timedelta(days=n)).isoformat()
    except Exception:
        pass
    return None


def job(id, title, url, locations, posted=None, desc=None, ref=None, exp=None):
    """Normalized job record every connector returns. exp = (min, max) when the site gives it as data."""
    if isinstance(locations, (str, dict)):
        locations = [locations]
    locs = []
    for l in flatten_text(locations or [], limit=20):
        l = re.sub(r"\s+", " ", l).strip(" ,|")
        if l and len(l) < 160 and l not in locs:
            locs.append(l)
    rec = {"id": str(id), "title": re.sub(r"\s+", " ", html.unescape(title or "")).strip(), "url": url,
           "locations": locs, "posted": to_iso(posted), "desc": desc, "ref": ref, "exp": exp}
    if getattr(_local, "quick", False):
        _local.sink.append(rec)
    return rec


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")

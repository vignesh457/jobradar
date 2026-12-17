"""A real (headless) Chromium, used when plain HTTP isn't enough:
  * fetch(): call a site's job API from inside its own page, with the cookies/tokens the site sets (Microsoft etc.)
  * sniff(): open a careers page like a person would and record every JSON request it makes (the "network tab")
  * dom():   read job links straight off a rendered page (Meta, Goldman Sachs, ...)

Needs:  pip install playwright  &&  python -m playwright install chromium
Each worker thread owns its own browser (Playwright objects can't cross threads); callers just queue work.
"""
import json, queue, threading, time, re
from concurrent.futures import Future, TimeoutError as FutTimeout

try:
    from playwright.sync_api import sync_playwright
    HAVE_PLAYWRIGHT = True
except Exception:  # not installed
    HAVE_PLAYWRIGHT = False

from common import UA, STOP

BLOCK_TYPES = {"image", "media", "font"}
MAX_BODY = 4_000_000

DOM_JS = r"""() => {
  const JOB = /(\/jobs?\/|\/job-|\/job_|\/roles?\/|\/positions?\/|\/openings?\/|\/opportunit|\/vacanc|\/requisition|job_details|jobdetail|job-detail|\/careers?\/[^?#]*\d{3,}|[?&](job|gh_jid|jobid|jid|pid|req|reqid|id)=|\/o\/[\w-]+|\/p\/[\w-]{6,}|\/j\/[\w-]+)/i;
  const BAD = /(login|signin|sign-in|register|privacy|cookie|terms|faq|benefit|\/blog|\/news|press|life-at|culture|\/about|\/teams?\/?$|departments?\/?$|category|\/search\/?(\?|$)|alerts?|linkedin\.com|facebook|twitter\.com|x\.com\/|instagram|youtube|glassdoor|naukri|ambitionbox|mailto:|tel:|javascript:)/i;
  const out = []; const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href; if (!href || seen.has(href)) continue;
    if (!JOB.test(href) || BAD.test(href)) continue;
    const card = a.closest('li,article,tr,[class*="job" i],[class*="card" i],[class*="position" i],[class*="opening" i],[class*="result" i],[class*="item" i]') || a;
    const text = (a.innerText || a.getAttribute('aria-label') || a.title || '').trim();
    const ctx = ((card === a ? a.parentElement : card) || a).innerText || '';
    if (!text && !ctx.trim()) continue;
    seen.add(href); out.push({href, text: text.slice(0, 300), ctx: ctx.trim().slice(0, 700)});
    if (out.length > 2000) break;
  }
  return out;
}"""

CLICK_WORDS = re.compile(r"(view|see|search|explore|browse|find|show)\s+(all\s+)?(open\s+)?(jobs|openings|positions|roles|opportunities|vacancies|careers)"
                         r"|open\s+(positions|roles)|current\s+openings|job\s+openings|all\s+jobs|join\s+(us|our team)|apply\s+now|we.re\s+hiring", re.I)
MORE_WORDS = re.compile(r"^\s*(load|show|view|see)\s+more|^\s*more\s+(jobs|results)|^\s*next\s*(page)?\s*[›»>]?\s*$", re.I)


class BrowserBridge:
    def __init__(self, workers=2, headless=True):
        self.available = HAVE_PLAYWRIGHT
        self.q = queue.Queue()
        self.workers = []
        self.headless = headless
        self.lock = threading.Lock()
        self.base_workers = max(1, workers)
        self.max_workers = self.base_workers + 6      # spare windows to replace ones that freeze on a bad site
        self.timeouts_in_a_row = 0
        self.drivers = []          # Playwright objects, so their Node driver can be stopped at the end
        self.error = None if HAVE_PLAYWRIGHT else "Playwright not installed (pip install playwright && python -m playwright install chromium)"
        if self.available:
            for _ in range(self.base_workers):
                self._spawn()

    def _spawn(self):
        t = threading.Thread(target=self._worker, name=f"browser-{len(self.workers)}", daemon=True)
        t.start()
        self.workers.append(t)

    # ---------------- public API (thread-safe, blocking with timeout) ----------------
    def fetch(self, url, method="GET", headers=None, body=None, origin=None, timeout=60):
        return self._call("fetch", dict(url=url, method=method, headers=headers or {}, body=body, origin=origin or url), timeout)

    def sniff(self, url, click=True, timeout=75):
        return self._call("sniff", dict(url=url, click=click), timeout)

    def dom(self, url, max_more=6, timeout=75):
        return self._call("dom", dict(url=url, max_more=max_more), timeout)

    def close(self, wait=10):
        """Close every window and stop the Playwright drivers. Without this, Python exits while the Node driver is
        still writing to it, and Node prints 'Error: EPIPE: broken pipe' after the run."""
        for _ in self.workers:
            self.q.put(None)
        deadline = time.monotonic() + wait
        for t in self.workers:
            t.join(max(0.0, deadline - time.monotonic()))
        for pw in list(self.drivers):
            _kill_driver(pw)

    def _call(self, kind, args, timeout):
        if not self.available:
            raise RuntimeError(self.error)
        if STOP.is_set():
            raise KeyboardInterrupt("stopping")
        f = Future()
        f.picked = threading.Event()
        self.q.put((kind, args, f))
        # Waiting in line for a free window is not a freeze, so the time limit starts once a window takes the job.
        line_limit = time.monotonic() + max(180, timeout * 4)
        while not f.picked.wait(0.5):
            if f.done():
                break
            if STOP.is_set():
                f.cancel()
                raise KeyboardInterrupt("stopping")
            if time.monotonic() > line_limit or not self.available:
                f.cancel()
                raise TimeoutError("browser busy: every window was taken for too long")
        try:
            res = f.result(timeout=timeout)
            with self.lock:
                self.timeouts_in_a_row = 0
            return res
        except FutTimeout:
            f.cancel()
            with self.lock:
                self.timeouts_in_a_row += 1
                # a window is stuck on some site (endless script, popup...): add a fresh one so the queue keeps moving
                if len(self.workers) < self.max_workers:
                    self._spawn()
                if self.timeouts_in_a_row >= 8:
                    self.available = False
                    self.error = "the browser kept freezing, so it was switched off for the rest of this run"
                    print("⚠  " + self.error, flush=True)
            raise TimeoutError(f"browser {kind} timed out: {args.get('url', '')[:80]}")

    # ---------------- worker ----------------
    def _worker(self):
        try:
            pw = sync_playwright().start()
            with self.lock:
                self.drivers.append(pw)
            browser = pw.chromium.launch(headless=self.headless, args=["--disable-dev-shm-usage", "--no-sandbox",
                                                                       "--disable-blink-features=AutomationControlled",
                                                                       "--blink-settings=imagesEnabled=false",
                                                                       "--autoplay-policy=user-gesture-required"])
        except Exception as e:
            self.available = False
            self.error = f"Could not start Chromium: {e}. Run: python -m playwright install chromium"
            while True:
                item = self.q.get()
                if item is None:
                    return
                item[2].set_exception(RuntimeError(self.error))
        origin_pages = {}   # origin -> (context, page, last_used)
        while True:
            item = self.q.get()
            if item is None:
                break
            kind, args, fut = item
            if getattr(fut, "picked", None) is not None:
                fut.picked.set()
            if fut.done() or STOP.is_set():
                if not fut.done():
                    fut.set_exception(KeyboardInterrupt("stopping"))
                continue
            try:
                if kind == "fetch":
                    res = self._do_fetch(browser, origin_pages, **args)
                elif kind == "sniff":
                    res = self._do_sniff(browser, **args)
                else:
                    res = self._do_dom(browser, **args)
                if not fut.done():
                    fut.set_result(res)
            except Exception as e:
                if not fut.done():
                    fut.set_exception(e)
        try:
            for ctx, _, _ in origin_pages.values():
                ctx.close()
            browser.close()
            pw.stop()
            with self.lock:
                if pw in self.drivers:
                    self.drivers.remove(pw)
        except Exception:
            pass

    def _new_context(self, browser):
        ctx = browser.new_context(user_agent=UA, locale="en-US", viewport={"width": 1366, "height": 900},
                                  java_script_enabled=True, ignore_https_errors=True)
        ctx.set_default_timeout(25000)
        ctx.set_default_navigation_timeout(30000)
        ctx.on("page", lambda p: p.on("dialog", lambda d: _safe(d.dismiss)))
        return ctx

    def _origin_page(self, browser, cache, origin):
        key = re.match(r"https?://[^/]+", origin).group(0)
        if key in cache:
            ctx, page, _ = cache[key]
            cache[key] = (ctx, page, time.time())
            return page
        if len(cache) >= 4:   # keep memory low: close the least recently used site
            old = min(cache, key=lambda k: cache[k][2])
            try:
                cache.pop(old)[0].close()
            except Exception:
                pass
        ctx = self._new_context(browser)
        page = ctx.new_page()
        try:
            page.goto(origin, wait_until="domcontentloaded", timeout=30000)
            self._settle(page, 10000)          # let redirects, bot checks and cookies settle
        except Exception:
            pass
        cache[key] = (ctx, page, time.time())
        return page

    def _do_fetch(self, browser, cache, url, method, headers, body, origin):
        page = self._origin_page(browser, cache, origin)
        js = """async ([url, method, headers, body, maxBody]) => {
            const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 30000);
            try {
              const r = await fetch(url, {method, headers, body: body ?? undefined, credentials: 'include', signal: ctl.signal});
              let text = await r.text(); if (text.length > maxBody) text = text.slice(0, maxBody);
              return {status: r.status, url: r.url, text, headers: {'content-type': r.headers.get('content-type') || ''}};
            } finally { clearTimeout(t); }
        }"""
        last = None
        own = re.match(r"https?://[^/]+", url).group(0)
        for attempt in range(4):     # the page may still be redirecting (e.g. Microsoft adds ?pid=...): wait and retry
            try:
                res = page.evaluate(js, [url, method, headers, body, MAX_BODY])
                # AWS WAF / bot "challenge" pages answer 202/405 to a script but let a real page load through:
                # open the address once like a person would (the challenge runs and sets a cookie), then ask again.
                if (res.get("status") in (202, 405) and method == "GET" and attempt < 2
                        and re.search(r"awswaf|challenge|captcha|<html", res.get("text") or "", re.I)):
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=30000)
                        self._settle(page, 8000)
                    except Exception:
                        pass
                    continue
                return res
            except Exception as e:
                last = e
                if re.search(r"Failed to fetch|NetworkError|CORS", str(e), re.I) and \
                        re.match(r"https?://[^/]+", page.url or "") and not (page.url or "").startswith(own):
                    # the careers page lives on another site than its job API, and that API refuses
                    # cross-site calls: read the API from a page on its own site instead
                    page = self._origin_page(browser, cache, own + "/")
                    continue
                if not re.search(r"context was destroyed|navigation|Target closed|frame was detached", str(e), re.I):
                    raise
                try:
                    page.wait_for_load_state("load", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(1500)
        if last:
            raise last
        return res

    NOISE = re.compile(r"google-analytics|googletagmanager|doubleclick|facebook|hotjar|segment\.(io|com)|mixpanel|clarity\.ms|"
                       r"newrelic|nr-data|sentry|datadog|optimizely|cookielaw|onetrust|linkedin\.com/(px|collect)|bing\.com|"
                       r"adobedtm|demdex|omtrdc|appdynamics|akstat|go-mpulse|recaptcha|hcaptcha|cloudflareinsights|intercom|"
                       r"zendesk|drift|qualtrics|trustarc|cookiebot|launchdarkly|amplitude|fullstory|braze|branch\.io", re.I)

    def _collect(self, page, responses):
        out, kept = [], 0
        t_end = time.time() + 12           # reading bodies must not take forever
        for resp in responses:
            if time.time() > t_end:
                break
            try:
                req = resp.request
                if self.NOISE.search(resp.url):
                    continue
                ct = (resp.headers.get("content-type") or "").lower()
                if req.resource_type not in ("xhr", "fetch") and "json" not in ct:
                    continue
                if resp.status >= 400:
                    continue
                body = None
                if ("json" in ct or "text/plain" in ct or not ct) and kept < 30_000_000:   # cap memory per page
                    try:
                        b = resp.body()
                        if len(b) <= MAX_BODY:
                            body = b.decode("utf-8", errors="replace")
                            kept += len(b)
                    except Exception:
                        body = None
                hdrs = {k: v for k, v in req.headers.items()
                        if k.lower() in ("content-type", "accept") or (k.lower().startswith("x-") and "token" not in k.lower()
                                                                        and "auth" not in k.lower() and "csrf" not in k.lower())}
                out.append({"url": resp.url, "method": req.method, "status": resp.status, "ctype": ct,
                            "post": req.post_data, "headers": hdrs, "body": body})
            except Exception:
                continue
        return out

    def _settle(self, page, ms=12000):
        try:
            page.wait_for_load_state("networkidle", timeout=ms)
        except Exception:
            pass
        page.wait_for_timeout(1200)

    def _scroll(self, page, times=3):
        for _ in range(times):
            try:
                page.mouse.wheel(0, 4000)
                page.wait_for_timeout(700)
            except Exception:
                break

    def _do_sniff(self, browser, url, click):
        ctx = self._new_context(browser)
        responses, requests_seen = [], []
        try:
            page = ctx.new_page()
            page.on("response", lambda r: responses.append(r) if len(responses) < 400 else None)
            page.on("request", lambda r: requests_seen.append(r.url) if len(requests_seen) < 800 else None)
            status = None
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=30000)
                status = resp.status if resp else None
            except Exception as e:
                return {"url": url, "error": str(e)[:200], "final_url": url, "net": [], "requests": [], "anchors": [], "html": ""}
            self._settle(page)
            self._scroll(page, 2)
            clicked = None
            if click:
                try:
                    clicked = page.evaluate("""(re) => {
                        const rx = new RegExp(re, 'i');
                        const els = [...document.querySelectorAll('a,button,[role=button]')];
                        const el = els.find(e => rx.test((e.innerText || e.getAttribute('aria-label') || '').trim()) && (e.offsetParent !== null));
                        if (!el) return null;
                        const href = el.tagName === 'A' ? el.href : null;
                        if (href && !/^javascript:|#$/.test(href) && new URL(href).host !== location.host) return {href};
                        el.click(); return {clicked: (el.innerText || '').trim().slice(0, 60), href};
                    }""", CLICK_WORDS.pattern)
                    if clicked and clicked.get("href") and not clicked.get("clicked"):
                        page.goto(clicked["href"], wait_until="domcontentloaded", timeout=30000)
                    if clicked:
                        self._settle(page)
                        self._scroll(page, 2)
                except Exception:
                    pass
            frames = [f.url for f in page.frames if f.url and f.url != "about:blank"]
            anchors = []
            for fr in page.frames:
                try:
                    anchors += _eval_capped(fr, DOM_JS, default=[]) or []
                except Exception:
                    pass
            try:
                html = (_eval_capped(page, '() => document.documentElement.outerHTML', default='') or '')[:2_000_000]
            except Exception:
                html = ""
            return {"url": url, "final_url": page.url, "status": status, "clicked": clicked, "frames": frames,
                    "net": self._collect(page, responses), "requests": requests_seen, "anchors": anchors, "html": html}
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    def _do_dom(self, browser, url, max_more):
        ctx = self._new_context(browser)
        try:
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            self._settle(page)
            seen = {}
            for _ in range(max_more + 1):
                self._scroll(page, 3)
                for fr in page.frames:
                    try:
                        for a in (_eval_capped(fr, DOM_JS, default=[]) or []):
                            seen.setdefault(a["href"], a)
                    except Exception:
                        pass
                try:
                    more = page.evaluate("""(re) => {
                        const rx = new RegExp(re, 'i');
                        const el = [...document.querySelectorAll('button,a,[role=button]')].find(e => rx.test((e.innerText||'').trim()) && e.offsetParent !== null && !e.disabled);
                        if (!el) return false; el.click(); return true; }""", MORE_WORDS.pattern)
                except Exception:
                    more = False
                if not more:
                    break
                self._settle(page, 8000)
            return {"final_url": page.url, "anchors": list(seen.values())}
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def _safe(fn):
    try:
        fn()
    except Exception:
        pass


def _eval_capped(target, js, arg=None, ms=8000, default=None):
    """Run JS in a page/frame but give up after `ms` (a busy page can't block us)."""
    wrapped = ("async (a) => await Promise.race([(" + js + ")(a), new Promise(r => setTimeout(() => r(%s), %d))])"
               % (json.dumps(default), ms))
    try:
        return target.evaluate(wrapped, arg)
    except Exception:
        return default


_BRIDGE = None
_LOCK = threading.Lock()


def _kill_driver(pw):
    """Terminate a Playwright Node driver that is still running (its worker was stuck on a bad site)."""
    try:
        proc = pw._impl_obj._connection._transport._proc
    except Exception:
        return
    try:
        if proc.returncode is None:
            proc.kill()
    except Exception:
        pass


def get_bridge(workers=2):
    """One shared browser pool per run, started on first use."""
    global _BRIDGE
    with _LOCK:
        if _BRIDGE is None:
            _BRIDGE = BrowserBridge(workers=workers)
        return _BRIDGE


def shutdown(wait=10):
    global _BRIDGE
    if _BRIDGE:
        try:
            _BRIDGE.close(wait=wait)
        except Exception:
            pass
        _BRIDGE = None

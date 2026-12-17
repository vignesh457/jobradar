# Job Radar

Checks the careers sites of your ~510 target companies every hour and shows new India software jobs on one
dashboard, ranked by how well they fit your resume. It reads the same job lists the companies' own careers pages
load, so a job shows up here as soon as it's posted.

## What's new in v2.6 (Dec 17): 91 more Hyderabad companies + hackathons and hiring challenges

**More companies.** 91 Hyderabad companies that weren't on the list yet (65 GCCs, 9 product companies,
9 startups, 8 IT services firms). Each has `group:` set (GCC / product company / startup / IT services).
- 10 were checked by hand and already have a working source (`manual: true`): Zenoti, Cohere Health, Nasuni,
  Astera Labs, Model N, Sonatype, Gainsight, Fidelity, Northern Trust, Vanguard.
- 28 have a likely careers system under `try:` (mostly Workday). Discovery tests those first and keeps one only
  if it lists India jobs.
- The other 53 have a careers page and domain; discovery finds their source.
Discovery runs on GitHub by itself when `config/companies.yaml` is pushed, so no extra step is needed.

**Hackathons & challenges tab.** `scripts/fetch_events.py` collects open events every 3 hours into
`docs/data/events.json`:
- Unstop: hackathons and hiring challenges (non-tech case competitions are left out)
- HackerEarth, Devfolio, Hack2skill, Devpost (online only, or in India)
- CodeChef, Codeforces, LeetCode coding contests (good practice for online coding rounds)

The dashboard tab can show hiring challenges, hackathons and contests. Filters: online / Hyderabad,
"open to graduates / freshers" (on by default, so student-only events are hidden), and "companies you track".
Hiring challenges and events that offer interviews (PPI / PPO) come first; events from companies on your list are
starred and sorted to the top. Closed events drop off by themselves.
To refresh by hand: `python scripts/fetch_events.py --force`.

## What's new in v2.5 (Dec 17): fixes from the first health report

The first week of health data (120 runs) flagged 96 of 330 companies. What was wrong, and what changed:

- **Stuck in the slow browser.** One refused request used to send a company to the browser *for good*. 48 Workday
  companies were stuck there; the big ones (Cisco, Barclays, GE Vernova, Hitachi) ran out of time every run. Now a
  refusal means "browser for 24 hours", then a plain request is tried again. `429 Too Many Requests` is answered by
  waiting a few seconds instead of switching to the browser.
- **"Failed to fetch" in the browser** (DBS, eBay, Palo Alto, Arctic Wolf, Clario): the browser opened the company's
  own site and then called the Workday API on another site, which refuses cross-site calls. It now opens the API's site.
- **Moved careers sites**, fixed by hand after checking each one live: Flipkart (TurboHire, new connector), Myntra
  (spire2grow, new connector), Persistent and Livspace (Zwayam), Verizon (its own API), ThoughtSpot (Rippling),
  Autodesk (Eightfold), American Express (new Oracle site), Providence India (careers.providence.in), Acko (Kula),
  Omnissa (Workday), Moneyview, Tanla, NxtWave, GlobalLogic (browser), Teachmint (locations).
- **Clearer health report.** "Lists jobs but never a match" is now split into *no India jobs* (often a wrong job board)
  and *India jobs, none for your roles* (usually fine), each with example titles. Companies checked by hand that simply
  have nothing for you are marked `quiet: <reason>` in `companies.yaml` and no longer flagged (errors still are).
- Highspot (merged into Seismic) and Cleartrip (posts on Flipkart's page) are no longer tracked; `skip_discovery: true`
  stops the weekly discovery from guessing a source for them.
- Bot-protected sites that can't be read automatically even in a normal browser are noted in `companies.yaml`:
  EPAM (Cloudflare check), MathWorks (Access Denied), Teradata (its own search errors out).

## What's new in v2.4: source health (is the tool working?)

Every fetch run now records how each company's source performs (`docs/data/health.json`). After a few days it
flags companies whose fetching is probably broken:

| Health | Meaning |
|---|---|
| ✖ Failing | errors on the last 3+ runs in a row |
| ⚠ Never any job | every run worked, but the source has never returned a single job (3+ days) |
| ⚠ Went silent | it used to list jobs, and has listed 0 for 3+ days |
| • Lists, never matches | lists jobs, but none matched your filters in 7+ days (maybe a location or role problem) |
| … Watching | 0 jobs so far, tracked for less than 3 days |
| ✓ Healthy | listing jobs normally |

Where to see it:
- **End of every fetch run:** a line like `Health: 6 companies need a look`.
- **Dashboard → Companies tab:** a *Health* column, the filter *⚠ Needs a look*, and **📋 Copy health report**,
  which copies a ready-to-paste report (with each company's current source) to send to Claude.
- **Command line:** `python scripts\health_report.py` writes `docs\data\health_report.md` with the same report.
  Use `--days 5` to wait longer before flagging.

When a company's source is changed (for example after Claude fixes it), its health history starts fresh.
The scheduled GitHub run saves `health.json` with the rest of `docs/data`, so health builds up over days.

## What's new in v2.3 (Dec 6, evening)

- **No more "EPIPE: broken pipe" crash at the end of a run.** Browser windows and their Node drivers are now
  closed properly before the program exits, and the per-request image blocker that caused the noise is gone.
- **"Posted within" filter works on a fresh install.** It uses the company's posting date when there is one,
  and otherwise when the tracker first found the job. Before, every job from the first run was excluded.
- **🎓 Entry level / fresher filter** (toolbar). Shows internships and fresher roles: intern, graduate, trainee,
  junior, SDE I / Engineer I, campus or new-grad titles, jobs asking for 0–1 years, and "freshers can apply".
  Internships are hidden from the normal view and appear only here.
- **Better matching.** Embedded/firmware/automotive and non-software analyst roles (supply chain, procurement,
  business analyst…) are no longer matched. Skill tags no longer fire on look-alike words: "process node" is not
  Node.js, "express interest" is not Express, and "spring" is not Spring Boot. Jobs saved by older versions are
  re-checked once with the new rules.
- **Companies that showed 0 jobs or errors, fixed one by one in the browser:**
  - ServiceNow (now read from its own careers site), IBM (3,000+ India jobs via IBM's search API), SAP (new jobs
    site), Visa (moved to Workday), Walmart Global Tech India (`wd504`), Expedia (`wd108`), AMD (Jibe),
    American Express (Oracle), Infor (Pinpoint), Optum (India facet; pages went from 9 MB to 70 KB),
    HCLTech (SuccessFactors' newer job app, newest 300 each run), OpenText (country code "IND"), Sapiens (HiBob),
    Moody's (TalentBrew), Cognizant (reads all 164 pages), Nutanix, ADP India (its India location page),
    GlobalLogic, McKinsey, and Planview / PowerSchool / RealPage (iCIMS, through the browser).
  - Big Greenhouse boards (DoorDash, Coupang, Agoda, Databricks) were over the 6 MB response cap and got cut off.
    They now load in full, or fall back to a list plus per-job details.
  - TalentBrew sites whose links start with a language code (Ford, Alter Domus) now read correctly.
- **No flood of "NEW" after a fix.** The first time a company is read with a new or changed source, its jobs
  are marked "already open". Only jobs that appear after that are flagged NEW (and sent to Telegram).
  So you can keep your old `docs/data` folder when you upgrade. On the first v2.3 run nothing is flagged NEW,
  because older status files don't carry this information yet.
- **New source types:** `jibe`, `ibm`, `pinpoint`, `hibob`, `sf_jobs` (plus `darwinbox` and `zwayam` from v2.2).
  Discovery recognises Pinpoint, HiBob and Jibe sites on its own.
- **Still manual:** MathWorks (blocks automated browsers), EPAM (Cloudflare check), Indeed (bot check),
  Flipkart / Cleartrip / Navi (TurboHire was down for maintenance on Dec 6), and the Eternal group (Zomato, Blinkit,
  District: referral-only hiring).

## What's new in v2.2 (Dec 6)

- **302 of 419 companies now have a working source (169 of the 188 with a Hyderabad office).** New this round:
  - **Darwinbox support** (new): one feed per company, with experience ranges. Covers Delhivery, Porter, udaan, Ather,
    Treebo, Locus, MoEngage, Upstox, Times Internet, Capillary, LeadSquared, bigbasket, Pixxel, Pine Labs, Licious, MPL,
    Ninjacart, Mamaearth, Curefit, Zepto, HDFC securities, Rapido and Darwinbox itself. Discovery now recognises
    Darwinbox links and also tries `{name}.darwinbox.in` as a name guess.
  - **Zwayam support** (new): Coforge, 155 jobs worldwide with experience ranges.
  - Found in the browser: MakeMyTrip (its own job feed), Samsung R&D (Workday), eBay, Zebra, Siemens (India search),
    TEKsystems, Accolite (now Bounteous) and Omnissa.
  - **Zomato, Blinkit and District (Eternal) hire only through employee referrals**: there is no public job list to
    track. The Companies tab shows a note for these and for other companies that need a manual check
    (Indeed shows a bot check; Kotak, Info Edge, O.C. Tanner and PW careers pages are gone or moved).
  - 49 good finds from your own discovery run. Junk ones were dropped: JobTwine test data, Country Delight page parts,
    Pine (a US real-estate firm), the NTT data-centre subsidiary, Rakuten Rewards US and Springworks' third-party job board.
  - A bulk check of Greenhouse / Lever / Ashby / SmartRecruiters found Agoda, Coupang, Deliveroo, DoorDash,
    DigitalOcean, Groww, Harness, New Relic, PubMatic, Roku, Toast, Zuora, Hitachi Solutions, Freshworks, Swiggy,
    Arista, CRED, Meesho, Paytm and more.
  - Careers pages read one by one found AVEVA, DBS, Cubic, Candescent, Centific, Fractal, BrowserStack (Workday), Sapiens,
    HCLTech, Schindler (SuccessFactors), NTT Data (Phenom), NetApp (Eightfold), Alter Domus (TalentBrew), Razorpay,
    ShipBob, Xebia (Greenhouse), PriceLabs (Workable), Cornerstone, MathWorks, TCS, LTIMindtree, Flipkart, Zoho,
    NxtWave and others.
- **Discovery no longer collapses into "TaskTimeout" for everyone.** In v2.1, a company that hung kept its worker forever,
  and every company queued behind it was counted as timed out without ever being checked. Now each company's clock starts when
  it actually starts, a stuck company is set aside without blocking anyone, and waiting for a free browser window is
  no longer treated as a freeze.
- **Checking a source is quick:** it reads the first few pages instead of all 600+ jobs of a big company.
- **Stricter junk filter:** titles must look like real job titles (whole words: "HEADER" no longer counts as "head").
  A company-name guess also has to show at least one India job, or it's ignored.
- **`try:` hints:** a company can list suggested sources in `companies.yaml`. Discovery checks them first and keeps one
  only if it returns India jobs. Used for educated guesses (Samsung, Zebra, UKG, TI, eBay…).
- **Workable** is read through its widget feed (one request for all jobs), because its search API rate-limits.
- **Dashboard:** role chips show ✓ when selected and say "pick any". Click several (e.g. AI / ML + SDE) to see
  them together. The header shows the dashboard version (v2.2), so you can tell whether GitHub Pages has the new one.

**After replacing the folder:** run `python scripts\discover.py --retry`, then `python scripts\fetch_jobs.py`.
Commit and push the `docs` folder too, or the GitHub Pages dashboard stays on the old version.

## What's new in v2.1 (Dec 6)

- **About 150 companies researched and verified by hand** before any script runs, with Hyderabad GCCs first (100 of the
  188 companies with a Hyderabad office). These include Workday tenants (Unisys, Barclays, Bank of America, Lloyds Technology Centre,
  BMS, Hitachi, Sprinklr, Blue Yonder, Postman, Genpact, NCR Voyix, F5, ThoughtSpot…), Oracle (Chubb, Honeywell, Pearson),
  Avature (EA, Deloitte USI, IBM, Infor), Greenhouse/Ashby/Lever (Fanatics, Tide, Zscaler, Commvault, Ivanti, Arcesium,
  Kore.ai, UiPath, Apollo.io, Highspot), SmartRecruiters (Wise), Eightfold (Ericsson), TalentBrew (Optum),
  SuccessFactors sites (Capgemini, American Airlines), and HTML job lists (Cognizant, ADP, Progress/Jobvite,
  Publicis Sapient, iCIMS sites). These are marked `manual: true`, so discovery never changes them.
- **The browser can't freeze the run any more.** Pop-ups are dismissed automatically, every page script has a time
  limit, and if a browser window locks up on a bad site, a fresh one takes over. If the browser keeps freezing, it's switched off for the rest of
  the run instead of making every remaining company time out.
- **No more junk sources.** The network sniffer now rejects lists that aren't jobs (product categories, emoji
  lists, department names, feature flags, CDN files). A learned source is saved only if most of its titles look like job titles.
- **One bad site can't stop a company's discovery** (the "'website' does not appear to be an IPv4" crash is fixed).
- Web search (DuckDuckGo/Bing) answers scripts with bot checks, so after a few empty answers it's skipped automatically.

**If you ran v2 before:** replace your `config/companies.yaml` with the new one. Your old one contains junk sources
from the first run.

## What's new in v2

- **No more hanging.** Every request has a hard time and size limit, each company has a time budget, Ctrl+C always
  works (press it twice to quit instantly), and progress is saved as it goes. Run discovery again and it continues
  where it stopped.
- **Finds far more companies.** For each company, discovery tries these in order, cheapest first, and saves the first one that works:
  1. Look for a known careers system on the guessed careers pages.
  2. Do a **web search** for the real careers page.
  3. Try the company name on the public job boards.
  4. Open the careers page in a **real headless browser** and record its network traffic, the same way DevTools →
     Network does. From that it picks the job API the page itself calls (fields and paging) and replays it every run. If there's
     no API, it reads the job links off the rendered page.

  Sites that block scripts (Microsoft, for example) are read from inside the browser automatically.
- **Wider roles:** any SDE / backend / full-stack / frontend / AI-ML / FDE & solutions / mobile / platform / data engineering
  title is kept. The dashboard filters by role.
- **Flexible experience:** pick "experience asked: up to 1+ … 5+ yrs, or any". "3+ years" counts as 3, and jobs that
  don't mention experience are kept unless you untick "+ not stated". When a job lists several requirements, the
  smallest one is used, and "preferred / nice to have" requirements are ignored.
- **Fit score (0–100)** for every job: role family, how many of your skills it mentions, experience asked, and seniority.
- **Dashboard:** filter by city, "found in the last 3h/24h/7d", Saved ☆ / Applied ✓ lists, hide a job (Shift+click
  hides a whole company), CSV export, and auto-refresh with a "new jobs" toast while the page is open.

## Setup (one time, about 15 minutes)

1. **Create the repository.** github.com → **New repository** → `job-radar` → **Public** → Create.
   Public keeps GitHub Pages and Actions free; the files contain no personal data.
2. **Upload the files.** Unzip, open the repo page → **uploading an existing file** → drag in *everything inside*
   the `job-radar` folder, including `.github` → **Commit changes**. Check that `.github/workflows/update-jobs.yml` is in the repo.
3. **Settings → Actions → General → Workflow permissions → Read and write permissions** → Save.
4. **Settings → Pages** → Deploy from a branch → `main` / `/docs` → Save.
5. **Actions → Discover career sites → Run workflow** (mode `retry`). The first run takes 1–2 hours, because it
   opens hundreds of careers sites. After that, **Update jobs** runs every hour by itself (see the next section).
6. Dashboard: `https://<your-username>.github.io/job-radar/`
7. **Set up the hourly timer** (next section). GitHub's own timer often skips runs on new repos.

## Hourly timer (cron-job.org)

GitHub's built-in schedule is best effort: on new repos it often skips runs for hours. So an outside timer presses
**Run workflow** every hour, and GitHub's own schedule stays as a backup.

1. **GitHub key:** profile photo → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** →
   Generate new token. Name `jobradar-timer`, longest expiry, *Only select repositories* → this repo,
   Permissions → **Actions: Read and write**. Copy the token.
2. **cron-job.org** → Create cronjob:
   - URL: `https://api.github.com/repos/<your-username>/<repo>/actions/workflows/update-jobs.yml/dispatches`
   - Schedule: Custom → minute **23**, hours **6 to 22**, every day, time zone Asia/Kolkata (6:23 AM to 10:23 PM)
   - Advanced → Request method **POST**, headers
     `Accept: application/vnd.github+json`, `Authorization: Bearer <token>`,
     `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`
   - Request body: `{"ref":"main","inputs":{"timer":"true"}}`
   - **Test run** should return 204.

**Nothing runs at night** (11 PM to 6 AM IST). Jobs posted overnight are picked up by the first morning run.

**No double runs:** every automatic run (the outside timer, or GitHub's backup at :53 IST, 6:53 AM to 10:53 PM) first checks when the jobs
were last updated, and skips itself in a few seconds if that was under 45 minutes ago. Skipped runs show the
`update` job as skipped, with the reason in the run summary. So the careers sites get at most about one visit an
hour, whichever timer fires. Clicking **Run workflow** yourself (box unticked) always runs. Two runs never overlap
either: a run that starts while another is going waits for it to finish first.

Already set up v1? Upload the new files over the old ones (keep your `config/companies.yaml` if you edited it,
**but take the new one** if you didn't, since it has live-verified sources), then run **Discover career sites** with mode `retry`.

## Running on your own computer (Windows)

```powershell
cd job-radar
pip install -r requirements.txt
python -m playwright install chromium        # the headless browser (one time, ~150 MB)

python scripts\discover.py                   # find careers systems (Ctrl+C anytime; rerun continues)
python scripts\fetch_jobs.py                 # fetch jobs
python -m http.server -d docs 8000           # dashboard at http://localhost:8000
```

Useful options:

| Command | What it does |
|---|---|
| `discover.py --only "Flipkart,Swiggy"` | just these companies |
| `discover.py --retry` | also retry companies marked "not found" earlier |
| `discover.py --workers 4 --browser-workers 1` | gentler on a low-memory laptop |
| `discover.py --no-browser` | skip the browser step (fast, finds less) |
| `discover.py --budget 90` | max seconds spent per company (default 150) |
| `fetch_jobs.py --only "NVIDIA,Uber"` | test a few companies |
| `python -m pytest tests -q` | run the tests (includes a real browser test against a local mock site) |

Memory: each browser worker uses about 300–500 MB. The defaults (8 workers, 2 browser workers) are fine on 8 GB of RAM.

## Phone alerts (optional)

1. Telegram → **@BotFather** → `/newbot` → copy the token.
2. Send your bot any message, then ask **@userinfobot** for your chat id.
3. Repo **Settings → Secrets and variables → Actions**: add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

New matching jobs (not senior, ≤ 3 yrs or experience not stated) are sent in fit-score order.

## Files

| File | What it is |
|---|---|
| `config/companies.yaml` | your companies; `source` = where jobs are read from, `status`/`checked` = discovery progress |
| `config/profile.yaml` | which titles count, what's "senior", and your skills. Edit freely |
| `scripts/discover.py` | finds each company's source (search, careers systems, browser network sniffing) |
| `scripts/fetch_jobs.py` | fetches, filters, scores, and writes `docs/data/jobs.json` + `status.json` |
| `scripts/fetch_events.py` | hackathons, hiring challenges and coding contests → `docs/data/events.json` |
| `scripts/browser.py`, `scripts/sniff.py` | the headless browser and the network-traffic analysis |
| `scripts/connectors/` | Workday, Greenhouse, Lever, Ashby, SmartRecruiters, Eightfold, Oracle, SuccessFactors, Phenom, TalentBrew, Amazon, Google, Apple, Uber, Infosys, plus the learned `api` / `dom` sources |
| `docs/index.html` | the dashboard |

## Fixing a company by hand

If the Companies tab lists a company under "Check manually" or "Error", open its careers page and look at
DevTools → Network for the request that returns the jobs. Or just tell Claude the company name. A source you
set yourself, with `manual: true`, is never changed by discovery:

```yaml
- name: Acme
  domain: acme.com
  source: {type: workday, host: acme.wd3.myworkdayjobs.com, tenant: acme, site: AcmeCareers, manual: true}
```

Other source types: `{type: greenhouse, token: x}`, `{type: lever, slug: x}`, `{type: ashby, name: x}`,
`{type: smartrecruiters, id: X}`, `{type: dom, url: "https://…careers page…", assume_india: true}`
(reads the job links with the browser), and `browser: true` on any source to always fetch it through the browser.

Checked live in Dec 2026: Workday (NVIDIA), Microsoft (Eightfold, browser-only), Google, Apple, Uber (new jobs.uber.com
API), Amazon, Meta and Goldman Sachs (job links), Infosys (hot-jobs API), and TalentBrew sites (Synopsys).
Flipkart's careers site (TurboHire) was down for maintenance at the time; discovery will pick it up when it's back.

# Job Hunt Auto-Apply (Discord edition)

Every day at 7:00 AM IST: **fetch listings (last 5 days) → Claude scores each against your resume → Discord ping → you review → apply pack on Discord.**
Companies you list in an xlsx are also checked every 6 hours.

```
Cloud Scheduler 7am ─► Cloud Run Job (python -m app.pipeline)
                          ├─ Adzuna + Remotive + your xlsx companies (careers pages found automatically,
                          │   headless browser for JavaScript pages)
                          ├─ dedupe against Postgres, score new ones with claude-haiku-5-5
                          └─ Discord: "5 matches" + one embed per job
You ─► tap the review link ─► draft cover letter (claude-sonnet-5-5) ─► edit ─► Approve
                          └─ Discord: cover letter + apply link, ready on your phone
```

## What "apply" means (read this)
There is no email step. After you approve, the app posts the **cover letter and apply link to Discord** and you
submit on the company's page yourself, then tap "I applied" so it's tracked.
It does **not** log in to LinkedIn/Naukri/Indeed and fill forms: that breaks their terms and gets accounts banned,
and company application forms need CAPTCHAs and per-site logic. (A Playwright form-filler for Greenhouse/Lever is possible later.)

## Target companies from xlsx: a link is optional
One row per company. Only the name is required:

| Company | Careers URL | Website | Keywords |
|---|---|---|---|
| Acme | https://boards.greenhouse.io/acme | | ios, swift |
| Some Startup | https://somestartup.com/careers | | |
| Probe Corp | | | |
| Webonly Ltd | | https://webonly.com | python, backend |

**If you give a careers link**, it is read like this:
1. Greenhouse / Lever / Ashby / Workable link → their public JSON API (most reliable, full job text, real dates).
2. Any other page → the scraper looks for an embedded ATS link, then schema.org job data, then Claude Haiku picks which links are individual jobs and each job page is read.
3. If a plain fetch finds no jobs (JavaScript-built pages), the page is opened in **headless Chromium (Playwright)**, which scrolls and presses "Load more", and the same steps run on the rendered page. Job pages with very little text are re-read with the browser too.

**If you give no link**, the app finds the careers page itself, cheapest method first:
1. **ATS probe**: guesses the company's id on Greenhouse/Lever/Ashby/Workable from its name (`probecorp`, `probe-corp`, ...) and asks their APIs. Names are verified where the API returns one.
2. **Website**: if you gave a Website, tries `/careers`, `/jobs`, `careers.<site>`, `jobs.<site>`.
3. **Web search**: Claude searches for the careers page (needs web search enabled for your organisation in the Anthropic Console; costs a little).

Whatever is found is saved, so later runs go straight to fetching jobs. A company that cannot be found is retried once a week, not every run.
**Check the "Found via" column on the Target companies page**: a guess can pick the wrong company with a similar name. Put the correct link in the xlsx and re-import to override it.

Notes:
- Scraped pages have no post date, so "first time we saw it" counts as new. Your first run scores every open matching role once (capped by `MAX_SCORE_PER_RUN`); after that only new roles appear.
- Import: Target companies page (upload) or `python -m app.import_companies file.xlsx`. After importing, run `gcloud run jobs execute jobhunt-companies --region asia-south1 --wait` to find/fetch right away instead of waiting for the next scheduled run.
- Debug one page locally: `python -m app.browser https://company.com/careers`.
- Headless Chromium makes the image bigger and needs memory, so the jobs deploy with 2 GiB.

## Set it up, step by step

**1. Get the keys you need**
- Anthropic API key (console.anthropic.com)
- Adzuna free key (developer.adzuna.com)
- A free hosted Postgres (Neon or Supabase). Cloud Run loses local files, so the DB must be hosted.
- Discord webhook: in your server, *Server Settings → Integrations → Webhooks → New Webhook → Copy Webhook URL*. Make a private server just for this.

**2. Fill in `.env`**: `cp .env.example .env`, then fill every value.

**3. Edit `data/`**
- `resume.md` is already filled from your resume (the LLM reads it).
- `profile.json`: change `queries`, `locations`, `title_keywords`, `exclude_title_keywords` to steer the search.

**4. Try it locally first**
```bash
pip install -r requirements.txt
set -a; source .env; set +a
python -m app.pipeline                 # fetch + score + Discord ping
uvicorn app.web:app --reload           # review UI at http://localhost:8000
```

**5. Deploy** (needs `gcloud` logged in)
```bash
PROJECT_ID=your-gcp-project ./deploy.sh
```
Builds the Docker image, stores `.env` in Secret Manager, deploys the review service and two Cloud Run jobs, and creates two Cloud Scheduler triggers (7:00 AM IST daily; every 6 hours for target companies).

**6. Import your companies and test**
Open the review URL the script prints → *Target companies* → upload your xlsx, then:
```bash
gcloud run jobs execute jobhunt-daily --region asia-south1 --wait
```

## Tuning
| Setting | Default | Effect |
|---|---|---|
| `MIN_SCORE` | 70 | Matches below this are skipped silently |
| `LOOKBACK_DAYS` | 5 | Listing age window |
| `MAX_SCORE_PER_RUN` | 80 | Cost cap on LLM scoring per run |
| `MATCH_MODEL` / `WRITER_MODEL` | haiku / sonnet | Cheap scorer, better writer |

Adzuna only returns a description snippet, so those scores are rougher than for company-board jobs.
The review page is protected by a password but is publicly reachable; use a long `REVIEW_PASSWORD`.

## Source diagnostics

The app loads the project `.env` before reading settings (existing environment values take priority).
Run the offline regression checks with `python -m unittest discover -s tests -v`.
To check feeds without scoring jobs, changing the database, or posting to Discord:

```bash
python - <<'PYTHON'
import logging
from app import config, sources
logging.basicConfig(level=logging.INFO)
names = {s.__name__ for s in sources.SOURCES if s.__name__ != "company_boards"}
jobs = sources.fetch_all(config.PROFILE, only=names)
print(f"{len(jobs)} recent listings after filters")
PYTHON
```

Posting dates are normalized to UTC for filtering and storage. Invalid dates are logged and skipped.
A failed job feed is logged while the other sources continue.

## Gemini free-tier pacing

Google enforces project-level requests/minute, input tokens/minute, and requests/day.
Check your model's active limits in AI Studio; these defaults are conservative settings,
not a claim about your project's allowance:

```dotenv
GEMINI_REQUEST_GAP_SECONDS=15
GEMINI_MAX_ATTEMPTS=4
GEMINI_RETRY_BASE_SECONDS=30
GEMINI_RETRY_MAX_SECONDS=120
GEMINI_MAX_SERVER_WAIT_SECONDS=300
```

All generation requests (scoring, cover letters, and discovery) share a lock and minimum
start-to-start gap within one process. Retry gaps are 30, 60, and 120 seconds plus 0–5
seconds of jitter, or longer when Google supplies Retry-After/RetryInfo. Server delays
over 300 seconds defer work instead of retrying early. Explicit daily quota errors stop
immediately; daily quotas reset at midnight Pacific time. Pending jobs remain queued.
Full JDs are preserved. Spacing does not guarantee compliance with token/day quotas;
increase the gap for large JDs and adjust MAX_SCORE_PER_RUN to your daily allowance.
Separate web workers and pipeline processes do not share this in-memory limiter; avoid
overlapping them against the same project quota.

References: https://ai.google.dev/gemini-api/docs/rate-limits and
https://ai.google.dev/gemini-api/docs/troubleshooting

Gemini now defaults to `gemini-3.1-flash-lite`, tested against a full saved resume/JD.
Generation uses standard HTTPS JSON requests. The per-request timeout defaults to
120 seconds; set `GEMINI_REQUEST_TIMEOUT_SECONDS` to override it. Rate-limit gaps
and quota-aware retries still apply. Restart running processes after changing settings.

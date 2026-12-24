# Electricity Prices

Tracks current and historical residential electricity **generation** offers
from Pennsylvania's shopping site, [PA Power Switch](https://www.papowerswitch.com),
and publishes them as a phone-friendly page on GitHub Pages. Same approach as
the sibling [heating-oil-prices](https://github.com/RMGallagher/heating-oil-prices) repo.

## Plan (settled 2026-12-10)

**Purpose:** answer "what is the cheapest qualifying offer in PPL territory
now, and how has it moved against the Price to Compare?" Renewable energy
is a secondary marker, not a separate goal.

**Scope:** PPL Electric Utilities, standard residential (RS - Regular
Residential Service) only. May expand to other utilities later.

**Offers counted:** exactly what PA Power Switch returns with four
checkboxes ticked: fixed price, no cancellation fee, no enrollment fee,
no monthly fee. Nothing is excluded based on offer description text or
other flags (introductory price, new-customer, discount). Only offers
with a term of 0 months are dropped by the scraper.

**Benchmark:** PPL's Price to Compare (the default-service generation rate),
shown on the same results page.

**Data source (checked 2026-12-10):** one GET of
`/shop-for-rates-results/?serviceType=residential&zipcode=<zip>&distributor=1186`
`&ratePreferences[]=fixed&offerPreferences[]=no_cancellation`
`&offerPreferences[]=no_enrollment&offerPreferences[]=no_monthly`
returns plain HTML. Each offer is a `div.supplier-card` whose `data-*`
attributes hold supplier, perkwh, ratestructure, termlength, cancelfee,
monthlyfee, enrollment, renewable, introprice, newcustoffer, url. The
Price to Compare is in the page header. (`distributor=1181` is Met-Ed; a zip
can fall in more than one utility, so the distributor is always passed.)

**Page** (same features as heating-oil-prices unless noted):
- Main chart: one line per term group: 1-3, 4-6, 7-12, 13+ months
  (changed 2026-12-10 from <=6, 7-12, 13-24, 25+). Every offer in the
  table falls in a group.
  each the cheapest qualifying offer that day. A bucket with no offers on
  a day shows a gap. Hover shows the supplier and term behind the point.
- Price to Compare on its own shorter chart below.
- Daily (default), `#weekly` and `#monthly` views, as on the oil site.
- Table of every qualifying offer from the latest scrape, cheapest first:
  supplier, cents/kWh, term (months), renewable %, link to the offer.
  A "100% renewable only" checkbox filters it.
- Prices in cents per kWh only, with a note that this is the supply
  (generation) part of the bill; PPL's delivery charges are the same
  whichever supplier you choose.
- "Last updated" banner. Unlike the oil site it reads
  `data/status.json` (`last_success`), not the GitHub API, because the
  scraper rewrites that file on every run.

**Collection:** scrape every 6 hours, started by a cron-job.org job, with
GitHub's own schedule as a backup (as in the oil repo).

**Data stored:** a CSV in the repo. A scrape appends the full list of
qualifying offers with a timestamp, only when the list differs from the
last one stored. Rows carry utility and rate-class columns (now always
PPL / residential) so other utilities can be added without a format
change. The page computes daily minimums per term bucket.

**Backfill:** load PPL's past Price to Compare values from PA Power
Switch's "See Past Prices" (`/umbraco/api/shopapi/ZipSearch`). That API
labels periods by start date up to 2020-12-01 and by end date from
2021-11-30 on, so only the end-dated run is used (history starts
2021-12-01). Supplier offers start on the first scrape day (no history
is published).

## Price-drop alerts (plan settled 2026-12-17; live since 2026-12-19)

**What:** email a few hand-picked people when the cheapest qualifying
offer in any term group (1-3, 4-6, 7-12, 13+ months) drops by their
chosen amount below the price they were last alerted about.

**Rule (per subscriber, per group):**
- Reference = the price of their last alert (or their starting price).
- Alert when the group's current cheapest price <= reference - drop.
- After the email is sent, reference = the price just alerted for.
  The reference never moves up; a group with no offers is skipped.
- Offers counted: the same four-checkbox set as the page (latest
  snapshot in `data/offers.csv`).

**Privacy (repo is public; Actions logs are public too):**
- Addresses live only in the `SUBSCRIBERS` secret. Code never prints,
  logs, commits or renders an address; logs show counts only
  ("2 alerts sent, 0 failed").
- State is keyed by `HMAC-SHA256(ALERT_KEY, lowercased address)`,
  first 16 hex chars, never by the address.

**Secrets** (repo Settings > Secrets and variables > Actions):
- `SUBSCRIBERS`: one line per person, `address drop_cents`, e.g.
  `someone@example.com 0.5`. Blank lines and `#` comments ignored.
- `ALERT_KEY`: random string for the HMAC (e.g. `openssl rand -hex 32`).
  Changing it resets everyone to "new subscriber".
- `ALERT_GMAIL_USER`, `ALERT_GMAIL_APP_PASSWORD`: a separate Gmail
  account made for alerts (2-Step Verification on, then an app password).

**State file:** `data/alerts_state.json`,
`{"<hmac>": {"drop": 0.5, "ref": {"1-3": 0.1129, ...}}}`, prices in
$/kWh like `offers.csv`. Committed with the data update.
- A key not in state = new subscriber: send a welcome email (current
  cheapest per group, their drop amount, "reply to unsubscribe"), then
  store current prices as references.
- A key in state but not in `SUBSCRIBERS` = removed: delete its entry.
- A changed drop amount keeps the references.
- A reference is written only after its email was sent, so a failed
  send is retried on the next run.

**Email** (one per subscriber per run, all dropped groups together):
subject like `PPL electricity: 7-12 mo down to 9.8¢`; per group: term
group, supplier, new price, last alerted price, drop, exact term,
renewable %, offer link; footer links to PA Power Switch and the
tracker page, and "reply to unsubscribe". (`offers.csv` has no plan
name, so the supplier name stands in.) Sent with Python's `smtplib`
over `smtp.gmail.com:465`, no new dependencies.

**Workflow:** in `scrape.yml`, a new step after "Scrape offers" and
before "Commit data" runs `python3 alerts.py` with the four secrets as
env vars; its exit code is recorded like the scraper's. Any failed send
(or bad `SUBSCRIBERS` line, reported by line number only) makes the job
fail at the end, after the data commit, so GitHub emails the owner.
If `SUBSCRIBERS` is empty or unset, the step does nothing.

**Build steps:**
1. `alerts.py`: parse subscribers, HMAC keys, cheapest-per-group from
   the latest snapshot (same group boundaries as `index.html`), rule,
   state read/write, email text. `--dry-run` prints the emails it would
   send with addresses masked (`s***@example.com`) and writes no state.
2. Test locally on a scratch copy with made-up snapshots and a fake
   `SUBSCRIBERS` (new subscriber, drop exactly equal, drop too small,
   two groups at once, removed subscriber, failed send). Never commit
   made-up data.
3. Wire the step into `scrape.yml`; README Operations + Files updated.
4. Owner creates the alerts Gmail + app password and the four secrets;
   first run with only the owner's address, check the welcome email,
   then add the others.

## Operations

**How runs are triggered** (set up after the repo is on GitHub)
- Main: a cron-job.org job (owner's account) POSTs to
  `https://api.github.com/repos/RMGallagher/electricity-prices/actions/workflows/scrape.yml/dispatches`
  every 6 hours, body `{"ref":"main"}`, headers
  `Accept: application/vnd.github+json`, `Content-Type: application/json`,
  `Authorization: Bearer <token>`. Schedule `7 */6 * * *`
  (America/New_York).
- Token: fine-grained PAT "cron-job.org electricity-prices" (this repo
  only, Actions read/write). **It expires 2027-12-09.** To renew:
  regenerate it on GitHub and paste `Bearer <token>` into the
  cron-job.org job's Authorization header.
- Backup: the workflow's own GitHub cron (`23 */6 * * *`), best-effort.
- Manual: `gh workflow run scrape.yml`.

**Data rules**
- `data/offers.csv` gets a new snapshot (every qualifying offer, one
  shared `scraped_at`) only when the list differs from the last one.
- `data/ptc.csv` is merged from the site's API each run; rows the API
  stops returning are kept.
- `data/status.json` changes every run, so every run commits.
  It counts failed *days*; 3 in a row makes the run fail (GitHub emails
  the owner).
- `data/alerts_state.json` holds each alert subscriber's reference
  prices, keyed by HMAC (no addresses); `alerts.py` updates it each run.
- `pages.yml` redeploys after a scrape that committed, or on any push.

**Alert subscribers** (see "Price-drop alerts" above)
- Add, remove or change someone: edit the whole `SUBSCRIBERS` secret
  (it can't be read back, so keep your own copy of the list off this
  repo). The next run sends a welcome email to anyone new.
- Test without sending: `SUBSCRIBERS="you@example.com 0.5" python3
  alerts.py --dry-run` (addresses masked, nothing written).
- A failed email or bad line fails the run (GitHub emails the owner);
  the log names only the line number or error type.
- The Gmail app password stops working if the alerts account's password
  is changed or 2-Step Verification is turned off; make a new one and
  update `ALERT_GMAIL_APP_PASSWORD`.

**Files**
- `scrape.py` (`--dry-run`, `--parse FILE`), `alerts.py` (`--dry-run`),
  `index.html` (whole site, no build step), `data/offers.csv`,
  `data/ptc.csv`, `data/status.json`, `data/alerts_state.json`,
  `.github/workflows/scrape.yml`, `.github/workflows/pages.yml`.
- `tools/test_alerts.py`: tests for `alerts.py` with made-up offers and
  a fake sender, written to a scratch dir at runtime
  (`python3 tools/test_alerts.py . <scratch-dir>`; never commit its data).

## Status

- [x] Plan settled
- [x] Scraper (`scrape.py`; see its docstring)
- [x] Page (`index.html`)
- [x] Workflows (scrape + Pages), on GitHub; site live on Pages
- [x] cron-job.org trigger (every 6 h)
- [x] Price-drop alerts planned (2026-12-17)
- [x] Price-drop alerts built (`alerts.py`, workflow step)
- [x] Alerts Gmail account + the four secrets; owner's welcome email
      received 2026-12-19

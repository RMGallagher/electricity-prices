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
- `pages.yml` redeploys after a scrape that committed, or on any push.

**Files**
- `scrape.py` (`--dry-run`, `--parse FILE`), `index.html` (whole site, no
  build step), `data/offers.csv`, `data/ptc.csv`, `data/status.json`,
  `.github/workflows/scrape.yml`, `.github/workflows/pages.yml`.

## Status

- [x] Plan settled
- [x] Scraper (`scrape.py`; see its docstring)
- [x] Page (`index.html`)
- [x] Workflows (scrape + Pages), on GitHub; site live on Pages
- [x] cron-job.org trigger (every 6 h)

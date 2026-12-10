#!/usr/bin/env python3
"""Scrape PPL residential electricity supplier offers from PA Power Switch.

Writes three files under data/:
  offers.csv   qualifying offers; a new snapshot (all offers, one shared
               scraped_at) is appended only when the list differs from the
               last snapshot stored.
  ptc.csv      PPL's Price to Compare, one row per period start date,
               merged from the site's past-prices API and the current rate.
  status.json  last attempt / success and a failure streak in days.
Exits non-zero when scraping has failed FAIL_LIMIT days in a row, so the
GitHub Actions run fails and emails.

Standard library only.

    python3 scrape.py              # scrape and write data files
    python3 scrape.py --dry-run    # scrape and print, write nothing
    python3 scrape.py --parse FILE # parse a saved results page and print
"""

import csv
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OFFERS_CSV = ROOT / "data" / "offers.csv"
PTC_CSV = ROOT / "data" / "ptc.csv"
STATUS_JSON = ROOT / "data" / "status.json"
OFFER_FIELDS = ["scraped_at", "utility", "rate_class", "supplier", "price",
                "term_months", "renewable_pct", "url"]
PTC_FIELDS = ["start_date", "utility", "rate_class", "price", "source"]
FAIL_LIMIT = 3
TZ = ZoneInfo("America/New_York")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
SITE = "https://www.papowerswitch.com"

# Any zip in PPL territory works; Allentown's is used. A zip can fall in
# more than one utility, so the distributor id is always passed too.
UTILITY = dict(name="PPL", distributor=1186, zip="18101",
               rate_class="RS - Regular Residential Service")

# The owner's rule is exactly these four site checkboxes: fixed price, no
# cancellation, enrollment or monthly fee. Nothing is judged from offer
# text or other flags. The same four are re-checked on every card below.
RESULTS_QUERY = [("serviceType", "residential"),
                 ("ratePreferences[]", "fixed"),
                 ("offerPreferences[]", "no_cancellation"),
                 ("offerPreferences[]", "no_enrollment"),
                 ("offerPreferences[]", "no_monthly")]

# The past-prices API used period START dates up to 2020-12-01, then
# period END dates from 2021-11-30 on. Only the end-dated run is used:
# each value applies from the day after the previous key through its key.
PTC_END_DATED_FROM = "2021-11-30"


class ScrapeError(Exception):
    pass


# ---------------------------------------------------------------- helpers

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="replace")


def results_url(u):
    q = [("zipcode", u["zip"]), ("distributor", u["distributor"])]
    return (f"{SITE}/shop-for-rates-results/?"
            + urllib.parse.urlencode(RESULTS_QUERY + q))


def zip_api_url(u):
    return (f"{SITE}/umbraco/api/shopapi/ZipSearch?"
            + urllib.parse.urlencode({"zipcode": u["zip"],
                                      "serviceType": "residential"}))


def text(fragment):
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))


def to_price(s):
    p = float(s.replace("$", "").strip())
    if not 0.02 <= p <= 0.60:
        raise ScrapeError(f"implausible price {p}")
    return p


# ---------------------------------------------------------------- parsers

def parse_offers(raw, u):
    """Return (qualifying offers, list of (supplier, reason) skipped)."""
    head = re.search(r'id="shop-for-rates"[^>]*', raw)
    if not head or f'data-edcid="{u["distributor"]}"' not in head[0]:
        raise ScrapeError("results page is not for the expected utility")
    if f'data-rs="{u["rate_class"]}"' not in head[0]:
        raise ScrapeError("results page is not for the expected rate class")

    cards = re.split(r'<div class="card supplier-card"', raw)[1:]
    if not cards:
        raise ScrapeError("no offer cards found (page layout changed?)")
    offers, skipped, seen = [], [], set()
    for card in cards:
        tag = card[:card.index(">")]
        a = {k: html.unescape(v)
             for k, v in re.findall(r'data-(\w+)="([^"]*)"', tag)}
        name = a.get("supplier", "?")

        why = None
        if a.get("ratestructure") != "Fixed":
            why = "not fixed"
        elif any(a.get(k) != "No"
                 for k in ("cancelfee", "monthlyfee", "enrollment")):
            why = "has a fee"
        m = re.fullmatch(r"(\d+) Months?", a.get("termlength", ""))
        if not why and (not m or int(m[1]) == 0):
            why = f"unusable term length {a.get('termlength')!r}"
        if why:
            skipped.append((name, why))
            continue

        # the card shows 5 decimals; data-perkwh is rounded to 4
        shown = re.search(r'highlight large">\s*\$(\d+\.\d+)', card)
        price = to_price(shown[1] if shown else a["perkwh"])
        ren = re.fullmatch(r"(\d+)%", a.get("renewable", ""))
        row = dict(utility=u["name"], rate_class=u["rate_class"],
                   supplier=name, price=f"{price:.5f}",
                   term_months=m[1], renewable_pct=ren[1] if ren else "",
                   url=a.get("url", ""))
        key = tuple(row.values())
        if key not in seen:
            seen.add(key)
            offers.append(row)
    if not offers:
        raise ScrapeError("every offer was skipped (filters or layout?)")
    offers.sort(key=lambda r: (float(r["price"]), int(r["term_months"]),
                               r["supplier"], r["url"]))
    return offers, skipped


def parse_ptc(raw, u):
    """Return [(start_date, price)] from the ZipSearch API, oldest first."""
    for edc in json.loads(raw):
        if edc.get("id") != u["distributor"]:
            continue
        for r in edc.get("rates") or []:
            if r.get("rateSchedule") != u["rate_class"]:
                continue
            keys = sorted((p["key"], float(p["value"]))
                          for p in r.get("pastRates") or [])
            keys = [k for k in keys if k[0] >= PTC_END_DATED_FROM]
            periods = []
            for (prev, _), (end, val) in zip(keys, keys[1:]):
                start = date.fromisoformat(prev) + timedelta(days=1)
                periods.append((start.isoformat(), to_price(str(val))))
            if keys:
                start = date.fromisoformat(keys[-1][0]) + timedelta(days=1)
                periods.append((start.isoformat(), to_price(str(r["rate"]))))
            if not periods:
                raise ScrapeError("no Price to Compare data")
            return periods
    raise ScrapeError("utility / rate class not in ZipSearch response")


# ---------------------------------------------------------------- storage

def read_csv(path):
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, fields, rows):
    path.parent.mkdir(exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def append_snapshot(offers, now):
    """Append offers as a new snapshot if they differ from the last one."""
    rows = read_csv(OFFERS_CSV)
    last = {}
    for r in rows:
        if r["utility"] == UTILITY["name"]:
            last.setdefault(r["scraped_at"], []).append(r)
    prev = last[max(last)] if last else []
    strip = lambda rs: sorted(tuple(r[k] for k in OFFER_FIELDS[1:])
                              for r in rs)
    if strip(prev) == strip(offers):
        return False
    rows += [dict(scraped_at=now, **o) for o in offers]
    write_csv(OFFERS_CSV, OFFER_FIELDS, rows)
    return True


def merge_ptc(periods):
    """Add or update PTC periods; keep rows the API no longer returns."""
    rows = {(r["utility"], r["start_date"]): r for r in read_csv(PTC_CSV)}
    changed = False
    for start, price in periods:
        k = (UTILITY["name"], start)
        new = dict(start_date=start, utility=UTILITY["name"],
                   rate_class=UTILITY["rate_class"], price=f"{price:.5f}",
                   source="papowerswitch")
        if rows.get(k) != new:
            rows[k] = new
            changed = True
    if changed:
        write_csv(PTC_CSV, PTC_FIELDS,
                  sorted(rows.values(),
                         key=lambda r: (r["utility"], r["start_date"])))
    return changed


# ---------------------------------------------------------------- main

def scrape():
    offers, skipped = parse_offers(fetch(results_url(UTILITY)), UTILITY)
    periods = parse_ptc(fetch(zip_api_url(UTILITY)), UTILITY)
    return offers, skipped, periods


def show(offers, skipped, periods=()):
    for o in offers:
        print(f"{float(o['price']) * 100:7.3f}c {o['term_months']:>3} mo "
              f"{o['renewable_pct'] or '?':>3}%  {o['supplier']}")
    print(f"{len(offers)} qualifying offers")
    for name, why in skipped:
        print(f"skipped: {name}: {why}")
    for start, price in periods[-3:]:
        print(f"PTC from {start}: {price * 100:.3f}c")


def run(dry_run=False):
    now = datetime.now(TZ)
    today = now.date().isoformat()
    try:
        offers, skipped, periods = scrape()
        err = None
    except Exception as e:  # network, parse, anything: record it
        err = f"{type(e).__name__}: {e}"
        print(f"FAIL {err}")
    else:
        show(offers, skipped, periods)
    if dry_run:
        return 0 if not err else 1

    status = json.loads(STATUS_JSON.read_text()) if STATUS_JSON.exists() \
        else {}
    st = status.setdefault(UTILITY["name"], {})
    st["last_attempt"] = now.isoformat(timespec="seconds")
    if not err:
        new = append_snapshot(offers, now.isoformat(timespec="seconds"))
        merge_ptc(periods)
        print("offers changed: new snapshot" if new else "offers unchanged")
        st.update(last_success=st["last_attempt"], fail_streak=0,
                  last_error=None, offer_count=len(offers))
    else:
        # count each failed day once, even if run several times a day
        if st.get("last_fail_day") != today:
            st["fail_streak"] = st.get("fail_streak", 0) + 1
        st.update(last_fail_day=today, last_error=err)
    STATUS_JSON.parent.mkdir(exist_ok=True)
    STATUS_JSON.write_text(json.dumps(status, indent=2) + "\n")

    if st.get("fail_streak", 0) >= FAIL_LIMIT:
        print(f"FAILED {FAIL_LIMIT}+ days in a row")
        return 1
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--parse"] and len(args) == 2:
        show(*parse_offers(Path(args[1]).read_text(), UTILITY))
        sys.exit(0)
    sys.exit(run(dry_run=args == ["--dry-run"]))

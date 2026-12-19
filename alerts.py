#!/usr/bin/env python3
"""Email subscribers when the cheapest PPL offer in a term group drops.

Plan and rules: README.md, "Price-drop alerts". In short, for each
subscriber and each term group (1-3, 4-6, 7-12, 13+ months):

  reference = price of their last alert (or their starting price)
  alert when current cheapest <= reference - their drop amount
  after the email is sent, reference = the price just alerted for
  (the reference never moves up)

Inputs (environment, from GitHub Actions secrets):
  SUBSCRIBERS               one "address drop_cents" per line; # comments
  ALERT_KEY                 HMAC key that turns addresses into state keys
  ALERT_GMAIL_USER          the alerts Gmail account
  ALERT_GMAIL_APP_PASSWORD  its app password
Reads the latest snapshot in data/offers.csv; reads and writes
data/alerts_state.json.

PRIVACY: the repo and its Actions logs are public. Never print, log,
commit or render an address. Output is counts and line numbers only;
send errors show the exception type, not its message (SMTP messages can
quote the address). --dry-run masks addresses (s***@example.com).

Exit code 1 if any email failed or any SUBSCRIBERS line was bad, so the
GitHub Actions run fails and emails the owner. A failed email leaves its
references unchanged, so the next run retries it.

Standard library only.

    python3 alerts.py            # check, send emails, write state
    python3 alerts.py --dry-run  # print emails (masked), send/write nothing
"""

import csv
import hashlib
import hmac
import json
import os
import smtplib
import sys
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OFFERS_CSV = ROOT / "data" / "offers.csv"
STATE_JSON = ROOT / "data" / "alerts_state.json"
UTILITY = "PPL"
PAGE_URL = "https://rmgallagher.github.io/electricity-prices/"
SITE_URL = "https://www.papowerswitch.com"
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465

# Same boundaries as BUCKETS in index.html.
GROUPS = [("1-3", 1, 3), ("4-6", 4, 6), ("7-12", 7, 12), ("13+", 13, 10**6)]


def group_of(months):
    for name, lo, hi in GROUPS:
        if lo <= months <= hi:
            return name
    return None


# ---------------------------------------------------------------- inputs

def parse_subscribers(text):
    """Return ([(address, drop_cents)], [bad line numbers])."""
    subs, bad, seen = [], [], set()
    for n, line in enumerate((text or "").splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        try:
            addr, drop = parts[0], Decimal(parts[1])
            ok = (len(parts) == 2 and "@" in addr and drop > 0
                  and addr.lower() not in seen)
        except (IndexError, InvalidOperation):
            ok = False
        if not ok:
            bad.append(n)
            continue
        seen.add(addr.lower())
        subs.append((addr, drop))
    return subs, bad


def key_of(addr, secret):
    return hmac.new(secret.encode(), addr.strip().lower().encode(),
                    hashlib.sha256).hexdigest()[:16]


def mask(addr):
    user, _, domain = addr.partition("@")
    return f"{user[:1]}***@{domain}"


def latest_cheapest(rows):
    """{group: offer} for the cheapest offer per group in the latest
    snapshot. Offer prices become Decimal cents in o["cents"]."""
    rows = [r for r in rows if r["utility"] == UTILITY]
    if not rows:
        return {}
    last = max(r["scraped_at"] for r in rows)
    best = {}
    for r in rows:
        if r["scraped_at"] != last:
            continue
        g = group_of(int(r["term_months"]))
        if not g:
            continue
        o = dict(r, cents=Decimal(r["price"]) * 100)
        if g not in best or o["cents"] < best[g]["cents"]:
            best[g] = o
    return best


# ---------------------------------------------------------------- rule

def decide(subs, state, cheapest, secret):
    """Work out what to send. Pure: no I/O, state is not modified.

    Returns (jobs, removed_keys). Each job is a dict with addr, key,
    drop, kind ("welcome" or "alert"), drops (alert: [(group, offer,
    old_cents)]), and new_entry: the state entry to store once the email
    has been sent. Subscribers with nothing to send but a state change
    (new group seen, drop amount changed) get kind None.
    """
    jobs, keys = [], set()
    for addr, drop in subs:
        k = key_of(addr, secret)
        keys.add(k)
        cur = {g: o["cents"] for g, o in cheapest.items()}
        old = state.get(k)
        if old is None:
            jobs.append(dict(addr=addr, key=k, drop=drop, kind="welcome",
                             drops=[], new_entry=entry(drop, cur)))
            continue
        ref = {g: Decimal(str(v)) * 100          # $/kWh -> cents
               for g, v in old.get("ref", {}).items()}
        drops = []
        for g, c in cur.items():
            if g not in ref:
                ref[g] = c          # group first seen: start from here
            elif c <= ref[g] - drop:
                drops.append((g, cheapest[g], ref[g]))
                ref[g] = c
        new = entry(drop, ref)
        kind = "alert" if drops else None
        if kind or new != old:
            jobs.append(dict(addr=addr, key=k, drop=drop, kind=kind,
                             drops=drops, new_entry=new))
    removed = [k for k in state if k not in keys]
    return jobs, removed


def entry(drop, ref_cents):
    """State entry; prices stored in $/kWh like offers.csv."""
    order = [g for g, _, _ in GROUPS]
    return {"drop": float(drop),
            "ref": {g: float(ref_cents[g] / 100)
                    for g in order if g in ref_cents}}


# ---------------------------------------------------------------- email

def cents(c):
    s = f"{c:.3f}".rstrip("0")
    return s + "0" if s.endswith(".") else s


def offer_lines(o):
    pct = o.get("renewable_pct") or "?"
    return [f"  Supplier: {o['supplier']}",
            f"  Term: {o['term_months']} months, {pct}% renewable",
            f"  Offer: {o['url']}"]


FOOTER = [
    "Offers counted: fixed price, no enrollment, cancellation or monthly",
    "fee (the four PA Power Switch checkboxes). Prices are the supply",
    "(generation) part of the bill. Check the supplier's terms first.",
    "",
    f"Tracker: {PAGE_URL}",
    f"PA Power Switch: {SITE_URL}",
    "",
    "Reply to this email to unsubscribe.",
]


def compose(job, cheapest):
    """Return (subject, body) for a job."""
    drop = cents(job["drop"])
    if job["kind"] == "welcome":
        subject = "PPL electricity price alerts: you're subscribed"
        lines = ["You'll get an email when the cheapest qualifying PPL",
                 f"supplier offer for any contract length drops {drop}¢/kWh",
                 "or more below the price of your last alert.",
                 "", "Current cheapest offers:", ""]
        for g, _, _ in GROUPS:
            if g in cheapest:
                o = cheapest[g]
                lines += [f"{g} months: {cents(o['cents'])}¢/kWh",
                          *offer_lines(o), ""]
            else:
                lines += [f"{g} months: no offers right now", ""]
        return subject, "\n".join(lines + FOOTER) + "\n"

    parts = [f"{g} mo down to {cents(o['cents'])}¢"
             for g, o, _ in job["drops"]]
    subject = "PPL electricity: " + ", ".join(parts)
    lines = [f"Cheapest qualifying PPL offers that dropped {drop}¢/kWh or",
             "more since your last alert:", ""]
    for g, o, old in job["drops"]:
        lines += [f"{g} months: {cents(o['cents'])}¢/kWh "
                  f"(was {cents(old)}¢, down {cents(old - o['cents'])}¢)",
                  *offer_lines(o), ""]
    return subject, "\n".join(lines + FOOTER) + "\n"


class LoginRejected(Exception):
    """Gmail refused ALERT_GMAIL_USER / ALERT_GMAIL_APP_PASSWORD."""


class GmailSender:
    def __init__(self, user, password):
        # Google shows app passwords in groups of four; drop the spaces.
        self.user = user.strip()
        self.password = "".join(password.split())
        self.smtp = None

    def send(self, to, subject, body):
        if self.smtp is None:
            s = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30)
            # AUTH PLAIN only: smtp.login() would retry with AUTH LOGIN
            # after a 535, Gmail hangs up, and the real error is lost.
            s.ehlo()
            s.user, s.password = self.user, self.password
            try:
                s.auth("PLAIN", s.auth_plain)
            except smtplib.SMTPAuthenticationError as e:
                raise LoginRejected(e.smtp_code) from None
            self.smtp = s
        m = EmailMessage()
        m["From"] = formataddr(("PPL price alerts", self.user))
        m["To"] = to
        m["Subject"] = subject
        m.set_content(body)
        self.smtp.send_message(m)

    def close(self):
        if self.smtp is not None:
            try:
                self.smtp.quit()
            except smtplib.SMTPException:
                pass


# ---------------------------------------------------------------- main

def read_offers():
    if not OFFERS_CSV.exists():
        return []
    with OFFERS_CSV.open(newline="") as f:
        return list(csv.DictReader(f))


def run(env, sender=None, dry_run=False):
    subs, bad = parse_subscribers(env.get("SUBSCRIBERS"))
    for n in bad:
        print(f"SUBSCRIBERS line {n}: expected 'address drop_cents' "
              "(drop > 0, address not repeated); skipped")
    if not subs and not bad:
        print("No subscribers; nothing to do")
        return 0
    secret = env.get("ALERT_KEY") or ("dry-run" if dry_run else "")
    if not secret:
        print("ALERT_KEY is not set")
        return 1

    state = json.loads(STATE_JSON.read_text()) if STATE_JSON.exists() \
        else {}
    cheapest = latest_cheapest(read_offers())
    if not cheapest:
        print("No offers in data/offers.csv; nothing to compare")
        return 1 if bad else 0
    jobs, removed = decide(subs, state, cheapest, secret)
    if bad:
        removed = []    # a bad line may be someone's; keep their state

    if not dry_run and sender is None and any(j["kind"] for j in jobs):
        user = env.get("ALERT_GMAIL_USER")
        password = env.get("ALERT_GMAIL_APP_PASSWORD")
        if not (user and password):
            print("ALERT_GMAIL_USER / ALERT_GMAIL_APP_PASSWORD not set")
            return 1
        sender = GmailSender(user, password)

    sent = {"welcome": 0, "alert": 0}
    failed = 0
    try:
        for j in jobs:
            if j["kind"]:
                subject, body = compose(j, cheapest)
                if dry_run:
                    print(f"--- to {mask(j['addr'])}\nSubject: {subject}\n"
                          f"\n{body}")
                else:
                    try:
                        sender.send(j["addr"], subject, body)
                    except LoginRejected as e:
                        print(f"Gmail login rejected (code {e.args[0]}): "
                              "check ALERT_GMAIL_USER and "
                              "ALERT_GMAIL_APP_PASSWORD")
                        failed += sum(1 for x in jobs if x["kind"])
                        failed -= sum(sent.values())
                        break       # every send would fail the same way
                    except Exception as e:  # never print e: may quote addr
                        code = getattr(e, "smtp_code", "")
                        print(f"send failed: {type(e).__name__} {code}")
                        failed += 1
                        continue
                sent[j["kind"]] += 1
            state[j["key"]] = j["new_entry"]
    finally:
        if sender is not None and hasattr(sender, "close"):
            sender.close()
    for k in removed:
        del state[k]

    verb = "would send" if dry_run else "sent"
    print(f"{len(subs)} subscribers: {verb} {sent['welcome']} welcome, "
          f"{sent['alert']} alert emails; {failed} failed; "
          f"{len(removed)} removed")
    if not dry_run:
        STATE_JSON.parent.mkdir(exist_ok=True)
        STATE_JSON.write_text(json.dumps(state, indent=2, sort_keys=True)
                              + "\n")
    return 1 if failed or bad else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args not in ([], ["--dry-run"]):
        sys.exit(__doc__)
    sys.exit(run(os.environ, dry_run=bool(args)))

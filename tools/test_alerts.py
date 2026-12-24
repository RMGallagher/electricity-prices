# Test harness for alerts.py. Uses only made-up prices and addresses
# (x.test) written to a scratch dir at runtime; never commit that data.
# Run: python3 tools/test_alerts.py . <scratch-dir>
import csv, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import alerts as A

D = Path(sys.argv[2]); D.mkdir(exist_ok=True)
A.OFFERS_CSV, A.STATE_JSON = D / "offers.csv", D / "alerts_state.json"
for p in (A.OFFERS_CSV, A.STATE_JSON):
    p.unlink(missing_ok=True)
F = ["scraped_at","utility","rate_class","supplier","price","term_months","renewable_pct","url"]
n = 0
def snap(prices):  # {term_months: $/kWh}
    global n; n += 1
    new = not A.OFFERS_CSV.exists()
    with A.OFFERS_CSV.open("a", newline="") as f:
        w = csv.DictWriter(f, F, lineterminator="\n")
        if new: w.writeheader()
        for t, p in prices.items():
            w.writerow(dict(scraped_at=f"2026-12-{n:02d}T00:00:00-05:00", utility="PPL",
                rate_class="RS", supplier=f"Fake {t}", price=f"{p:.5f}",
                term_months=t, renewable_pct="100", url="https://example.invalid"))

class Fake:
    def __init__(s, fail=()): s.out, s.fail = [], set(fail)
    def send(s, to, subj, body):
        if to in s.fail: raise RuntimeError("refused " + to)
        s.out.append((to, subj, body))

ENV = dict(ALERT_KEY="k", SUBSCRIBERS="a@x.test 0.5\nb@x.test 1.0  # comment\n")
def go(env=ENV, fail=()):
    f = Fake(fail); rc = A.run(env, sender=f); return rc, f.out
def state(): return json.loads(A.STATE_JSON.read_text())
ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)

snap({3: .11000, 6: .11500, 12: .12000})            # no 13+ group
rc, out = go()
check("new subscribers get welcome", rc == 0 and [o[0] for o in out] == ["a@x.test","b@x.test"]
      and "you're subscribed" in out[0][1] and "13+ months: no offers" in out[0][2])
check("state keyed by hmac, no address", all("@" not in k for k in state())
      and "x.test" not in A.STATE_JSON.read_text())
rc, out = go(); check("no change -> no email", rc == 0 and out == [])

snap({3: .10500, 6: .11400, 12: .12000, 24: .13000})  # 3: drop exactly 0.5c; 6: 0.1c; 13+ appears
rc, out = go()
check("exact 0.5c drop alerts a only", [o[0] for o in out] == ["a@x.test"]
      and out[0][1] == "PPL electricity: 1-3 mo down to 10.5¢" and "was 11.0¢, down 0.5¢" in out[0][2])
ka = A.key_of("a@x.test", "k"); kb = A.key_of("b@x.test", "k")
check("reference reset; new group seeded silently", state()[ka]["ref"] == {"1-3": .105, "4-6": .115, "7-12": .12, "13+": .13})

snap({3: .10100, 6: .11400, 12: .11000, 24: .13000})  # 3: -0.4 from a's ref, -0.9 from b's; 12: -1.0
rc, out = go()
check("a and b alerted for 7-12 (1.0c drop)", [o[0] for o in out] == ["a@x.test", "b@x.test"]
      and out[0][1] == out[1][1] == "PPL electricity: 7-12 mo down to 11.0¢")
check("1-3 not alerted (a 0.4 < 0.5, b 0.9 < 1.0)", "1-3" not in out[0][1] + out[1][1])

snap({3: .12000, 6: .11400, 12: .11000, 24: .12000})  # price rises, 13+ drops 1.0
rc, out = go(fail={"b@x.test"})
check("failed send -> rc 1, a still gets 13+", rc == 1 and [o[0] for o in out] == ["a@x.test"] and "13+ mo" in out[0][1])
check("b's ref unchanged after failure", state()[kb]["ref"]["13+"] == .13)
check("a's ref never moves up", state()[ka]["ref"]["1-3"] == .105)
rc, out = go(); check("retry sends b next run", rc == 0 and [o[0] for o in out] == ["b@x.test"])

rc, out = go(dict(ALERT_KEY="k", SUBSCRIBERS="a@x.test 0.5\nb@x.test oops\n"))
check("bad line -> rc 1, b's state kept", rc == 1 and kb in state())
rc, out = go(dict(ALERT_KEY="k", SUBSCRIBERS="a@x.test 0.5\n"))
check("removed subscriber deleted", rc == 0 and kb not in state() and ka in state())
rc, out = go(dict(ALERT_KEY="k", SUBSCRIBERS=""))
check("empty SUBSCRIBERS: no-op, state kept", rc == 0 and ka in state())
rc, out = go(dict(ALERT_KEY="k", SUBSCRIBERS="a@x.test 0.25\n"))
check("changed drop keeps refs", state()[ka]["drop"] == .25 and state()[ka]["ref"]["1-3"] == .105 and out == [])
snap({3: .10200, 6: .11400, 12: .10700, 24: .12000})  # a (0.25): 1-3 -0.3, 7-12 -0.3
rc, out = go(dict(ALERT_KEY="k", SUBSCRIBERS="a@x.test 0.25\n"))
check("two groups in one email", len(out) == 1 and out[0][1] == "PPL electricity: 1-3 mo down to 10.2¢, 7-12 mo down to 10.7¢")
A.run(dict(ALERT_KEY="k", SUBSCRIBERS="zed@x.test 0.5\n"), dry_run=True)
print("ALL PASS" if ok else "SOME FAILED")

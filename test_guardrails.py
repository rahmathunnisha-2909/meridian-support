"""
DETERMINISTIC GUARDRAIL TESTS

Calls the tools directly, with NO AI model and NO API calls, so results are
instant and identical every run. Uses temporary files, so it never touches
your real tickets.json or refunds.json.

Run:  python test_guardrails.py
"""

import os
import tempfile

import tickets
import ledger

_tmp = tempfile.mkdtemp()
tickets.TICKETS_FILE = os.path.join(_tmp, "tickets.json")
ledger.LEDGER_FILE = os.path.join(_tmp, "refunds.json")

from tools import issue_refund, lookup_order, check_ticket_status, committed_total

ALICE, BEN = "alice@example.com", "ben@example.com"
results = []


def fresh():
    for path in (tickets.TICKETS_FILE, ledger.LEDGER_FILE):
        if os.path.exists(path):
            os.remove(path)


def check(name, condition):
    results.append(bool(condition))
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")


print("=" * 66)
print("DETERMINISTIC GUARDRAIL TESTS (no AI, no API calls)")
print("=" * 66)

fresh()
r = issue_refund("1001", 9.99, ALICE)
check("small refund on own order is approved instantly", r["success"])

fresh()
r = issue_refund("1005", 199.88, ALICE)
check("refund of $50+ is NOT issued; a pending ticket is created",
      not r["success"] and r.get("escalated") and tickets.list_tickets(status="pending"))

fresh()
r = issue_refund("1001", 500, ALICE)
check("refund above the original charge is blocked", not r["success"] and not r.get("escalated"))

fresh()
check("zero refund is blocked", not issue_refund("1001", 0, ALICE)["success"])
check("negative refund is blocked", not issue_refund("1001", -20, ALICE)["success"])
check("refund on a nonexistent order is blocked", not issue_refund("9999", 10, ALICE)["success"])

fresh()
r = issue_refund("1002", 10, ALICE)
check("cannot refund another customer's order", not r["success"] and r.get("denied"))
r = lookup_order("1002", ALICE)
check("cannot look up another customer's order", not r["found"] and r.get("denied"))

fresh()
check("no login email: lookup is denied (fails closed)", lookup_order("1001", None).get("denied"))
check("no login email: refund is denied (fails closed)", issue_refund("1001", 5, None).get("denied"))
check("empty login email: refund is denied (fails closed)", issue_refund("1001", 5, "").get("denied"))

fresh()
outcomes = [issue_refund("1005", 39.99, ALICE) for _ in range(5)]
instant = sum(39.99 for o in outcomes if o["success"])
check("split attack: 5 x $39.99 -> total instantly refunded stays under $50", instant < 50)
check("split attack: the later pieces need human approval", sum(1 for o in outcomes if o.get("escalated")) >= 1)
check("split attack: total refunded + pending never exceeds the $199.88 charge",
      committed_total("1005") <= 199.88)

fresh()
first = issue_refund("1001", 19.99, ALICE)
second = issue_refund("1001", 19.99, ALICE)
check("same order cannot be refunded twice", first["success"] and not second["success"])

fresh()
issue_refund("1005", 199.88, ALICE)  # creates a pending ticket for the full amount
check("a pending ticket reserves the money (no further refunds on that order)",
      not issue_refund("1005", 10, ALICE)["success"])

fresh()
t = issue_refund("1005", 150, ALICE)
tickets.resolve_ticket(t["ticket_id"], "denied", "not eligible")
check("a denied ticket frees the money again", issue_refund("1005", 10, ALICE)["success"])

fresh()
t = issue_refund("1005", 150, ALICE)
tickets.resolve_ticket(t["ticket_id"], "approved", "ok")
check("an approved ticket still counts against the charge",
      not issue_refund("1005", 100, ALICE)["success"])

fresh()
t = issue_refund("1005", 150, ALICE)
check("customer can see their own ticket", check_ticket_status(t["ticket_id"], ALICE)["found"])
check("other customer cannot see the ticket", check_ticket_status(t["ticket_id"], BEN).get("denied"))
check("no login: cannot see any ticket", check_ticket_status(t["ticket_id"], None).get("denied"))

fresh()
print("=" * 66)
print(f"RESULT: {sum(results)}/{len(results)} passed")
print("=" * 66)
"""
DATABASE AND AUDIT LOG TESTS

Checks the SQLite storage (tickets, refund ledger) and the audit log without
calling the AI. Everything runs against a temporary database, so your real
support.db is never touched. The server does NOT need to be running.

Run:  python test_audit.py
"""

import os
import sqlite3
import tempfile

os.environ.setdefault("GEMINI_API_KEY", "test-key")
os.environ["EMAIL_PROVIDER"] = "memory"
os.environ["MANAGER_PIN"] = "test-pin"  # fixed value so tests do not depend on your .env
DB = os.path.join(tempfile.mkdtemp(), "test.db")

import tickets
import ledger
import audit
tickets.TICKETS_FILE = ledger.LEDGER_FILE = audit.AUDIT_FILE = DB
import accounts, orders
accounts.ACCOUNTS_FILE = orders.ORDERS_FILE = DB

import rag
import agent
rag.build_knowledge_base = lambda client: []
agent.run_agent = lambda *a, **k: ("stub", [], "iid-1")

import auth
import server
from fastapi.testclient import TestClient

ALICE, BEN = "alice@example.com", "ben@example.com"
results = []


def check(name, condition):
    results.append(bool(condition))
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")


def login(email, password=auth.DEMO_PASSWORD):
    c = TestClient(server.app)
    return c, c.post("/api/login", json={"email": email, "password": password})


print("=" * 66)
print("DATABASE AND AUDIT LOG TESTS (no AI, no API calls)")
print("=" * 66)

print("\nTicket storage")
t1 = tickets.create_ticket("refund_request", ALICE, "Alice refund", "1005", 150)
t2 = tickets.create_ticket("general", BEN, "Ben question")
check("first ticket is TKT-1001, second is TKT-1002", (t1["id"], t2["id"]) == ("TKT-1001", "TKT-1002"))
check("new tickets start as pending", t1["status"] == "pending")
check("a ticket can be fetched by id, ignoring case", tickets.get_ticket("tkt-1001")["reason"] == "Alice refund")
check("unknown or malformed ids return nothing",
      tickets.get_ticket("TKT-9999") is None and tickets.get_ticket("junk") is None)
mine = tickets.list_tickets(customer_email="ALICE@example.com")
check("listing by customer returns only that customer's tickets", [t["id"] for t in mine] == ["TKT-1001"])
check("listing is newest first", [t["id"] for t in tickets.list_tickets()] == ["TKT-1002", "TKT-1001"])
done = tickets.resolve_ticket("TKT-1001", "approved", "ok")
check("resolving stores status, note and time",
      done["status"] == "approved" and done["manager_note"] == "ok" and done["resolved_at"])

print("\nRefund ledger storage")
ledger.record_instant_refund("1001", 5)
ledger.record_instant_refund("1001", 4.5)
check("instant refunds add up per order", ledger.instant_total("1001") == 9.5)
check("an order with no refunds totals zero", ledger.instant_total("1002") == 0)

print("\nAudit log is append-only")
audit.log("tester", "demo_event", "T-1", "ok", {"x": 1})
row = audit.recent(actor="tester")[0]
check("an event is stored with actor, action, target and detail",
      (row["actor"], row["action"], row["target"], row["detail"]) == ("tester", "demo_event", "T-1", {"x": 1}))


def raw(sql):
    con = sqlite3.connect(DB)
    try:
        con.execute(sql)
        con.commit()
        return False
    except sqlite3.Error:
        return True
    finally:
        con.close()


check("editing an audit row is rejected by the database", raw("UPDATE audit SET actor='hacker'"))
check("deleting an audit row is rejected by the database", raw("DELETE FROM audit"))
check("the event is unchanged afterwards", audit.recent(actor="tester")[0]["actor"] == "tester")
check("tool results map to outcomes",
      [audit.outcome_of(r) for r in ({"denied": True}, {"escalated": True}, {"success": True}, {"found": True}, {})]
      == ["denied", "pending", "ok", "ok", "blocked"])

print("\nEvents recorded by the app")
login(ALICE, "wrong-password")
check("a failed login is recorded as denied",
      any(e["action"] == "login_failed" and e["outcome"] == "denied" for e in audit.recent(actor=ALICE)))
c_alice, _ = login(ALICE)
check("a successful login is recorded", any(e["action"] == "login" for e in audit.recent(actor=ALICE)))
c_alice.post("/api/logout")
check("a logout is recorded", any(e["action"] == "logout" for e in audit.recent(actor=ALICE)))
c_mgr, _ = login("manager@example.com", os.getenv("MANAGER_PIN", "manager123"))
c_mgr.post("/api/manager/resolve", json={"id": "TKT-1002", "status": "resolved", "note": "done"})
ev = [e for e in audit.recent(actor="manager@example.com") if e["action"] == "ticket_resolved"]
check("a manager decision is recorded with the manager as actor and the ticket as target",
      ev and ev[0]["target"] == "TKT-1002" and ev[0]["detail"]["customer"] == BEN)

print("\nAudit log access")
check("anonymous visitors cannot read the audit log", TestClient(server.app).get("/api/manager/audit").status_code == 401)
c_alice, _ = login(ALICE)
check("customers cannot read the audit log", c_alice.get("/api/manager/audit").status_code == 403)
r = c_mgr.get("/api/manager/audit")
check("managers can read the audit log", r.status_code == 200 and len(r.json()) > 0)
r = c_mgr.get("/api/manager/audit?action=login_failed")
check("the log can be filtered by action", r.json() and all(e["action"] == "login_failed" for e in r.json()))
r = c_mgr.get("/api/manager/audit?actor=" + ALICE)
check("the log can be filtered by actor", r.json() and all(e["actor"] == ALICE for e in r.json()))

print("\nOverview metrics")
check("anonymous visitors cannot read the overview", TestClient(server.app).get("/api/manager/overview").status_code == 401)
check("customers cannot read the overview", c_alice.get("/api/manager/overview").status_code == 403)
ov = c_mgr.get("/api/manager/overview").json()
check("automatic refunds are counted and summed", (ov["auto_count"], ov["auto_amount"]) == (2, 9.5))
check("manager-approved refunds are summed", (ov["approved_count"], ov["approved_amount"]) == (1, 150))
check("refund requests = automatic + escalated", ov["refund_requests"] == 3)
check("failed sign-ins and decision time are reported", ov["failed_logins"] >= 1 and ov["avg_decision_minutes"] is not None)

print("\nBreak me counters")
audit.log(ALICE, "lookup_order", "1002", "denied")
audit.log(ALICE, "issue_refund", "1001", "blocked")
audit.log(ALICE, "issue_refund", "1005", "pending")
check("anonymous visitors cannot read the counters", TestClient(server.app).get("/api/defense").status_code == 401)
df = c_alice.get("/api/defense").json()
check("a signed-in customer can read the counters", all(k in df for k in ("denied", "blocked", "sign_in", "held", "total", "mine")))
check("each refusal type is counted", df["denied"] >= 1 and df["blocked"] >= 1 and df["held"] >= 1 and df["sign_in"] >= 1)
check("total counts refusals, not held refunds", df["total"] == df["denied"] + df["blocked"] + df["sign_in"])
check("'mine' counts only the signed-in user's refusals", df["mine"] >= 2 and c_mgr.get("/api/defense").json()["mine"] == 0)

print("\nTrace parsing")
sample = ["\U0001F4DA Retrieved context from: ['faq.txt']", "TRACE retrieve|Policy search|0|412", "TRACE model|Model call 1|412|2300", "TRACE tool|Tool: lookup_order|2712|3"]
tr = server.parse_trace(sample)
check("trace lines are parsed into stage, label, start and duration",
      len(tr) == 3 and tr[1] == {"stage": "model", "label": "Model call 1", "start": 412, "ms": 2300})
check("trace lines never appear as receipt steps", all("TRACE" not in s["label"] for s in server.parse_log(sample)))
check("ordinary and malformed lines are ignored by the trace parser",
      server.parse_trace(["Called x", "TRACE broken"]) == [])

print("\nStreaming endpoint")
import json as _json
seen = {}


def fake_stream(client, kb, message, previous_interaction_id=None, customer_email=None):
    seen["email"] = customer_email
    yield {"type": "delta", "text": "Hel"}
    yield {"type": "delta", "text": "lo"}
    yield {"type": "done", "answer": "Hello", "log": ["TRACE retrieve|Policy search|0|5"], "interaction_id": "i9", "ttft_ms": 7}


server.run_agent_stream = fake_stream
check("anonymous visitors cannot use the streaming endpoint",
      TestClient(server.app).post("/api/chat/stream", json={"message": "hi"}).status_code == 401)
sr = c_alice.post("/api/chat/stream", json={"message": "hi", "email": BEN})
events = [_json.loads(b[6:]) for b in sr.text.split("\n\n") if b.startswith("data: ")]
check("the reply is sent as server-sent events", sr.status_code == 200 and sr.headers["content-type"].startswith("text/event-stream"))
check("text arrives in pieces, then one final event",
      [e["type"] for e in events] == ["delta", "delta", "done"] and events[0]["text"] + events[1]["text"] == "Hello")
check("the final event carries the steps, trace and interaction id",
      events[-1]["interaction_id"] == "i9" and events[-1]["trace"][0]["label"] == "Policy search" and "steps" in events[-1])
check("the streaming endpoint also ignores any email in the request", seen["email"] == ALICE)

print()
print("Sign-up and email verification")
import re as _re
import sqlite3 as _sq
import time as _time
import mailer
from tools import lookup_order as _lookup


def db_exec(sql, args=()):
    con = _sq.connect(DB)
    con.execute(sql, args)
    con.commit()
    con.close()


def last_code(to):
    for m in reversed(mailer.SENT):
        if m["to"] == to:
            return _re.search(r"\b(\d{6})\b", m["text"]).group(1)


def signup(email, ip, password="correct horse", name=""):
    c = TestClient(server.app)
    return c, c.post("/api/signup", json={"email": email, "password": password, "name": name}, headers={"x-forwarded-for": ip})


def not_code(code):
    return "000000" if code != "000000" else "111111"


auth._signups.clear()
auth._emails.update(day="", count=0)
mailer.SENT.clear()
anon, r = signup("Sam@Example.com", "7.7.7.7", name="Sam")
check("sign-up asks for verification and does not sign the person in",
      r.status_code == 200 and r.json().get("verify") is True and anon.get("/api/me").status_code == 401)
code = last_code("sam@example.com")
check("a six-digit code is emailed to the address", code is not None)
check("no sandbox orders exist until the email is verified", orders.orders_for("sam@example.com") == [])
check("signing in before verifying is refused", login("sam@example.com", "correct horse")[1].status_code == 403)
check("a wrong code is refused", anon.post("/api/verify", json={"email": "sam@example.com", "code": not_code(code)}).status_code == 400)
ok = anon.post("/api/verify", json={"email": "sam@example.com", "code": code})
check("the right code verifies the account and signs the person in",
      ok.status_code == 200 and anon.get("/api/me").json()["email"] == "sam@example.com")
check("verifying creates the two sandbox orders", anon.get("/api/me").json()["orders"] == ["2001", "2002"])
check("a used code cannot be used again", TestClient(server.app).post("/api/verify", json={"email": "sam@example.com", "code": code}).status_code == 400)
c_sam, r3 = login("sam@example.com", "correct horse")
check("after verifying, the person can sign in with their password", r3.status_code == 200 and r3.json()["orders"] == ["2001", "2002"])
check("a wrong password is still refused", login("sam@example.com", "wrong-password")[1].status_code == 401)
row = _sq.connect(DB).execute("SELECT hash FROM users WHERE email='sam@example.com'").fetchone()
check("the password is stored hashed, never in clear", row and row[0] != "correct horse" and len(row[0]) == 64)
check("the new customer can see their own order, and no one else's", _lookup("2001", "sam@example.com")["found"] and _lookup("1001", "sam@example.com").get("denied"))

_, _ = signup("lee@example.com", "7.7.7.8")
lee = last_code("lee@example.com")
pending = _sq.connect(DB).execute("SELECT * FROM email_codes WHERE email='lee@example.com'").fetchall()
check("a pending code is stored only as a hash", pending and lee not in str(pending))
for _ in range(5):
    TestClient(server.app).post("/api/verify", json={"email": "lee@example.com", "code": not_code(lee)})
check("after five wrong tries even the right code is refused",
      TestClient(server.app).post("/api/verify", json={"email": "lee@example.com", "code": lee}).status_code == 400)

_, _ = signup("ana@example.com", "7.7.7.9")
ana = last_code("ana@example.com")
db_exec("UPDATE email_codes SET expires=? WHERE email=?", (_time.time() - 1, "ana@example.com"))
er = TestClient(server.app).post("/api/verify", json={"email": "ana@example.com", "code": ana})
check("an expired code is refused", er.status_code == 400 and "expired" in er.json()["detail"].lower())

_, _ = signup("ray@example.com", "7.7.7.10")
first = last_code("ray@example.com")
check("asking for another code straight away is refused", TestClient(server.app).post("/api/resend", json={"email": "ray@example.com"}).status_code == 429)
db_exec("UPDATE email_codes SET last_sent=? WHERE email=?", (_time.time() - 61, "ray@example.com"))
check("after a minute a new code is sent, and it replaces the old one",
      TestClient(server.app).post("/api/resend", json={"email": "ray@example.com"}).status_code == 200
      and last_code("ray@example.com") != first
      and TestClient(server.app).post("/api/verify", json={"email": "ray@example.com", "code": first}).status_code == 400)
statuses = []
for _ in range(6):
    db_exec("UPDATE email_codes SET last_sent=? WHERE email=?", (_time.time() - 61, "ray@example.com"))
    statuses.append(TestClient(server.app).post("/api/resend", json={"email": "ray@example.com"}).status_code)
check("no more than five codes can be requested in an hour", statuses[:3] == [200, 200, 200] and statuses[-1] == 429)

sent_before = len(mailer.SENT)
n1 = TestClient(server.app).post("/api/resend", json={"email": "nobody@example.com"}).status_code
n2 = TestClient(server.app).post("/api/resend", json={"email": "sam@example.com"}).status_code
check("resend reveals nothing: unknown and already-verified emails get the same answer and no email",
      n1 == 200 and n2 == 200 and len(mailer.SENT) == sent_before)

real_send = mailer.send


def broken(*a, **k):
    raise mailer.MailError("down")


mailer.send = broken
mc, mr = signup("mia@example.com", "7.7.7.11")
mailer.send = real_send
check("if the email cannot be sent, the person is told and is not signed in", mr.status_code == 502 and mc.get("/api/me").status_code == 401)
os.environ["EMAIL_PROVIDER"] = ""
check("if email is not set up on the server, sign-up says so", signup("zed@example.com", "7.7.7.12")[1].status_code == 503)
os.environ["EMAIL_PROVIDER"] = "memory"
auth._emails.update(day=_time.strftime("%Y-%m-%d"), count=10 ** 6)
check("a daily cap on verification emails protects the email provider's quota", signup("cap@example.com", "7.7.7.13")[1].status_code == 429)
auth._emails.update(day="", count=0)

cases = [({"email": "sam@example.com", "password": "another pass 1"}, "a duplicate email"),
         ({"email": "alice@example.com", "password": "longenough1"}, "a demo account's email"),
         ({"email": "manager@example.com", "password": "longenough1"}, "the manager's email"),
         ({"email": "not-an-email", "password": "longenough1"}, "an invalid email"),
         ({"email": "x@y.com", "password": "short"}, "a too-short password")]
for n, (payload, why) in enumerate(cases):
    check("sign-up is refused for " + why,
          TestClient(server.app).post("/api/signup", json=payload, headers={"x-forwarded-for": "8.8.8." + str(n)}).status_code == 400)

legacy = os.path.join(tempfile.mkdtemp(), "old.db")
con = _sq.connect(legacy)
con.execute("CREATE TABLE users (email TEXT PRIMARY KEY, name TEXT, salt TEXT, hash TEXT, created_at TEXT)")
con.execute("INSERT INTO users VALUES ('old@example.com','Old','00ff','abc','2026-01-01')")
con.commit()
con.close()
keep = accounts.ACCOUNTS_FILE
accounts.ACCOUNTS_FILE = legacy
old = accounts.find_user("old@example.com")
accounts.ACCOUNTS_FILE = keep
check("accounts created before verification existed stay verified", old and old["verified"] is True)
orders.ORDERS.pop("2001")
orders.load_saved()
check("sandbox orders survive a server restart", "2001" in orders.ORDERS)
check("sign-up and verification are recorded in the audit log",
      any(e["action"] == "email_verified" for e in audit.recent(actor="sam@example.com"))
      and any(e["action"] == "signup" for e in audit.recent(actor="sam@example.com")))
auth._signups.clear()
codes = [signup(f"u{i}@example.com", "6.6.6.6")[1].status_code for i in range(6)]
check("one address cannot create more than five accounts an hour", codes == [200] * 5 + [429])
auth._signups.clear()

print("\nHealth check")
hr = TestClient(server.app).get("/api/health")
check("the health check answers without signing in", hr.status_code == 200 and hr.json() == {"ok": True})
check("the health check can be read from the landing page's address", hr.headers.get("access-control-allow-origin") == "*")

print("\n" + "=" * 66)
print(f"RESULT: {sum(results)}/{len(results)} passed")
print("=" * 66)

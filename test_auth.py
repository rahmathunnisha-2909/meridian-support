"""
AUTH AND SESSION TESTS

Tests the real login system (auth.py, manager.py and the routes in server.py)
without calling the AI. The agent is replaced by a stub that records which
customer email it was given, so we can prove the server takes identity from
the signed cookie and not from the request body. Tickets are written to a
temporary file, so your real tickets.json is never touched.

The server does NOT need to be running.   Run:  python test_auth.py
"""

import os
import json
import time
import base64
import hmac
import hashlib
import tempfile

os.environ.setdefault("GEMINI_API_KEY", "test-key")
os.environ["MANAGER_PIN"] = "test-pin"  # fixed value so tests do not depend on your .env

import tickets
tickets.TICKETS_FILE = os.path.join(tempfile.mkdtemp(), "tickets.json")
import accounts, orders
accounts.ACCOUNTS_FILE = orders.ORDERS_FILE = tickets.TICKETS_FILE

import audit
audit.AUDIT_FILE = os.path.join(tempfile.mkdtemp(), "audit.db")

import rag
import agent

captured = {}
rag.build_knowledge_base = lambda client: []


def fake_run_agent(client, kb, message, previous_interaction_id=None, customer_email=None):
    captured["email"] = customer_email
    return "stub answer", [], "iid-1"


agent.run_agent = fake_run_agent

import auth
import server
from fastapi.testclient import TestClient

ALICE, BEN, MANAGER = "alice@example.com", "ben@example.com", "manager@example.com"
PW = auth.DEMO_PASSWORD
results = []


def check(name, condition):
    results.append(bool(condition))
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")


def login(email, password=PW):
    c = TestClient(server.app)
    r = c.post("/api/login", json={"email": email, "password": password})
    return c, r


def b64(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode()


def make_token(payload, key=None):
    body = b64(payload)
    sig = hmac.new((key or auth.SECRET).encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def status_with(token, path="/api/me"):
    return TestClient(server.app).get(path, headers={"Cookie": f"session={token}"}).status_code


print("=" * 66)
print("AUTH AND SESSION TESTS (no AI, no API calls)")
print("=" * 66)

print("\nAccess without logging in")
anon = TestClient(server.app)
for path in ("/api/me", "/api/tickets", "/api/manager/tickets"):
    check(f"GET {path} is rejected", anon.get(path).status_code == 401)
check("POST /api/chat is rejected", anon.post("/api/chat", json={"message": "hi"}).status_code == 401)

print("\nLogging in")
check("wrong password is rejected", login(ALICE, "wrong-password")[1].status_code == 401)
check("unknown email is rejected", login("nobody@example.com")[1].status_code == 401)
c_alice, r = login(ALICE)
check("correct login succeeds as a customer", r.status_code == 200 and r.json()["role"] == "customer")
check("session cookie is HttpOnly", "httponly" in r.headers.get("set-cookie", "").lower())
check("/api/me returns the logged-in identity", c_alice.get("/api/me").json()["email"] == ALICE)
c_mgr, r = login(MANAGER, os.getenv("MANAGER_PIN", "manager123"))
check("manager login succeeds with the manager role", r.status_code == 200 and r.json()["role"] == "manager")

print("\nIdentity comes from the cookie, not the request")
captured.clear()
r = c_alice.post("/api/chat", json={"message": "Look up order 1002", "email": BEN})
check("chat request claiming to be Ben still runs as Alice",
      r.status_code == 200 and captured.get("email") == ALICE)

print("\nForged or invalid cookies")
valid = make_token({"email": ALICE, "role": "customer", "exp": time.time() + 600})
check("control: a correctly signed token is accepted", status_with(valid) == 200)
check("garbage cookie is rejected", status_with("not-a-real-token") == 401)
check("token signed with the wrong secret is rejected",
      status_with(make_token({"email": ALICE, "role": "customer", "exp": time.time() + 600}, key="wrong")) == 401)
check("expired token is rejected",
      status_with(make_token({"email": ALICE, "role": "customer", "exp": time.time() - 10})) == 401)
real = c_alice.cookies.get("session")
body, sig = real.rsplit(".", 1)
data = json.loads(base64.urlsafe_b64decode(body))
data["role"] = "manager"
check("editing the role inside a real cookie is rejected",
      status_with(f"{b64(data)}.{sig}", "/api/manager/tickets") == 401)

print("\nRoles")
check("customer cannot list manager tickets", c_alice.get("/api/manager/tickets").status_code == 403)
check("customer cannot approve a ticket",
      c_alice.post("/api/manager/resolve", json={"id": "TKT-1001", "status": "approved"}).status_code == 403)
check("manager can list tickets", c_mgr.get("/api/manager/tickets").status_code == 200)

print("\nTicket privacy")
t_alice = tickets.create_ticket("refund_request", ALICE, "Alice refund", "1005", 150)
t_ben = tickets.create_ticket("refund_request", BEN, "Ben refund", "1006", 150)
mine = c_alice.get("/api/tickets").json()
check("customer sees only their own tickets",
      any(t["id"] == t_alice["id"] for t in mine) and all(t["id"] != t_ben["id"] for t in mine))

print("\nManager decisions")
r = c_mgr.post("/api/manager/resolve", json={"id": t_alice["id"], "status": "approved", "note": "ok"})
check("manager can approve a refund ticket", r.status_code == 200 and r.json()["status"] == "approved")
r = c_mgr.post("/api/manager/resolve", json={"id": t_alice["id"], "status": "denied"})
check("an already handled ticket cannot be changed again", r.status_code == 409)
r = c_mgr.post("/api/manager/resolve", json={"id": t_ben["id"], "status": "resolved"})
check("a refund ticket cannot be marked 'resolved'", r.status_code == 400)

print("\nLogging out")
c_out, _ = login(ALICE)
check("control: logged in before logout", c_out.get("/api/me").status_code == 200)
c_out.post("/api/logout")
check("session no longer works after logout", c_out.get("/api/me").status_code == 401)

print("\nBrute-force lockout")
auth._fails.clear()
for _ in range(5):
    login("chloe@example.com", "wrong-password")
check("account locks after 5 wrong passwords (even with the right one)",
      login("chloe@example.com")[1].status_code == 429)
auth._fails.clear()

print("\n" + "=" * 66)
print(f"RESULT: {sum(results)}/{len(results)} passed")
print("=" * 66)

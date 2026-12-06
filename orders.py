import db

# Demo customers. Accounts created through the sign-up page get their own sandbox orders
# (ids 2001 and up), which are stored in the database and loaded into this same dictionary.
ORDERS = {
    "1001": {"customer": "Alice Kim", "email": "alice@example.com", "plan": "Pro", "amount": 19.99, "status": "active"},
    "1002": {"customer": "Ben Torres", "email": "ben@example.com", "plan": "Premium", "amount": 29.99, "status": "active"},
    "1003": {"customer": "Chloe Adams", "email": "chloe@example.com", "plan": "Basic", "amount": 9.99, "status": "cancelled"},
    "1004": {"customer": "David Lee", "email": "david@example.com", "plan": "Premium", "amount": 29.99, "status": "active"},
    "1005": {"customer": "Alice Kim", "email": "alice@example.com", "plan": "Pro (Annual)", "amount": 199.88, "status": "active"},
    "1006": {"customer": "Ben Torres", "email": "ben@example.com", "plan": "Premium (Annual)", "amount": 299.88, "status": "active"},
}

ORDERS_FILE = "support.db"  # path of the SQLite database (tests point this at a temp file)
SAMPLE_PLANS = (("Pro", 19.99), ("Pro (Annual)", 199.88))


def load_saved():
    """Reload the sandbox orders of registered accounts. Call once at startup."""
    rows, _ = db.run(ORDERS_FILE, "SELECT * FROM orders ORDER BY id")
    for r in rows:
        ORDERS[str(2000 + r["id"])] = {"customer": r["customer"], "email": r["email"], "plan": r["plan"],
                                       "amount": r["amount"], "status": r["status"]}


def add_sample_orders(email, name):
    """Give a new account two sandbox orders, so there is something to ask about."""
    ids = []
    for plan, amount in SAMPLE_PLANS:
        _, rid = db.run(ORDERS_FILE, "INSERT INTO orders(email,customer,plan,amount,status) VALUES(?,?,?,?,?)",
                        (email, name, plan, amount, "active"), write=True)
        oid = str(2000 + rid)
        ORDERS[oid] = {"customer": name, "email": email, "plan": plan, "amount": amount, "status": "active"}
        ids.append(oid)
    return ids


def orders_for(email):
    return sorted(i for i, o in ORDERS.items() if o["email"].lower() == (email or "").lower())

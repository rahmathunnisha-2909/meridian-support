import os
import re
import hmac
import hashlib
from datetime import datetime
import db
import orders

ACCOUNTS_FILE = "support.db"  # path of the SQLite database (tests point this at a temp file)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000).hex()


def find_user(email):
    rows, _ = db.run(ACCOUNTS_FILE, "SELECT * FROM users WHERE email=?", ((email or "").strip().lower(),))
    if not rows:
        return None
    r = rows[0]
    return {"email": r["email"], "role": "customer", "salt": bytes.fromhex(r["salt"]), "hash": r["hash"], "name": r["name"]}


def create_user(email, password, name="", reserved=()):
    """Create a customer account plus two sandbox orders. Raises ValueError with a message for the user."""
    email = (email or "").strip().lower()
    name = (name or "").strip()[:60]
    if not EMAIL_RE.match(email) or len(email) > 120:
        raise ValueError("Please enter a valid email address.")
    if not (8 <= len(password or "") <= 128):
        raise ValueError("Use a password of at least 8 characters.")
    if email in reserved or find_user(email):
        raise ValueError("An account with this email already exists. Try signing in.")
    salt = os.urandom(16)
    db.run(ACCOUNTS_FILE, "INSERT INTO users(email,name,salt,hash,created_at) VALUES(?,?,?,?,?)",
           (email, name, salt.hex(), hash_password(password, salt), datetime.now().strftime("%Y-%m-%d %H:%M:%S")), write=True)
    ids = orders.add_sample_orders(email, name or email.split("@")[0])
    return {"email": email, "orders": ids}

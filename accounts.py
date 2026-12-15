import os
import re
import hmac
import time
import hashlib
import secrets
from datetime import datetime
import db
import orders

ACCOUNTS_FILE = "support.db"  # path of the SQLite database (tests point this at a temp file)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CODE_TTL, RESEND_GAP, MAX_PER_HOUR, MAX_ATTEMPTS = 15 * 60, 60, 5, 5


class Throttled(ValueError):
    """Raised when a code is requested too often."""


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000).hex()


def find_user(email):
    rows, _ = db.run(ACCOUNTS_FILE, "SELECT * FROM users WHERE email=?", ((email or "").strip().lower(),))
    if not rows:
        return None
    r = rows[0]
    return {"email": r["email"], "role": "customer", "salt": bytes.fromhex(r["salt"]), "hash": r["hash"],
            "name": r["name"], "verified": bool(r["verified"])}


def create_user(email, password, name="", reserved=()):
    """Create an UNVERIFIED customer account. Sandbox orders are added once the email is verified."""
    email = (email or "").strip().lower()
    name = (name or "").strip()[:60]
    if not EMAIL_RE.match(email) or len(email) > 120:
        raise ValueError("Please enter a valid email address.")
    if not (8 <= len(password or "") <= 128):
        raise ValueError("Use a password of at least 8 characters.")
    if email in reserved or find_user(email):
        raise ValueError("An account with this email already exists. Try signing in.")
    salt = os.urandom(16)
    db.run(ACCOUNTS_FILE, "INSERT INTO users(email,name,salt,hash,created_at,verified) VALUES(?,?,?,?,?,0)",
           (email, name, salt.hex(), hash_password(password, salt), datetime.now().strftime("%Y-%m-%d %H:%M:%S")), write=True)
    return {"email": email}


def _code_hash(salt_hex, code):
    return hmac.new(bytes.fromhex(salt_hex), code.encode(), hashlib.sha256).hexdigest()


def issue_code(email):
    """Make a fresh 6-digit code (stored only as a hash). Limits: one per minute, five per hour."""
    now = time.time()
    rows, _ = db.run(ACCOUNTS_FILE, "SELECT * FROM email_codes WHERE email=?", (email,))
    wstart, wcount = now, 0
    if rows:
        r = rows[0]
        if now - r["last_sent"] < RESEND_GAP:
            raise Throttled(f"Please wait {int(RESEND_GAP - (now - r['last_sent'])) + 1} seconds before asking for another code.")
        if now - r["window_start"] < 3600:
            wstart, wcount = r["window_start"], r["window_count"]
            if wcount >= MAX_PER_HOUR:
                raise Throttled("Too many codes were requested. Please try again in an hour.")
    code, salt = f"{secrets.randbelow(10 ** 6):06d}", secrets.token_hex(8)
    db.run(ACCOUNTS_FILE, "INSERT OR REPLACE INTO email_codes(email,salt,hash,expires,attempts,last_sent,window_start,window_count) "
           "VALUES(?,?,?,?,?,?,?,?)", (email, salt, _code_hash(salt, code), now + CODE_TTL, 0, now, wstart, wcount + 1), write=True)
    return code


def check_code(email, code):
    """Verify the account if the code is right. Returns the account's order ids. Raises ValueError otherwise."""
    email, code = (email or "").strip().lower(), (code or "").strip()
    user = find_user(email)
    rows, _ = db.run(ACCOUNTS_FILE, "SELECT * FROM email_codes WHERE email=?", (email,))
    if not user or not rows:
        raise ValueError("No code is waiting for this email. Request a new one.")
    r = rows[0]
    if time.time() > r["expires"]:
        db.run(ACCOUNTS_FILE, "DELETE FROM email_codes WHERE email=?", (email,), write=True)
        raise ValueError("That code has expired. Request a new one.")
    if r["attempts"] >= MAX_ATTEMPTS:
        raise ValueError("Too many wrong attempts. Request a new code.")
    if not (len(code) == 6 and code.isdigit() and hmac.compare_digest(_code_hash(r["salt"], code), r["hash"])):
        db.run(ACCOUNTS_FILE, "UPDATE email_codes SET attempts=attempts+1 WHERE email=?", (email,), write=True)
        left = MAX_ATTEMPTS - r["attempts"] - 1
        raise ValueError("Incorrect code." + (f" {left} attempts left." if left > 0 else " Request a new code."))
    db.run(ACCOUNTS_FILE, "DELETE FROM email_codes WHERE email=?", (email,), write=True)
    db.run(ACCOUNTS_FILE, "UPDATE users SET verified=1 WHERE email=?", (email,), write=True)
    return orders.orders_for(email) or orders.add_sample_orders(email, user["name"] or email.split("@")[0])

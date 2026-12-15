import os
import hmac
import time
import json
import base64
import hashlib
from fastapi import Cookie, Depends, HTTPException, Response
import audit
import accounts
import mailer

COOKIE = "session"
TTL = 8 * 3600
# Set SESSION_SECRET in .env so logins survive a server restart.
SECRET = os.getenv("SESSION_SECRET") or os.urandom(32).hex()
DEMO_PASSWORD = "demo1234"


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000).hex()


def _user(email, password, role):
    salt = os.urandom(16)
    return {"email": email, "role": role, "salt": salt, "hash": _hash(password, salt)}


USERS = {u["email"]: u for u in (
    [_user(e, DEMO_PASSWORD, "customer")
     for e in ("alice@example.com", "ben@example.com", "chloe@example.com", "david@example.com")]
    + [_user("manager@example.com", os.getenv("MANAGER_PIN", "manager123"), "manager")]
)}

_fails = {}  # email -> (failed attempts, locked until)


def _sign(data):
    body = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    return body + "." + hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()


def login(email, password, response: Response):
    email = (email or "").strip().lower()
    if _fails.get(email, (0, 0))[1] > time.time():
        audit.log(email, "login_locked", "", "denied")
        raise HTTPException(429, "Too many attempts. Try again in a minute.")
    user = USERS.get(email) or accounts.find_user(email)
    if not (user and hmac.compare_digest(_hash(password or "", user["salt"]), user["hash"])):
        n = _fails.get(email, (0, 0))[0] + 1
        _fails[email] = (n, time.time() + 60 if n >= 5 else 0)
        audit.log(email, "login_failed", "", "denied")
        raise HTTPException(401, "Incorrect email or password.")
    _fails.pop(email, None)
    if not user.get("verified", True):
        raise HTTPException(403, "Please verify your email first. We can send you a new code.")
    token = _sign({"email": email, "role": user["role"], "exp": time.time() + TTL})
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=TTL,
                        secure=os.getenv("COOKIE_SECURE") == "1")
    audit.log(email, "login", "", "ok", {"role": user["role"]})
    return {"email": email, "role": user["role"]}


def current_user(session: str | None = Cookie(None)):
    """Identity comes ONLY from the signed cookie, never from the request body."""
    try:
        body, sig = (session or "").rsplit(".", 1)
        good = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(body))
        if data["exp"] < time.time():
            raise ValueError
        return data
    except Exception:
        raise HTTPException(401, "Please sign in.")


def require_manager(user=Depends(current_user)):
    if user["role"] != "manager":
        raise HTTPException(403, "Manager access only.")
    return user


_signups = {}  # ip -> timestamps of recent sign-ups


def _signup_allowed(ip):
    now = time.time()
    for k in list(_signups):
        _signups[k] = [t for t in _signups[k] if now - t < 3600]
    if len(_signups.get(ip, [])) >= 5 or sum(len(v) for v in _signups.values()) >= 40:
        return False
    _signups.setdefault(ip, []).append(now)
    return True


_emails = {"day": "", "count": 0}  # emails sent today, to protect the email provider's free quota


def _send_code(email):
    today = time.strftime("%Y-%m-%d")
    if _emails["day"] != today:
        _emails.update(day=today, count=0)
    if _emails["count"] >= int(os.getenv("EMAIL_DAILY_LIMIT", "80")):
        raise HTTPException(429, "Verification emails are paused for today. Please try again tomorrow.")
    _emails["count"] += 1
    try:
        code = accounts.issue_code(email)
    except accounts.Throttled as e:
        raise HTTPException(429, str(e))
    try:
        mailer.send(email, "Your Meridian Support verification code",
                    f"Your verification code is {code}.\n\nIt expires in 15 minutes. "
                    "If you did not create an account, you can ignore this email.")
    except mailer.MailError as e:
        raise HTTPException(502 if e.configured else 503, str(e))


def signup(email, password, name, response: Response, ip="unknown"):
    """Create an unverified account and email a code. The person is NOT signed in until they verify."""
    if not _signup_allowed(ip):
        raise HTTPException(429, "Too many accounts were created recently. Please try again later.")
    try:
        user = accounts.create_user(email, password, name, reserved=set(USERS))
    except ValueError as e:
        raise HTTPException(400, str(e))
    _send_code(user["email"])
    audit.log(user["email"], "signup", "", "ok", {})
    return {"verify": True, "email": user["email"]}


def resend(email):
    """Send a new code to an unverified account. Always answers the same, so it reveals nothing about who has accounts."""
    user = accounts.find_user(email)
    if user and not user["verified"]:
        _send_code(user["email"])
    return {"sent": True}


def verify(email, code, response: Response):
    email = (email or "").strip().lower()
    try:
        ids = accounts.check_code(email, code)
    except ValueError as e:
        raise HTTPException(400, str(e))
    token = _sign({"email": email, "role": "customer", "exp": time.time() + TTL})
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=TTL,
                        secure=os.getenv("COOKIE_SECURE") == "1")
    audit.log(email, "email_verified", "", "ok", {"orders": ids})
    return {"email": email, "role": "customer"}

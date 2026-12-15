import os
import json
import urllib.request
import urllib.error

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
SENT = []  # messages captured when EMAIL_PROVIDER=memory (used by the tests)


class MailError(Exception):
    def __init__(self, message, configured=True):
        super().__init__(message)
        self.configured = configured


def send(to, subject, text):
    """Send one plain-text email. EMAIL_PROVIDER: brevo (real), console (prints, for local use), memory (tests).
    Uses an HTTPS API, because free hosts such as Render block SMTP ports."""
    provider = os.getenv("EMAIL_PROVIDER", "").strip().lower()
    if provider == "console":
        print(f"\n[email to {to}] {subject}\n{text}\n")
        return
    if provider == "memory":
        SENT.append({"to": to, "subject": subject, "text": text})
        return
    if provider == "brevo":
        key, sender = os.getenv("EMAIL_API_KEY", ""), os.getenv("EMAIL_FROM", "")
        if not key or not sender:
            raise MailError("Email sending is not fully set up on this server.", configured=False)
        body = json.dumps({"sender": {"name": "Meridian Support", "email": sender}, "to": [{"email": to}],
                           "subject": subject, "textContent": text}).encode()
        req = urllib.request.Request(os.getenv("BREVO_URL", BREVO_URL), data=body, method="POST", headers={
            "api-key": key, "content-type": "application/json", "accept": "application/json",
            "user-agent": "meridian-support/1.0"})
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except urllib.error.HTTPError as e:
            print("email provider refused the message:", e.code, e.read()[:300])
            raise MailError("The email service refused the message. Please try again later.")
        except Exception as e:
            print("email provider unreachable:", repr(e))
            raise MailError("We could not reach the email service. Please try again in a minute.")
        return
    raise MailError("Email sending is not set up on this server.", configured=False)

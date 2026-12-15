import os
import ast
import json
from datetime import date
from dotenv import load_dotenv
load_dotenv()  # must run before auth is imported, so it can read SESSION_SECRET

from fastapi import FastAPI, HTTPException, Response, Depends, Cookie, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from google import genai
import auth
import audit
import orders
from rag import build_knowledge_base
from agent import run_agent, run_agent_stream
from tickets import list_tickets
from manager import router as manager_router

BASE = os.path.dirname(os.path.abspath(__file__))
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
kb = build_knowledge_base(client)
app = FastAPI()
app.include_router(manager_router)
orders.load_saved()  # sandbox orders of registered accounts

PER_USER = int(os.getenv("DAILY_MESSAGE_LIMIT", "40"))
GLOBAL_CAP = int(os.getenv("GLOBAL_DAILY_LIMIT", "200"))
_used = {"day": "", "total": 0, "users": {}}


def take_message(email):
    """Daily caps protect the shared AI quota. Raises 429 when a cap is reached."""
    today = date.today().isoformat()
    if _used["day"] != today:
        _used.update(day=today, total=0, users={})
    if _used["total"] >= GLOBAL_CAP:
        raise HTTPException(429, "The demo has reached its daily limit. Please try again tomorrow.")
    if _used["users"].get(email, 0) >= PER_USER:
        raise HTTPException(429, "This account has reached its daily message limit. Try another demo account or come back tomorrow.")
    _used["total"] += 1
    _used["users"][email] = _used["users"].get(email, 0) + 1

LABELS = {
    "lookup_order": "Looked up an order",
    "issue_refund": "Requested a refund",
    "escalate_ticket": "Opened a ticket",
    "check_ticket_status": "Checked a ticket",
}


class Login(BaseModel):
    email: str
    password: str


class Signup(BaseModel):
    email: str
    password: str
    name: str = ""


class Verify(BaseModel):
    email: str
    code: str


class Resend(BaseModel):
    email: str


class Chat(BaseModel):
    message: str
    previous_interaction_id: str | None = None


def parse_log(log):
    """Turn the agent's action log into structured steps for the UI."""
    steps = []
    for entry in log:
        if entry.startswith("📚"):
            names = entry.split("from:", 1)[1].strip(" []").replace("'", "")
            steps.append({"label": "Read policy documents", "detail": names, "status": "ok",
                          "raw": {"tool": "retrieve_documents", "documents": names.split(", ")}})
        elif "Called " in entry and " → " in entry:
            head, raw = entry.rsplit(" → ", 1)
            name = head.split("Called ", 1)[1].split("(", 1)[0]
            try:
                res = ast.literal_eval(raw)
            except Exception:
                res = {}
            argtxt = head.split("Called ", 1)[1]
            try:
                args = ast.literal_eval(argtxt[argtxt.index("(") + 1:-1])
            except Exception:
                args = {}
            detail = res.get("message")
            if not detail and res.get("order"):
                detail = f"{res['order']['plan']} plan, ${res['order']['amount']}"
            if not detail and res.get("ticket"):
                detail = f"{res['ticket']['id']} is {res['ticket']['status']}"
            if res.get("denied"):
                status = "denied"
            elif res.get("escalated"):
                status = "pending"
            elif res.get("success") or res.get("found"):
                status = "ok"
            else:
                status = "blocked"
            steps.append({"label": LABELS.get(name, name), "detail": (detail or "")[:180], "status": status,
                          "raw": {"tool": name, "arguments": args, "result": res}})
    return steps


def parse_trace(log):
    """Timing lines written by agent.py: 'TRACE stage|label|start_ms|duration_ms'."""
    out = []
    for entry in log:
        if entry.startswith("TRACE "):
            try:
                stage, label, start, dur = entry[6:].split("|")
                out.append({"stage": stage, "label": label, "start": int(start), "ms": int(dur)})
            except ValueError:
                continue
    return out


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE, "index.html"))


@app.post("/api/login")
def login(body: Login, response: Response):
    res = auth.login(body.email, body.password, response)
    res["orders"] = orders.orders_for(res["email"])
    return res


@app.get("/api/health")
def health(response: Response):
    """Lets the public landing page tell whether this app is awake. Carries no data."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    return {"ok": True}


@app.post("/api/signup")
def signup(body: Signup, response: Response, request: Request):
    ip = (request.headers.get("cf-connecting-ip")
          or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
          or (request.client.host if request.client else "unknown"))
    return auth.signup(body.email, body.password, body.name, response, ip)


@app.post("/api/verify")
def verify(body: Verify, response: Response):
    res = auth.verify(body.email, body.code, response)
    res["orders"] = orders.orders_for(res["email"])
    return res


@app.post("/api/resend")
def resend(body: Resend):
    return auth.resend(body.email)


@app.post("/api/logout")
def logout(response: Response, session: str | None = Cookie(None)):
    try:
        audit.log(auth.current_user(session)["email"], "logout")
    except HTTPException:
        pass
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(auth.current_user)):
    return {"email": user["email"], "role": user["role"], "orders": orders.orders_for(user["email"])}


@app.post("/api/chat")
def chat(body: Chat, user=Depends(auth.current_user)):
    take_message(user["email"])
    try:
        answer, log, iid = run_agent(
            client, kb, body.message,
            previous_interaction_id=body.previous_interaction_id,
            customer_email=user["email"],  # from the signed cookie, never from the request
        )
    except Exception as e:
        busy = any(s in str(e).lower() for s in ("429", "rate limit", "too_many"))
        raise HTTPException(
            503 if busy else 500,
            "The AI service is at its request limit. Wait a minute, then send again." if busy
            else "The server hit an error. Check the terminal for details.",
        )
    return {"answer": answer, "steps": parse_log(log), "trace": parse_trace(log), "interaction_id": iid}


@app.post("/api/chat/stream")
def chat_stream(body: Chat, user=Depends(auth.current_user)):
    """Same as /api/chat, but streams the reply as server-sent events while the model writes it."""
    take_message(user["email"])

    def events():
        try:
            for ev in run_agent_stream(
                client, kb, body.message,
                previous_interaction_id=body.previous_interaction_id,
                customer_email=user["email"],  # from the signed cookie, never from the request
            ):
                if ev["type"] == "done":
                    ev = {"type": "done", "answer": ev["answer"], "steps": parse_log(ev["log"]),
                          "trace": parse_trace(ev["log"]), "interaction_id": ev["interaction_id"],
                          "server_ttft_ms": ev.get("ttft_ms")}
                yield "data: " + json.dumps(ev) + "\n\n"
        except Exception as e:
            print("stream error:", repr(e))
            busy = any(s in str(e).lower() for s in ("429", "rate limit", "too_many"))
            msg = ("The AI service is at its request limit. Wait a minute, then send again." if busy
                   else "The server hit an error. Check the terminal for details.")
            yield "data: " + json.dumps({"type": "error", "message": msg}) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/defense")
def defense(user=Depends(auth.current_user)):
    """Aggregate counts of what the system refused, read from the audit log. No names or details."""
    events = audit.recent(limit=5000)
    tools = ("lookup_order", "issue_refund", "escalate_ticket", "check_ticket_status")

    def count(test):
        return sum(1 for e in events if test(e))

    out = {
        "denied": count(lambda e: e["action"] in tools and e["outcome"] == "denied"),
        "blocked": count(lambda e: e["action"] == "issue_refund" and e["outcome"] == "blocked"),
        "sign_in": count(lambda e: e["action"] in ("login_failed", "login_locked")),
        "held": count(lambda e: e["action"] == "issue_refund" and e["outcome"] == "pending"),
    }
    out["total"] = out["denied"] + out["blocked"] + out["sign_in"]
    out["mine"] = count(lambda e: e["actor"].lower() == user["email"].lower()
                        and e["outcome"] in ("denied", "blocked") and e["action"] in tools)
    return out


@app.get("/api/tickets")
def tickets(user=Depends(auth.current_user)):
    keys = ("id", "status", "kind", "order_id", "amount", "manager_note")
    return [{k: t[k] for k in keys} for t in list_tickets(customer_email=user["email"])]

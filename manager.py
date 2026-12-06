import os
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from tickets import list_tickets, get_ticket, resolve_ticket
from auth import require_manager
import audit
import db
import ledger
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
router = APIRouter()


class Resolve(BaseModel):
    id: str
    status: str
    note: str = ""


@router.get("/manager")
def page():
    return FileResponse(os.path.join(BASE, "manager.html"))


@router.get("/api/manager/tickets")
def all_tickets(user=Depends(require_manager)):
    return list_tickets()


@router.get("/api/manager/audit")
def audit_log(actor: str = "", action: str = "", limit: int = 200, user=Depends(require_manager)):
    return audit.recent(limit=max(1, min(limit, 500)), actor=actor or None, action=action or None)


TOOLS = ("lookup_order", "issue_refund", "escalate_ticket", "check_ticket_status")


@router.get("/api/manager/overview")
def overview(user=Depends(require_manager)):
    ts = list_tickets()
    events = audit.recent(limit=5000)
    refunds = [t for t in ts if t["kind"] == "refund_request"]
    rows, _ = db.run(ledger.LEDGER_FILE, "SELECT COALESCE(SUM(amount),0) AS t, COUNT(*) AS n FROM refunds")

    def part(status):
        sel = [t for t in refunds if t["status"] == status]
        return len(sel), round(sum(t["amount"] or 0 for t in sel), 2)

    fmt, mins = "%Y-%m-%d %H:%M:%S", []
    for t in ts:
        if t["resolved_at"]:
            gap = datetime.strptime(t["resolved_at"], fmt) - datetime.strptime(t["created_at"], fmt)
            mins.append(gap.total_seconds() / 60)
    (ap_n, ap_amt), (pe_n, pe_amt), (de_n, de_amt) = part("approved"), part("pending"), part("denied")
    return {
        "refund_requests": rows[0]["n"] + len(refunds),
        "auto_count": rows[0]["n"], "auto_amount": round(rows[0]["t"], 2),
        "approved_count": ap_n, "approved_amount": ap_amt,
        "pending_count": pe_n, "pending_amount": pe_amt,
        "denied_count": de_n, "denied_amount": de_amt,
        "avg_decision_minutes": round(sum(mins) / len(mins), 1) if mins else None,
        "failed_logins": sum(e["action"] in ("login_failed", "login_locked") for e in events),
        "access_denied": sum(e["outcome"] == "denied" and e["action"] in TOOLS for e in events),
        "events": len(events),
    }


@router.post("/api/manager/resolve")
def resolve(body: Resolve, user=Depends(require_manager)):
    t = get_ticket(body.id)
    if not t:
        raise HTTPException(404, "Ticket not found.")
    if t["status"] != "pending":
        raise HTTPException(409, "This ticket was already handled.")
    allowed = ("approved", "denied") if t["kind"] == "refund_request" else ("resolved",)
    if body.status not in allowed:
        raise HTTPException(400, "That action does not apply to this ticket.")
    done = resolve_ticket(t["id"], body.status, body.note.strip()[:300])
    audit.log(user["email"], f"ticket_{body.status}", t["id"], "ok",
              {"customer": t["customer_email"], "amount": t["amount"], "order": t["order_id"], "note": done["manager_note"]})
    return done

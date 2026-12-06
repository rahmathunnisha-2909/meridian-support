import json
from datetime import datetime
import db

AUDIT_FILE = "support.db"  # path of the SQLite database (tests point this at a temp file)


def outcome_of(result):
    """Classify a tool result as ok / pending / denied / blocked."""
    if result.get("denied"):
        return "denied"
    if result.get("escalated"):
        return "pending"
    if result.get("success") or result.get("found"):
        return "ok"
    return "blocked"


def log(actor, action, target="", outcome="ok", detail=None):
    """Append one event. The audit table rejects updates and deletes at the database level."""
    try:
        db.run(AUDIT_FILE,
               "INSERT INTO audit(at,actor,action,target,outcome,detail) VALUES(?,?,?,?,?,?)",
               (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), actor or "anonymous", action,
                str(target or ""), outcome, json.dumps(detail or {}, default=str)), write=True)
    except Exception as e:  # never let logging break a customer's request
        print("audit log write failed:", e)


def recent(limit=200, actor=None, action=None):
    sql, args = "SELECT * FROM audit WHERE 1=1", []
    if actor:
        sql += " AND lower(actor)=lower(?)"
        args.append(actor)
    if action:
        sql += " AND action=?"
        args.append(action)
    rows, _ = db.run(AUDIT_FILE, sql + " ORDER BY id DESC LIMIT ?", args + [limit])
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
    return rows

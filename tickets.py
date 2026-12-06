from datetime import datetime
import db

TICKETS_FILE = "support.db"  # path of the SQLite database (tests point this at a temp file)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _shape(row):
    if not row:
        return None
    row["id"] = f"TKT-{1000 + row.pop('num')}"
    return row


def _num(ticket_id):
    t = (ticket_id or "").strip().upper()
    if t.startswith("TKT-") and t[4:].isdigit():
        return int(t[4:]) - 1000
    return None


def create_ticket(kind, customer_email, reason, order_id=None, amount=None):
    _, num = db.run(
        TICKETS_FILE,
        "INSERT INTO tickets(kind,status,customer_email,order_id,amount,reason,created_at) VALUES(?,?,?,?,?,?,?)",
        (kind, "pending", customer_email or "unknown", order_id, amount, reason, _now()), write=True)
    return get_ticket(f"TKT-{1000 + num}")


def get_ticket(ticket_id):
    n = _num(ticket_id)
    if n is None:
        return None
    rows, _ = db.run(TICKETS_FILE, "SELECT * FROM tickets WHERE num=?", (n,))
    return _shape(rows[0]) if rows else None


def list_tickets(status=None, customer_email=None):
    sql, args = "SELECT * FROM tickets WHERE 1=1", []
    if status:
        sql += " AND status=?"
        args.append(status)
    if customer_email:
        sql += " AND lower(customer_email)=lower(?)"
        args.append(customer_email)
    rows, _ = db.run(TICKETS_FILE, sql + " ORDER BY num DESC", args)
    return [_shape(r) for r in rows]


def resolve_ticket(ticket_id, new_status, manager_note=""):
    n = _num(ticket_id)
    if n is None:
        return None
    db.run(TICKETS_FILE, "UPDATE tickets SET status=?, manager_note=?, resolved_at=? WHERE num=?",
           (new_status, manager_note, _now(), n), write=True)
    return get_ticket(ticket_id)

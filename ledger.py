from datetime import datetime
import db

LEDGER_FILE = "support.db"  # path of the SQLite database (tests point this at a temp file)


def record_instant_refund(order_id, amount):
    """Remember a refund that was processed automatically (no human involved)."""
    db.run(LEDGER_FILE, "INSERT INTO refunds(order_id,amount,at) VALUES(?,?,?)",
           (order_id, round(amount, 2), datetime.now().strftime("%Y-%m-%d %H:%M:%S")), write=True)


def instant_total(order_id):
    """Total automatically refunded so far on this order."""
    rows, _ = db.run(LEDGER_FILE, "SELECT COALESCE(SUM(amount),0) AS t FROM refunds WHERE order_id=?", (order_id,))
    return round(rows[0]["t"], 2)

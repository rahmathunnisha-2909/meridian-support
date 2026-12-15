import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    num INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL, status TEXT NOT NULL, customer_email TEXT,
    order_id TEXT, amount REAL, reason TEXT, manager_note TEXT DEFAULT '',
    created_at TEXT, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS refunds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, amount REAL NOT NULL, at TEXT
);
CREATE TABLE IF NOT EXISTS users (
    email TEXT PRIMARY KEY, name TEXT, salt TEXT, hash TEXT, created_at TEXT, verified INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT, customer TEXT, plan TEXT, amount REAL, status TEXT DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS email_codes (
    email TEXT PRIMARY KEY, salt TEXT, hash TEXT, expires REAL, attempts INTEGER DEFAULT 0,
    last_sent REAL, window_start REAL, window_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, target TEXT DEFAULT '', outcome TEXT DEFAULT 'ok', detail TEXT DEFAULT '{}'
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""


def run(path, sql, args=(), write=False):
    """Run one statement on the database at `path`. Returns (rows as dicts, last row id)."""
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(SCHEMA)
        if "verified" not in [r[1] for r in con.execute("PRAGMA table_info(users)")]:
            con.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 1")  # accounts from before verification stay verified
        cur = con.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        if write:
            con.commit()
        return rows, cur.lastrowid
    finally:
        con.close()

import sqlite3
from datetime import datetime

DB_PATH = "bot.db"


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            status TEXT DEFAULT 'free',
            assigned_admin INTEGER,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            admin_id INTEGER,
            sender TEXT,
            text TEXT,
            timestamp TEXT
        );
        CREATE TABLE IF NOT EXISTS admins (
            admin_id INTEGER PRIMARY KEY,
            role TEXT,
            added_by INTEGER,
            added_at TEXT
        );
        CREATE TABLE IF NOT EXISTS broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER,
            text TEXT,
            sent_count INTEGER,
            timestamp TEXT
        );
        CREATE TABLE IF NOT EXISTS blocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            reason_point TEXT,
            reason_text TEXT,
            blocked_by INTEGER,
            blocked_at TEXT
        );
    """)
    conn.commit()
    conn.close()


# ---------- users ----------
def get_user(user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def upsert_user(user_id, username, first_name):
    conn = get_conn()
    existing = conn.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,)).fetchone()
    now = datetime.utcnow().isoformat(timespec="seconds")
    if existing:
        conn.execute(
            "UPDATE users SET username=?, first_name=? WHERE user_id=?",
            (username, first_name, user_id),
        )
    else:
        conn.execute(
            "INSERT INTO users (user_id, username, first_name, status, created_at) VALUES (?, ?, ?, 'free', ?)",
            (user_id, username, first_name, now),
        )
    conn.commit()
    conn.close()


def set_user_status(user_id, status, assigned_admin=None):
    conn = get_conn()
    conn.execute(
        "UPDATE users SET status=?, assigned_admin=? WHERE user_id=?",
        (status, assigned_admin, user_id),
    )
    conn.commit()
    conn.close()


def get_user_status(user_id):
    conn = get_conn()
    row = conn.execute("SELECT status FROM users WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return row["status"] if row else None


def list_active_users():
    """Пользователи free/in_dialog (для /user)."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT u.user_id, u.username, u.first_name, u.status,
               (SELECT text FROM messages m WHERE m.user_id=u.user_id
                ORDER BY m.id DESC LIMIT 1) AS last_msg
        FROM users u
        WHERE u.status IN ('free','in_dialog')
        ORDER BY u.user_id
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_all_users_ids_not_blocked():
    conn = get_conn()
    rows = conn.execute("SELECT user_id FROM users WHERE status != 'blocked'").fetchall()
    conn.close()
    return [r["user_id"] for r in rows]


# ---------- messages ----------
def save_message(user_id, admin_id, sender, text):
    conn = get_conn()
    now = datetime.utcnow().isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO messages (user_id, admin_id, sender, text, timestamp) VALUES (?, ?, ?, ?, ?)",
        (user_id, admin_id, sender, text, now),
    )
    conn.commit()
    conn.close()


def get_history(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM messages WHERE user_id=? ORDER BY id ASC", (user_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------- admins ----------
def is_owner(user_id, owner_id):
    return int(user_id) == int(owner_id)


def is_admin(user_id):
    conn = get_conn()
    row = conn.execute("SELECT admin_id FROM admins WHERE admin_id=?", (user_id,)).fetchone()
    conn.close()
    return bool(row)


def get_role(user_id, owner_id):
    if is_owner(user_id, owner_id):
        return "owner"
    if is_admin(user_id):
        return "admin"
    return None


def add_admin(admin_id, added_by):
    conn = get_conn()
    now = datetime.utcnow().isoformat(timespec="seconds")
    conn.execute(
        "INSERT OR REPLACE INTO admins (admin_id, role, added_by, added_at) VALUES (?, 'admin', ?, ?)",
        (admin_id, added_by, now),
    )
    conn.commit()
    conn.close()


def remove_admin(admin_id):
    conn = get_conn()
    conn.execute("DELETE FROM admins WHERE admin_id=?", (admin_id,))
    conn.commit()
    conn.close()


def list_admins():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM admins ORDER BY admin_id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def all_admin_ids():
    conn = get_conn()
    rows = conn.execute("SELECT admin_id FROM admins").fetchall()
    conn.close()
    return [r["admin_id"] for r in rows]


# ---------- blocks ----------
def block_user(user_id, reason_point, reason_text, blocked_by):
    conn = get_conn()
    now = datetime.utcnow().isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO blocks (user_id, reason_point, reason_text, blocked_by, blocked_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, reason_point, reason_text, blocked_by, now),
    )
    conn.execute("UPDATE users SET status='blocked', assigned_admin=NULL WHERE user_id=?", (user_id,))
    conn.commit()
    conn.close()


def unblock_user(user_id):
    conn = get_conn()
    conn.execute("DELETE FROM blocks WHERE user_id=?", (user_id,))
    conn.execute("UPDATE users SET status='free', assigned_admin=NULL WHERE user_id=?", (user_id,))
    conn.commit()
    conn.close()


def get_block_info(user_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM blocks WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def list_blocked():
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT b.*, u.username, u.first_name
        FROM blocks b LEFT JOIN users u ON u.user_id=b.user_id
        ORDER BY b.id DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------- broadcasts ----------
def save_broadcast(admin_id, text, sent_count):
    conn = get_conn()
    now = datetime.utcnow().isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO broadcasts (admin_id, text, sent_count, timestamp) VALUES (?, ?, ?, ?)",
        (admin_id, text, sent_count, now),
    )
    conn.commit()
    conn.close()


# ---------- active dialogs (для /all) ----------
def list_active_dialogs():
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT u.user_id, u.username, u.first_name, u.assigned_admin,
               (SELECT text FROM messages m WHERE m.user_id=u.user_id
                ORDER BY m.id DESC LIMIT 1) AS last_msg
        FROM users u
        WHERE u.status='in_dialog' AND u.assigned_admin IS NOT NULL
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
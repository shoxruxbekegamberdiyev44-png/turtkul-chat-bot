import datetime
import os
import sqlite3
import time

DB_PATH = os.getenv("DB_PATH", "tanishuv.db")
_dir = os.path.dirname(DB_PATH)
if _dir:
    os.makedirs(_dir, exist_ok=True)

conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.row_factory = sqlite3.Row


def now() -> int:
    return int(time.time())


def cur_year() -> int:
    return datetime.datetime.now().year


def init():
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY,
            username TEXT,
            name TEXT,
            gender TEXT,
            birth_year INTEGER,
            city TEXT,
            about TEXT,
            looking TEXT,
            photo TEXT,
            min_age INTEGER DEFAULT 14,
            max_age INTEGER DEFAULT 80,
            same_city INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            banned INTEGER DEFAULT 0,
            created INTEGER
        );
        CREATE TABLE IF NOT EXISTS likes(
            from_id INTEGER,
            to_id INTEGER,
            created INTEGER,
            PRIMARY KEY(from_id, to_id)
        );
        CREATE TABLE IF NOT EXISTS skips(
            from_id INTEGER,
            to_id INTEGER,
            PRIMARY KEY(from_id, to_id)
        );
        CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_id INTEGER,
            to_id INTEGER,
            kind TEXT,
            content TEXT,
            file_id TEXT,
            created INTEGER
        );
        CREATE TABLE IF NOT EXISTS reports(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_id INTEGER,
            to_id INTEGER,
            reason TEXT,
            created INTEGER
        );
        CREATE TABLE IF NOT EXISTS admins(
            id INTEGER PRIMARY KEY,
            spy INTEGER DEFAULT 1
        );
        """
    )
    conn.commit()


# ---------- users ----------
def save_user(uid, username, name, gender, birth_year, city, about, looking, photo):
    conn.execute(
        """INSERT INTO users(id, username, name, gender, birth_year, city, about, looking, photo, created)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET
             username=excluded.username,
             name=excluded.name,
             gender=excluded.gender,
             birth_year=excluded.birth_year,
             city=excluded.city,
             about=excluded.about,
             looking=excluded.looking,
             photo=excluded.photo,
             active=1""",
        (uid, username, name, gender, birth_year, city, about, looking, photo, now()),
    )
    conn.commit()


def update_photo(uid, photo):
    conn.execute("UPDATE users SET photo=? WHERE id=?", (photo, uid))
    conn.commit()


def update_about(uid, about):
    conn.execute("UPDATE users SET about=? WHERE id=?", (about, uid))
    conn.commit()


def set_filter(uid, min_age: int, max_age: int, same_city: int):
    conn.execute(
        "UPDATE users SET min_age=?, max_age=?, same_city=? WHERE id=?",
        (min_age, max_age, same_city, uid),
    )
    conn.commit()


def get_user(uid):
    return conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def touch_username(uid, username):
    conn.execute("UPDATE users SET username=? WHERE id=?", (username, uid))
    conn.commit()


def set_active(uid, active: bool):
    conn.execute("UPDATE users SET active=? WHERE id=?", (int(active), uid))
    conn.commit()


def set_banned(uid, banned: bool):
    conn.execute("UPDATE users SET banned=? WHERE id=?", (int(banned), uid))
    conn.commit()


def is_banned(uid) -> bool:
    r = conn.execute("SELECT banned FROM users WHERE id=?", (uid,)).fetchone()
    return bool(r and r["banned"])


def delete_user(uid):
    conn.execute("DELETE FROM users WHERE id=?", (uid,))
    conn.execute("DELETE FROM likes WHERE from_id=? OR to_id=?", (uid, uid))
    conn.execute("DELETE FROM skips WHERE from_id=? OR to_id=?", (uid, uid))
    conn.commit()


def all_user_ids():
    return [r["id"] for r in conn.execute("SELECT id FROM users WHERE banned=0")]


def recent_users(limit=15):
    return conn.execute("SELECT * FROM users ORDER BY created DESC LIMIT ?", (limit,)).fetchall()


def users_by_gender(gender: str, limit: int = 12, offset: int = 0):
    return conn.execute(
        "SELECT * FROM users WHERE gender=? ORDER BY created DESC LIMIT ? OFFSET ?",
        (gender, limit, offset),
    ).fetchall()


def count_by_gender(gender: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE gender=?", (gender,)).fetchone()[0]


# ---------- browse / likes ----------
def next_candidate(uid):
    me = get_user(uid)
    if not me:
        return None
    y = cur_year()
    max_birth_year = y - (me["min_age"] or 14)
    min_birth_year = y - (me["max_age"] or 80)

    sql = """SELECT * FROM users
             WHERE id!=? AND active=1 AND banned=0 AND photo IS NOT NULL
             AND birth_year BETWEEN ? AND ?
             AND id NOT IN (SELECT to_id FROM likes WHERE from_id=?)
             AND id NOT IN (SELECT to_id FROM skips WHERE from_id=?)
             AND (looking='any' OR looking=?)"""
    params = [uid, min_birth_year, max_birth_year, uid, uid, me["gender"]]
    if me["looking"] in ("m", "f"):
        sql += " AND gender=?"
        params.append(me["looking"])
    if me["same_city"]:
        sql += " AND LOWER(TRIM(city))=LOWER(TRIM(?))"
        params.append(me["city"])
    sql += " ORDER BY RANDOM() LIMIT 1"
    return conn.execute(sql, params).fetchone()


def add_like(from_id, to_id) -> bool:
    """Layk qo'shadi. O'zaro layk (match) bo'lsa True qaytaradi."""
    conn.execute("INSERT OR IGNORE INTO likes VALUES(?,?,?)", (from_id, to_id, now()))
    conn.execute("DELETE FROM skips WHERE from_id=? AND to_id=?", (from_id, to_id))
    conn.commit()
    return has_like(to_id, from_id)


def has_like(from_id, to_id) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (from_id, to_id)
        ).fetchone()
        is not None
    )


def add_skip(from_id, to_id):
    conn.execute("INSERT OR IGNORE INTO skips VALUES(?,?)", (from_id, to_id))
    conn.commit()


def clear_skips(uid):
    conn.execute("DELETE FROM skips WHERE from_id=?", (uid,))
    conn.commit()


def likers(uid, limit=100):
    return conn.execute(
        """SELECT u.*, l.created AS liked_at
           FROM likes l JOIN users u ON u.id=l.from_id
           WHERE l.to_id=? AND u.banned=0
           ORDER BY l.created DESC LIMIT ?""",
        (uid, limit),
    ).fetchall()


def likes_count(uid) -> int:
    return conn.execute("SELECT COUNT(*) FROM likes WHERE to_id=?", (uid,)).fetchone()[0]


def matches(uid):
    return conn.execute(
        """SELECT u.* FROM likes a
           JOIN likes b ON a.to_id=b.from_id AND b.to_id=a.from_id
           JOIN users u ON u.id=a.to_id
           WHERE a.from_id=? AND u.banned=0
           ORDER BY a.created DESC LIMIT 50""",
        (uid,),
    ).fetchall()


def top(limit=10):
    return conn.execute(
        """SELECT u.*, COUNT(l.from_id) AS cnt
           FROM users u JOIN likes l ON l.to_id=u.id
           WHERE u.banned=0 AND u.active=1
           GROUP BY u.id ORDER BY cnt DESC LIMIT ?""",
        (limit,),
    ).fetchall()


# ---------- messages ----------
def log_message(from_id, to_id, kind, content, file_id) -> int:
    cur = conn.execute(
        "INSERT INTO messages(from_id, to_id, kind, content, file_id, created) VALUES(?,?,?,?,?,?)",
        (from_id, to_id, kind, content, file_id, now()),
    )
    conn.commit()
    return cur.lastrowid


_MSG_SELECT = """SELECT m.*, f.name AS from_name, f.username AS from_user,
                        t.name AS to_name, t.username AS to_user
                 FROM messages m
                 LEFT JOIN users f ON f.id=m.from_id
                 LEFT JOIN users t ON t.id=m.to_id"""


def last_messages(limit=25):
    rows = conn.execute(_MSG_SELECT + " ORDER BY m.id DESC LIMIT ?", (limit,)).fetchall()
    return list(reversed(rows))


def chat_between(a, b, limit=50):
    rows = conn.execute(
        _MSG_SELECT
        + """ WHERE (m.from_id=? AND m.to_id=?) OR (m.from_id=? AND m.to_id=?)
              ORDER BY m.id DESC LIMIT ?""",
        (a, b, b, a, limit),
    ).fetchall()
    return list(reversed(rows))


def user_messages(uid, limit=30):
    rows = conn.execute(
        _MSG_SELECT + " WHERE m.from_id=? OR m.to_id=? ORDER BY m.id DESC LIMIT ?",
        (uid, uid, limit),
    ).fetchall()
    return list(reversed(rows))


def get_message(mid):
    return conn.execute(_MSG_SELECT + " WHERE m.id=?", (mid,)).fetchone()


def feed_candidates(uid, limit=15):
    me = get_user(uid)
    if not me:
        return []
    y = cur_year()
    max_birth_year = y - (me["min_age"] or 14)
    min_birth_year = y - (me["max_age"] or 80)

    sql = """SELECT * FROM users
             WHERE id!=? AND active=1 AND banned=0 AND photo IS NOT NULL
             AND birth_year BETWEEN ? AND ?
             AND id NOT IN (SELECT to_id FROM likes WHERE from_id=?)
             AND id NOT IN (SELECT to_id FROM skips WHERE from_id=?)
             AND (looking='any' OR looking=?)"""
    params = [uid, min_birth_year, max_birth_year, uid, uid, me["gender"]]
    if me["looking"] in ("m", "f"):
        sql += " AND gender=?"
        params.append(me["looking"])
    if me["same_city"]:
        sql += " AND LOWER(TRIM(city))=LOWER(TRIM(?))"
        params.append(me["city"])
    sql += " ORDER BY RANDOM() LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def chat_partners(uid, limit=40):
    return conn.execute(
        """SELECT u.*, lm.content AS last_content, lm.kind AS last_kind,
                  lm.from_id AS last_from, lm.created AS last_time
           FROM (
               SELECT CASE WHEN from_id=? THEN to_id ELSE from_id END AS peer_id,
                      MAX(id) AS max_id
               FROM messages
               WHERE from_id=? OR to_id=?
               GROUP BY peer_id
           ) sub
           JOIN messages lm ON lm.id=sub.max_id
           JOIN users u ON u.id=sub.peer_id
           WHERE u.banned=0
           ORDER BY lm.id DESC
           LIMIT ?""",
        (uid, uid, uid, limit),
    ).fetchall()


# ---------- reports ----------
def add_report(from_id, to_id, reason="Nomaqbul anketa/xabar"):
    conn.execute(
        "INSERT INTO reports(from_id, to_id, reason, created) VALUES(?,?,?,?)",
        (from_id, to_id, reason, now()),
    )
    conn.commit()


def reports_summary(limit=15):
    return conn.execute(
        """SELECT r.to_id, u.name, COUNT(*) AS cnt, MAX(r.created) AS last
           FROM reports r LEFT JOIN users u ON u.id=r.to_id
           GROUP BY r.to_id ORDER BY last DESC LIMIT ?""",
        (limit,),
    ).fetchall()


# ---------- admins ----------
def add_admin(uid):
    conn.execute("INSERT OR IGNORE INTO admins(id) VALUES(?)", (uid,))
    conn.commit()


def remove_admin(uid):
    conn.execute("DELETE FROM admins WHERE id=?", (uid,))
    conn.commit()


def is_admin(uid) -> bool:
    return conn.execute("SELECT 1 FROM admins WHERE id=?", (uid,)).fetchone() is not None


def admins():
    return [r["id"] for r in conn.execute("SELECT id FROM admins")]


def spy_admins():
    return [r["id"] for r in conn.execute("SELECT id FROM admins WHERE spy=1")]


def get_spy(uid) -> bool:
    r = conn.execute("SELECT spy FROM admins WHERE id=?", (uid,)).fetchone()
    return bool(r and r["spy"])


def toggle_spy(uid) -> bool:
    conn.execute("UPDATE admins SET spy=1-spy WHERE id=?", (uid,))
    conn.commit()
    return get_spy(uid)


# ---------- stats ----------
def stats():
    q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]
    day_ago = now() - 86400
    return {
        "users": q("SELECT COUNT(*) FROM users"),
        "boys": q("SELECT COUNT(*) FROM users WHERE gender='m'"),
        "girls": q("SELECT COUNT(*) FROM users WHERE gender='f'"),
        "new24": q("SELECT COUNT(*) FROM users WHERE created>=?", day_ago),
        "banned": q("SELECT COUNT(*) FROM users WHERE banned=1"),
        "likes": q("SELECT COUNT(*) FROM likes"),
        "matches": q(
            "SELECT COUNT(*) FROM likes a JOIN likes b ON a.to_id=b.from_id AND b.to_id=a.from_id"
        )
        // 2,
        "messages": q("SELECT COUNT(*) FROM messages"),
        "messages24": q("SELECT COUNT(*) FROM messages WHERE created>=?", day_ago),
        "reports": q("SELECT COUNT(*) FROM reports"),
    }

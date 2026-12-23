"""تخزين مكتبة التقارير والجدولة (SQLite). مؤقت على Streamlit Cloud: يُمسح عند إعادة التشغيل."""
import json
import os
import sqlite3
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.getenv("DATA_DIR", os.path.join(ROOT, "data"))
DB = os.path.join(DATA, "ejada.db")


def _c():
    os.makedirs(os.path.join(DATA, "reports"), exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, title TEXT,"
              " bank TEXT, rdate TEXT, filename TEXT, path TEXT, rows INTEGER, created REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, bank TEXT,"
              " to_json TEXT, cc_json TEXT, next_run REAL, daily INTEGER, active INTEGER, chat INTEGER,"
              " last_status TEXT, created REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, employee TEXT, role TEXT, text TEXT, ts REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS chats (employee TEXT PRIMARY KEY, chat_id INTEGER, ts REAL)")
    return c


def save_report(res, kind):
    with _c() as c:
        n = int(time.time() * 1000)
        path = os.path.join(DATA, "reports", f"{n}_{res['filename']}")
        with open(path, "wb") as f:
            f.write(res["xlsx"])
        c.execute("INSERT INTO reports (kind,title,bank,rdate,filename,path,rows,created) VALUES (?,?,?,?,?,?,?,?)",
                  (kind, res["title"], res["bank"], res["rdate"], res["filename"], path, res["rows"], time.time()))
    from services import board
    board.publish(res, kind)      # يظهر في صفحة المحصلين
    return path


def list_reports(limit=20):
    with _c() as c:
        return [dict(r) for r in c.execute("SELECT * FROM reports ORDER BY id DESC LIMIT ?", (limit,))]


def add_schedule(kind, bank, to, cc, next_run, daily, chat):
    with _c() as c:
        cur = c.execute("INSERT INTO schedules (kind,bank,to_json,cc_json,next_run,daily,active,chat,created)"
                        " VALUES (?,?,?,?,?,?,1,?,?)", (kind, bank, json.dumps(to), json.dumps(cc), next_run, int(daily), chat, time.time()))
        return cur.lastrowid


def list_schedules(active_only=True):
    with _c() as c:
        q = "SELECT * FROM schedules" + (" WHERE active=1" if active_only else "") + " ORDER BY id"
        out = []
        for r in c.execute(q):
            d = dict(r)
            d["to"], d["cc"] = json.loads(d.pop("to_json")), json.loads(d.pop("cc_json"))
            out.append(d)
        return out


def due_schedules(now):
    return [s for s in list_schedules() if s["next_run"] <= now]


def finish_schedule(sid, status, now):
    with _c() as c:
        r = c.execute("SELECT next_run, daily FROM schedules WHERE id=?", (sid,)).fetchone()
        if not r:
            return
        if r["daily"]:
            nxt = r["next_run"]
            while nxt <= now:
                nxt += 86400
            c.execute("UPDATE schedules SET next_run=?, last_status=? WHERE id=?", (nxt, status, sid))
        else:
            c.execute("UPDATE schedules SET active=0, last_status=? WHERE id=?", (status, sid))


def cancel_schedule(sid):
    with _c() as c:
        return c.execute("UPDATE schedules SET active=0 WHERE id=? AND active=1", (sid,)).rowcount


def set_status(sid, status):
    with _c() as c:
        c.execute("UPDATE schedules SET last_status=? WHERE id=?", (status[:300], sid))


def add_message(emp, role, text):
    with _c() as c:
        c.execute("INSERT INTO messages (employee,role,text,ts) VALUES (?,?,?,?)", (emp, role, str(text)[:3500], time.time()))
        c.execute("DELETE FROM messages WHERE employee=? AND id NOT IN (SELECT id FROM messages WHERE employee=? ORDER BY id DESC LIMIT 200)", (emp, emp))


def recent_messages(emp, limit=40):
    with _c() as c:
        rows = c.execute("SELECT role,text,ts FROM messages WHERE employee=? ORDER BY id DESC LIMIT ?", (emp, limit)).fetchall()
    return [{"r": r["role"], "t": r["text"], "c": int(r["ts"])} for r in reversed(rows)]


def remember_chat(emp, chat_id):
    with _c() as c:
        c.execute("INSERT OR REPLACE INTO chats (employee,chat_id,ts) VALUES (?,?,?)", (emp, int(chat_id), time.time()))


def get_chat(emp):
    with _c() as c:
        r = c.execute("SELECT chat_id FROM chats WHERE employee=?", (emp,)).fetchone()
    return r["chat_id"] if r else None


def kv_get(k, default=None):
    with _c() as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def kv_set(k, v):
    with _c() as c:
        c.execute("INSERT OR REPLACE INTO kv (k,v) VALUES (?,?)", (k, str(v)))

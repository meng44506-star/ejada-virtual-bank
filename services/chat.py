"""الشات الجماعي. الرسائل في القاعدة (services/db.py)، ونسخة من أحدثها في الذاكرة حتى لا تُقرأ القاعدة مع كل تحديث."""
import re
import threading
import time

from services import db

MAX_LEN = 1000
CACHE = 1000        # أحدث الرسائل المحفوظة في الذاكرة
MAX_SHOWN = 5000    # أقصى عدد يُعرض عند الضغط على «رسائل أقدم»
_lock = threading.RLock()
_state = {"src": None, "msgs": [], "total": 0, "reads": {}}
_COLS = "id,cid,username,name,text,ts"


def _msg(r):
    return {"i": int(r[0]), "k": r[1], "u": r[2], "n": r[3], "t": r[4], "c": float(r[5])}


def _load():
    src = db.enabled()
    if _state["src"] == src:
        return
    rows = db.run(f"SELECT {_COLS} FROM chat_messages ORDER BY id DESC LIMIT %s", (CACHE,), True)
    total = db.run("SELECT COUNT(*) FROM chat_messages", (), True)[0][0]
    reads = dict(db.run("SELECT username,last_id FROM chat_reads", (), True))
    _state.update(src=src, msgs=[_msg(r) for r in reversed(rows)], total=int(total), reads=reads)


def send(username, name, cid, text):
    """يحفظ رسالة. تكرار نفس cid لا يكررها."""
    text = str(text or "").strip()[:MAX_LEN]
    cid = str(cid or "")
    if not text or not re.fullmatch(r"[\w-]{6,60}", cid):
        return
    cid = f"{username}:{cid}"
    with _lock:
        _load()
        if any(m["k"] == cid for m in _state["msgs"][-200:]):
            return
        db.run("INSERT INTO chat_messages (cid,username,name,text,ts) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (cid) DO NOTHING",
               (cid, username, name, text, time.time()))
        r = db.run(f"SELECT {_COLS} FROM chat_messages WHERE cid=%s", (cid,), True)
        _state["msgs"].append(_msg(r[0]))
        _state["total"] += 1
        del _state["msgs"][:-CACHE]


def mark_read(username, last_id):
    with _lock:
        _load()
        top = _state["msgs"][-1]["i"] if _state["msgs"] else 0
        last_id = min(int(last_id), top)
        if last_id <= _state["reads"].get(username, 0):
            return
        db.run("INSERT INTO chat_reads (username,last_id) VALUES (%s,%s)"
               " ON CONFLICT (username) DO UPDATE SET last_id=excluded.last_id", (username, last_id))
        _state["reads"][username] = last_id


def view(username, limit=0):
    """أحدث الرسائل (limit=0 للعداد فقط)، وعدد غير المقروء."""
    with _lock:
        _load()
        seen = _state["reads"].get(username, 0)
        unread = sum(1 for m in _state["msgs"] if m["i"] > seen and m["u"] != username)
        limit = max(0, min(int(limit), MAX_SHOWN))
        if limit > len(_state["msgs"]) and _state["total"] > len(_state["msgs"]):
            rows = db.run(f"SELECT {_COLS} FROM chat_messages ORDER BY id DESC LIMIT %s", (limit,), True)
            msgs = [_msg(r) for r in reversed(rows)]
        else:
            msgs = _state["msgs"][-limit:] if limit else []
        return {"msgs": msgs, "total": _state["total"], "unread": unread, "seen": seen}

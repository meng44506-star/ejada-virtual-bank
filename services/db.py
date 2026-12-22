"""التخزين الدائم للشات وحسابات المشرفين.

- لو DATABASE_URL موجود في Secrets: قاعدة PostgreSQL خارجية (مثل Neon)، ولا يضيع شيء عند إعادة تشغيل التطبيق.
- لو غير موجود: ملف SQLite محلي، وStreamlit Cloud يمسحه عند إعادة التشغيل.
لا يوجد تحويل صامت من الأولى للثانية: لو تعذر الاتصال بالقاعدة يظهر خطأ، حتى لا تُكتب رسائل في مكان مؤقت.
"""
import os
import sqlite3
import threading

from services import store

_lock = threading.RLock()
_conn = None
_ready = None


class DBError(Exception):
    pass


def enabled():
    return bool(os.getenv("DATABASE_URL", "").strip())


def _schema(serial):
    return (
        f"CREATE TABLE IF NOT EXISTS chat_messages (id {serial}, cid TEXT UNIQUE NOT NULL, username TEXT NOT NULL,"
        " name TEXT NOT NULL, text TEXT NOT NULL, ts DOUBLE PRECISION NOT NULL)",
        "CREATE TABLE IF NOT EXISTS chat_reads (username TEXT PRIMARY KEY, last_id BIGINT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS app_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    )


def _pg(sql, args, fetch):
    global _conn, _ready
    import psycopg

    url = os.environ["DATABASE_URL"].strip()
    for attempt in (1, 2):   # الاتصال الخامل قد تغلقه القاعدة، فنعيد المحاولة مرة. كل عمليات الكتابة آمنة عند التكرار.
        try:
            if _conn is None or _conn.closed or _ready != url:
                _conn = psycopg.connect(url, autocommit=True, connect_timeout=10, client_encoding="utf8", prepare_threshold=None)
                for q in _schema("BIGSERIAL PRIMARY KEY"):
                    _conn.execute(q)
                _ready = url
            cur = _conn.execute(sql, args)
            return cur.fetchall() if fetch else None
        except (psycopg.OperationalError, psycopg.InterfaceError) as e:
            _close()
            if attempt == 2:
                raise DBError("تعذر الاتصال بقاعدة البيانات. راجع DATABASE_URL في Secrets.") from e
        except psycopg.Error as e:   # لا نعرض النص لأنه قد يحوي بيانات اتصال
            _close()
            raise DBError("خطأ من قاعدة البيانات: " + type(e).__name__) from e


def _close():
    global _conn
    try:
        if _conn is not None:
            _conn.close()
    except Exception:
        pass
    _conn = None


def _lite(sql, args, fetch):
    c = store._c()
    try:
        for q in _schema("INTEGER PRIMARY KEY AUTOINCREMENT"):
            c.execute(q)
        rows = c.execute(sql.replace("%s", "?"), args).fetchall()
        c.commit()
        return [tuple(r) for r in rows] if fetch else None
    except sqlite3.Error as e:
        raise DBError("خطأ في التخزين المحلي: " + type(e).__name__) from e
    finally:
        c.close()


def run(sql, args=(), fetch=False):
    with _lock:
        return (_pg if enabled() else _lite)(sql, args, fetch)


def kv_get(k):
    r = run("SELECT v FROM app_kv WHERE k=%s", (k,), True)
    return r[0][0] if r else None


def kv_set(k, v):
    run("INSERT INTO app_kv (k,v) VALUES (%s,%s) ON CONFLICT (k) DO UPDATE SET v=excluded.v", (k, v))

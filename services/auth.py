"""المستخدمون والصلاحيات.

- المدير يدخل بكلمة APP_PASSWORD من Secrets، وله كل الصلاحيات، ولا يُحفظ في قاعدة البيانات.
- المشرفون يُنشئهم المدير من التطبيق. كلمة المرور تُحفظ كبصمة (PBKDF2) ولا يمكن استرجاعها.
- مع DATABASE_URL تُحفظ الحسابات في القاعدة الدائمة تلقائيًا.
- بدونه التخزين مؤقت على Streamlit Cloud، لذلك تُصدَّر الحسابات كنص يوضع في Secrets باسم USERS_JSON.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from services import db, store
from services.odoo_client import BANKS

VIEW = {
    "tab_bank": "البنك ثلاثي الأبعاد",
    "see_chats": "محادثات الموظفين ومهامهم (تشمل نتائج البحث وتنبيهات الإيميل)",
    "tab_overview": "صفحة Overview (السدادات والنشاط)",
    "tab_collectors": "صفحة المحصلين (التقارير حسب «يشوف مين» تحت)",
    "tab_performance": "صفحة أداء المحصلين (حسب «يشوف مين» لو محدد)",
    "tab_supervisors": "صفحة المشرفين (مقارنة مشرفي بنك الرياض)",
    "tab_reports": "التقارير والمكتبة والجدولة",
    "tab_visual": "لوحات Visual",
}
DO = {
    "search_portfolio": "البحث عن عميل في المحفظة",
    "search_payments": "البحث عن عميل في السدادات",
    "search_activity": "البحث عن عميل في النشاط",
    "run_reports": "تشغيل التقارير",
    "odoo_pull": "سحب البيانات من Odoo",
    "download": "تحميل ملفات Excel وPower BI",
    "send_tasks": "إرسال أوامر للموظفين (مسؤول Odoo والسكرتيرة وغيرهم)",
}
PERMS = {**VIEW, **DO}
PRESETS = {
    "مشرف كامل": list(PERMS),
    "محصل (تقاريره فقط)": ["tab_collectors", "download"],
    "مشرف (تقارير فريقه فقط)": ["tab_collectors", "download"],
    "بحث عن العملاء فقط": ["search_portfolio", "search_payments", "search_activity"],
    "تقارير ولوحات": ["tab_overview", "tab_performance", "tab_supervisors", "tab_reports", "tab_visual", "run_reports", "odoo_pull", "download"],
    "مشاهدة فقط": ["tab_bank", "tab_overview", "tab_performance", "tab_supervisors", "tab_reports", "tab_visual"],
}
ITER = 300_000
MAX_FAILS, LOCK_SECONDS = 5, 60
NAME_RE = re.compile(r"[\w.\-]{3,30}")
_fails = {}
_lock = threading.Lock()
_kept = {"loaded": False, "text": None}   # آخر نسخة محفوظة في القاعدة الدائمة


class AuthError(Exception):
    pass


def admin_name():
    return os.getenv("ADMIN_USER", "admin").strip().lower() or "admin"


def _key(name):
    return str(name or "").strip().lower()


def _c():
    c = store._c()
    c.execute("CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, name TEXT, salt TEXT, hash TEXT, iter INTEGER,"
              " perms TEXT, banks TEXT, active INTEGER, created REAL, last_login REAL, who TEXT)")
    if "who" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:   # قاعدة من إصدار سابق
        c.execute("ALTER TABLE users ADD COLUMN who TEXT")
    return c


def _hash(pw, salt, it):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), int(it)).hex()


WHO_TYPES = {"none": "لا أحد", "self": "تقاريره هو فقط (محصل)", "team": "تقاريره وتقارير فريقه (مشرف)", "all": "كل محصلي البنوك المسموحة"}


def clean_who(w):
    """مين يظهر له في صفحة المحصلين. أي قيمة ناقصة أو غير مفهومة تعني لا أحد."""
    try:
        w = json.loads(w) if isinstance(w, str) else dict(w or {})
    except (ValueError, TypeError):
        w = {}
    t = w.get("type")
    if t == "all":
        return {"type": "all"}
    if t in ("self", "team") and w.get("bank") in BANKS and str(w.get("name") or "").strip():
        return {"type": t, "bank": w["bank"], "name": str(w["name"]).strip()[:80]}
    return {"type": "none"}


def _row(r):
    d = dict(r)
    d["perms"] = [p for p in json.loads(d["perms"]) if p in PERMS]
    d["banks"] = [b for b in json.loads(d["banks"]) if b in BANKS]
    d["active"] = bool(d["active"])
    d["who"] = clean_who(d["who"])
    return d


# ---------- إدارة الحسابات ----------
def list_users():
    with _c() as c:
        return [_row(r) for r in c.execute("SELECT * FROM users ORDER BY created, username")]


def get_user(name):
    with _c() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", (_key(name),)).fetchone()
    return _row(r) if r else None


def _check_pw(pw):
    if len(pw or "") < 8:
        raise AuthError("كلمة المرور يجب أن تكون 8 أحرف على الأقل.")


def _check_access(perms, banks, who=None):
    if "tab_collectors" in perms and clean_who(who)["type"] == "none":
        raise AuthError("صفحة المحصلين مفعّلة: حدد «يشوف مين» (المحصل أو المشرف أو الكل).")
    if clean_who(who).get("bank") and clean_who(who)["bank"] not in banks:
        raise AuthError("المحصل أو المشرف المختار من بنك غير موجود في البنوك المسموحة.")
    if not [p for p in perms if p in PERMS]:
        raise AuthError("اختر صلاحية واحدة على الأقل.")
    if not [b for b in banks if b in BANKS]:
        raise AuthError("اختر بنكًا واحدًا على الأقل.")


def create_user(username, name, pw, perms, banks, who=None):
    u = _key(username)
    if not NAME_RE.fullmatch(u):
        raise AuthError("اسم المستخدم من 3 إلى 30 حرفًا أو رقمًا بدون مسافات (مسموح . _ -).")
    if u == admin_name():
        raise AuthError("هذا الاسم محجوز للمدير.")
    _check_pw(pw)
    _check_access(perms, banks, who)
    if get_user(u):
        raise AuthError("اسم المستخدم موجود بالفعل.")
    salt = secrets.token_hex(16)
    with _c() as c:
        c.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,1,?,NULL,?)",
                  (u, (name or "").strip()[:60] or u, salt, _hash(pw, salt, ITER), ITER,
                   json.dumps(list(perms)), json.dumps(list(banks)), time.time(), json.dumps(clean_who(who), ensure_ascii=False)))
    _persist()
    return u


def update_user(username, name, perms, banks, active, who=None):
    _check_access(perms, banks, who)
    with _c() as c:
        c.execute("UPDATE users SET name=?, perms=?, banks=?, active=?, who=? WHERE username=?",
                  ((name or "").strip()[:60] or username, json.dumps(list(perms)), json.dumps(list(banks)), int(active),
                   json.dumps(clean_who(who), ensure_ascii=False), _key(username)))
    _persist()


def set_password(username, pw):
    _check_pw(pw)
    salt = secrets.token_hex(16)
    with _c() as c:
        c.execute("UPDATE users SET salt=?, hash=?, iter=? WHERE username=?", (salt, _hash(pw, salt, ITER), ITER, _key(username)))
    _persist()


def delete_user(username):
    with _c() as c:
        c.execute("DELETE FROM users WHERE username=?", (_key(username),))
    _persist()


def new_password():
    """كلمة مرور قوية سهلة القراءة (بدون حروف متشابهة)."""
    abc = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))


# ---------- الحفظ الدائم ----------
def export_json():
    keys = ("username", "name", "salt", "hash", "iter", "perms", "banks", "active", "who")
    return json.dumps([{k: u[k] for k in keys} for u in list_users()], ensure_ascii=False)


def _canon(text):
    try:
        rows = json.loads(text or "[]")
        return sorted((json.dumps(r, sort_keys=True, ensure_ascii=False) for r in rows))
    except (ValueError, TypeError):
        return None


def _persist():
    """يحفظ كل الحسابات في القاعدة الدائمة لو كانت مفعّلة."""
    if db.enabled():
        text = export_json()
        try:
            db.kv_set("users", text)
        except db.DBError as e:
            raise AuthError(f"تم التعديل لكنه لم يُحفظ بشكل دائم. {e}") from e
        _kept["text"] = text


def is_saved():
    """هل الحسابات الحالية محفوظة بشكل دائم (في القاعدة أو في Secrets)؟"""
    return _canon(export_json()) == _canon(_kept["text"] if db.enabled() else os.getenv("USERS_JSON", ""))


def _replace_all(raw):
    rows = []
    for r in json.loads(raw):
        u = _key(r["username"])
        if not NAME_RE.fullmatch(u) or u == admin_name():
            raise ValueError(u)
        bytes.fromhex(r["salt"])
        rows.append((u, str(r.get("name") or u), r["salt"], str(r["hash"]), int(r["iter"]), json.dumps(list(r["perms"])),
                     json.dumps(list(r["banks"])), int(bool(r.get("active", True))), time.time(),
                     json.dumps(clean_who(r.get("who")), ensure_ascii=False)))
    with _c() as c:
        c.execute("DELETE FROM users")
        c.executemany("INSERT OR REPLACE INTO users VALUES (?,?,?,?,?,?,?,?,?,NULL,?)", rows)


def sync_users():
    """يحمّل الحسابات المحفوظة عند بدء التشغيل. يعيد رسالة خطأ أو None."""
    if db.enabled():
        if _kept["loaded"]:
            return None
        try:
            raw = db.kv_get("users")
            if raw is None:                       # أول تشغيل مع القاعدة: ننقل إليها الحسابات الموجودة
                err = _sync_from_secrets()
                _persist()
                _kept["loaded"] = True
                return err
            _replace_all(raw)
        except (db.DBError, AuthError) as e:
            return f"لم تُحمَّل حسابات المشرفين. {e}"
        except (ValueError, KeyError, TypeError, AttributeError):
            return "بيانات حسابات المشرفين في القاعدة غير صالحة."
        _kept.update(loaded=True, text=raw)
        return None
    return _sync_from_secrets()


def _sync_from_secrets():
    raw = os.getenv("USERS_JSON", "").strip()
    if not raw:
        return None
    mark = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if store.kv_get("users_seed") == mark:
        return None
    try:
        _replace_all(raw)
    except (ValueError, KeyError, TypeError, AttributeError):
        return "قيمة USERS_JSON في Secrets غير صحيحة، فلم تُحمَّل حسابات المشرفين. انسخ النص كاملًا من تبويب المستخدمون."
    store.kv_set("users_seed", mark)
    return None


# ---------- الدخول ----------
def login(username, pw):
    """يعيد (الاسم، None) عند النجاح أو (None، رسالة). القفل على مستوى اسم المستخدم لكل الجلسات."""
    u = _key(username) or admin_name()
    now = time.time()
    with _lock:
        n, until = _fails.get(u, (0, 0))
        if now < until:
            return None, f"محاولات كثيرة. حاول بعد {int(until - now) + 1} ثانية."
    if u == admin_name():
        master = os.getenv("APP_PASSWORD", "")
        ok = bool(master) and hmac.compare_digest((pw or "").encode(), master.encode())
    else:
        rec = get_user(u)
        h = _hash(pw or "", rec["salt"] if rec else "00" * 16, rec["iter"] if rec else ITER)
        ok = bool(rec) and hmac.compare_digest(h, rec["hash"]) and rec["active"]
    with _lock:
        if ok:
            _fails.pop(u, None)
        else:
            if len(_fails) > 2000:
                _fails.clear()
            n = _fails.get(u, (0, 0))[0] + 1
            _fails[u] = (0, now + LOCK_SECONDS) if n >= MAX_FAILS else (n, 0)
    if not ok:
        time.sleep(0.8)
        return None, "اسم المستخدم أو كلمة المرور غير صحيحة."
    if u != admin_name():
        with _c() as c:
            c.execute("UPDATE users SET last_login=? WHERE username=?", (now, u))
    return u, None


class Session:
    """صلاحيات المستخدم الحالي. تُقرأ من جديد في كل تحديث، فأي تعديل من المدير يسري فورًا."""

    def __init__(self, username):
        self.username = username
        self.admin = username == admin_name()
        rec = None if self.admin else get_user(username)
        self.valid = self.admin or bool(rec and rec["active"])
        self.name = "المدير" if self.admin else (rec or {}).get("name", "")
        self.perms = set(PERMS) if self.admin else set((rec or {}).get("perms", []))
        self.banks = list(BANKS) if self.admin else (rec or {}).get("banks", [])
        self.who = {"type": "all"} if self.admin else (rec or {}).get("who", {"type": "none"})
        self.stamp = "" if self.admin else (rec or {}).get("hash", "")[:16]   # تغيير كلمة المرور يُخرج الجلسات القديمة

    def can(self, perm):
        return self.admin or perm in self.perms

    def scopes(self):
        return [s for s in ("portfolio", "payments", "activity") if self.can("search_" + s)]

    def odoo_banks(self):
        """None = بدون تقييد (المدير)."""
        return None if self.admin else self.banks

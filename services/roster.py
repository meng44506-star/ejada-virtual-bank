"""فريق التحصيل: كل بنك ومشرفيه ومحصليه. القائمة الأساسية هنا، وأي تعديل من التطبيق يُحفظ في القاعدة."""
import json
import re
import threading

from services import db

DEFAULT = {
    "RIB": [
        {"name": "Nasser Al-Sharafi", "members": [
            "مشعل البشير", "احمد سالم", "بشرى حكمي", "تركي الفاضل", "جهاد علي", "رشا خالد", "رغد المالكي", "سلمان هاني",
            "عبدالرحمن حسن", "عبدالكريم الشمرى", "عمر ادريس", "محمد سيلان", "نورة الحسيني"]},
        {"name": "Abdullah Jalal", "members": ["حسين الثقفي", "ميسم احمد", "ابراهيم العمودي"]},
    ],
    "SAB": [
        {"name": "محمد ياسين", "members": [
            "احمد السعيد", "احمد الشحات", "بدر مسفر", "حسين إبراهيم", "صفاء أبو قمر", "ضاري الشمري", "عبدالله مجيد",
            "محمد السعيد", "محمد ياسين", "محيي الدين", "نجيب على"]},
    ],
}
_lock = threading.RLock()
_cache = {"src": None, "data": None}


def bare(name):
    """الاسم بدون بادئة البنك مثل «RIB II» أو «RIB ||»."""
    return re.sub(r"^\s*(rib|sab)\s*(ii|\|\||ll|//|11)?\s*[-:|]*\s*", "", str(name or ""), flags=re.I).strip()


def key(name):
    """مفتاح مقارنة: بدون بادئة ولا مسافات زيادة، والحروف المتشابهة والكبيرة والصغيرة موحدة."""
    s = re.sub(r"[\u064B-\u0652\u0640]", "", bare(name).lower())
    s = re.sub(r"[أإآٱ]", "ا", s).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return re.sub(r"[^\u0621-\u064Aa-z0-9]+", "", s)


def get():
    with _lock:
        src = db.enabled()
        if _cache["data"] is None or _cache["src"] != src:
            raw = db.kv_get("roster")
            _cache.update(src=src, data=json.loads(raw) if raw else DEFAULT)
        return _cache["data"]


def save(rows):
    """rows: [(بنك، مشرف، محصل)]."""
    out = {b: [] for b in DEFAULT}
    for bank, sup, who in rows:
        sup, who = bare(sup), bare(who)
        if bank not in out or not sup:
            continue
        s = next((x for x in out[bank] if key(x["name"]) == key(sup)), None)
        if s is None:
            s = {"name": sup, "members": []}
            out[bank].append(s)
        if who and key(who) not in [key(m) for m in s["members"]]:
            s["members"].append(who)
    if not any(out.values()):
        raise ValueError("القائمة فارغة.")
    with _lock:
        db.kv_set("roster", json.dumps(out, ensure_ascii=False))
        _cache["data"] = out


def rows():
    return [(b, s["name"], m) for b, sups in get().items() for s in sups for m in (s["members"] or [""])]


def team(bank, sup):
    """مفاتيح محصلي المشرف."""
    s = next((x for x in get().get(bank, []) if key(x["name"]) == key(sup)), None)
    return [key(m) for m in s["members"]] if s else []


def supervisor_of(bank, who):
    return next((s["name"] for s in get().get(bank, []) if key(who) in [key(m) for m in s["members"]]), None)

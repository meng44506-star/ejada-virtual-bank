"""لوحة المحصلين: أحدث نسخة من كل تقرير لكل بنك، وتقسيمها حسب المشرف أو المحصل.

البيانات في الذاكرة فقط، ولا تُكتب بيانات عملاء في القاعدة الخارجية. تتحدث بطريقتين:
- أي تقرير يُشغَّل من التطبيق أو تليجرام يظهر هنا مباشرة.
- سحب من Odoo: يحسب الوعود القائمة والإهمال وتقارير العملاء (التغطية والحالات) من المحفظة، والنشاط والوقت المهدر من مكالمات اليوم.
"""
import threading
import time
from datetime import datetime

import pandas as pd

from services import clients, odoo_screens as S, rebalance, reports as R, roster
from services.odoo_client import BANKS, Odoo, OdooError

MIN_GAP = 600     # أقل مدة بين سحبين لنفس البنك
_lock = threading.RLock()
_data = {b: {} for b in BANKS}      # بنك -> نوع التقرير -> {df, day, t, src}
_jobs = {}                          # بنك -> {state, t, errors, step}
WHO = {"promises": "Salesperson", "neglect": "Salesperson", "wasted": "المحصل", "activity": "Created by", **dict.fromkeys(R.CLIENT, "Salesperson"), **dict.fromkeys(R.REBALANCE, "المحصل الجديد")}


def fetch(kind, bank, day=None, progress=None, odoo=None):
    """بيانات التقرير من Odoo. يعيد (جدول، معلومات)."""
    if kind == "activity":
        day = day or datetime.now(S._tz()).date()
        d1, d2 = day if isinstance(day, tuple) else (day, day)
        cols, rows, note = S.pull_screen("activity", bank, d1, d2, progress, odoo)
        if not rows:
            raise OdooError(f"لا توجد مكالمات في Odoo من {d1} إلى {d2}.")
        return pd.DataFrame(rows, columns=cols), {"records": len(rows), "template": note, "warning": "", "fields": len(cols)}
    return (odoo or Odoo()).pull(bank, progress=progress)


def _put(bank, kind, df, day, src):
    with _lock:
        old = _data[bank].get(kind)
        if old and old["day"] and day and str(day) < str(old["day"]):
            return
        _data[bank][kind] = {"df": df, "day": str(day or ""), "t": time.time(), "src": src}


def publish(res, kind):
    """يُستدعى بعد أي تقرير. الوقت المهدر ليس له بنك، فيُقسَّم حسب أسماء المحصلين."""
    df = res.get("frame")
    if df is None or kind not in WHO:
        return
    if res.get("bank"):
        _put(res["bank"], kind, df, res.get("rdate"), res.get("source") or "")
        return
    col = R.find_col(df, WHO[kind])
    for b in BANKS:
        mine = {k for s in roster.get().get(b, []) for k in (roster.key(m) for m in s["members"])}
        part = df[[str(x).strip().lower().startswith(b.lower()) or roster.key(x) in mine for x in df[col]]]
        if len(part):
            _put(b, kind, part, max(part["اليوم"]) if "اليوم" in part else None, res.get("source") or "")


def _work(bank, job):
    today = datetime.now(S._tz()).date()

    def run(kind, df):
        try:
            res = R.run_report(kind, df=df, bank=bank if R.SPEC[kind]["bank"] else None, rdate=today if R.SPEC[kind]["date"] else None)
            _put(bank, kind, res["frame"], today, "Odoo")
        except R.ReportError as e:
            job["errors"][kind] = str(e)

    for title, first, kinds in (("المحفظة", "promises", ("promises", "neglect", *R.CLIENT)), ("مكالمات اليوم", "activity", ("activity", "wasted"))):
        job["step"] = title
        try:
            df, _ = fetch(first, bank, today)
        except OdooError as e:
            job["errors"].update({k: str(e) for k in kinds})
            continue
        except Exception as e:   # لا نعرض النص حتى لا تظهر بيانات اتصال
            job["errors"].update({k: "خطأ غير متوقع: " + type(e).__name__ for k in kinds})
            continue
        for k in kinds:
            try:
                run(k, df)
            except Exception as e:
                job["errors"][k] = "خطأ غير متوقع: " + type(e).__name__
    job.update(state="done", t=time.time())


def refresh(bank, auto=False):
    """يبدأ سحبًا في الخلفية. لا يكرر السحب لو كان آخر واحد منذ دقائق (دقيقة واحدة لو فشل جزء منه والطلب يدوي)."""
    with _lock:
        j = _jobs.get(bank)
        if j and (j["state"] == "run" or time.time() - j["t"] < (60 if j["errors"] and not auto else MIN_GAP)):
            return False
        job = _jobs[bank] = {"state": "run", "t": time.time(), "errors": {}, "step": ""}
    threading.Thread(target=_work, args=(bank, job), daemon=True, name="ejada-board").start()
    return True


def stale(bank):
    """هل ينقص تقرير بتاريخ اليوم؟"""
    today = str(datetime.now(S._tz()).date())
    return any((_data[bank].get(k) or {}).get("day") != today for k in WHO if k not in R.REBALANCE)


def job(bank):
    j = _jobs.get(bank)
    return {"state": j["state"], "step": j["step"], "wait": max(0, int((60 if j["errors"] else MIN_GAP) - (time.time() - j["t"]))) if j["state"] == "done" else 0} if j else {"state": "", "step": "", "wait": 0}


# ---------- التقسيم ----------
def _slice(bank, kind, sup=None, who=None):
    x = _data[bank].get(kind)
    if not x:
        return None
    df = x["df"]
    col = R.find_col(df, WHO[kind])
    keys = df[col].map(roster.key)
    if who:
        return df[(keys == roster.key(who)).astype(bool)]
    if len(roster.get().get(bank, [])) <= 1:       # مشرف واحد: كل محصلي البنك
        return df
    mine = keys.isin(roster.team(bank, sup))
    tc = R.find_col(df, "المشرف الجديد") or R.find_col(df, "Sales Team")
    if tc is not None:                              # عمود المشرف في التقرير هو المرجع
        mine = df[tc].map(roster.key) == roster.key(sup)
    return df[mine.astype(bool)]


def _measure(kind, d):
    """الرقم المعروض على الكارت ووصفه."""
    if kind == "wasted":
        m = float(d["بعد خصم البريك (دقيقة)"].sum()) if len(d) else 0.0
        return R.fmt_hm(m), "ساعة:دقيقة مهدرة", len(d)
    if kind == "activity":
        dc = R.find_col(d, "Debtor") or R.find_col(d, "Debitor")
        cov = d[dc].map(str).nunique()
        good = d.loc[d["المكالمات الناجحة"] == 1, dc].map(str).nunique()
        return cov, f"عميل مغطى، منهم {good} ناجحة", len(d)
    dc = R.find_col(d, "Debitor")
    n = len({clients.client_key(x) or f"#{i}" for i, x in enumerate(d[dc])}) if dc is not None else len(d)
    if kind in R.REBALANCE:
        fresh = d["نتيجة التوزيع"] == "محصل جديد"
        new = len({clients.client_key(x) or f"#{i}" for i, x in zip(d.index[fresh], d.loc[fresh, dc])})
        return n, f"عميل بعد التوزيع، منهم {new} جداد، {len(d)} حساب", len(d)
    if kind in R.CLIENT:
        return n, {"coverage": "عميل محدش كلمه", "conflict": "عميل حالاته مختلفة", "partial": "عميل حالته غير معممة"}[kind] + f"، {len(d)} حساب", len(d)
    return n, "عميل" + (f" في {len(d)} مطالبة" if n != len(d) else ""), len(d)


def cards(bank, sup=None, who=None):
    out = []
    j = _jobs.get(bank) or {"errors": {}}
    for kind in ("promises", "neglect", "activity", "wasted", *R.CLIENT, *R.REBALANCE):
        c = {"kind": kind, "title": R.SPEC[kind]["title"], "n": None, "sub": "", "rows": 0, "day": "", "at": ""}
        d = _slice(bank, kind, sup, who)
        if d is None:
            c["sub"] = j["errors"].get(kind) or ("يظهر بعد ما المدير يشغّله" if kind in R.REBALANCE else "لم يصدر بعد")
        else:
            x = _data[bank][kind]
            c["n"], c["sub"], c["rows"] = _measure(kind, d)
            c["day"], c["at"] = x["day"], datetime.fromtimestamp(x["t"], S._tz()).strftime("%H:%M")
        out.append(c)
    return out


def excel(bank, kind, sup=None, who=None):
    """ملف التقرير لهذا المحصل أو المشرف فقط. يعيد (اسم الملف، البيانات)."""
    d = _slice(bank, kind, sup, who)
    if d is None:
        raise R.ReportError("التقرير لم يصدر بعد.")
    if not len(d):
        raise R.ReportError("لا توجد بيانات في هذا التقرير.")
    name = " ".join(x for x in (R.SPEC[kind]["title"], roster.bare(who or sup or BANKS[bank]), _data[bank][kind]["day"]) if x)
    return "".join(ch if ch.isalnum() or ch in " ._-" else " " for ch in name) + ".xlsx", R.to_xlsx({"التقرير": d}, clients.styler_for(d, bank) if kind in R.CLIENT else rebalance.styler if kind in R.REBALANCE else None)


def reset():
    """للاختبارات فقط."""
    for b in _data:
        _data[b].clear()
    _jobs.clear()

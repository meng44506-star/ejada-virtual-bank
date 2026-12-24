"""أداء المحصلين: النشاط والسدادات لكل محصل في فترة، ومقارنتها بالتارجت الشهري والأسبوعي.

- المغطاة والناجحة والوقت المهدر بنفس قواعد تقريري النشاط والوقت المهدر.
- إجمالي السدادات من عمود Payment خلال الفترة. تحقيق الشهر والأسبوع محسوب من أول شهر/أسبوع نهاية الفترة وحتى نهايتها،
  لذلك السحب من Odoo يجيب سدادات الشهر كله حتى لو الفترة يوم واحد.
البيانات في الذاكرة فقط.
"""
import base64
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

import pandas as pd

from services import activity, odoo_screens as S, reports as R, roster
from services.odoo_client import OdooError

# التارجت الشهري لكل بنك، وعدد المحصلين الذي يُقسَم عليهم، وعدد أسابيع الشهر لحساب التارجت الأسبوعي
TARGETS = {"RIB": {"month": 3_800_000, "team": 16, "weeks": 4}, "SAB": {"month": 1_300_000, "team": 11, "weeks": 4}}
WEEK_START = 6            # الأحد (الاثنين = 0)
MAX_FILE = 25 * 1024 * 1024
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
PAY_COLS = {"day": ("Date of Receipt", "Receipt Date", "Payment Date"), "who": ("Collected By",), "pay": ("Payment", "Payment Amount"),
            "team": ("Team", "Sales Team"), "deb": ("Debitor", "Debtor"), "type": ("Portfolio Type",), "meth": ("Collection Method",)}
# نوع السداد من Collection Method: سداد محكمة = ناجز، جدولة + اسم البنك = جدولة، وأي شيء آخر = كاش
COURT = re.compile(r"محكم|ناجز|najiz|court", re.I)
KINDS = {"cash": "كاش", "court": "ناجز (سداد محكمة)", "sch": "جدولة"}
SCHEDULED = re.compile(r"جدول|schedul|instal", re.I)
_jobs = {}
_lock = threading.Lock()


def targets(bank):
    t = TARGETS[bank]
    m = t["month"] / t["team"]
    return {"bank": t["month"], "team": t["team"], "weeks": t["weeks"], "month": m, "week": m / t["weeks"]}


def pay_kind(method):
    s = "" if R.blank(method) else str(method)
    return "sch" if SCHEDULED.search(s) else "court" if COURT.search(s) else "cash"


def month_start(d):
    return d.replace(day=1)


def week_start(d):
    return d - timedelta(days=(d.weekday() - WEEK_START) % 7)


# ---------- قراءة الأعمدة ----------
def _sq(s):
    return re.sub(r"[\s\-–—_/|]+", "", str(s)).lower()


def pay_columns(df):
    have = {}
    for c in df.columns:
        have.setdefault(_sq(c), c)
    return {k: next((have[_sq(n)] for n in names if _sq(n) in have), None) for k, names in PAY_COLS.items()}


def _money(v):
    if R.blank(v):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")).replace("٬", "")
    try:
        return float(re.sub(r"[^\d.\-]", "", s) or 0)
    except ValueError:
        return 0.0


def _where(series, test):
    """قناع منطقي يعمل مع الجداول الفارغة أيضًا."""
    return pd.Series([bool(test(x)) for x in series], index=series.index, dtype=bool)


def _this_bank(df, col, bank, what):
    """يستبعد صفوف البنك الآخر لو العمود موجود."""
    if col is None:
        return df
    other = [b.lower() for b in TARGETS if b != bank]
    out = df[_where(df[col], lambda x: R.blank(x) or R.norm(x) not in other)]
    if len(df) and not len(out):
        raise R.ReportError(f"ملف {what} مفيهوش أي صف لـ {R.BANKS[bank]}. راجع البنك أو الملف.")
    return out


def _check_bank(names, bank, what):
    """ملف بنك مرفوع في صفحة البنك الآخر."""
    names = {str(x) for x in names if not R.blank(x)}
    other = next(b for b in TARGETS if b != bank)
    theirs = {roster.key(m) for s in roster.get().get(other, []) for m in s["members"]}
    ours = {roster.key(m) for s in roster.get().get(bank, []) for m in s["members"]}
    n = sum(1 for x in names if R.norm(x).startswith(other.lower()) or (roster.key(x) in theirs - ours))
    if names and n > len(names) / 2:
        raise R.ReportError(f"ملف {what} شكله بتاع {R.BANKS[other]}، وأنت فاتح {R.BANKS[bank]}. راجع الملف.")


def prepare_payments(df, bank):
    """جدول (day, who, v, kind, sch, deb, team) بمفاتيح أسماء موحدة، وعدد الصفوف المتجاهلة."""
    c = pay_columns(df)
    miss = [n for k, n in (("day", "Date of Receipt"), ("who", "Collected By"), ("pay", "Payment")) if c[k] is None]
    if miss:
        raise R.MissingColumns(miss, df.columns)
    d = _this_bank(df, c["type"], bank, "السدادات")
    text = lambda k: ["" if R.blank(x) else str(x).strip() for x in d[c[k]]] if c[k] is not None else ""     # noqa: E731
    out = pd.DataFrame({"day": pd.Series([R.to_date(x) for x in d[c["day"]]], index=d.index, dtype=object), "name": text("who"),
                        "v": [_money(x) for x in d[c["pay"]]], "kind": [pay_kind(x) for x in d[c["meth"]]] if c["meth"] is not None else "cash",
                        "meth": text("meth"), "deb": [activity._debtor(v, i) for i, v in zip(d.index, d[c["deb"]])] if c["deb"] is not None else [f"#{i}" for i in d.index],
                        "team": text("team")}, index=d.index)
    out["sch"] = out["kind"] == "sch"
    real = _where(out["name"], bool) | _where(out["v"], bool)          # صفوف الإجمالي الفارغة في آخر الشيت
    dated = _where(out["day"], lambda x: not R.blank(x))
    out, bad = out[real & dated].copy(), int((real & ~dated).sum())
    out["who"] = [roster.key(x) for x in out["name"]]
    return out, bad


def prepare_calls(df, bank):
    c = activity.require(df)
    d = _this_bank(df.reset_index(drop=True), c["type"], bank, "النشاط")
    ts = pd.Series([R.to_datetime(x) for x in d[c["on"]]], index=d.index, dtype=object)
    ok = _where(ts, lambda x: not R.blank(x)) & _where(d[c["by"]], lambda x: not R.blank(x))
    bad, d, ts = int((~ok).sum()), d[ok], ts[ok]
    out = pd.DataFrame({"ts": ts, "name": [str(x).strip() for x in d[c["by"]]], "deb": [activity._debtor(v, i) for i, v in zip(d.index, d[c["deb"]])],
                        "ok": pd.Series([p >= 0.5 for p in activity.label_rows(d, c)], index=d.index, dtype=bool),
                        "team": ["" if R.blank(x) else str(x).strip() for x in d[c["team"]]] if c["team"] is not None else ""}, index=d.index)
    out["day"] = pd.Series([x.date() for x in ts], index=d.index, dtype=object)
    out["who"] = [roster.key(x) for x in out["name"]]
    return out, bad


def supervisors(cur, mon, calls, team, sup_of):
    """مقارنة المشرفين من السدادات: العدد والقيمة والأنواع والعملاء، ومعها المكالمات. الأساس مشرف كل محصل."""
    def name(who, row_team):
        if who in team:
            return team[who][1]
        return sup_of.get(who, "") if who else roster.bare(row_team)
    cur, mon, calls = (d.assign(sup=pd.Series([name(w, t) for w, t in zip(d["who"], d["team"])], index=d.index, dtype=object)) for d in (cur, mon, calls))
    show = {}
    for s in [x[1] for x in team.values()] + [*cur["sup"], *mon["sup"], *calls["sup"]]:
        show.setdefault(roster.key(s), s or "بدون مشرف")
    out = []
    for k, title in show.items():
        a, m, c = (d[_where(d["sup"], lambda x: roster.key(x) == k)] for d in (cur, mon, calls))
        r = {"name": title, "team": sum(roster.key(x[1]) == k for x in team.values()), "n": len(a), "clients": int(a["deb"].nunique()), "pay": round(float(a["v"].sum()), 2),
             "cov": int(c["deb"].nunique()), "ok": int(c.loc[_where(c["ok"], bool), "deb"].nunique()) if len(c) else 0,
             "mon": round(float(m["v"].sum()), 2), "monSch": round(float(m.loc[_where(m["sch"], bool), "v"].sum()), 2)}
        for t in KINDS:
            x = a[_where(a["kind"], lambda v: v == t)]
            r[t], r[t + "N"] = round(float(x["v"].sum()), 2), len(x)
        out.append(r)
    return sorted((r for r in out if r["team"] or r["n"] or r["cov"] or r["mon"]), key=lambda r: (-r["pay"], r["name"]))


def _wasted(calls):
    """دقائق مهدرة لكل محصل، من نفس دالة تقرير الوقت المهدر (كل يوم لوحده ثم الجمع)."""
    if not len(calls):
        return {}
    rep = R.wasted_time([pd.DataFrame({"Created on": calls["ts"], "Created by": calls["who"]})])["sheets"]["التقرير"]
    return rep.groupby("المحصل")["بعد خصم البريك (دقيقة)"].sum().to_dict()


# ---------- الحساب ----------
def compute(bank, pay, calls, d1=None, d2=None, only=None, source="Odoo"):
    """only: مفاتيح المحصلين المسموحين للمستخدم، أو None للكل. calls=None: صفحة المشرفين بشيت السدادات فقط."""
    notes, no_calls = [], calls is None
    if no_calls:
        calls = pd.DataFrame(columns=["Created on", "Collector by", "Notes", "Debtor"])
    (pay, bad_p), (calls, bad_c) = prepare_payments(pay, bank), prepare_calls(calls, bank)
    if source == "Excel":
        _check_bank(pay["name"], bank, "السدادات")
        _check_bank(calls["name"], bank, "النشاط")
    days = list(pay["day"]) + list(calls["day"])
    if not days:
        raise R.ReportError("لا توجد صفوف صالحة في البيانات.")
    if source == "Excel" and len(pay) and len(calls):
        a, b = (min(pay["day"]), max(pay["day"])), (min(calls["day"]), max(calls["day"]))
        if a != b and not (d1 and d2):
            notes.append(f"أيام الملفين مختلفة: السدادات من {a[0]} إلى {a[1]}، والنشاط من {b[0]} إلى {b[1]}.")
    d1, d2 = d1 or min(days), d2 or max(days)
    if only is not None:
        pay, calls = pay[pay["who"].isin(only)], calls[calls["who"].isin(only)]
    calls = calls[_where(calls["day"], lambda x: d1 <= x <= d2)]
    ms, ws = month_start(d2), week_start(d2)
    cur = pay[_where(pay["day"], lambda x: d1 <= x <= d2)]
    mon = pay[_where(pay["day"], lambda x: ms <= x <= d2)]
    wk = pay[_where(pay["day"], lambda x: ws <= x <= d2)]
    if not len(calls) and not len(cur):
        raise R.ReportError(f"لا توجد مكالمات ولا سدادات من {d1} إلى {d2}.")
    if not len(calls):
        notes.append("شيت النشاط لم يُرفع، فالمكالمات غير متاحة." if no_calls else "لا توجد مكالمات في الفترة.")
    if not len(cur):
        notes.append("لا توجد سدادات في الفترة.")
    if bad_p + bad_c:
        notes.append(f"صفوف مُتجاهلة لأن التاريخ غير مقروء أو اسم المحصل فاضي: {bad_p} سدادات و{bad_c} نشاط.")
    if source == "Excel":
        notes.append("تحقيق الشهر والأسبوع محسوب من الأيام الموجودة في شيت السدادات، فارفع شيت من أول الشهر عشان النسبة تكون كاملة.")

    def total(d):
        return {"all": d.groupby("who")["v"].sum().to_dict(), "sch": d[d["sch"]].groupby("who")["v"].sum().to_dict()}
    P, M, W, waste = total(cur), total(mon), total(wk), _wasted(calls)
    count = cur.groupby("who").size().to_dict()
    cov = calls.groupby("who")["deb"].nunique().to_dict()
    good = calls[calls["ok"]].groupby("who")["deb"].nunique().to_dict()
    n_days = calls.groupby("who")["day"].nunique().to_dict()

    team = {}                          # مفتاح -> (اسم العرض، المشرف)
    for s in roster.get().get(bank, []):
        for m in s["members"]:
            if only is None or roster.key(m) in only:
                team.setdefault(roster.key(m), (m, s["name"]))
    # المشرف من عمود Team في النشاط أولًا، ثم السدادات، ثم قائمة «فريق التحصيل»
    known = {roster.key(s["name"]): s["name"] for s in roster.get().get(bank, [])}
    sup_of = {}
    for d in (calls, pay):
        for k, g in d[_where(d["team"], roster.key)].groupby("who"):
            if k not in sup_of:
                x = roster.bare(g["team"].mode().iloc[0])
                sup_of[k] = known.get(roster.key(x), x)
    team = {k: (m, sup_of.get(k, s)) for k, (m, s) in team.items()}
    seen = pd.concat([calls[["who", "name", "team"]], pay[["who", "name", "team"]]]) if len(calls) or len(pay) else pd.DataFrame(columns=["who", "name", "team"])
    extra = {}
    for k, g in seen.groupby("who"):
        if k not in team and (k in cov or k in P["all"] or k in M["all"]):
            extra[k] = (roster.bare(g["name"].iloc[0]) or "بدون اسم محصل", sup_of.get(k, ""))
    rows = []
    for k, (name, sup) in {**team, **extra}.items():
        v = lambda t: round(float(t.get(k, 0)), 2)     # noqa: E731
        rows.append({"name": name, "sup": sup, "cov": int(cov.get(k, 0)), "ok": int(good.get(k, 0)), "days": int(n_days.get(k, 0)),
                     "waste": round(float(waste.get(k, 0)), 1), "pay": v(P["all"]), "n": int(count.get(k, 0)),
                     "mon": v(M["all"]), "monSch": v(M["sch"]), "week": v(W["all"]), "weekSch": v(W["sch"]), "in": k in team})
    if extra:
        notes.append("أسماء في البيانات وليست في «فريق التحصيل»، محسوبة في الإجماليات وغير داخلة في ترتيب الخمسة: " + "، ".join(x[0] for x in list(extra.values())[:12]) + ".")
    if not any(r["in"] and (r["cov"] or r["pay"]) for r in rows):
        for r in rows:
            r["in"] = True             # أسماء الملف لا تطابق الفريق إطلاقًا: نرتب الموجود
        rows = [r for r in rows if r["cov"] or r["pay"] or r["mon"]]
    rows.sort(key=lambda r: (-r["cov"], -r["pay"], r["name"]))
    tot_cov, tot_ok = int(calls["deb"].nunique()), int(calls.loc[calls["ok"], "deb"].nunique())
    if sum(r["cov"] for r in rows) != tot_cov:
        notes.append(f"مجموع المحصلين {sum(r['cov'] for r in rows):,} مغطاة، والإجمالي {tot_cov:,} لأن العميل الذي كلمه أكثر من محصل يُحسب مرة واحدة.")
    t = targets(bank)
    if only is not None:
        t["bank"] = t["month"] * len(only)
    res = {"bank": bank, "name": R.BANKS[bank], "from": str(d1), "to": str(d2), "source": source, "at": f"{datetime.now(S._tz()):%Y-%m-%d %H:%M}",
            "month": MONTHS[d2.month - 1], "weekFrom": str(ws), "target": t, "rows": rows, "notes": notes, "scoped": only is not None, "noCalls": no_calls,
            "total": {"cov": tot_cov, "ok": tot_ok, "waste": round(sum(r["waste"] for r in rows), 1), "pay": round(float(cur["v"].sum()), 2), "n": len(cur),
                      "mon": round(float(mon["v"].sum()), 2), "monSch": round(float(mon.loc[mon["sch"], "v"].sum()), 2)}}
    if bank == "RIB":                  # مقارنة المشرفين لبنك الرياض فقط
        res["sups"] = supervisors(cur, mon, calls, team, sup_of)
        res["kinds"] = [{"id": k, "name": n, "v": round(float(cur.loc[_where(cur["kind"], lambda x: x == k), "v"].sum()), 2), "n": int(sum(cur["kind"] == k))} for k, n in KINDS.items()]
        res["clients"] = int(cur["deb"].nunique())
        if len(cur) and not any(cur["meth"]):
            notes.append("مش لاقي عمود Collection Method (أو كله فاضي)، فكل السدادات محسوبة كاش. راجع الشيت.")
        else:
            said = {k: sorted({" ".join(x.split()) or "فاضي" for x in cur.loc[_where(cur["kind"], lambda v: v == k), "meth"]}) for k in KINDS}
            notes.append("تصنيف Collection Method: " + "، ".join(f"{KINDS[k].split(' (')[0]} = {' + '.join(v[:8])}" for k, v in said.items() if v) + ".")
    at = {id(r): i for i, r in enumerate(rows)}
    res["rank"] = {f"{by}{'Low' if low else 'High'}": [at[id(r)] for r in ranked(res, by, low)] for by in ("cov", "pay") for low in (False, True)}
    return res


# ---------- مصدر البيانات ----------
def _from_odoo(job, bank, d1, d2):
    def prog(n, total):
        job["done"], job["total"] = n, total
    out = {}
    for scope, a in (("payments", min(d1, month_start(d2), week_start(d2))), ("activity", d1)):
        job.update(step=S.SCOPES[scope]["title"], done=0, total=0)
        cols, rows, note = S.pull_screen(scope, bank, a, d2, prog)
        if "شلت أعمدة" in note:
            job.setdefault("notes", []).append(f"{S.SCOPES[scope]['title']}: " + note[note.index("شلت أعمدة"):])
        out[scope] = pd.DataFrame(rows, columns=cols)
    return out["payments"], out["activity"]


def _sheet(files, test, what):
    """أفضل شيت من كل ملف، ثم دمج الملفات (مثال: نشاط الفترة الأولى والثانية)."""
    got = []
    for f in files:
        raw = base64.b64decode(f["b64"])
        if len(raw) > MAX_FILE:
            raise R.ReportError(f"ملف {what} أكبر من 25 ميجا.")
        try:
            sheets = R._read_files([(str(f["name"]), raw)], [])
        except R.ReportError:
            raise
        except Exception as e:
            raise R.ReportError(f"تعذرت قراءة ملف {what}. احفظه xlsx وارفعه من جديد.") from e
        fit = [x[2] for x in sheets if test(x[2])]
        if not fit:
            raise R.MissingColumns(["Date of Receipt", "Collected By", "Payment"] if what == "السدادات" else ["Created on", "Collector by / Created by", "Notes", "Debtor / Debitor"],
                                   max((x[2] for x in sheets), key=len).columns)
        got.append(max(fit, key=len))
    if not got:
        raise R.ReportError(f"ارفع ملف {what}.")
    return pd.concat(got, ignore_index=True)


def _is_pay(df):
    c = pay_columns(df)
    return all(c[k] is not None for k in ("day", "who", "pay"))


def _is_act(df):
    c = activity.columns(df)
    return all(c[k] is not None for k in ("on", "by", "notes", "deb"))


def _work(job, bank, d1, d2, files, only):
    try:
        if files:
            job["step"] = "قراءة الملفات"
            pay, act = _sheet(files["pay"], _is_pay, "السدادات"), _sheet(files["act"], _is_act, "النشاط") if files["act"] else None
        else:
            pay, act = _from_odoo(job, bank, d1, d2)
        job.update(step="حساب الأداء", done=0, total=0)
        job.update(result=compute(bank, pay, act, d1, d2, only, "Excel" if files else "Odoo"))
        job["result"]["notes"] += job.get("notes", [])
        job["state"] = "done"
    except (R.ReportError, OdooError) as e:
        job.update(state="error", error=str(e))
    except Exception as e:             # لا نعرض النص حتى لا تظهر بيانات اتصال
        job.update(state="error", error="خطأ غير متوقع: " + type(e).__name__)
    job["t"] = time.time()


def start(bank, d1, d2, files=None, only=None):
    """يبدأ الحساب في الخلفية ويعيد رقم المهمة."""
    if bank not in TARGETS:
        raise R.ReportError("بنك غير معروف.")
    if (d1 and d2 and d1 > d2) or (not files and not (d1 and d2)):
        raise R.ReportError("حدد فترة صحيحة (من / إلى).")
    jid = uuid.uuid4().hex
    job = {"state": "run", "step": "", "done": 0, "total": 0, "error": "", "result": None, "t": time.time()}
    with _lock:
        for k in [k for k, j in _jobs.items() if j["state"] != "run" and time.time() - j["t"] > 600]:
            _jobs.pop(k)
        _jobs[jid] = job
    threading.Thread(target=_work, args=(job, bank, d1, d2, files, only), daemon=True, name="ejada-performance").start()
    return jid


def status(jid):
    return _jobs.get(jid)


# ---------- Excel ----------
def ranked(res, by, low=False, n=5):
    """أعلى أو أقل n محصلين حسب المكالمات المغطاة (cov) أو السدادات (pay). نفس الترتيب في الصفحة والملفات."""
    other = "pay" if by == "cov" else "cov"
    rows = sorted((r for r in res["rows"] if r["in"]), key=lambda r: r["name"])
    return sorted(rows, key=lambda r: (r[by], r[other]), reverse=not low)[:n]


def sup_sheets(res, jad):
    """شيتات مقارنة المشرفين."""
    S_, t, tot = res["sups"], res["target"], res["total"]["pay"] or 0
    one = [[s["name"], s["team"], s["n"], s["pay"], *(("غير متاح",) * 2 if res.get("noCalls") else (s["cov"], s["ok"])), s["cash"], s["court"], s["sch"]] for s in S_]
    two = [[s["name"], s["clients"], s["pay"], s["pay"] / tot if tot else 0] for s in S_] + [["الإجمالي", res["clients"], tot, 1 if tot else 0]]
    three = []
    for s in S_:
        goal, got = s["team"] * t["month"], s["mon"] - (0 if jad else s["monSch"])
        three.append([s["name"], s["team"], goal, got, max(0, goal - got), got / goal if goal else 0])
    a = [sum(r[i] for r in three) for i in range(1, 5)]
    three.append(["الإجمالي", *a, a[2] / a[1] if a[1] else 0])
    four = [[k["name"], k["n"], k["v"], k["v"] / tot if tot else 0] for k in res["kinds"]] + [["الإجمالي", res["total"]["n"], tot, 1 if tot else 0]]
    return {"مقارنة المشرفين": pd.DataFrame(one, columns=["المشرف", "عدد المحصلين", "عدد السدادات", "قيمة السدادات", "المكالمات المغطاة", "المكالمات الناجحة", "كاش", "ناجز", "جدولة"]),
            "سدادات المشرفين": pd.DataFrame(two, columns=["المشرف", "عدد العملاء اللي سددوا", "قيمة السدادات", "نسبة من الإجمالي"]),
            "تارجت المشرفين": pd.DataFrame(three, columns=["المشرف", "عدد المحصلين", "التارجت الشهري", "المحقق", "الباقي", "تحقيق التارجت"]),
            "حالة السداد": pd.DataFrame(four, columns=["نوع السداد", "عدد السدادات", "قيمة السداد", "نسبة من الإجمالي"])}


def excel(res, with_scheduled=False, page="team"):
    """ملف Excel للصفحة: أداء المحصلين (team) أو المشرفين (sups). الجدولة خارج تارجت الرياض إلا لو المستخدم اختار ضمها."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.formatting.rule import DataBarRule
    t, jad = res["target"], with_scheduled or res["bank"] != "RIB"
    mv, wv = (lambda r: r["mon"] - (0 if jad else r["monSch"])), (lambda r: r["week"] - (0 if jad else r["weekSch"]))

    def line(r):
        return [r["name"], r["sup"], r["cov"], r["ok"], r["ok"] / r["cov"] if r["cov"] else 0, R.fmt_hm(r["waste"]), r["pay"], r["n"],
                mv(r), t["month"], mv(r) / t["month"], wv(r), t["week"], wv(r) / t["week"]]
    head = ["المحصل", "المشرف", "المكالمات المغطاة", "المكالمات الناجحة", "نسبة النجاح", "الوقت المهدر (ساعة:دقيقة)", "السدادات في الفترة", "عدد السدادات",
            f"سدادات {res['month']}", "التارجت الشهري", "تحقيق الشهري", "سدادات الأسبوع", "التارجت الأسبوعي", "تحقيق الأسبوعي"]
    x, bm = res["total"], res["total"]["mon"] - (0 if jad else res["total"]["monSch"])
    summ = [["البنك", res["name"]], ["الفترة", f"{res['from']} إلى {res['to']}"], ["المصدر", f"{res['source']} ({res['at']})"],
            ["إجمالي المكالمات المغطاة", x["cov"]], ["إجمالي المكالمات الناجحة", x["ok"]], ["الوقت المهدر (ساعة:دقيقة)", R.fmt_hm(x["waste"])],
            ["إجمالي السدادات", x["pay"]], [f"سدادات {res['month']} المحسوبة للتارجت", bm], ["التارجت الشهري", t["bank"]], ["تحقيق التارجت الشهري", bm / t["bank"]],
            ["تارجت المحصل الشهري", t["month"]], ["تارجت المحصل الأسبوعي", t["week"]], ["بداية الأسبوع المحسوب", res["weekFrom"]]]
    summ += [["ملاحظة", n] for n in res["notes"]]
    if res["bank"] == "RIB":
        summ.append(["ملاحظة", "الجدولة " + ("محسوبة" if jad else "غير محسوبة") + " ضمن التارجت."])
    tops = [[title, i, *line(r)] for title, by, low in (("أعلى 5 في المكالمات المغطاة", "cov", False), ("أقل 5 في المكالمات المغطاة", "cov", True),
                                                       ("أعلى 5 في السدادات", "pay", False), ("أقل 5 في السدادات", "pay", True))
            for i, r in enumerate(ranked(res, by, low), 1)]
    sheets = {"ملخص الفترة": pd.DataFrame(summ, columns=["البند", "القيمة"]), "أداء المحصلين": pd.DataFrame([line(r) for r in res["rows"]], columns=head),
              "أعلى وأقل خمسة": pd.DataFrame(tops, columns=["القائمة", "الترتيب", *head])}

    if page == "sups":
        if not res.get("sups"):
            raise R.ReportError("مقارنة المشرفين متاحة لبنك الرياض فقط.")
        info = [["البنك", res["name"]], ["الفترة", f"{res['from']} إلى {res['to']}"], ["المصدر", f"{res['source']} ({res['at']})"], ["إجمالي السدادات", x["pay"]], ["عدد السدادات", x["n"]]]
        sheets = {**sup_sheets(res, jad), "ملخص الفترة": pd.DataFrame(info + [r for r in summ if r[0] == "ملاحظة"], columns=["البند", "القيمة"])}

    def style(wb):
        for ws in wb:
            ws.sheet_view.rightToLeft = True
            for c in ws[1]:
                c.fill, c.font = PatternFill("solid", fgColor="2A1E8C"), Font(bold=True, color="FFFFFF")
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[1].height = 34
            for c in ws[1]:
                h, L = str(c.value), c.column_letter
                pct, money = h.startswith(("نسبة", "تحقيق")), h.startswith(("سدادات", "السدادات", "التارجت", "قيمة", "كاش", "ناجز", "جدولة", "الباقي", "المحقق"))
                ws.column_dimensions[L].width = 28 if h in ("المحصل", "المشرف", "القائمة") else 17
                for row in range(2, ws.max_row + 1):
                    if pct or money:
                        ws[f"{L}{row}"].number_format = "0.0%" if pct else "#,##0"
                if pct and ws.max_row > 1:
                    ws.conditional_formatting.add(f"{L}2:{L}{ws.max_row}", DataBarRule("num", 0, "num", 1, color="7C5CFF"))
        ws = wb["ملخص الفترة"]
        ws.auto_filter.ref = None
        ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 36, 90
        for row in ws.iter_rows(min_row=2):
            row[0].font = Font(bold=True)
            row[1].alignment = Alignment(horizontal="right", vertical="top", wrap_text=True)
            if isinstance(row[1].value, (int, float)):
                row[1].number_format = "0.0%" if str(row[0].value).startswith("تحقيق") else "#,##0"
        for title in [n for n in wb.sheetnames if n != "ملخص الفترة"]:
            ws = wb[title]
            ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
            ws.sheet_properties.pageSetUpPr.fitToPage = True
    name = f"{'مقارنة المشرفين' if page == 'sups' else 'أداء المحصلين'} {res['name']} {res['from']} إلى {res['to']}.xlsx"
    return name, R.to_xlsx(sheets, style)

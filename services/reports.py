"""محرك التقارير (pandas). كل خطوة معرّفة حرفيًا حسب مواصفات التقارير، ولا تُخمَّن أي قيمة."""
import datetime as dt
import io
import os
import re

from zoneinfo import ZoneInfo

import pandas as pd

BANKS = {"RIB": "بنك الرياض", "SAB": "بنك ساب"}
SPEC = {
    "promises": {"title": "الوعود القائمة", "bank": True, "date": True, "file": "pending_promises"},
    "wasted": {"title": "الوقت المهدر", "bank": False, "date": False, "file": "wasted_time"},
    "neglect": {"title": "الإهمال", "bank": True, "date": True, "file": "neglect"},
    "activity": {"title": "النشاط", "bank": True, "date": False, "file": "activity"},   # الفترة بالساعة، والتاريخ للسحب من Odoo فقط
    "coverage": {"title": "تغطية العملاء", "bank": True, "date": False, "file": "client_coverage"},
    "conflict": {"title": "اختلاف الحالات", "bank": True, "date": False, "file": "state_conflicts"},
    "partial": {"title": "عدم تعميم الحالات", "bank": True, "date": False, "file": "state_not_generalized"},
}
SPEC["rotation"] = {"title": "التدوير", "bank": True, "date": False, "file": "rotation"}
SPEC["balance"] = {"title": "المساواة", "bank": True, "date": False, "file": "balance"}
SPEC["pack"] = {"title": "مجمع التقارير", "bank": True, "date": False, "file": "all_reports"}      # في pack.py
CLIENT = ("coverage", "conflict", "partial")   # تقارير على مستوى العميل، حسابها في clients.py
REBALANCE = ("rotation", "balance")               # توزيع العملاء، حسابها في rebalance.py، وتحتاج اختيارات من صفحة التقارير
AVG_CALL_MIN = 7   # متوسط مدة المكالمة (قابل للتعديل)
BREAK_MIN = 45     # وقت البريك (قابل للتعديل)
NEGLECT_DAYS = 3   # الإهمال: أكبر من هذا العدد من الأيام


class ReportError(Exception):
    pass


class MissingColumns(ReportError):
    def __init__(self, missing, found):
        self.missing, self.found = missing, list(found)
        super().__init__(
            "أعمدة مطلوبة غير موجودة: " + "، ".join(missing)
            + "\nالأعمدة التي وجدتها في الملف: " + "، ".join(str(c) for c in self.found[:60])
        )


# ---------- أدوات النصوص والتواريخ ----------
def norm(s):
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def norm_sab(s):
    return re.sub(r"\s*-\s*", "-", norm(s))


def blank(v):
    if v is None or v is False:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(v, str) and v.strip() == ""


def _serial(x):
    try:
        x = float(x)
        if not 20000 < x < 80000:
            return None
        return dt.datetime(1899, 12, 30) + dt.timedelta(days=x)
    except (OverflowError, ValueError):
        return None


_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?")
_DMY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?")


def _mk(y, mo, d, h=0, mi=0, s=0):
    try:
        return dt.datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
    except ValueError:
        return None


def to_datetime(v):
    if blank(v):
        return None
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime().replace(tzinfo=None)
    if isinstance(v, dt.datetime):
        return v.replace(tzinfo=None)
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return _serial(v)
    s = str(v).strip()
    m = _ISO.match(s)
    if m:
        return _mk(*m.groups())
    m = _DMY.match(s)
    if m:
        d, mo, y, h, mi, sec = m.groups()
        return _mk(y, mo, d, h, mi, sec)
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return _serial(s)
    return None


def to_date(v):
    d = to_datetime(v)
    return d.date() if d else None


def fmt_date(d):
    return d.strftime("%Y-%m-%d") if d else None


def fmt_hm(minutes):
    m = int(minutes + 0.5)
    return f"{m // 60}:{m % 60:02d}"


# ---------- الأعمدة ----------
# عمود اسم المحصل في النشاط: Collector by أولًا، وCreated by لو مش موجود
COLLECTOR = ("Collector by", "Collected by", "Collector", "Created by")
ALIASES = {"created by": COLLECTOR, "debitor": ("Debitor", "Debtor", "ID Number"), "sub state": ("Sub State", "Sup State", "SubState"),
           "product": ("التمويل-Product", "Product-التمويل", "Product", "المنتج"), "net amount": ("Net Amount", "Net Amt", "Remaining Amount", "المبلغ المتبقي", "المتبقي"),
           "payment": ("Payment", "Payments", "Payment Amount", "Paid Amount", "Total Payment"), "salesperson": ("Salesperson", "المحصل"),
           "sales team": ("Sales Team", "Team", "المشرف")}


def squash(s):
    """اسم العمود بدون مسافات وشرطات، وبدون بادئة Claim/ التي يضيفها Odoo."""
    return re.sub(r"[\s\-–—_/|.:]+", "", re.sub(r"^\s*claim\s*/", "", str(s).lower())).replace("ى", "ي")


def find_col(df, name):
    names = ALIASES.get(norm(name), (name,))
    for form in (norm, squash):          # المطابقة الحرفية أولًا، ثم بدون المسافات والشرطات
        for t in map(form, names):
            for c in df.columns:
                if t and form(c) == t:
                    return c
    return None


def require(df, names):
    cols, missing = {}, []
    for n in names:
        c = find_col(df, n)
        if c is None:
            missing.append(n)
        else:
            cols[n] = c
    if missing:
        raise MissingColumns(missing, df.columns)
    return cols


def required_columns(kind, bank):
    if kind == "wasted":
        return ["Created on", "Created by"]
    if kind == "activity":
        return ["Created on", "Created by", "Notes"]
    state = "Main State" if bank == "RIB" else "Sub State"
    if kind in CLIENT:
        return ["Debitor", state, "Sales Team", "Salesperson"]
    if kind in REBALANCE:
        return ["Debitor", "Salesperson", "Sales Team", "Net Amount", "Product", state]
    base = ["Follow up Last Date", "Sales Team", "Salesperson", state]
    return base + (["Follow up Due Date"] if kind == "promises" else [])


def _state_matcher(bank, values):
    if bank == "RIB":
        ok = {norm(v) for v in values}
        return lambda x: norm(x) in ok
    ok = {norm_sab(v) for v in values}
    return lambda x: norm_sab(x) in ok


def _near_notes(series, matched_mask, words, label):
    """قيم حالة قريبة لم تُعتبر، للتنبيه فقط."""
    seen = []
    for v in series[~matched_mask].dropna().unique():
        n = norm(v)
        if any(w in n for w in words) and str(v) not in seen:
            seen.append(str(v))
    return [f"{label}: وجدت قيمة «{x}» ولم أعتبرها. أخبرني إن كانت تُحسب." for x in seen[:5]]


def _exclusions(d, cols, bank, log, notes):
    team = d[cols["Sales Team"]].map(norm)
    arch = (team == "all bank").astype(bool)
    d1 = d[~arch]
    hold_name = f"hold ii {bank.lower()}"
    hold = (d1[cols["Salesperson"]].map(norm) == hold_name).astype(bool)
    d2 = d1[~hold]
    log.append((f"استبعاد الأرشيف (All Bank: {int(arch.sum())}) والهولد (Hold II {bank}: {int(hold.sum())})", len(d2), len(d) - len(d2)))
    return d2


# ---------- تقرير الوعود القائمة ----------
def pending_promises(df, bank, rdate):
    state_col = "Main State" if bank == "RIB" else "Sub State"
    cols = require(df, required_columns("promises", bank))
    d0 = df.reset_index(drop=True)
    log, notes = [("الملف الأصلي", len(d0), 0)], []
    due = d0[cols["Follow up Due Date"]].map(to_date)
    last = d0[cols["Follow up Last Date"]].map(to_date)
    m1 = due.map(lambda x: x == rdate).astype(bool)
    d1 = d0[m1]
    log.append(("Follow up Due Date = تاريخ التقرير", len(d1), len(d0) - len(d1)))
    last1 = last[m1]
    m2 = last1.map(lambda x: x != rdate).astype(bool)
    d2 = d1[m2]
    log.append(("إزالة ما تمت متابعته في تاريخ التقرير", len(d2), len(d1) - len(d2)))
    if bank == "RIB":
        match = _state_matcher("RIB", ["واعد بالسداد"])
        label = "Main State = «واعد بالسداد»"
    else:
        match = _state_matcher("SAB", ["PP", "Promise To Pay - وعد بالسداد"])
        label = "Sub State = PP أو Promise To Pay - وعد بالسداد"
    ms = d2[cols[state_col]].map(match).astype(bool)
    notes += _near_notes(d2[cols[state_col]], ms, ("promise", "وعد", "pp"), "الحالة")
    d3 = d2[ms]
    log.append((label, len(d3), len(d2) - len(d3)))
    d4 = _exclusions(d3, cols, bank, log, notes)
    out = d4.copy()
    due4, last4 = due[d4.index], last[d4.index]
    newcol = "عدد ايام الترحيل"
    days = [(a - b).days if (a and b) else None for a, b in zip(due4, last4)]
    out[cols["Follow up Due Date"]] = [fmt_date(x) for x in due4]
    out[cols["Follow up Last Date"]] = [fmt_date(x) for x in last4]
    out.insert(list(out.columns).index(cols["Follow up Last Date"]) + 1, newcol, pd.array(days, dtype="Int64"))
    log.append((f"إضافة عمود «{newcol}» بعد Follow up Last Date", len(out), 0))
    return {"sheets": {"التقرير": out}, "log": log, "notes": notes, "preview": out,
            "preview_cols": [cols["Follow up Due Date"], cols["Follow up Last Date"], newcol, cols[state_col], cols["Salesperson"]]}


# ---------- تقرير الإهمال ----------
def neglect(df, bank, rdate):
    state_col = "Main State" if bank == "RIB" else "Sub State"
    cols = require(df, required_columns("neglect", bank))
    d0 = df.reset_index(drop=True)
    log, notes = [("الملف الأصلي", len(d0), 0)], []
    d1 = _exclusions(d0, cols, bank, log, notes)
    if bank == "RIB":
        match = _state_matcher("RIB", ["متجاوب", "واعد بالسداد"])
        label = "Main State = «متجاوب» أو «واعد بالسداد»"
        words = ("responsive", "متجاوب")
    else:
        match = _state_matcher("SAB", ["PP", "Promise To Pay - وعد بالسداد"])
        label = "Sub State = PP أو Promise To Pay - وعد بالسداد"
        words = ("promise", "وعد", "pp")
    ms = d1[cols[state_col]].map(match).astype(bool)
    notes += _near_notes(d1[cols[state_col]], ms, words, "الحالة")
    d2 = d1[ms]
    log.append((label, len(d2), len(d1) - len(d2)))
    last = d2[cols["Follow up Last Date"]].map(to_date)
    no_last = last.isna()
    newcol = "عدد الايام المهملة"
    days = last.map(lambda x: (rdate - x).days if x else None)
    keep = days.map(lambda x: x is not None and x > NEGLECT_DAYS).astype(bool)
    d3 = d2[keep]
    log.append((f"إضافة «{newcol}» وإبقاء ما هو أكبر من {NEGLECT_DAYS} أيام", len(d3), len(d2) - len(d3)))
    notes.append(f"صفوف استُبعدت لأن Follow up Last Date فاضي: {int(no_last.sum())}")
    out = d3.copy()
    out[cols["Follow up Last Date"]] = [fmt_date(x) for x in last[d3.index]]
    out.insert(list(out.columns).index(cols["Follow up Last Date"]) + 1, newcol, [int(x) for x in days[d3.index]])
    return {"sheets": {"التقرير": out}, "log": log, "notes": notes, "preview": out,
            "preview_cols": [cols["Follow up Last Date"], newcol, cols[state_col], cols["Salesperson"], cols["Sales Team"]]}


# ---------- تقرير الوقت المهدر ----------
def wasted_time(frames, avg=AVG_CALL_MIN, brk=BREAK_MIN):
    parts = []
    for df in frames:
        c = require(df, ["Created on", "Created by"])
        parts.append(pd.DataFrame({"ts": df[c["Created on"]].map(to_datetime), "who": df[c["Created by"]]}))
    allr = pd.concat(parts, ignore_index=True)
    bad = allr["ts"].isna() | allr["who"].map(blank)
    n_bad = int(bad.sum())
    allr = allr[~bad].copy()
    allr["who"] = allr["who"].astype(str).str.strip()
    allr["key"] = allr["who"].map(norm)
    allr["ts"] = allr["ts"].map(lambda t: t.replace(microsecond=0))
    before = len(allr)
    allr = allr.drop_duplicates(["key", "ts"])
    dups = before - len(allr)
    names = allr.groupby("key")["who"].first()
    allr["day"] = allr["ts"].map(lambda t: t.date())
    allr = allr.sort_values(["key", "day", "ts"])
    det, daily = [], []
    for (key, day), g in allr.groupby(["key", "day"], sort=True):
        prev, total = None, 0.0
        for ts in g["ts"]:
            if prev is None:
                det.append([names[key], fmt_date(day), ts.strftime("%H:%M:%S"), None, None, None])
            else:
                diff = (ts - prev).total_seconds() / 60
                after = diff - avg
                w = max(0.0, after)
                total += w
                det.append([names[key], fmt_date(day), ts.strftime("%H:%M:%S"), round(diff, 2), round(after, 2), round(w, 2)])
            prev = ts
        net = max(0.0, total - brk)
        daily.append([names[key], fmt_date(day), len(g), g["ts"].min().strftime("%H:%M:%S"), g["ts"].max().strftime("%H:%M:%S"),
                      round(total, 2), round(net, 2), fmt_hm(net)])
    cols_d = ["المحصل", "اليوم", "عدد المكالمات", "أول مكالمة", "آخر مكالمة",
              "مجموع الوقت المهدر (دقيقة)", "بعد خصم البريك (دقيقة)", "الوقت المهدر (ساعة:دقيقة)"]
    rep = pd.DataFrame(daily, columns=cols_d)
    detail = pd.DataFrame(det, columns=["المحصل", "اليوم", "وقت المكالمة", "الفرق عن اللي قبلها (دقيقة)",
                                       f"بعد خصم {avg}", "الوقت المهدر"])
    sheets = {"التقرير": rep}
    n_days = rep["اليوم"].nunique() if len(rep) else 0
    tot = None
    if n_days > 1:
        tot = rep.groupby("المحصل", sort=True).agg(
            **{"عدد الأيام": ("اليوم", "nunique"), "عدد المكالمات": ("عدد المكالمات", "sum"),
               "إجمالي الوقت المهدر الصافي (دقيقة)": ("بعد خصم البريك (دقيقة)", "sum")}).reset_index()
        tot["إجمالي الوقت المهدر الصافي (دقيقة)"] = tot["إجمالي الوقت المهدر الصافي (دقيقة)"].round(2)
        tot["ساعة:دقيقة"] = tot["إجمالي الوقت المهدر الصافي (دقيقة)"].map(fmt_hm)
        sheets["إجمالي المحصلين"] = tot
    sheets["تفاصيل"] = detail
    log = [("المكالمات بعد الدمج وشيل المكرر", len(allr), 0)]
    notes = [f"مكالمات مكررة اتشالت: {dups}", f"صفوف مُتجاهلة (تاريخ غير مقروء أو محصل فاضي): {n_bad}",
             f"عدد المحصلين: {allr['key'].nunique()} | عدد الأيام: {n_days}",
             f"الثوابت: متوسط المكالمة {avg} دقيقة، البريك {brk} دقيقة",
             "مطابقة اسم المحصل تجاهلت المسافات الزيادة والحروف الكابيتال/السمول."]
    prev = tot if tot is not None else rep
    return {"sheets": sheets, "log": log, "notes": notes, "preview": prev,
            "preview_cols": list(prev.columns)[:5] if tot is not None else ["المحصل", "اليوم", "عدد المكالمات", "بعد خصم البريك (دقيقة)", "الوقت المهدر (ساعة:دقيقة)"]}


# ---------- التحميل والتصدير ----------
def _read_files(files, req):
    out, seen = [], []
    for fname, data in files:
        n = (fname or "").lower()
        if n.endswith(".csv"):
            df = None
            for enc in ("utf-8-sig", "cp1256", "utf-8"):
                try:
                    df = pd.read_csv(io.BytesIO(data), encoding=enc, dtype=object)
                    break
                except UnicodeDecodeError:
                    continue
            if df is None:
                raise ReportError("تعذر قراءة ترميز ملف CSV.")
            sheets = {"CSV": df}
        elif n.endswith((".xlsx", ".xlsm", ".xls")):
            sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, dtype=object)
        else:
            raise ReportError("صيغة غير مدعومة: " + str(fname) + ". أرسل XLSX أو CSV.")
        for sname, df in sheets.items():
            if re.search(r"pivot|ملخص", norm(sname)):
                continue
            seen.append(df)
            if all(find_col(df, c) for c in req):
                out.append((fname, sname, df))
    if not out:
        if not seen:
            raise ReportError("لم أجد شيت بيانات في الملف.")
        first = seen[0]
        raise MissingColumns([c for c in req if not find_col(first, c)], first.columns)
    return out


def to_xlsx(sheets, styler=None):
    from openpyxl.utils import get_column_letter

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name, df in sheets.items():
            name = name[:31]
            df.to_excel(w, sheet_name=name, index=False)
            ws = w.sheets[name]
            ws.auto_filter.ref = ws.dimensions
            ws.freeze_panes = "A2"
            for i, c in enumerate(df.columns, 1):
                ws.column_dimensions[get_column_letter(i)].width = min(40, max(11, len(str(c)) + 3))
        if styler:
            styler(w.book)
    return buf.getvalue()


def _plain(wb):
    """تنسيق بسيط لملف التفاصيل."""
    from openpyxl.styles import Alignment, Font, PatternFill
    for ws in wb:
        ws.sheet_view.rightToLeft = True
        for c in ws[1]:
            c.fill, c.font, c.alignment = PatternFill("solid", fgColor="1C3B69"), Font(bold=True, color="FFFFFF"), Alignment(horizontal="center", vertical="center", wrap_text=True)
            if str(c.value).startswith("المبلغ"):
                for r in range(2, ws.max_row + 1):
                    ws.cell(r, c.column).number_format = "#,##0"


def _preview(df, cols, n=5):
    if df is None or len(df) == 0:
        return "لا توجد صفوف في النتيجة."
    cols = [c for c in cols if c in df.columns][:6] or list(df.columns)[:6]
    lines = []
    for i, (_, r) in enumerate(df.head(n).iterrows(), 1):
        lines.append(f"{i}) " + " | ".join(f"{c}: {'' if blank(r[c]) else str(r[c])[:30]}" for c in cols))
    return "\n".join(lines)


def run_report(kind, files=None, df=None, bank=None, rdate=None, t1=None, t2=None, opts=None):
    spec = SPEC[kind]
    if spec["bank"] and bank not in BANKS:
        raise ReportError("حدد البنك أولًا.")
    if spec["date"] and rdate is None:
        raise ReportError("حدد تاريخ التقرير.")
    req = required_columns(kind, bank)
    if df is not None:
        require(df, req)
        frames = [("Odoo", "Odoo", df)]
    else:
        frames = _read_files(files or [], req)
    extra = []
    if kind == "wasted":
        res = wasted_time([f[2] for f in frames])
    elif kind == "activity":
        from services import activity
        res = activity.build(pd.concat([f[2] for f in frames], ignore_index=True), bank, t1, t2)
        rdate = res["day"]
    else:
        if len(frames) > 1:
            extra.append(f"وجدت أكثر من شيت مناسب، استخدمت الأول: {frames[0][1]}")
        if kind in CLIENT + REBALANCE:
            from services import clients, rebalance
            res = clients.build(kind, frames[0][2], bank) if kind in CLIENT else rebalance.build(kind, frames[0][2], bank, opts)
            rdate = rdate or dt.datetime.now(ZoneInfo(os.getenv("TZ_NAME", "Asia/Riyadh"))).date()
        else:
            res = (pending_promises if kind == "promises" else neglect)(frames[0][2], bank, rdate)
    res["notes"] = extra + res["notes"]
    from services import summary
    main, more = res["sheets"]["التقرير"], {k: v for k, v in res["sheets"].items() if k not in ("التقرير", "ملخص التقرير") and len(v)}
    if kind in CLIENT + REBALANCE:         # الملخص التفصيلي في ملف التفاصيل
        more = {"ملخص قبل وبعد" if kind in REBALANCE else "ملخص تفصيلي": res["sheets"]["ملخص التقرير"], **more}
    title = res.get("head") or f"تقرير {spec['title']}"
    xlsx = summary.book(kind, main, bank or summary.bank_of(main, "المحصل"), title, res.get("styler"))
    tag = f"{bank}_{rdate}" if bank else dt.date.today().isoformat()
    head = spec["title"] + (f" — {BANKS[bank]}" if bank else "") + (f" — {rdate}" if rdate else "")
    lines = [head, "", "الخطوات:"]
    for label, n, removed in res["log"]:
        lines.append(f"• {label}: {n} صف" + (f" (اتشال {removed})" if removed else ""))
    if res["notes"]:
        lines += ["", "ملاحظات:"] + [f"• {x}" for x in res["notes"]]
    lines += ["", "أول 5 صفوف:", _preview(res["preview"], res["preview_cols"])]
    rows = len(res["sheets"]["التقرير"])
    return {"title": spec["title"], "bank": bank, "rdate": str(rdate) if rdate else None, "xlsx": xlsx,
            "filename": f"{spec['file']}_{tag}.xlsx", "rows": rows, "head": title, "more": to_xlsx(more, _plain) if more else None, "text": "\n".join(lines), "log": res["log"],
            "frame": res["sheets"]["التقرير"], "source": (opts or {}).get("source") or ("Odoo" if df is not None else "Excel"),
            "summary": res["sheets"].get("ملخص التقرير"), "doubt": res.get("doubt", []), "notes": res["notes"]}

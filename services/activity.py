"""تقرير النشاط: المكالمات المغطاة والناجحة لكل محصل في فترة من اليوم. التقييم من services/activity_model.py."""
import datetime as dt
import io

import pandas as pd

from services import activity_model as M
from services.reports import COLLECTOR, MissingColumns, ReportError, blank, find_col, norm, to_datetime

COL_TIME, COL_OK = "Time", "المكالمات الناجحة"
S_ROWS, S_COV, S_OK, S_RATE = "عدد الصفوف في الفترة", "المكالمات المغطاة", "المكالمات الناجحة", "نسبة النجاح %"
DAY = (dt.time(0, 0, 0), dt.time(23, 59, 59))


def columns(df):
    """أسماء الأعمدة الفعلية في الملف. Debtor قد يكون اسمه Debitor."""
    names = {"on": ("Created on",), "by": ("Created by",), "notes": ("Notes", "Note"), "deb": ("Debtor", "Debitor"),
             "team": ("Team", "Sales Team"), "type": ("Portfolio Type",), "ok": (COL_OK,), "time": (COL_TIME,)}
    out = {k: next((c for c in (find_col(df, n) for n in v) if c is not None), None) for k, v in names.items()}
    for c in df.columns:   # أعمدة قالب Odoo تأتي مثل «Claim / التمويل-Product»
        n = norm(c)
        out["product"] = out.get("product") or (c if "product" in n else None)
        out["age"] = out.get("age") or (c if "عمر" in n and "دين" in n else None)
    return out


def require(df):
    c = columns(df)
    miss = [n for k, n in (("on", "Created on"), ("by", "Collector by / Created by"), ("notes", "Notes"), ("deb", "Debtor / Debitor")) if c[k] is None]
    if miss:
        raise MissingColumns(miss, df.columns)
    return c


def end_time(t):
    """نهاية الفترة تشمل الدقيقة كلها."""
    return t.replace(second=59) if t.second == 0 else t


def _debtor(v, i):
    if blank(v):
        return f"#{i}"     # بدون هوية: كل صف عميل مستقل
    s = norm(v)
    return s[:-2] if s.endswith(".0") else s


def label_rows(df, c):
    """احتمال النجاح لكل صف. كل نص يُقيَّم مرة واحدة."""
    m = M.get()
    memo = {}
    return [memo[t] if t in memo else memo.setdefault(t, m.prob(t)) for t in ("" if blank(x) else str(x) for x in df[c["notes"]])]


def build(df, bank=None, t1=None, t2=None):
    c = require(df)
    t1, t2 = t1 or DAY[0], end_time(t2 or DAY[1])
    if t1 > t2:
        raise ReportError("بداية الفترة بعد نهايتها. راجع الساعة من / إلى.")
    d0 = df.reset_index(drop=True)
    log, notes = [("الملف الأصلي", len(d0), 0)], []
    drop = [c[k] for k in ("time", "ok") if c[k] is not None]
    if drop:
        notes.append("الأعمدة " + "، ".join(f"«{x}»" for x in drop) + " موجودة في الملف، فأعدت حسابها من جديد.")
        d0 = d0.drop(columns=drop)
    if bank and c["type"] is not None:
        kinds = d0[c["type"]].map(lambda x: "" if blank(x) else norm(x))
        other = kinds.isin([b for b in ("rib", "sab") if b != bank.lower()])
        if other.any():
            d0 = d0[~other]
            log.append((f"إبقاء صفوف بنك {bank} فقط", len(d0), int(other.sum())))
    ts = d0[c["on"]].map(to_datetime)
    bad = ts.isna()
    if bad.any():
        notes.append(f"صفوف مُتجاهلة لأن Created on غير مقروء: {int(bad.sum())}")
        d0, ts = d0[~bad], ts[~bad]
    nobody = d0[c["by"]].map(blank).astype(bool)
    if nobody.any():
        notes.append(f"صفوف مُتجاهلة لأن اسم المحصل فاضي: {int(nobody.sum())}")
        d0, ts = d0[~nobody], ts[~nobody]
    inside = ts.map(lambda x: t1 <= x.time().replace(microsecond=0) <= t2).astype(bool) if len(ts) else ts.astype(bool)
    before = len(d0)
    d, ts = d0[inside].copy(), ts[inside]
    log.append((f"المكالمات من {t1:%H:%M:%S} إلى {t2:%H:%M:%S}", len(d), before - len(d)))
    if not len(d):
        raise ReportError(f"لا توجد مكالمات من {t1:%H:%M} إلى {t2:%H:%M} في هذه البيانات.")
    probs = label_rows(d, c)
    ok = [int(p >= 0.5) for p in probs]
    d[c["on"]] = [x.replace(microsecond=0) for x in ts]
    d.insert(list(d.columns).index(c["on"]) + 1, COL_TIME, [x.strftime("%H:%M:%S") for x in ts])
    d.insert(list(d.columns).index(c["notes"]) + 1, COL_OK, ok)

    w = pd.DataFrame({"who": [str(x).strip() for x in d[c["by"]]], "deb": [_debtor(v, i) for i, v in zip(d.index, d[c["deb"]])], "ok": ok}, index=d.index)
    w["key"] = w["who"].map(norm)
    w["pair"] = w["key"] + "|" + w["deb"]
    for k in ("team", "product", "age"):
        w[k] = [("—" if blank(x) else str(x).strip()) for x in d[c[k]]] if c.get(k) is not None else "—"

    def nums(g, col="pair"):
        cov, good = g[col].nunique(), g.loc[g["ok"] == 1, col].nunique()
        return [len(g), cov, good, round(good / cov * 100, 1) if cov else 0.0]

    names = w.groupby("key")["who"].first()
    summ = [[names[k], *nums(g)] for k, g in w.groupby("key", sort=False)]
    summ.sort(key=lambda r: (-r[2], str(r[0])))
    head = ["المحصل", S_ROWS, S_COV, S_OK, S_RATE]
    total = ["الإجمالي", *nums(w, "deb")]
    summary = pd.DataFrame(summ + [total], columns=head)
    per_sum = sum(r[2] for r in summ), sum(r[3] for r in summ)
    if per_sum[0] != total[2]:
        notes.append(f"مجموع المحصلين {per_sum[0]} مغطاة و{per_sum[1]} ناجحة، والإجمالي {total[2]} و{total[3]} لأن العميل الذي كلمه أكثر من محصل يُحسب مرة واحدة في الإجمالي.")

    sheets = {"التقرير": d, "ملخص التقرير": summary}
    parts = []
    team_of = w.groupby("key")["team"].agg(lambda s: s.mode().iloc[0])
    if c["team"] is not None:
        parts += [["المشرف والمحصل", team, names[k], *nums(w[w["key"] == k])] for k, team in sorted(team_of.items(), key=lambda x: (x[1], names[x[0]]))]
    for k, title in (("product", "المنتج"), ("age", "عمر المديونية")):
        if c.get(k) is not None:
            parts += [[title, team, val, *nums(g)] for (team, val), g in w.groupby(["team", k], sort=True)]
    if parts:
        sheets["تفصيل المشرفين"] = pd.DataFrame(parts, columns=["التقسيم", "المشرف", "البند", *head[1:]])

    model = M.get()
    doubt = {}
    for text, p, y in zip(d[c["notes"]], probs, ok):
        if M.LOW <= p <= M.HIGH and not model.answered(text):
            x = doubt.setdefault(M.norm(text), [str(text).strip(), 0, p, y])
            x[1] += 1
    rev = sorted(doubt.values(), key=lambda x: (-x[1], abs(x[2] - 0.5)))
    sheets["إفادات للمراجعة"] = pd.DataFrame([[t, n, round(p * 100), "ناجحة" if y else "غير ناجحة"] for t, n, p, y in rev],
                                              columns=["الإفادة", "عدد مرات الظهور", "احتمال النجاح %", "التقييم المختار"])
    notes.append(f"إفادات غير مؤكدة (30% إلى 70%): {len(rev)}، موجودة في شيت «إفادات للمراجعة».")
    days = sorted({x.date() for x in ts})
    if len(days) > 1:
        notes.append(f"البيانات فيها {len(days)} أيام ({days[0]} إلى {days[-1]})، والفترة طُبِّقت على كل يوم. العميل يُحسب مرة واحدة للمحصل على كل الأيام.")
    return {"sheets": sheets, "log": log, "notes": notes, "preview": summary, "preview_cols": head, "doubt": rev, "day": days[-1],
            "styler": lambda wb: style(wb, c)}


def style(wb, c):
    from openpyxl.styles import Alignment, Font, PatternFill
    yellow, headf = PatternFill("solid", fgColor="FFFF00"), PatternFill("solid", fgColor="1F3864")
    for ws in wb:
        ws.sheet_view.rightToLeft = True
        for x in ws[1]:
            x.fill, x.font = headf, Font(bold=True, color="FFFFFF")
            x.alignment = Alignment(horizontal="center", vertical="center")
    ws = wb["التقرير"]
    h = {x.value: x.column for x in ws[1]}
    ws.column_dimensions[ws.cell(1, h[c["notes"]]).column_letter].width = 60
    ws.column_dimensions[ws.cell(1, h[c["on"]]).column_letter].width = 20
    for r in range(2, ws.max_row + 1):
        ws.cell(r, h[c["on"]]).number_format = "yyyy-mm-dd hh:mm:ss"
        if ws.cell(r, h[COL_OK]).value == 1:
            ws.cell(r, h[c["notes"]]).fill = yellow
    ws = wb["ملخص التقرير"]
    ws.column_dimensions["A"].width = 32
    for x in ws[ws.max_row]:
        x.font, x.fill = Font(bold=True), PatternFill("solid", fgColor="CCEFE7")
    if "تفصيل المشرفين" in wb.sheetnames:
        for col, wd in (("B", 28), ("C", 30)):
            wb["تفصيل المشرفين"].column_dimensions[col].width = wd
    wb["إفادات للمراجعة"].column_dimensions["A"].width = 80


# ---------- ملفات التدريب ----------
def _is_yellow(cell):
    f = cell.fill
    if f is None or f.fill_type != "solid":
        return False
    col = f.fgColor
    if col.type == "rgb" and isinstance(col.rgb, str):
        r, g, b = (int(col.rgb[-6:][i:i + 2], 16) for i in (0, 2, 4))
        return r >= 200 and g >= 190 and b <= 170 and abs(r - g) <= 70
    return (col.type == "indexed" and col.indexed in (5, 13, 34, 43, 51)) or (col.type == "theme" and col.theme == 7)


def training_items(data):
    """يقرأ ملفًا معلّمًا: خلفية صفراء في Notes، أو عمود المكالمات الناجحة فيه 1 و0. يعيد (عناصر، طريقة التعليم)."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception as e:
        raise ReportError("تعذرت قراءة ملف التدريب. ارفع ملف xlsx.") from e
    for ws in wb:
        rows = ws.iter_rows()
        first = next(rows, None)
        if not first:
            continue
        head = {norm(x.value): i for i, x in enumerate(first) if x.value is not None}
        nt = head.get("notes", head.get("note"))
        by, deb, okc = next((head[k] for k in map(norm, COLLECTOR) if k in head), None), head.get("debtor", head.get("debitor")), head.get(norm(COL_OK))
        if nt is None or by is None:
            continue
        raw = [(r[nt].value, _is_yellow(r[nt]), r[okc].value if okc is not None else None, r[by].value, r[deb].value if deb is not None else None)
               for r in rows if len(r) > nt]
        yellow = any(x[1] for x in raw)
        if not yellow and okc is None:
            raise ReportError("لا يوجد تعليم في الملف: لا خلفية صفراء في Notes ولا عمود «المكالمات الناجحة».")
        items = []
        for t, y, v, who, d in raw:
            if blank(t):
                continue
            lab = int(y) if yellow else int(str(v).strip() in ("1", "1.0"))
            items.append((str(t), lab, "" if blank(d) else f"{norm(who)}|{_debtor(d, 0)}"))
        if not items or len({y for _, y, _ in items}) < 2:
            raise ReportError("ملف التدريب يحتاج إفادات ناجحة وغير ناجحة معًا.")
        return items, "اللون الأصفر" if yellow else f"عمود {COL_OK}"
    raise ReportError("لم أجد شيت فيه Notes و Collector by في ملف التدريب.")


def conflicts(items):
    """نفس الإفادة معلّمة مرة ناجحة ومرة لأ، بعد استبعاد المكالمات المكررة لنفس العميل."""
    good = {g for _, y, g in items if y and g}
    seen = {}
    for t, y, g in items:
        if y or g not in good:
            seen.setdefault(M.norm(t), [t.strip(), 0, 0])[1 if y else 2] += 1
    return [v for k, v in seen.items() if k and v[1] and v[2]]

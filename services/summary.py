"""ملف أي تقرير صفحتين: «التقرير»، و«ملخص التقرير» فيها Pivot Table بتنسيق البنك.

- الرياض: عنوان كحلي ورأس وإجمالي أخضر فاتح، والمشرف قبل المحصل. ساب: عنوان أبيض ورأس وإجمالي رمادي، والمحصل فقط.
- شعار البنك من services/logos/RIB.png وservices/logos/SAB.png. لو الملف غير موجود يظهر العنوان بدون شعار.
- الـ Pivot العادي لا يحسب «عميل بدون تكرار»، فنضع بياناته في شيت مخفي فيه 1 لأول ظهور للعميل و0 لغيره.
  صف الإجمالي تحت الـ Pivot قيمة مستقلة: العميل المتكرر عند أكثر من محصل أو تقرير يُحسب فيه مرة واحدة.
"""
import io
import os
import re
import zipfile
from datetime import time as dtime


from services import reports as R

SHEET, HIDDEN = "ملخص التقرير", "بيانات الملخص"
SUP, WHO, NAME, TOTAL = "المشرف", "المحصل", "اسم التقرير", "الاجمالى"
N_CLIENTS, AMOUNT, COVERED, GOOD, CALLS, WASTE = "عدد العملاء", "المبلغ المتبقى", "المكالمات المغطاة", "المكالمات الناجحة", "عدد المكالمات", "الوقت المهدر"
THEME = {"RIB": {"title": "230871", "ink": "FFFFFF", "head": "CCEFE7"}, "SAB": {"title": "FFFFFF", "ink": "C00000", "head": "A6A6A6"}}
LOGOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logos")
FMT = {AMOUNT: "#,##0", WASTE: "[h]:mm"}


def activity_title(t1, t2):
    """عنوان النشاط حسب الفترة المختارة."""
    base = "تقرير مجمع النشاط اليومى"
    if (not t1 or t1 == dtime(0)) and (not t2 or (t2.hour, t2.minute) == (23, 59)):
        return base
    if (not t1 or t1.hour < 12) and t2 and t2 < dtime(12):
        return base + " للفترة الاولى"
    if t1 and t1 >= dtime(12):
        return base + " للفترة الثانية"
    return f"{base} من {t1 or dtime(0):%H:%M} الى {t2 or dtime(23, 59):%H:%M}"


def bank_of(df, col):
    """بنك تقرير ليس له بنك محدد (الوقت المهدر): من بادئة اسم المحصل ثم من فريق التحصيل."""
    from services import roster
    sab = {roster.key(m) for s in roster.get().get("SAB", []) for m in s["members"]} - {roster.key(m) for s in roster.get().get("RIB", []) for m in s["members"]}
    n = sum(1 if R.norm(x).startswith("sab") or roster.key(x) in sab else -1 for x in df[col])
    return "SAB" if n > 0 else "RIB"


# ---------- بيانات الملخص ----------
def _names(series, empty):
    """توحيد كتابة الاسم: المسافات وبادئة البنك لا تصنع اسمين. تظهر أكثر كتابة تكرارًا."""
    from services import roster
    seen = {}
    raw = ["" if R.blank(x) else " ".join(str(x).split()) for x in series]
    for x in raw:
        if x:
            seen.setdefault(roster.key(x) or x, {}).setdefault(x, 0)
            seen[roster.key(x) or x][x] += 1
    best = {k: max(v, key=v.get) for k, v in seen.items()}
    return [best[roster.key(x) or x] if x else empty for x in raw]


def _same_case(vals, empty):
    """Excel لا يفرق بين cc وCC في الـ Pivot، فنوحّدهم على أكثر كتابة تكرارًا."""
    raw = [empty if R.blank(x) else " ".join(str(x).split()) for x in vals]
    seen = {}
    for x in raw:
        seen.setdefault(x.lower(), {}).setdefault(x, 0)
        seen[x.lower()][x] += 1
    return [max(seen[x.lower()], key=seen[x.lower()].get) for x in raw]


def _first(keys, ids, hit=None):
    """1 لأول ظهور للعميل داخل المجموعة (وبشرط hit لو موجود)، و0 لغير ذلك."""
    seen, out = set(), []
    for i, (k, c) in enumerate(zip(keys, ids)):
        ok = (hit is None or hit[i]) and (k, c) not in seen
        if ok:
            seen.add((k, c))
        out.append(int(ok))
    return out


def _ids(df, *names):
    from services.clients import client_key
    c = next((x for x in (R.find_col(df, n) for n in names) if x is not None), None)
    return [(client_key(x) or f"#{i}") for i, x in enumerate(df[c])] if c is not None else [f"#{i}" for i in range(len(df))]


def sections(kind, df, bank, title):
    """أقسام صفحة الملخص. كل قسم: {title, keys:[(اسم، قيم)], values:[(اسم، قيم)], total:[...], sort}."""
    from services import rebalance, roster
    if kind in ("pack", "combined"):
        names = [str(x) for x in df[NAME]]
        ids = _ids(df, "_id")
        amt = [None if R.blank(x) else float(x) for x in df["_amt"]]
        vals = [(N_CLIENTS, _first(names, ids)), (AMOUNT, amt)]
        return [{"title": title, "keys": [(NAME, names)], "values": vals, "total": [len(set(ids)), sum(a or 0 for a in amt)], "sort": True}]

    who_col = {"activity": "Created by", "wasted": "المحصل", "rotation": "المحصل الجديد", "balance": "المحصل الجديد"}.get(kind, "Salesperson")
    who = _names(df[R.find_col(df, who_col)], "بدون محصل")
    sc = R.find_col(df, "المشرف الجديد") if kind in R.REBALANCE else R.find_col(df, "Sales Team")
    if sc is not None:
        sup = _names(df[sc], "بدون مشرف")
    else:                                    # الوقت المهدر ليس فيه عمود مشرف: من فريق التحصيل
        own = {w: roster.supervisor_of(bank, w) for w in set(who)}
        sup = [f"{bank} II {own[w]}" if own[w] else "بدون مشرف" for w in who]
    lead = [(SUP, sup)] if bank == "RIB" else []

    def keys(name, vals):
        return [*lead, (name, vals)]

    def groups(vals):
        return list(zip(sup, vals)) if lead else list(vals)
    if kind == "wasted":
        mins = [float(x or 0) / 1440 for x in df["بعد خصم البريك (دقيقة)"]]
        calls = [int(x) for x in df["عدد المكالمات"]]
        return [{"title": title, "keys": keys(WHO, who), "values": [(CALLS, calls), (WASTE, mins)], "total": [sum(calls), sum(mins)]}]
    if kind == "activity":
        from services import activity
        c = activity.columns(df)
        ids, ok = _ids(df, "Debtor", "Debitor"), [x == 1 for x in df[activity.COL_OK]]
        # آخر صف ناجح للعميل عند المحصل هو الذي يُحسب، حتى لا يتكرر في أكثر من منتج أو عمر (نفس ملفات الإدارة)
        won = [x == 1 for x in _first(who[::-1], ids[::-1], ok[::-1])][::-1]
        out = []
        tot = [len(set(ids)), len({i for i, y in zip(ids, ok) if y})]
        for head, name, vals in ((title, WHO, who), ("المتابعات حسب المنتج", "Product", c.get("product")), ("المتابعات حسب عمر المديونية", "عمر المديونية", c.get("age"))):
            if vals is None:
                continue
            vals = vals if name == WHO else _same_case(df[vals], "غير محدد")
            g = groups(vals)
            out.append({"title": head, "keys": keys(name, vals), "values": [(COVERED, _first(g, ids)), (GOOD, _first(g, ids, won))], "total": tot})
        return out
    ids, cn = _ids(df, "Debitor"), R.find_col(df, "Net Amount")
    vals, tot = [(N_CLIENTS, _first(groups(who), ids))], [len(set(ids))]
    if cn is not None:
        amt = [rebalance.money(x) for x in df[cn]]
        vals.append((AMOUNT, amt))
        tot.append(sum(amt))
    return [{"title": title, "keys": keys(WHO, who), "values": vals, "total": tot}]


# ---------- الـ Pivot ----------
def _cache(cols, n):
    from openpyxl.pivot.cache import CacheDefinition, CacheField, CacheSource, SharedItems, WorksheetSource
    from openpyxl.pivot.fields import Index, Missing, Number, Text
    from openpyxl.pivot.record import Record, RecordList
    from openpyxl.utils import get_column_letter
    fields, cells = [], []
    for name, vals, items in cols:
        if items is not None:
            at = {x: i for i, x in enumerate(items)}
            fields.append(CacheField(name=name, numFmtId=0, sharedItems=SharedItems(_fields=[Text(v=x) for x in items])))
            cells.append([Index(v=at[x]) for x in vals])
            continue
        known = [v for v in vals if v is not None]
        whole = all(isinstance(v, int) for v in known)
        fields.append(CacheField(name=name, numFmtId=0, sharedItems=SharedItems(
            containsSemiMixedTypes=False if len(known) == n else None, containsString=False, containsNumber=bool(known) or None, containsNonDate=None if known else False,
            containsInteger=True if whole and known else None, containsBlank=True if len(known) < n else None, minValue=min(known) if known else None, maxValue=max(known) if known else None)))
        cells.append([Missing() if v is None else Number(v=v) for v in vals])
    c = CacheDefinition(cacheSource=CacheSource(type="worksheet", worksheetSource=WorksheetSource(ref=f"A1:{get_column_letter(len(cols))}{n + 1}", sheet=HIDDEN)), cacheFields=fields,
                        refreshOnLoad=False, refreshedBy="EJADA", createdVersion=6, refreshedVersion=6, minRefreshableVersion=3, recordCount=n, id="rId1")
    c.records = RecordList(r=[Record(_fields=list(r)) for r in zip(*cells)])
    return c


def _table(cache, cols, number, sec, rows, top, dxf, fmt_id):
    """sec: keys وvalues كأرقام أعمدة في cols. rows: صفوف الـ Pivot المرتبة (المفاتيح)."""
    from openpyxl.pivot.fields import Index
    from openpyxl.pivot.table import (DataField, FieldItem, Format, Location, PivotArea, PivotField, PivotTableStyle, Reference, RowColField, RowColItem, TableDefinition)
    from openpyxl.utils import get_column_letter
    keys, vals = sec["key_cols"], sec["val_cols"]
    flat = {"compact": False, "outline": False, "subtotalTop": False, "showAll": False, "defaultSubtotal": False}
    used = {k: list(dict.fromkeys(r[j] for r in rows)) for j, k in enumerate(keys)}
    pf = []
    for i, (_, _, items) in enumerate(cols):
        if i in keys:
            order = used[i] if sec.get("sort") else [x for x in items if x in set(used[i])]
            sec.setdefault("order", {})[i] = order
            pf.append(PivotField(axis="axisRow", items=[FieldItem(x=items.index(x)) for x in order], **flat))
        else:
            pf.append(PivotField(dataField=True if i in vals else None, **flat))
    lines, last = [], None
    for r in rows:
        idx = [sec["order"][k].index(v) for k, v in zip(keys, r)]
        if len(keys) == 2 and last == r[0]:
            lines.append(RowColItem(r=1, x=[Index(v=idx[1])]))
        else:
            lines.append(RowColItem(x=[Index(v=i) for i in idx]))
        last = r[0]
    area = lambda **k: PivotArea(dataOnly=False, outline=False, fieldPosition=k.pop("pos", 0), **k)     # noqa: E731
    fm = [Format(dxfId=dxf["body"], pivotArea=area(type="all"))]
    fm += [Format(dxfId=dxf["head"], pivotArea=area(field=k, type="button", labelOnly=True, axis="axisRow", pos=j)) for j, k in enumerate(keys)]
    fm.append(Format(dxfId=dxf["head"], pivotArea=area(labelOnly=True, references=[Reference(field=4294967294, count=len(vals), x=[Index(v=i) for i in range(len(vals))])])))
    if len(keys) == 2:
        fm.append(Format(dxfId=dxf["head"], pivotArea=area(labelOnly=True, references=[Reference(field=keys[0], count=0)])))
    t = TableDefinition(
        name=f"PivotTable{number}", cacheId=1, dataCaption="Values", grandTotalCaption=TOTAL, applyNumberFormats=False, applyBorderFormats=False, applyFontFormats=False,
        applyPatternFormats=False, applyAlignmentFormats=False, applyWidthHeightFormats=True, updatedVersion=6, minRefreshableVersion=3, createdVersion=6, useAutoFormatting=True,
        itemPrintTitles=True, mergeItem=True, indent=0, compact=False, compactData=False, outline=False, outlineData=False, multipleFieldFilters=False, rowGrandTotals=False, colGrandTotals=False,
        location=Location(ref=f"A{top}:{get_column_letter(len(keys) + len(vals))}{top + len(rows)}", firstHeaderRow=0, firstDataRow=1, firstDataCol=len(keys)),
        pivotFields=pf, rowFields=[RowColField(x=k) for k in keys], rowItems=lines,
        colFields=[RowColField(x=-2)] if len(vals) > 1 else (), colItems=[RowColItem(i=i, x=[Index(v=i)]) for i in range(len(vals))] if len(vals) > 1 else [RowColItem()],
        dataFields=[DataField(name=sec["values"][i][0], fld=v, baseField=0, baseItem=0, numFmtId=fmt_id(sec["values"][i][0])) for i, v in enumerate(vals)],
        formats=fm, pivotTableStyleInfo=PivotTableStyle(name="PivotStyleLight16", showRowHeaders=False, showColHeaders=False, showRowStripes=False, showColStripes=False, showLastColumn=True))
    if len(vals) == 1:
        t.location.firstHeaderRow = 1
    t.cache = cache
    return t


def _rows(sec):
    """تجميع القيم لكل صف، مرتبة أبجديًا أو تنازليًا بأول قيمة (المجمع)."""
    agg = {}
    for i, k in enumerate(zip(*[v for _, v in sec["keys"]])):
        a = agg.setdefault(k, [None] * len(sec["values"]))
        for j, (_, v) in enumerate(sec["values"]):
            if v[i] is not None:
                a[j] = (a[j] or 0) + v[i]
    order = sorted(agg, key=lambda k: (-(agg[k][0] or 0), k)) if sec.get("sort") else sorted(agg)
    return [(k, agg[k]) for k in order]


def add(wb, kind, df, bank, title):
    """يضيف صفحة الملخص (وشيت بياناتها المخفي) لملف openpyxl مفتوح."""
    from openpyxl.drawing.image import Image
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
    from openpyxl.drawing.xdr import XDRPositiveSize2D
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.styles.differential import DifferentialStyle
    th = THEME[bank]
    fill = lambda c: PatternFill("solid", fgColor=c, bgColor=c)     # noqa: E731
    line, mid = Side("thin", "000000"), Alignment(horizontal="center", vertical="center")
    box = Border(left=line, right=line, top=line, bottom=line)
    secs = sections(kind, df, bank, title)
    ws, hid = wb.create_sheet(SHEET, 1), wb.create_sheet(HIDDEN)
    hid.sheet_state = "veryHidden"
    # أعمدة الشيت المخفي: المفاتيح مرة واحدة، والقيم لكل قسم
    cols, where = [], {}
    for n, sec in enumerate(secs, 1):
        sec["rows"] = _rows(sec)
        sec["key_cols"], sec["val_cols"] = [], []
        for name, v in sec["keys"]:
            if name not in where:
                where[name] = len(cols)
                cols.append((name, v, sorted(set(v))))
            sec["key_cols"].append(where[name])
        for name, v in sec["values"]:
            sec["val_cols"].append(len(cols))
            cols.append((f"{name} ({sec['keys'][-1][0]})", v, None))
    hid.append([c[0] for c in cols])
    for r in zip(*[c[1] for c in cols]):
        hid.append(list(r))
    dxf = {"body": wb._differential_styles.add(DifferentialStyle(alignment=mid, border=box)),
           "head": wb._differential_styles.add(DifferentialStyle(font=Font(bold=True, color="000000"), fill=fill(th["head"]), alignment=mid, border=box))}
    width = [0, 0, 0, 0]

    def put(r, c, v, bold=False, size=12, color="000000", bg=None, fmt=None):
        x = ws.cell(r, c, v)
        x.font, x.alignment, x.border = Font(name="Calibri", size=size, bold=bold, color=color), mid, box
        if bg:
            x.fill = fill(bg)
        if fmt:
            x.number_format = fmt
        if v is not None and bg != th["title"]:
            width[c - 1] = max(width[c - 1], len(str(v)) if not isinstance(v, float) else 11)
        return x
    top, drawn, logo = 1, [], next((p for p in (os.path.join(LOGOS, bank + e) for e in (".png", ".jpg", ".jpeg")) if os.path.exists(p)), None)
    for sec in secs:
        nk, last = len(sec["keys"]), len(sec["keys"]) + len(sec["values"])
        ink = "000000" if kind in ("pack", "combined") and bank == "SAB" else th["ink"]
        for r in (top, top + 1):
            for c in range(1, last + 1):
                put(r, c, sec["title"] if (r, c) == (top, 1) else None, True, 14, ink, th["title"])
            ws.row_dimensions[r].height = 17
        ws.merge_cells(start_row=top, end_row=top + 1, start_column=1, end_column=last)
        if logo:
            pic = Image(logo)
            h = 35 * 9525
            pic.anchor = OneCellAnchor(_from=AnchorMarker(col=0, colOff=200000, row=top - 1, rowOff=57150), ext=XDRPositiveSize2D(int(h * pic.width / pic.height), h))
            ws.add_image(pic)
        hr = top + 2
        for c, (name, _) in enumerate([*sec["keys"], *sec["values"]], 1):
            put(hr, c, name, True, 11, bg=th["head"])
        r, start = hr + 1, hr + 1
        for i, (k, v) in enumerate(sec["rows"]):
            new = i == 0 or k[0] != sec["rows"][i - 1][0][0]
            for c, x in enumerate(k, 1):
                side = nk == 2 and c == 1
                put(r, c, x if not side or new else None, side, 11 if side else 12, bg=th["head"] if side else None)
            if nk == 2:
                if new:
                    start = r
                if i + 1 == len(sec["rows"]) or sec["rows"][i + 1][0][0] != k[0]:
                    if r > start:
                        ws.merge_cells(start_row=start, end_row=r, start_column=1, end_column=1)
            for c, (x, (name, _)) in enumerate(zip(v, sec["values"]), nk + 1):
                put(r, c, x if x is not None else ("غير متاح" if name == AMOUNT else 0), fmt=FMT.get(name))
            r += 1
        for c in range(1, nk + 1):
            put(r, c, TOTAL if c == 1 else None, True, 11, bg=th["head"])
        if nk > 1:
            ws.merge_cells(start_row=r, end_row=r, start_column=1, end_column=nk)
        for c, (x, (name, _)) in enumerate(zip(sec["total"], sec["values"]), nk + 1):
            put(r, c, x, True, 11, bg=th["head"], fmt=FMT.get(name))
        drawn.append((sec, hr))
        top = r + 3
    for i, n in enumerate(width):
        if n:
            ws.column_dimensions["ABCD"[i]].width = min(48, max(14, n * 1.15 + 4))
    ws.column_dimensions["A"].width = max(ws.column_dimensions["A"].width, 30)

    def fmt_id(name):
        from openpyxl.styles.numbers import BUILTIN_FORMATS_REVERSE
        f = FMT.get(name)
        if not f:
            return None
        return BUILTIN_FORMATS_REVERSE[f] if f in BUILTIN_FORMATS_REVERSE else wb._number_formats.index(f) + 164
    if len(df):
        cache = _cache(cols, len(df))
        for i, (sec, hr) in enumerate(drawn, 1):
            ws.add_pivot(_table(cache, cols, i, sec, [k for k, _ in sec["rows"]], hr, dxf, fmt_id))
    wb.active = 0
    for x in wb:
        x.sheet_view.tabSelected = x is wb.worksheets[0]


def book(kind, df, bank, title, styler=None, extra=None, drop=()):
    """ملف التقرير كامل. drop: أعمدة مساعدة لا تظهر في صفحة التقرير."""
    def run(wb):
        if styler:
            styler(wb)
        add(wb, kind, df, bank, title)
    shown = df.drop(columns=[c for c in drop if c in df.columns])
    return tidy(R.to_xlsx({"التقرير": shown, **(extra or {})}, run))


def tidy(data):
    """يحذف سمات زائدة يكتبها openpyxl وليست في مواصفات Excel، حتى يفتح الملف بدون رسالة إصلاح."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as b:
        for i in a.infolist():
            x = a.read(i.filename)
            if i.filename.startswith("xl/pivotTables/pivotTable"):
                x = re.sub(rb'(<pivotTableDefinition[^>]*?) r:id="[^"]*"', rb"\1", x)
            elif i.filename.startswith("xl/pivotCache/pivotCacheDefinition"):
                x = x.replace(b'<sharedItems count="0"', b"<sharedItems")
            b.writestr(i.filename, x)
    return out.getvalue()

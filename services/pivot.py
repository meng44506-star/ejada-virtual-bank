"""ملف المجمع: صفحة «التقارير» بكل الصفوف، وصفحة «المجمع» فيها Pivot Table حقيقي يتحدث من Excel.

openpyxl يكتب تعريف الـ Pivot، والقيم مكتوبة أيضًا في الخلايا حتى تظهر في أي برنامج لا يحدّثه.
"""
import io
import re
import zipfile

import pandas as pd

from services import reports as R

LEAD = ("اسم التقرير", "اسم المحصل", "عميل", "المتبقي")     # الأعمدة الأربعة الأولى، وهي مصدر الـ Pivot
NAMES = ("عدد العملاء", "المبلغ المتبقي")
TOP = 4                                                      # صف رأس الـ Pivot


def combine(frames, who, net=None):
    """يضع التقارير تحت بعض بأعمدة LEAD. يعيد (الجدول أو None، ملخص [{kind, title, n, amt, rows}]).

    frames: {نوع التقرير: جدوله}، who: اسم عمود المحصل في كل تقرير، net: {هوية: المتبقي} للنشاط.
    الوقت المهدر غير داخل لأنه ليس قائمة عملاء. amt يساوي None لو المبلغ غير متاح في التقرير."""
    from services import clients, rebalance, roster
    parts, rows, same = [], [], {}
    for kind, d in frames.items():
        if d is None or not len(d):
            continue
        ci = R.find_col(d, "Debtor") if kind == "activity" else None
        ci = ci if ci is not None else R.find_col(d, "Debitor")
        if ci is None:
            continue
        ids = [clients.client_key(x) or f"#{i}" for i, x in enumerate(d[ci])]
        first, seen = [], set()
        for i in ids:
            first.append(int(i not in seen))
            seen.add(i)
        cn = R.find_col(d, "Net Amount")
        if kind == "activity":                  # العميل الواحد له أكثر من مكالمة: المبلغ مرة واحدة
            amt = [(net or {}).get(i) if f else None for i, f in zip(ids, first)]
        else:
            amt = [rebalance.money(x) for x in d[cn]] if cn is not None else [None] * len(d)
        x = d.drop(columns=[c for c in LEAD if c in d.columns])
        title = R.SPEC[kind]["title"]
        for c, v in zip(reversed(LEAD), (amt, first, [roster.bare(w) for w in d[R.find_col(d, who[kind])]], [title] * len(d))):
            x.insert(0, c, v)
        # نفس العمود بمسافات أو حالة حروف مختلفة لا يتكرر
        x.columns = [same.setdefault(R.squash(c), c) for c in x.columns]
        parts.append(x.loc[:, ~x.columns.duplicated()])
        known = [a for a in amt if a is not None]
        rows.append({"kind": kind, "title": title, "n": len(seen), "amt": round(sum(known), 2) if known else None, "rows": len(d)})
    return (pd.concat(parts, ignore_index=True) if parts else None), rows


def _definition(df, rows):
    from openpyxl.pivot.cache import CacheDefinition, CacheField, CacheSource, SharedItems, WorksheetSource
    from openpyxl.pivot.fields import Index, Missing, Number, Text
    from openpyxl.pivot.record import Record, RecordList
    from openpyxl.pivot.table import (DataField, FieldItem, Location, PivotField, PivotTableStyle, RowColField, RowColItem, TableDefinition)
    n = len(df)
    titles = [r["title"] for r in rows]
    who = list(dict.fromkeys(str(x) for x in df[LEAD[1]]))
    amt = [None if R.blank(x) else float(x) for x in df[LEAD[3]]]
    known = [a for a in amt if a is not None]

    def text(name, items):
        return CacheField(name=name, numFmtId=0, sharedItems=SharedItems(_fields=[Text(v=x) for x in items]))
    money = SharedItems(containsSemiMixedTypes=False if len(known) == n else None, containsString=False, containsNumber=True, containsBlank=len(known) < n or None,
                        minValue=min(known, default=0), maxValue=max(known, default=0)) if known else SharedItems(containsNonDate=False, containsString=False, containsBlank=True)
    fields = [text(LEAD[0], titles), text(LEAD[1], who),
              CacheField(name=LEAD[2], numFmtId=0, sharedItems=SharedItems(containsSemiMixedTypes=False, containsString=False, containsNumber=True, containsInteger=True, minValue=0, maxValue=1)),
              CacheField(name=LEAD[3], numFmtId=0, sharedItems=money)]
    ti, wi = {t: i for i, t in enumerate(titles)}, {w: i for i, w in enumerate(who)}
    records = RecordList(r=[Record(_fields=[Index(v=ti[t]), Index(v=wi[str(w)]), Number(v=int(c)), Missing() if a is None else Number(v=a)])
                            for t, w, c, a in zip(df[LEAD[0]], df[LEAD[1]], df[LEAD[2]], amt)])
    cache = CacheDefinition(cacheSource=CacheSource(type="worksheet", worksheetSource=WorksheetSource(ref=f"A1:D{n + 1}", sheet="التقارير")), cacheFields=fields,
                            refreshOnLoad=True, refreshedBy="EJADA", createdVersion=6, refreshedVersion=6, minRefreshableVersion=3, recordCount=n, id="rId1")
    cache.records = records
    k = len(titles)
    axis = PivotField(axis="axisRow", showAll=False, items=[FieldItem(x=i) for i in range(k)] + [FieldItem(t="default")])
    table = TableDefinition(
        name="المجمع", cacheId=1, dataCaption="القيم", rowHeaderCaption=LEAD[0], applyNumberFormats=False, applyBorderFormats=False, applyFontFormats=False,
        applyPatternFormats=False, applyAlignmentFormats=False, applyWidthHeightFormats=True, updatedVersion=6, minRefreshableVersion=3, createdVersion=6,
        useAutoFormatting=True, itemPrintTitles=True, indent=0, outline=True, outlineData=True, multipleFieldFilters=False, colGrandTotals=False, rowGrandTotals=False,
        location=Location(ref=f"A{TOP}:C{TOP + k}", firstHeaderRow=0, firstDataRow=1, firstDataCol=1),
        pivotFields=[axis, PivotField(showAll=False), PivotField(dataField=True, showAll=False), PivotField(dataField=True, showAll=False)],
        rowFields=[RowColField(x=0)], rowItems=[RowColItem(x=[Index(v=i)]) for i in range(k)],
        colFields=[RowColField(x=-2)], colItems=[RowColItem(x=[Index(v=0)]), RowColItem(i=1, x=[Index(v=1)])],
        dataFields=[DataField(name=NAMES[0], fld=2, baseField=0, baseItem=0, numFmtId=3), DataField(name=NAMES[1], fld=3, baseField=0, baseItem=0, numFmtId=3)],
        pivotTableStyleInfo=PivotTableStyle(name="PivotStyleMedium9", showRowHeaders=True, showColHeaders=True, showRowStripes=True, showColStripes=False, showLastColumn=True))
    table.cache = cache
    return table


def workbook(df, rows, title, extra=None):
    """df: كل الصفوف بأعمدة LEAD في الأول. rows: ملخص كل تقرير بنفس ترتيب ظهوره. extra: شيتات إضافية {اسم: جدول}."""
    def style(wb):
        from openpyxl.formatting.rule import DataBarRule
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        fill = lambda c: PatternFill("solid", fgColor=c)     # noqa: E731
        tone = ["EDE7FF", "FFE3E6", "DDF3FF", "FFEFD6", "FFE4F5", "EFF9D5", "E2E8FF", "FFF6D1"]
        hue = {r["title"]: tone[i % len(tone)] for i, r in enumerate(rows)}
        ws = wb["التقارير"]
        ws.sheet_view.rightToLeft = True
        ws.freeze_panes = "E2"
        for i, c in enumerate(ws[1]):
            c.fill, c.font, c.alignment = fill("5B2BD9" if i < 4 else "1C3B69"), Font(bold=True, color="FFFFFF"), Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 32
        for col, width in zip("ABCD", (22, 26, 9, 16)):
            ws.column_dimensions[col].width = width
        if ws.max_row <= 20_000:
            for a, b, c, d in ws.iter_rows(min_row=2, max_col=4):
                for x in (a, b, c, d):
                    x.fill = fill(hue.get(a.value, "FFFFFF"))
                d.number_format = "#,##0.00"
        for name in extra or {}:
            x = wb[name]
            x.sheet_view.rightToLeft = True
            for c in x[1]:
                c.fill, c.font, c.alignment = fill("1C3B69"), Font(bold=True, color="FFFFFF"), Alignment(horizontal="center", vertical="center", wrap_text=True)
                x.column_dimensions[c.column_letter].width = 24
        p = wb.create_sheet("المجمع", 1)
        p.sheet_view.rightToLeft, p.sheet_view.showGridLines = True, False
        for col, width in zip("ABC", (36, 22, 28)):
            p.column_dimensions[col].width = width
        p.merge_cells("A1:C1")
        p.merge_cells("A2:C2")
        p["A1"], p["A2"] = title, "العميل ممكن يظهر في أكثر من تقرير، فمجموع الصفوف مش عدد العملاء الفعلي."
        p["A1"].fill, p["A1"].font, p["A1"].alignment = fill("2A1E8C"), Font(bold=True, size=16, color="FFFFFF"), Alignment(horizontal="center", vertical="center", readingOrder=2)
        p["A2"].fill, p["A2"].font, p["A2"].alignment = fill("EDE7FF"), Font(size=11, color="2A1E8C"), Alignment(horizontal="center", vertical="center", readingOrder=2)
        p.row_dimensions[1].height, p.row_dimensions[2].height, p.row_dimensions[TOP].height = 38, 24, 28
        line = Border(bottom=Side("thin", "BFB3F5"), top=Side("thin", "BFB3F5"), left=Side("thin", "BFB3F5"), right=Side("thin", "BFB3F5"))
        for c, v in zip(p[TOP], (LEAD[0], *NAMES)):
            c.value, c.fill, c.font, c.border, c.alignment = v, fill("5B2BD9"), Font(bold=True, size=13, color="FFFFFF"), line, Alignment(horizontal="center", vertical="center")
        for i, r in enumerate(rows, TOP + 1):
            p.row_dimensions[i].height = 25
            for c, v in zip(p[i], (r["title"], r["n"], r["amt"])):
                c.value, c.fill, c.font, c.border = v, fill(hue[r["title"]]), Font(bold=True, size=12, color="1F1A4F"), line
                c.alignment = Alignment(horizontal="right" if c.column == 1 else "center", vertical="center")
                c.number_format = "#,##0"
        last = TOP + len(rows)
        p.conditional_formatting.add(f"C{TOP + 1}:C{last}", DataBarRule("num", 0, "max", color="8D6BFF"))
        p.conditional_formatting.add(f"B{TOP + 1}:B{last}", DataBarRule("num", 0, "max", color="2FC4B8"))
        p.add_pivot(_definition(df, rows))
        wb.active = 1
        for x in wb:
            x.sheet_view.tabSelected = x.title == "المجمع"
    data = R.to_xlsx({"التقارير": df.astype(object).where(pd.notna(df), None), **(extra or {})}, style)
    return _tidy(data)


def _tidy(data):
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

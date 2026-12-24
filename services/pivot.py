"""تجميع أكثر من تقرير في جدول واحد (المجمع)، والملف نفسه من summary.py."""
import pandas as pd

from services import reports as R, summary

HELP = ("_id", "_amt")          # هوية العميل والمبلغ للملخص فقط، ولا يظهران في صفحة التقرير
TITLE = "مجمع التقارير اليومية"


def combine(frames, who, net=None):
    """يضع التقارير تحت بعض. يعيد (الجدول أو None، ملخص [{kind, title, n, amt, rows}] مرتب تنازليًا بعدد العملاء).

    frames: {نوع التقرير: جدوله}، who: اسم عمود المحصل في كل تقرير، net: {هوية: المتبقي} للنشاط.
    الوقت المهدر غير داخل لأنه ليس قائمة عملاء. amt يساوي None لو المبلغ غير متاح في التقرير."""
    from services import clients, rebalance
    parts, rows, same = [], [], {}
    for kind, d in frames.items():
        if d is None or not len(d):
            continue
        ci = R.find_col(d, "Debtor") if kind == "activity" else None
        ci = ci if ci is not None else R.find_col(d, "Debitor")
        if ci is None:
            continue
        ids = [clients.client_key(x) or f"#{kind}{i}" for i, x in enumerate(d[ci])]
        cn = R.find_col(d, "Net Amount")
        if kind == "activity":                  # العميل الواحد له أكثر من مكالمة: المبلغ مرة واحدة
            first = summary._first(ids, ids)
            amt = [(net or {}).get(i) if f else None for i, f in zip(ids, first)]
        else:
            amt = [rebalance.money(x) for x in d[cn]] if cn is not None else [None] * len(d)
        title = R.SPEC[kind]["title"]
        x = d.drop(columns=[c for c in (summary.NAME, *HELP) if c in d.columns])
        x.insert(0, summary.NAME, [title] * len(d))
        x.columns = [same.setdefault(R.squash(c), c) for c in x.columns]     # نفس العمود بمسافات مختلفة لا يتكرر
        x = x.loc[:, ~x.columns.duplicated()].copy()
        x["_id"], x["_amt"] = ids, amt
        parts.append(x)
        known = [a for a in amt if a is not None]
        rows.append({"kind": kind, "title": title, "n": len(set(ids)), "amt": round(sum(known), 2) if known else None, "rows": len(d)})
    rows.sort(key=lambda r: (-r["n"], r["title"]))
    df = pd.concat(parts, ignore_index=True) if parts else None
    if df is not None:
        df = df[[c for c in df.columns if c not in HELP] + list(HELP)]
    return df, rows


def clients_in(df):
    """عدد العملاء في المجمع بدون تكرار بين التقارير."""
    return df["_id"].nunique()


def style(wb):
    from openpyxl.styles import Alignment, Font, PatternFill
    for ws in wb:
        ws.sheet_view.rightToLeft = True
        for c in ws[1]:
            c.fill, c.font = PatternFill("solid", fgColor="230871"), Font(bold=True, color="FFFFFF")
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    wb["التقرير"].column_dimensions["A"].width = 24


def workbook(df, bank, extra=None):
    df = df.astype(object).where(pd.notna(df), None)
    return summary.book("pack", df, bank, TITLE, style, extra, HELP)

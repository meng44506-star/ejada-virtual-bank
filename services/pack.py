"""مجمع التقارير: المستخدم يختار التقارير، وتطلع كلها في ملف واحد (صفحة التقارير + Pivot Table).

- الوعود والإهمال وتقارير العملاء من شيت المحفظة، والنشاط والوقت المهدر من شيت المكالمات.
- التدوير والمساواة محتاجين اختيارات، فنأخذ آخر نسخة صدرت منهم ولا نعيد التوزيع.
"""
from services import board, pivot, rebalance, reports as R

PORTFOLIO = ("promises", "neglect", *R.CLIENT)
CALLS = ("activity", "wasted")
KINDS = (*PORTFOLIO, *CALLS, *R.REBALANCE)


def choices(bank):
    """التقارير المتاحة للاختيار: (الأنواع، ما لا يمكن إضافته الآن)."""
    late = [k for k in R.REBALANCE if board.latest(bank, k) is None]
    return [k for k in KINDS if k not in late], late


def run(kinds, bank, rdate, portfolio=None, calls=None, source="Excel"):
    """يعيد نتيجة بنفس شكل R.run_report. فشل تقرير لا يوقف الباقي ويُكتب في الملاحظات."""
    kinds = [k for k in KINDS if k in kinds]
    if not kinds:
        raise R.ReportError("اختار تقرير واحد على الأقل.")
    frames, notes, empty, extra = {}, [], [], {}
    for k in kinds:
        title = R.SPEC[k]["title"]
        if k in R.REBALANCE:
            x = board.latest(bank, k)
            if x is None:
                notes.append(f"{title}: لم يصدر بعد، شغّله الأول من صفحته.")
                continue
            frames[k] = x[0]
            notes.append(f"{title}: من آخر تشغيل يوم {x[1]} الساعة {x[2]}.")
            continue
        df = portfolio if k in PORTFOLIO else calls
        if df is None:
            notes.append(f"{title}: لم يُضف لأن بياناته غير موجودة.")
            continue
        try:
            res = R.run_report(k, df=df, bank=bank if R.SPEC[k]["bank"] else None, rdate=rdate if R.SPEC[k]["date"] else None, opts={"source": source})
        except R.ReportError as e:
            notes.append(f"{title}: لم يُضف. {e}")
            continue
        board.publish(res, k)
        if not len(res["frame"]):
            empty.append(title)
        elif k == "wasted":
            extra[title] = res["frame"]
        else:
            frames[k] = res["frame"]
    net = board.net(bank)
    if portfolio is not None:
        ci, cn = R.find_col(portfolio, "Debitor"), R.find_col(portfolio, "Net Amount")
        if ci is not None and cn is not None:
            net = {}
            for i, v in zip(portfolio[ci], portfolio[cn]):
                i = rebalance.client_key(i)
                net[i] = net.get(i, 0) + rebalance.money(v)
    df, rows = pivot.combine(frames, board.WHO, net)
    if empty:
        notes.append("تقارير طلعت من غير أي صفوف: " + "، ".join(empty) + ".")
    if df is None:
        raise R.ReportError("مفيش تقرير فيه عملاء ينفع يتجمع.\n" + "\n".join(notes))
    if "activity" in frames and not net:
        notes.append("المبلغ المتبقي للنشاط غير متاح لأن شيت المحفظة مش موجود.")
    if extra:
        notes.append("الوقت المهدر في صفحة لوحده لأنه مش قائمة عملاء.")
    title = R.SPEC["pack"]["title"]
    lines = [f"{title} — {R.BANKS[bank]} — {rdate}", ""] + [f"• {r['title']}: {r['n']} عميل في {r['rows']} صف" for r in rows] + (["", "ملاحظات:"] + [f"• {n}" for n in notes] if notes else [])
    return {"title": title, "bank": bank, "rdate": str(rdate), "xlsx": pivot.workbook(df, rows, f"{title}: {R.BANKS[bank]}، {rdate}", extra), "filename": f"{R.SPEC['pack']['file']}_{bank}_{rdate}.xlsx",
            "rows": len(df), "text": "\n".join(lines), "log": [], "notes": notes, "pivot": rows, "frame": None, "source": source, "summary": None, "doubt": []}

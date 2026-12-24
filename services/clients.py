"""تقارير على مستوى العميل (هوية Debitor) من ملف المحفظة، بكل أعمدة الملف:

- coverage: تغطية العملاء — عملاء كل حساباتهم بدون حالة. حساب واحد له حالة يعني أن العميل متغطى.
- conflict: اختلاف الحالات — عملاء لهم أكثر من حساب والحالات المكتوبة على حساباتهم مختلفة.
- partial: عدم تعميم الحالات — عملاء لهم حساب بحالة وحساب آخر بدون حالة.
الحالة من Main State في الرياض وSub State في ساب.
"""
import pandas as pd

from services import reports as R

N_ACC, STATES, WHOS, N_EMPTY = "عدد حسابات العميل", "حالات العميل", "محصلين العميل", "حسابات بدون حالة"
MAX_STYLED = 15_000          # فوق هذا العدد لا نلوّن الصفوف حتى يظل الملف سريعًا
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def client_key(v):
    """هوية موحدة: بدون مسافات أو .0 في آخر الرقم، أو فارغة."""
    if R.blank(v):
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = "".join(str(v).translate(_DIGITS).split()).lower()
    return s[:-2] if s.endswith(".0") else s


def state_key(v, bank):
    """الحالة للمقارنة. PP وPromise To Pay - وعد بالسداد حالة واحدة في ساب، كما في تقريري الوعود والإهمال."""
    if R.blank(v):
        return ""
    s = R.norm_sab(v)
    return "pp" if bank == "SAB" and s == "promise to pay-وعد بالسداد" else s


def _uniq(values):
    return " / ".join(dict.fromkeys(str(x).strip() for x in values if not R.blank(x)))


def _check_bank(d, cols, bank):
    other = next(b for b in R.BANKS if b != bank)
    for c in ("Salesperson", "Sales Team"):
        names = [R.norm(x) for x in d[cols[c]] if not R.blank(x)]
        if names and sum(x.startswith(other.lower() + " ") for x in names) > len(names) / 2:
            raise R.ReportError(f"الملف شكله بتاع {R.BANKS[other]}، وأنت مختار {R.BANKS[bank]}. راجع البنك أو الملف.")


def build(kind, df, bank):
    state = "Main State" if bank == "RIB" else "Sub State"
    cols = R.require(df, R.required_columns(kind, bank))
    d0 = df.reset_index(drop=True)
    empty = pd.Series([all(R.blank(x) for x in r) for r in d0[[cols["Debitor"], cols["Salesperson"], cols["Sales Team"]]].itertuples(index=False)], index=d0.index, dtype=bool)
    d0 = d0[~empty]              # صفوف فارغة أو إجمالي في آخر الشيت
    _check_bank(d0, cols, bank)
    log, notes = [("الملف الأصلي", len(d0), 0)], []
    d = R._exclusions(d0, cols, bank, log, notes)
    w = pd.DataFrame({"id": [client_key(x) for x in d[cols["Debitor"]]], "st": [state_key(x, bank) for x in d[cols[state]]]}, index=d.index)
    no_id = w["id"] == ""
    if no_id.any():
        notes.append(f"حسابات بدون هوية في {cols['Debitor']}: {int(no_id.sum())}. " + ("كل حساب منها محسوب عميل لوحده." if kind == "coverage" else "غير داخلة في التقرير."))
        w.loc[no_id, "id"] = [f"#{i}" for i in w.index[no_id]]
    w["full"] = w["st"] != ""
    g = w.groupby("id", sort=False)
    n_acc, n_full = g["id"].transform("size"), g["full"].transform("sum")
    n_states = w["id"].map(w[w["full"]].groupby("id")["st"].nunique()).fillna(0)
    pick = {"coverage": n_full == 0, "conflict": n_states > 1, "partial": (n_full > 0) & (n_full < n_acc)}[kind]
    clients = w["id"].nunique()
    log.append((f"تجميع الحسابات حسب هوية العميل: {clients} عميل", len(d), 0))

    # صفوف العميل الواحد جنب بعضها، بترتيب أول ظهور له في الملف
    first = {k: i for i, k in enumerate(dict.fromkeys(w["id"]))}
    order = sorted(w.index[pick], key=lambda i: (first[w.at[i, "id"]], i))
    out, wo = d.loc[order].copy(), w.loc[order]
    label = {"coverage": f"عملاء كل حساباتهم {cols[state]} فاضي", "conflict": f"عملاء لهم أكثر من {cols[state]} مختلفة", "partial": f"عملاء لهم حساب بحالة وحساب {cols[state]} فاضي"}[kind]
    log.append((f"{label}: {wo['id'].nunique()} عميل", len(out), len(d) - len(out)))

    at = list(out.columns).index(cols[state]) + 1
    extra = {N_ACC: [int(x) for x in n_acc[order]]}
    if kind != "coverage":
        if kind == "partial":
            extra[N_EMPTY] = [int(x) for x in (n_acc - n_full)[order]]
        for name, c in ((STATES, cols[state]), (WHOS, cols["Salesperson"])):
            by = out[c].groupby(wo["id"]).agg(_uniq) if len(out) else {}
            extra[name] = [by[k] for k in wo["id"]] if len(out) else []
    for name, v in extra.items():
        if name not in out.columns:
            out.insert(at, name, v)
            at += 1

    # تنبيهات
    gone = d0.index.difference(d.index)
    if len(gone):
        other = {client_key(a) for a, b in zip(d0.loc[gone, cols["Debitor"]], d0.loc[gone, cols[state]]) if state_key(b, bank)} & set(wo["id"])
        if other and kind == "coverage":
            notes.append(f"{len(other)} عميل من التقرير لهم حساب في الأرشيف أو الهولد عليه حالة. اعتبرتهم غير متغطين لأن الأرشيف والهولد مستبعدين.")
    if kind == "coverage":
        fresh = sorted({str(x).strip() for x, f in zip(d[cols[state]], w["full"]) if f and (R.norm(x) in ("-", "--", "new", "false", "none", "n/a") or R.norm(x).startswith("جديد"))})
        if fresh:
            notes.append("حالات اعتبرتها تغطية مع أن اسمها يوحي بغير ذلك: " + "، ".join(fresh[:5]) + ". أخبرني إن كانت لا تُحسب.")
    if len(out) and kind != "coverage":
        shared = out[cols["Salesperson"]].map(R.norm).groupby(wo["id"]).nunique()
        if (shared > 1).any():
            notes.append(f"{int((shared > 1).sum())} عميل حساباتهم موزعة على أكثر من محصل. الأسماء في عمود «{WHOS}».")
    return {"sheets": {"التقرير": out, "ملخص التقرير": _summary(kind, d, w, pick, cols)}, "log": log, "notes": notes, "preview": out,
            "preview_cols": [cols["Debitor"], cols[state], *([STATES] if kind != "coverage" else [N_ACC]), cols["Salesperson"], cols["Sales Team"]],
            "styler": styler(cols["Debitor"], cols[state])}


def _summary(kind, d, w, pick, cols):
    """لكل محصل: عملاؤه كلهم، وعدد عملاء التقرير منهم وحساباتهم."""
    t = pd.DataFrame({"sup": d[cols["Sales Team"]].map(lambda x: "" if R.blank(x) else " ".join(str(x).split())), "who": d[cols["Salesperson"]].map(lambda x: "بدون محصل" if R.blank(x) else " ".join(str(x).split())),
                      "id": w["id"], "hit": pick.astype(bool)}, index=d.index)
    name = {"coverage": "عملاء لم تتم تغطيتهم", "conflict": "عملاء عندهم اختلاف حالات", "partial": "عملاء حالتهم غير معممة"}[kind]
    rate = "نسبة التغطية" if kind == "coverage" else "نسبتهم من عملائه"
    head = ["المشرف", "المحصل", "إجمالي العملاء", name, "حساباتهم في التقرير", rate]

    def line(a, b, x):
        n, h = x["id"].nunique(), x.loc[x["hit"], "id"].nunique()
        p = (n - h if kind == "coverage" else h) / n if n else 0
        return [a, b, n, h, int(x["hit"].sum()), f"{p * 100:.1f}%"]
    rows = [line(a, b, x) for (a, b), x in t.groupby(["sup", "who"])]
    rows.sort(key=lambda r: (r[0], -r[3], r[1]))
    return pd.DataFrame(rows + [line("", "الإجمالي", t)], columns=head)


def styler(id_col, state_col):
    """رأس ملون، وتظليل متبادل لكل عميل، وعمود الحالة بارز (الفاضي بلون مختلف)."""
    def run(wb):
        from openpyxl.styles import Alignment, Font, PatternFill
        fill = lambda c: PatternFill("solid", fgColor=c)     # noqa: E731
        band, state, none = fill("EEF3FF"), fill("FFF2B8"), fill("FFD5D5")
        for ws in wb:
            for c in ws[1]:
                c.fill, c.font, c.alignment = fill("23307A"), Font(bold=True, color="FFFFFF"), Alignment(horizontal="center", vertical="center", wrap_text=True)
        if "ملخص التقرير" in wb.sheetnames:
            ws = wb["ملخص التقرير"]
            ws.sheet_view.rightToLeft = True
            for col, width in zip("ABCDEF", (30, 30, 16, 24, 22, 20)):
                ws.column_dimensions[col].width = width
            for c in ws[ws.max_row]:
                c.font = Font(bold=True)
        ws = wb["التقرير"]
        names = [c.value for c in ws[1]]
        if ws.max_row > MAX_STYLED or id_col not in names or state_col not in names:
            return
        i, s = names.index(id_col), names.index(state_col)
        last, on = None, True
        for row in ws.iter_rows(min_row=2):
            k = client_key(row[i].value)
            if not k or k != last:
                last, on = k, not on
            if on:
                for c in row:
                    c.fill = band
            row[s].fill = none if R.blank(row[s].value) else state
    return run


def styler_for(df, bank):
    """نفس التنسيق لنسخة المحصل أو المشرف من التقرير."""
    return styler(R.find_col(df, "Debitor"), R.find_col(df, "Main State" if bank == "RIB" else "Sub State"))

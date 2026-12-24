"""التدوير والمساواة: إعادة توزيع عملاء المحفظة على المحصلين.

- rotation (التدوير): كل عميل يروح لمحصل جديد غير أي محصل كان معاه، ما عدا عملاء الاحتفاظ.
- balance (المساواة): أقل نقل ممكن يخلي المحصلين متساويين، والعميل الذي له سداد لا يتحرك من محصله.
في الاثنين: العميل بكل حساباته مع محصل واحد، وعدد العملاء متساوٍ (الفرق عميل واحد بالأكثر متى أمكن)،
والتوزيع على كل محصلي البنك، أو داخل فريق كل مشرف (opts["scope"] = "team") فالمساواة داخل كل فريق لوحده.
ثم المبلغ المتبقي Net Amount والحالات والمنتجات متقاربة قدر الإمكان. نفس البيانات تعطي نفس الناتج.
"""
import io
from collections import Counter, deque

import numpy as np
import pandas as pd

from services import reports as R, roster
from services.clients import client_key

NEW, NEW_SUP, ACTION, N_ACC = "المحصل الجديد", "المشرف الجديد", "نتيجة التوزيع", "عدد حسابات العميل"
KINDS = ("rotation", "balance")
MORE_SUMMARY = "ملخص قبل وبعد"     # اسم الملخص التفصيلي في ملف التفاصيل
W_AMOUNT = 2e4        # وزن فرق المبلغ النسبي أمام فروق الحالات والمنتجات
MOVE_COST = 0.15      # المساواة: لا ننقل عميلًا من أجل تحسن أقل من هذا
SAMPLE, MAX_SWAPS = 400, 16_000


def clean(v):
    return "" if R.blank(v) else " ".join(str(v).split())


def money(v):
    from services.performance import _money
    return _money(v)


def prepare(df, bank, kind="rotation"):
    """يستبعد الأرشيف والهولد والصفوف الفارغة. يعيد (جدول، أعمدة، خطوات)."""
    cols = R.require(df, R.required_columns(kind, bank))
    d0 = df.reset_index(drop=True)
    keep = [not all(R.blank(x) for x in r) for r in d0[[cols["Debitor"], cols["Salesperson"], cols["Net Amount"]]].itertuples(index=False)]
    d0 = d0[pd.Series(keep, index=d0.index, dtype=bool)]
    from services.clients import _check_bank
    _check_bank(d0, cols, bank)
    log = [("الملف الأصلي", len(d0), 0)]
    return R._exclusions(d0, cols, bank, log, []), cols, log


def collectors(df, bank):
    """المحصلون للاختيار منهم: [{key, name, n, default, sup}]. الافتراضي من له عملاء ومسجل في فريق التحصيل."""
    d, cols, _ = prepare(df, bank)
    ids = [client_key(x) or f"#{i}" for i, x in zip(d.index, d[cols["Debitor"]])]
    names, count, sups = {}, {}, {}
    for who, c, s in zip(d[cols["Salesperson"]], ids, d[cols["Sales Team"]]):
        k = roster.key(who) if clean(who) else ""
        if k:
            names.setdefault(k, Counter())[clean(who)] += 1
            count.setdefault(k, set()).add(c)
            if clean(s):
                sups.setdefault(k, Counter())[clean(s)] += 1
    team = {roster.key(m): m for s in roster.get().get(bank, []) for m in s["members"]}
    known = any(k in team for k in names)
    out = [{"key": k, "name": c.most_common(1)[0][0], "n": len(count[k]), "default": k in team or not known} for k, c in names.items()]
    out.sort(key=lambda x: (-x["n"], x["name"]))
    pre = f"{bank} II " if sum(x["name"].upper().startswith(bank) for x in out) > len(out) / 2 else ""
    out += [{"key": k, "name": pre + m, "n": 0, "default": False} for k, m in team.items() if k not in names]
    # مشرف كل محصل: من عمود Sales Team، ثم من قائمة فريق التحصيل بنفس كتابة الملف
    spelled = {roster.key(s): s for c in sups.values() for s in c}
    for p in out:
        s = sups[p["key"]].most_common(1)[0][0] if p["key"] in sups else roster.supervisor_of(bank, p["key"]) or ""
        p["sup"] = spelled.get(roster.key(s), pre + s) if s else ""
    return out


# ---------- ملفات مساعدة ----------
def read_keep(files, ids, people):
    """شيت الاحتفاظ: يتعرف على عمود الهوية وعمود المحصل من القيم نفسها، فاسم العمود لا يهم.

    يعيد (هوية -> مفتاح المحصل أو None، عدد الهويات غير الموجودة في المحفظة)."""
    ids, out, lost = set(ids), {}, set()
    for name, data in files:
        try:
            sheets = {"CSV": pd.read_csv(io.BytesIO(data), dtype=object, header=None, encoding="utf-8-sig")} if name.lower().endswith(".csv") else pd.read_excel(io.BytesIO(data), sheet_name=None, dtype=object, header=None)
        except Exception as e:
            raise R.ReportError("تعذرت قراءة شيت عملاء الاحتفاظ. احفظه xlsx وارفعه من جديد.") from e
        for df in sheets.values():
            if not len(df):
                continue
            hits = {c: sum(client_key(x) in ids for x in df[c]) for c in df.columns}
            who = {c: sum(clean(x) != "" and roster.key(x) in people for x in df[c]) for c in df.columns}
            ci = max(hits, key=hits.get)
            if not hits[ci]:
                continue
            cw = max(who, key=who.get)
            for i, w in zip(df[ci], df[cw]):
                k = client_key(i)
                if k in ids:
                    p = roster.key(w) if who[cw] and clean(w) else None
                    out[k] = p if p in people else out.get(k)
                elif k.isdigit() and len(k) >= 6:
                    lost.add(k)
    if not out:
        raise R.ReportError("شيت عملاء الاحتفاظ مفيهوش أي هوية موجودة في المحفظة. راجع الملف.")
    return out, len(lost - set(out))


def paid_ids(df):
    """هويات العملاء الذين لهم سداد، من شيت السدادات."""
    ci, cp = R.find_col(df, "Debitor"), R.find_col(df, "Payment")
    if ci is None or cp is None:
        raise R.MissingColumns([n for n, c in (("Debitor", ci), ("Payment", cp)) if c is None], df.columns)
    return {client_key(i) for i, p in zip(df[ci], df[cp]) if money(p) != 0} - {""}


# ---------- التوزيع ----------
def _solve(F, base, allowed, start, home, w, lam):
    """F: خصائص كل عميل (العمود 0 = واحد)، base: أحمال ثابتة لكل محصل، allowed: المسموح، start: البداية أو -1."""
    n, K = allowed.shape
    A, L = start.copy(), base.astype(float).copy()
    for i in np.where(A >= 0)[0]:
        L[A[i]] += F[i]
    T = (base.sum(0) + F.sum(0)) / K
    rng = np.random.default_rng(7)

    def gain(rows, k):            # تغير التكلفة عند إضافة العملاء rows للمحصل k
        return ((2 * (L[k] - T) + rows) * rows * w).sum(-1)
    cap = np.ceil(T[0] - 1e-9)
    for i in sorted(np.where(A < 0)[0], key=lambda i: -F[i, 1]):
        ok = np.where(allowed[i])[0]
        room = ok[L[ok, 0] < cap]
        pool = room if len(room) else ok[L[ok, 0] == L[ok, 0].min()]
        k = pool[np.argmin([gain(F[i], q) for q in pool])]
        A[i] = k
        L[k] += F[i]

    def move(i, k):
        L[A[i]] -= F[i]
        L[k] += F[i]
        A[i] = k
    # تساوي العدد: ننقل من الأكثر للأقل، مباشرة أو عبر محصل ثالث لو النقل المباشر ممنوع
    while True:
        cnt = L[:, 0]
        edge = np.array([allowed[A == x].any(0) if (A == x).any() else np.zeros(K, bool) for x in range(K)])
        path = None
        for hi in np.argsort(-cnt, kind="stable"):
            prev, q = {hi: None}, deque([hi])
            while q:
                x = q.popleft()
                for y in np.where(edge[x])[0]:
                    if y not in prev:
                        prev[y] = x
                        q.append(y)
            low = min((y for y in prev if y != hi), key=lambda y: cnt[y], default=None)
            if low is not None and cnt[hi] - cnt[low] >= 2 - 1e-9:
                path = [low]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                path.reverse()
                break
        if path is None:
            break
        steps = []
        for x, y in zip(path, path[1:]):
            c = np.where((A == x) & allowed[:, y])[0]
            rows = F[c]
            cost = gain(rows, y) + ((-2 * (L[x] - T) + rows) * rows * w).sum(-1) + lam * (home[c, x].astype(float) - home[c, y])
            steps.append((c[np.argmin(cost)], y))
        for i, y in steps:
            move(i, y)
    # تبديل عميل بعميل: العدد ثابت والمبلغ والحالات والمنتجات تتقارب
    if n > 1 and K > 1:
        still = 0
        for _ in range(MAX_SWAPS):
            i = rng.integers(n)
            a = A[i]
            j = rng.integers(0, n, min(SAMPLE, 4 * n))
            b = A[j]
            j = j[(b != a) & allowed[i, b] & allowed[j, a]]
            best = 0
            if len(j):
                b = A[j]
                dF = F[j] - F[i]
                cost = ((2 * (L[a] - L[b]) + 2 * dF) * dF * w).sum(1)
                if lam:
                    cost = cost + lam * (home[i, a] * 1.0 - home[i, b] + home[j, b] * 1.0 - home[j, a])
                m = int(np.argmin(cost))
                best = cost[m]
            if best < -1e-6:
                y, k = j[m], A[j[m]]
                move(i, k)
                move(y, a)
                still = 0
            else:
                still += 1
                if still > max(600, 3 * n):
                    break
    return A


def build(kind, df, bank, opts=None):
    opts = opts or {}
    d, cols, log = prepare(df, bank, kind)
    notes = []
    state, prod = cols["Main State" if bank == "RIB" else "Sub State"], cols["Product"]
    ids = [client_key(x) or f"#{i}" for i, x in zip(d.index, d[cols["Debitor"]])]
    blank_ids = sum(x.startswith("#") for x in ids)
    if blank_ids:
        notes.append(f"{blank_ids} حساب بدون هوية، كل واحد محسوب عميل لوحده.")
    people = collectors(df, bank)
    chosen = opts.get("who") or [p["key"] for p in people if p["default"]]
    P = [p for p in people if p["key"] in set(chosen)]
    if len(P) < 2:
        raise R.ReportError("اختار محصلين اثنين على الأقل للتوزيع.")
    at, K = {p["key"]: i for i, p in enumerate(P)}, len(P)
    sup_of = {p["key"]: p["sup"] for p in people}
    by_team = opts.get("scope") == "team"
    crew = [roster.key(p["sup"]) if by_team else "" for p in P]                 # فريق كل محصل مشارك
    crew_of = {p["key"]: roster.key(p["sup"]) if by_team else "" for p in people}

    w = pd.DataFrame({"id": ids, "who": [roster.key(x) if clean(x) else "" for x in d[cols["Salesperson"]]], "amt": [money(x) for x in d[cols["Net Amount"]]],
                      "st": [clean(x) or "بدون حالة" for x in d[state]], "pr": [clean(x) or "بدون منتج" for x in d[prod]]}, index=d.index)
    show = {}                                # توحيد كتابة الحالات والمنتجات
    for c in ("st", "pr"):
        w[c] = [show.setdefault((c, R.norm_sab(x)), x) for x in w[c]]
    codes, uniq = pd.factorize(w["id"])
    n = len(uniq)
    if not n:
        raise R.ReportError("لا يوجد عملاء للتوزيع بعد استبعاد الأرشيف والهولد.")
    sts, prs = sorted(set(w["st"])), sorted(set(w["pr"]))
    X = np.zeros((len(w), 2 + len(sts) + len(prs)))          # خصائص كل حساب
    X[:, 1] = w["amt"]
    X[np.arange(len(w)), 2 + pd.Categorical(w["st"], sts).codes] = 1
    X[np.arange(len(w)), 2 + len(sts) + pd.Categorical(w["pr"], prs).codes] = 1
    F = np.zeros((n, X.shape[1]))
    np.add.at(F, codes, X)
    F[:, 0] = 1
    owners = [dict() for _ in range(n)]      # عميل -> {محصله الحالي: مبلغه معه}
    for c, k, a in zip(codes, w["who"], w["amt"]):
        if k:
            owners[c][k] = owners[c].get(k, 0) + abs(a) + 1e-6
    row_sup = [Counter() for _ in range(n)]
    for c, s in zip(codes, d[cols["Sales Team"]]):
        if clean(s):
            row_sup[c][roster.key(s)] += 1

    def team_of(i, own):
        """فريق العميل: مشرف محصله الحالي صاحب أكبر مبلغ. بدون محصل: مشرف حسابه، ثم أول فريق."""
        if own:
            return crew_of.get(max(own, key=own.get), "")
        s = row_sup[i].most_common(1)[0][0] if by_team and row_sup[i] else ""
        return s if s in crew else crew[0]
    group = []                               # فريق كل عميل داخل في التوزيع
    split = np.array([len(o) > 1 for o in owners])
    log.append((f"تجميع الحسابات حسب هوية العميل: {n} عميل", len(d), 0))

    dest, act = [None] * n, [""] * n         # المفتاح الجديد لكل عميل، ووصف ما حدث
    base = np.zeros((K, F.shape[1]))
    pool, start, allowed, home = [], [], [], []
    if kind == "rotation":
        keep, lost = read_keep(opts["keep"], uniq, {p["key"] for p in people}) if opts.get("keep") else ({}, 0)
        odd = stuck = 0
        for i, cid in enumerate(uniq):
            own = owners[i]
            if cid in keep:
                k = keep[cid]
                if k is None or k not in own:
                    odd += k is not None and bool(own)
                    k = max(own, key=own.get) if own else k
                if k is not None:
                    dest[i], act[i] = k, "احتفاظ"
                    if opts.get("count_keep") and k in at:
                        base[at[k]] += F[i]
                    continue
            g = team_of(i, own)
            ok = np.array([p["key"] not in own and q == g for p, q in zip(P, crew)])
            if not ok.any():
                stuck += 1
                dest[i], act[i] = max(own, key=own.get), "لم يتدور"
                if dest[i] in at:
                    base[at[dest[i]]] += F[i]
                continue
            pool.append(i)
            start.append(-1)
            allowed.append(ok)
            group.append(g)
        if keep:
            log.append((f"عملاء الاحتفاظ خارج التدوير: {act.count('احتفاظ')} عميل", int(np.isin(codes, [i for i in range(n) if act[i] == 'احتفاظ']).sum()), 0))
        if lost:
            notes.append(f"{lost} هوية في شيت الاحتفاظ غير موجودة في المحفظة (أو في الأرشيف/الهولد).")
        if odd:
            notes.append(f"{odd} عميل في شيت الاحتفاظ مكتوب قدامهم محصل غير محصلهم الحالي. سبتهم مع محصلهم الحالي.")
        if stuck:
            notes.append(f"{stuck} عميل مفيش ليهم محصل جديد " + ("جوه فريق مشرفهم" if by_team else "وسط المختارين") + "، ففضلوا مكانهم.")
    else:
        cp, paid = R.find_col(d, "Payment"), set(opts.get("paid") or ())
        if cp is None and opts.get("paid") is None:
            raise R.ReportError("مش لاقي عمود Payment في الملف. لازم أعرف مين سدد عشان مانقلوش من محصله. ارفع شيت السدادات أو شيت محفظة فيه Payment.")
        pays = [money(x) for x in d[cp]] if cp is not None else [0.0] * len(d)
        if cp is not None and not any(pays) and not paid:
            notes.append(f"عمود {cp} كله صفر أو فاضي، فاعتبرت إن مفيش عميل سدد. راجعه قبل ما تعتمد التقرير.")
        payer = [set() for _ in range(n)]
        for c, k, v in zip(codes, w["who"], pays):
            if v:
                payer[c].add(k)
        multi = 0
        for i, cid in enumerate(uniq):
            own = owners[i]
            mine = {k: v for k, v in own.items() if k in at}
            if own and not mine:
                act[i] = "خارج المساواة"            # محصله غير مختار
                continue
            if payer[i] or cid in paid:
                froze = {k for k in payer[i] if k} or set(own)
                if len(froze) == 1:
                    k = next(iter(froze))
                    dest[i], act[i] = k, "ثابت، عليه سداد"
                    if k in at:
                        base[at[k]] += F[i]
                    continue
                if froze:                             # سدد مع أكثر من محصل: لا نلمسه
                    multi += 1
                    act[i] = "ثابت، عليه سداد"
                    for r in np.where(codes == i)[0]:
                        if w["who"].iloc[r] in at:
                            base[at[w["who"].iloc[r]]] += X[r]
                    for k in mine:
                        base[at[k], 0] += 1
                    continue
            pool.append(i)
            start.append(at[max(mine, key=mine.get)] if mine else -1)
            g = team_of(i, mine)
            allowed.append(np.array([q == g for q in crew]))
            group.append(g)
        log.append((f"عملاء لهم سداد وثابتين مع محصلهم: {act.count('ثابت، عليه سداد')} عميل", int(np.isin(codes, [i for i in range(n) if act[i] == 'ثابت، عليه سداد']).sum()), 0))
        if multi:
            notes.append(f"{multi} عميل سددوا وحساباتهم مع أكثر من محصل. سبتهم زي ما هم لأن السداد يمنع نقلهم.")
    home = np.array([[p["key"] in owners[i] for p in P] for i in pool], bool).reshape(len(pool), K)
    if pool:
        Fp, ok, st0, A = F[pool], np.array(allowed), np.array(start), np.zeros(len(pool), int)
        for g in dict.fromkeys(group):       # كل فريق يُحل لوحده. في وضع البنك كله فريق واحد
            r, m = np.array([x == g for x in group]), np.array([x == g for x in crew])
            back = np.where(m)[0]
            T = np.abs(base[m].sum(0) + Fp[r].sum(0)) / len(back)
            wt = 1 / np.maximum(T, 1)
            wt[0], wt[1] = 0, (W_AMOUNT / T[1] ** 2 if T[1] > 0 else 0)
            local = np.array([-1 if x < 0 else int(np.where(back == x)[0][0]) for x in st0[r]])
            A[r] = back[_solve(Fp[r], base[m], ok[r][:, m], local, home[r][:, m], wt, MOVE_COST if kind == "balance" else 0)]
        for i, k in zip(pool, A):
            key = P[k]["key"]
            dest[i] = key
            act[i] = "محصل جديد" if key not in owners[i] else "حساباته اتجمعت عند محصل واحد" if split[i] else "ثابت"
    if split.any():
        one = sum(1 for i in np.where(split)[0] if dest[i] is not None)
        if one:
            notes.append(f"{one} عميل كانت حساباتهم مع أكثر من محصل، واتجمعت عند محصل واحد.")
    _verify(kind, dest, act, owners, crew_of)

    # ---------- الناتج ----------
    full = {p["key"]: p["name"] for p in people}

    def sup_name(k):
        return sup_of.get(k, "")
    new = [dest[c] if dest[c] is not None else k for c, k in zip(codes, w["who"])]
    out = d.copy()
    pos = list(out.columns).index(cols["Salesperson"]) + 1
    size = np.bincount(codes)
    for name, v in ((NEW, [full.get(k, "") for k in new]), (NEW_SUP, [sup_name(k) if k else "" for k in new]), (ACTION, [act[c] for c in codes]), (N_ACC, [int(size[c]) for c in codes])):
        if name in out.columns:
            out = out.drop(columns=name)
        out.insert(min(pos, len(out.columns)), name, v)
        pos += 1
    order = np.lexsort((np.arange(len(out)), codes, pd.Categorical(out[NEW]).codes))
    out = out.iloc[order]
    moved = sum(a == "محصل جديد" for a in act)
    log.append((f"عملاء راحوا لمحصل جديد: {moved} عميل", len(out), 0))

    kept = np.array([a == "احتفاظ" for a in act])
    sheets = {"التقرير": out, "ملخص التقرير": _summary(kind, P, people, w, codes, new, kept, sup_name),
              "الحالات بعد التوزيع": _mix(P, w, new, "st", sts), "المنتجات بعد التوزيع": _mix(P, w, new, "pr", prs)}
    if kind == "balance":
        sheets["العملاء المنقولين"] = out[out[ACTION] == "محصل جديد"]
    s = sheets["ملخص التقرير"].iloc[:-1]
    share = s[s["المحصل"].isin([p["name"] for p in P])]
    parts = [(sup_of[next(p["key"] for p, q in zip(P, crew) if q == g)], share[share["المحصل"].isin([p["name"] for p, q in zip(P, crew) if q == g])]) for g in dict.fromkeys(crew)]
    if kind == "rotation" and kept.any() and not opts.get("count_keep"):
        notes.append("المساواة محسوبة على العملاء المتدورين فقط، وعملاء الاحتفاظ زيادة عليهم.")
        cn, am = "عملاء جداد", "المبلغ الجديد"
    else:
        cn, am = "العملاء بعد", "المبلغ بعد"
    uneven, lines = False, []
    for name, x in parts:
        lo, hi, mean = x[cn].min(), x[cn].max(), x[am].mean()
        gap = max(abs(x[am] - mean)) / mean * 100 if mean else 0
        uneven |= hi - lo > 1
        lines.append((f"فريق {roster.bare(name) or 'بدون مشرف'} ({len(x)} محصل): " if by_team else "") + f"عدد العملاء لكل محصل من {lo} إلى {hi}، وأكبر فرق في المبلغ عن المتوسط {gap:.2f}%.")
    notes[:0] = [("التوزيع جوه فريق كل مشرف، والمساواة داخل كل فريق لوحده." if by_team else lines.pop(0))] + lines
    if uneven:
        notes.insert(len(lines) + 1, "العدد مش متساوي بالكامل لأن " + ("بعض العملاء عليهم سداد وماينفعش يتنقلوا." if kind == "balance" else "شرط المحصل الجديد أو عملاء الاحتفاظ بيمنعوا ده."))
    return {"sheets": sheets, "log": log, "notes": notes, "preview": out, "preview_cols": [cols["Debitor"], cols["Salesperson"], NEW, cols["Net Amount"], state],
            "styler": styler}


def _verify(kind, dest, act, owners, crew_of):
    """الشروط الأساسية تُفحص قبل إخراج أي ملف."""
    for k, a, own in zip(dest, act, owners):
        if kind == "rotation" and a == "محصل جديد" and k in own:
            raise R.ReportError("خطأ داخلي: عميل رجع لنفس المحصل. لم يُصدر التقرير.")
        if a == "محصل جديد" and k is None:
            raise R.ReportError("خطأ داخلي: عميل بدون محصل. لم يُصدر التقرير.")
        if a == "محصل جديد" and own and crew_of[k] not in {crew_of.get(o) for o in own}:
            raise R.ReportError("خطأ داخلي: عميل خرج من فريق مشرفه. لم يُصدر التقرير.")


def _summary(kind, P, people, w, codes, new, kept, sup_name):
    t = pd.DataFrame({"c": codes, "old": w["who"].to_numpy(), "new": new, "amt": w["amt"].to_numpy(), "kept": kept[codes]})
    seen = {p["key"] for p in P} | set(t["new"]) | set(t["old"])
    names = [p for p in people if p["key"] in seen] + ([{"key": "", "name": "بدون محصل"}] if "" in seen else [])
    head = ["المشرف", "المحصل", "العملاء قبل", "العملاء بعد", "المبلغ قبل", "المبلغ بعد", "الحسابات بعد"]
    head += ["احتفاظ", "عملاء جداد", "المبلغ الجديد"] if kind == "rotation" else ["دخل له", "خرج منه"]
    rows = []
    for p in names:
        a, b = t[t["old"] == p["key"]], t[t["new"] == p["key"]]
        r = [sup_name(p["key"]) if p["key"] else "", p["name"], a["c"].nunique(), b["c"].nunique(), round(a["amt"].sum(), 2), round(b["amt"].sum(), 2), len(b)]
        if kind == "rotation":
            f = b[~b["kept"]]
            r += [b.loc[b["kept"], "c"].nunique(), f["c"].nunique(), round(f["amt"].sum(), 2)]
        else:
            r += [len(set(b["c"]) - set(a["c"])), len(set(a["c"]) - set(b["c"]))]
        rows.append(r)
    s = pd.DataFrame(rows, columns=head)
    tot = ["", "الإجمالي", t["c"].nunique(), t["c"].nunique(), *[round(t["amt"].sum(), 2)] * 2, len(t), *[s[c].sum() for c in head[7:]]]
    return pd.concat([s, pd.DataFrame([tot], columns=head)], ignore_index=True)


def _mix(P, w, new, col, values):
    """عدد الحسابات لكل محصل حسب الحالة أو المنتج."""
    t = pd.crosstab(pd.Series(new, name="k"), pd.Series(w[col].to_numpy(), name="v")).reindex(index=[p["key"] for p in P], columns=values, fill_value=0)
    t.insert(0, "المحصل", [p["name"] for p in P])
    return t.reset_index(drop=True).rename_axis(columns=None)


def styler(wb):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    fill = lambda c: PatternFill("solid", fgColor=c)     # noqa: E731
    for ws in wb:
        names = [c.value for c in ws[1]]
        for c in ws[1]:
            c.fill, c.font, c.alignment = fill("1C3B69"), Font(bold=True, color="FFFFFF"), Alignment(horizontal="center", vertical="center", wrap_text=True)
        if ws.title in ("التقرير", "العملاء المنقولين"):
            for i, n in enumerate(names, 1):
                if n in (NEW, NEW_SUP, ACTION):
                    ws.column_dimensions[get_column_letter(i)].width = 28
                    ws.cell(1, i).fill = fill("0F8F6B")
                    if ws.max_row <= 15_000:
                        for r in range(2, ws.max_row + 1):
                            ws.cell(r, i).fill = fill("E3F6EE")
            continue
        ws.sheet_view.rightToLeft = True
        for i, n in enumerate(names, 1):
            ws.column_dimensions[get_column_letter(i)].width = 28 if n in ("المشرف", "المحصل") else 17
            for r in range(2, ws.max_row + 1):
                if str(n).startswith("المبلغ"):
                    ws.cell(r, i).number_format = "#,##0"
        if ws.title == MORE_SUMMARY:
            for c in ws[ws.max_row]:
                c.font = Font(bold=True)

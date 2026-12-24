"""شاشات Odoo الثلاث (المحفظة، السدادات، النشاط): البحث برقم الهوية والسحب للوحات. قراءة فقط.

الخطوات هي نفس الخطوات اليدوية:
- المحفظة: Claims ثم البحث بـ ID Number.
- السدادات: Payments ثم البحث بـ Debitor.
- النشاط: Claims ثم Followup States ثم البحث بـ Debitor.

اسم النموذج التقني للسدادات والنشاط يُكتشف من Odoo نفسه. لو تعذر الاكتشاف يُحدَّد يدويًا في Secrets
(ODOO_PAYMENTS_MODEL و ODOO_ACTIVITY_MODEL)، ولا يُخمَّن أبدًا.
"""
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from services.odoo_client import BANKS, MODEL, Odoo, OdooError

BATCH = 1000
SEARCH_LIMIT = 500       # أقصى عدد سجلات تُعرض للعميل الواحد في كل شاشة
PULL_LIMIT = 200_000     # حد أمان لسحب السدادات والنشاط
SCOPES = {
    "portfolio": {"title": "المحفظة", "icon": "💼"},
    "payments": {"title": "السدادات", "icon": "💰"},
    "activity": {"title": "النشاط", "icon": "📞"},
}
_SCREEN = {
    "payments": {
        "env": "ODOO_PAYMENTS_MODEL", "menus": ("payments", "payment"),
        "labels": {"date of receipt": 3, "collection method": 3, "collected by": 3, "payment": 1},
        "template": ("ODOO_PAYMENTS_TEMPLATE", ("SD_{bank}", "SD_RIB")),
        "date": ("date of receipt", "receipt date", "payment date"),
    },
    "activity": {
        "env": "ODOO_ACTIVITY_MODEL", "menus": ("followup states", "follow up states", "followup state", "follow up state"),
        "labels": {"main state": 3, "sub state": 3, "notes": 1, "note": 1, "follow up due date": 2, "due date": 1},
        "template": ("ODOO_ACTIVITY_TEMPLATE", ("نشاط {bank}", "نشاط RIB", "نشاط RIP")),   # البنكان يستخدمان نفس القالب
        "date": (),
    },
}
_MIN_SCORE = 4
_DEBITOR = ("debitor", "debtor")
_ID_NUMBER = ("id number",)
_SKIP_MODELS = ("mail.", "ir.", "res.", "calendar.", "bus.", "rating.", "utm.")
_SIMPLE = {"char", "text", "html", "selection", "date", "datetime", "float", "integer", "monetary", "many2one", "boolean"}
_TECH = re.compile(r"^(id|display_name|write_|message_|activity_|website_|access_|my_activity|has_message|image|color$|__)")
_CLAIM_EXTRA = re.compile(r"product|عمر.*الدين|القانونية", re.I)
_model_cache = {}


def _tz():
    return ZoneInfo(os.getenv("TZ_NAME", "Asia/Riyadh"))


def _n(s):
    return re.sub(r"[\s_\-]+", " ", str(s or "")).strip().lower()


def clean_id(text):
    """يستخرج رقم الهوية (5 إلى 20 رقمًا) من النص، ويقبل الأرقام العربية. يعيد None لو غير موجود."""
    t = str(text or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
    m = re.search(r"(?<![\d.])\d{5,20}(?![\d.])", t)
    return m.group(0) if m else None


def _by_label(fields, labels):
    for want in labels:
        hits = [k for k, f in fields.items() if _n(f.get("string")) == want]
        if hits:
            return hits
    return []


# ---------- اكتشاف الشاشة ----------
def _menu_models(o, scope):
    """النماذج المرتبطة بقائمة تحمل نفس اسم الشاشة، إن سمحت الصلاحيات."""
    out = set()
    try:
        rows = o.call("ir.ui.menu", "search_read", [[("name", "ilike", "payment" if scope == "payments" else "follow")]],
                      {"fields": ["name", "action"], "limit": 80})
    except OdooError:
        return out
    for r in rows:
        act = str(r.get("action") or "")
        if _n(r.get("name")) not in _SCREEN[scope]["menus"] or not act.startswith("ir.actions.act_window,"):
            continue
        try:
            a = o.call("ir.actions.act_window", "read", [[int(act.split(",")[1])], ["res_model"]])
            out.add(a[0]["res_model"])
        except (OdooError, IndexError, ValueError):
            continue
    return out


def _named_models(o, scope):
    try:
        rows = o.call("ir.model", "search_read", [[("name", "ilike", "payment" if scope == "payments" else "follow")]],
                      {"fields": ["model", "name"], "limit": 80})
    except OdooError:
        return set()
    return {r["model"] for r in rows}


def find_model(o, scope):
    """اسم نموذج الشاشة. يُكتشف بأسماء الحقول الظاهرة فيها، ويُحفظ بعد أول مرة."""
    if scope == "portfolio":
        return MODEL
    spec = _SCREEN[scope]
    title = SCOPES[scope]["title"]
    forced = os.getenv(spec["env"], "").strip()
    if forced:
        o.allowed.add(forced)
        return forced
    key = (o.url, scope)
    if key in _model_cache:
        o.allowed.add(_model_cache[key])
        return _model_cache[key]
    menu = _menu_models(o, scope)
    linked = {}
    for k, f in o.fields(MODEL).items():
        if f.get("type") in ("one2many", "many2many") and f.get("relation"):
            linked.setdefault(f["relation"], []).append(_n(f.get("string")))
    cands = menu | set(linked) | _named_models(o, scope)
    scored = []
    for m in cands:
        if m == MODEL or (m.startswith(_SKIP_MODELS) and m not in menu):
            continue
        try:
            fg = o.fields(m)
        except OdooError:
            continue
        if not _by_label(fg, _DEBITOR):
            continue
        labels = {_n(f.get("string")) for f in fg.values()}
        score = sum(w for lab, w in spec["labels"].items() if lab in labels)
        score += 10 if m in menu else 0
        score += 5 if any(x in spec["menus"] for x in linked.get(m, [])) else 0
        scored.append((score, m))
    scored.sort(reverse=True)
    if not scored or scored[0][0] < _MIN_SCORE or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        raise OdooError(
            f"لم أستطع تحديد شاشة {title} في Odoo تلقائيًا. افتح الشاشة في Odoo وانسخ الكلمة التي بعد model= في الرابط، "
            f"ثم ضعها في Secrets باسم {spec['env']}.")
    _model_cache[key] = scored[0][1]
    o.allowed.add(scored[0][1])
    return scored[0][1]


def _claim_field(o, model):
    c = [(k, f) for k, f in o.fields(model).items() if f.get("type") == "many2one" and f.get("relation") == MODEL]
    c.sort(key=lambda x: (_n(x[1].get("string")) not in ("claim", "claims"), x[0]))
    return c[0][0] if c else None


# ---------- القراءة ----------
def _fmt(v, f, tz):
    t = f.get("type")
    if t == "boolean":
        return "نعم" if v else "لا"
    if v is False or v is None:
        return ""
    if t == "many2one":
        return v[1] if isinstance(v, (list, tuple)) and len(v) > 1 else v
    if t == "selection":
        return dict((str(a), b) for a, b in f.get("selection") or []).get(str(v), v)
    if t == "datetime":
        try:
            d = datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            return d.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return str(v)
    if t == "html":
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(v))).strip()
    return v


def read_paths(o, model, ids, paths, progress=None):
    """يقرأ مسارات مثل name أو claim_id/product_id/name ويعيد {id: [قيم بنفس ترتيب paths]}."""
    tz = _tz()
    fg = o.fields(model)
    heads = {p.split("/")[0] for p in paths} - {"id", ".id"}
    heads = sorted(h for h in heads if h in fg)
    recs = []
    for i in range(0, len(ids), BATCH):
        recs += o.call(model, "read", [ids[i:i + BATCH], heads or ["id"]])
        if progress:
            progress(len(recs), len(ids))
    sub = {}
    for h in heads:
        f = fg[h]
        tails = sorted({p.split("/", 1)[1] for p in paths if p.startswith(h + "/")})
        many = f.get("type") in ("one2many", "many2many")
        if not f.get("relation") or not (tails or many):
            continue
        o.allowed.add(f["relation"])
        rel = set()
        for r in recs:
            v = r.get(h)
            if v:
                rel.update(v if many else [v[0]])
        tails = tails or ["display_name"]
        sub[h] = (tails, read_paths(o, f["relation"], sorted(rel), tails) if rel else {})
    out = {}
    for r in recs:
        row = []
        for p in paths:
            h, _, tail = p.partition("/")
            if h in ("id", ".id"):
                row.append(r["id"])
            elif h not in fg:
                row.append("")
            elif h in sub and (tail or fg[h]["type"] != "many2one"):
                tails, got = sub[h]
                j = tails.index(tail or "display_name")
                v = r.get(h) or []
                vals = [got[x][j] for x in (v if fg[h]["type"] != "many2one" else v[:1]) if x in got]
                row.append(vals[0] if len(vals) == 1 else "، ".join(str(x) for x in vals if x != ""))
            else:
                row.append(_fmt(r.get(h), fg[h], tz))
        out[r["id"]] = row
    return out


def list_fields(o, model):
    """الأعمدة الظاهرة في قائمة الشاشة. لو تعذر قراءة شكل القائمة تُستخدم كل الحقول المفهومة."""
    fg = o.fields(model)
    for vt in ("list", "tree"):
        try:
            v = o.call(model, "get_views", [[[False, vt]]])["views"]
            root = ET.fromstring(next(iter(v.values()))["arch"])
        except (OdooError, ET.ParseError, KeyError, StopIteration, TypeError):
            continue
        names = []
        for el in root.findall("field"):
            n = el.get("name")
            hidden = (el.get("column_invisible") or el.get("invisible") or "").strip().lower() in ("1", "true")
            if n in fg and n not in names and not hidden and el.get("widget") != "handle":
                names.append(n)
        if names:
            return names
    names = [k for k, f in fg.items() if f.get("type") in _SIMPLE and not _TECH.match(k)]
    return names[:80]


def _template(o, model, bank):
    """قالب التصدير المحفوظ باسم البنك على هذا النموذج، إن وُجد."""
    try:
        rows = o.call("ir.exports", "search_read", [[("resource", "=", model)]], {"fields": ["name", "export_fields"]})
        same = [r for r in rows if r["name"].strip().upper() == bank]
        pick = same[0] if same else (rows[0] if len(rows) == 1 else None)
        if not pick:
            return None, None
        lines = o.call("ir.exports.line", "read", [pick["export_fields"], ["name"]])
        lines.sort(key=lambda x: x["id"])
        return [x["name"] for x in lines] or None, pick["name"]
    except OdooError:
        return None, None


def _tokens(name):
    """كلمات الاسم بدون ترتيب ولا مسافات ولا فرق بين الكبير والصغير: SD_RIB = sd rib = Rib-Sd."""
    return frozenset(re.findall(r"[a-z]+|\d+|[\u0621-\u064A]+", str(name).lower()))


def _squash(name):
    return re.sub(r"[^a-z0-9\u0621-\u064A]+", "", str(name).lower())


def named_template(o, model, names):
    """قالب بأول اسم مطابق من names، بمرونة في المسافات وحالة الحروف والترتيب. يعيد (مسارات، الاسم، أسماء كل القوالب)."""
    try:
        rows = o.call("ir.exports", "search_read", [[("resource", "=", model)]], {"fields": ["name", "export_fields"]})
        for n in names:
            for same in (lambda x: _tokens(x) == _tokens(n), lambda x: _squash(x) == _squash(n)):
                for r in rows:
                    if same(r["name"]) and r["export_fields"]:
                        lines = o.call("ir.exports.line", "read", [r["export_fields"], ["name"]])
                        lines.sort(key=lambda x: x["id"])
                        return [x["name"] for x in lines], r["name"].strip(), []
        return None, None, [r["name"].strip() for r in rows]
    except OdooError:
        return None, None, []


def _labels(o, model, paths):
    out, seen = [], {}
    for p in paths:
        cur, parts = model, []
        for x in p.split("/"):
            if x in ("id", ".id"):
                parts.append("ID")
                break
            f = o.fields(cur).get(x)
            parts.append((f or {}).get("string") or x)
            if not f or not f.get("relation"):
                break
            cur = f["relation"]
        lab = " / ".join(parts)
        seen[lab] = seen.get(lab, 0) + 1
        out.append(lab if seen[lab] == 1 else f"{lab} ({seen[lab]})")
    return out


def read_allowed(o, model, ids, paths, must=(), progress=None):
    """يقرأ الأعمدة. لو Odoo رفض بسبب الصلاحيات نشيل Collection Type ونسحب تاني، ثم أي عمود آخر مرفوض.

    must: أعمدة لا يصح التقرير بدونها. يعيد (أسماء الأعمدة، {id: صف}، أسماء الأعمدة المشالة)."""
    def run(ps, some=ids, prog=None):
        return _labels(o, model, ps), read_paths(o, model, some, ps, prog)
    try:
        return (*run(paths, prog=progress), [])
    except OdooError as first:
        def is_type(p):
            f = o.fields(model).get(p.split("/")[0]) or {}
            return "collectiontype" in _squash(p) or _squash(f.get("string")) == "collectiontype"
        left = [p for p in paths if not is_type(p)]
        if left and len(left) < len(paths):
            try:
                return (*run(left, prog=progress), ["Collection Type"])
            except OdooError:
                pass
        good = []
        for p in left:                       # نجرب كل عمود لوحده على أول السجلات
            try:
                run([p], ids[:50])
                good.append(p)
            except OdooError:
                if p in must:
                    raise first from None
        if not good or len(good) == len(paths):
            raise
        gone = [p for p in paths if p not in good]
        cols, got = run(good, prog=progress)
        return cols, got, ["Collection Type" if is_type(p) else (o.fields(model).get(p.split("/")[0]) or {}).get("string") or p for p in gone]


# ---------- الشروط ----------
def _or(terms):
    return ["|"] * (len(terms) - 1) + terms


def _bank_terms(o, banks, prefix="", field=None):
    """شرط البنوك المسموحة. field: حقل Portfolio Type في الشاشة نفسها إن وُجد، وإلا حقل Claims."""
    vals, name = [], None
    for b in banks:
        name, _, v = o.portfolio_domain(b, field)[0]
        vals += v
    if not vals:
        raise OdooError("لا توجد بنوك مسموحة لهذا الحساب.")
    return [(prefix + name, "in", vals)]


def _screen_bank(o, model, banks, claim):
    """فلتر Portfolio Type is in البنك، من حقل الشاشة نفسها أو من Claims المرتبطة. None لو تعذر."""
    own = _by_label(o.fields(model), ("portfolio type",))
    if own:
        return _bank_terms(o, banks, "", (own[0], o.fields(model)[own[0]]))
    return _bank_terms(o, banks, claim + ".") if claim else None


def _id_terms(o, model, field, idn):
    f = o.fields(model)[field]
    if f["type"] == "many2one":
        rel = f["relation"]
        o.allowed.add(rel)
        ids = [i for i, n in o.call(rel, "name_search", [idn], {"limit": 200})
               if re.search(rf"(?<!\d){idn}(?!\d)", str(n))]
        terms = [(field, "in", ids)]
        if rel == MODEL:
            terms += [(f"{field}.{k}", "=", idn) for k in _portfolio_id_fields(o)]
        return terms
    if f["type"] in ("integer", "float"):
        return [(field, "=", int(idn))]
    return [(field, "=", idn)]


def _portfolio_id_fields(o):
    fg = o.fields(MODEL)
    forced = os.getenv("ODOO_ID_FIELD", "").strip()
    if forced:
        if forced not in fg:
            raise OdooError(f"الحقل {forced} غير موجود في {MODEL}. راجع ODOO_ID_FIELD في Secrets.")
        return [forced]
    hits = _by_label(fg, _ID_NUMBER) or _by_label(fg, _DEBITOR)
    if not hits:
        raise OdooError("لم أجد حقل ID Number في شاشة Claims. حدد اسمه التقني في Secrets باسم ODOO_ID_FIELD.")
    return hits


# ---------- البحث ----------
_NA = re.compile(r"^\W*(n\s*[/\\.]\s*a\.?|na|nan|not available|غير متاح|غير متوفر)\W*$", re.I)


def drop_na(v):
    """قيمة N/A تعتبر فاضية فلا تظهر. لو القيمة قائمة نشيل منها الـ N/A فقط."""
    if not isinstance(v, str):
        return "" if v != v else v
    if "، " in v:
        return "، ".join(x for x in v.split("، ") if x.strip() and not _NA.match(x))
    return "" if _NA.match(v) else v


def _search_one(o, scope, idn, banks):
    model = find_model(o, scope)
    note = ""
    if scope == "portfolio":
        domain = _or([t for k in _portfolio_id_fields(o) for t in _id_terms(o, MODEL, k, idn)])
        if banks is not None:
            domain += _bank_terms(o, banks)
        ids = o.call(MODEL, "search", [domain], {"limit": SEARCH_LIMIT + 1, "order": "id desc"})
    else:
        fields = _by_label(o.fields(model), _DEBITOR)
        if not fields:
            raise OdooError(f"لم أجد حقل Debitor في شاشة {SCOPES[scope]['title']}.")
        claim = _claim_field(o, model)
        guard = []
        if banks is not None:
            guard = _screen_bank(o, model, banks, claim)
            if guard is None:
                raise OdooError("لا يمكن التأكد من البنك في هذه الشاشة، فالبحث فيها متاح للمدير فقط.")
        kw = {"limit": SEARCH_LIMIT + 1, "order": "create_date desc, id desc"}
        ids = o.call(model, "search", [_or([t for k in fields for t in _id_terms(o, model, k, idn)]) + guard], kw)
        if not ids and claim:
            leads = o.call(MODEL, "search", [_or([(k, "=", idn) for k in _portfolio_id_fields(o)])], {"limit": 200})
            ids = o.call(model, "search", [[(claim, "in", leads)] + guard], kw) if leads else []
    if len(ids) > SEARCH_LIMIT:
        ids, note = ids[:SEARCH_LIMIT], f"النتائج أكثر من {SEARCH_LIMIT}، المعروض هو الأحدث فقط."
    if not ids:
        return {"count": 0, "columns": [], "rows": [], "note": ""}
    paths = list_fields(o, model)
    if scope == "portfolio":
        pf, _ = o.portfolio_field()
        kinds = {str(v[0]).strip().upper() for v in read_paths(o, MODEL, ids, [pf]).values()}
        extra = []
        for b in BANKS:
            if b in kinds or any(BANKS[b] in k for k in kinds):
                extra += _template(o, MODEL, b)[0] or []
        done = {p.split("/")[0] for p in extra}   # حقل موجود في القالب لا يتكرر من القائمة
        paths = list(dict.fromkeys(extra)) + [p for p in paths if p not in done]
    cols, got, gone = read_allowed(o, model, ids, paths)
    rows = [[drop_na(v) for v in got[i]] for i in ids if i in got]
    if gone:
        note = (note + " " if note else "") + "أعمدة غير معروضة لعدم وجود صلاحية: " + "، ".join(gone) + "."
    keep = [j for j in range(len(cols)) if any(r[j] not in ("", None) for r in rows)]
    return {"count": len(rows), "columns": [cols[j] for j in keep], "rows": [[r[j] for j in keep] for r in rows], "note": note}


def lookup(idn, scopes, banks=None, odoo=None):
    """يبحث عن العميل في الشاشات المطلوبة. فشل شاشة لا يوقف الباقي."""
    idn = clean_id(idn)
    if not idn:
        raise OdooError("رقم الهوية غير صحيح. اكتب أرقامًا فقط.")
    o = odoo or Odoo()
    out = []
    for s in scopes:
        if s not in SCOPES:
            continue
        base = {"scope": s, "title": SCOPES[s]["title"], "icon": SCOPES[s]["icon"], "error": ""}
        try:
            out.append({**base, **_search_one(o, s, idn, banks)})
        except OdooError as e:
            out.append({**base, "count": 0, "columns": [], "rows": [], "note": "", "error": str(e)})
    return {"id": idn, "results": out}


def payments_total(res):
    """مجموع عمود Payment في نتيجة السدادات، أو None."""
    j = next((i for i, c in enumerate(res["columns"]) if _n(c) in ("payment", "payment amount", "amount")), None)
    if res["scope"] != "payments" or j is None:
        return None
    try:
        return sum(float(str(r[j] or 0).replace(",", "")) for r in res["rows"])
    except ValueError:
        return None


def to_text(found, max_rows=5):
    """نص مرتب للمحادثة: كل سجل كقائمة (العمود: القيمة)."""
    lines = [f"🔎 نتيجة البحث برقم الهوية {found['id']}"]
    for r in found["results"]:
        lines += ["", f"{r['icon']} {r['title']}"]
        if r["error"]:
            lines.append("تعذر البحث: " + r["error"])
            continue
        if not r["count"]:
            lines.append("لا توجد سجلات بهذا الرقم.")
            continue
        tot = payments_total(r)
        lines.append(f"عدد السجلات: {r['count']}" + (f" | إجمالي السداد: {tot:,.2f}" if tot is not None else ""))
        if r["note"]:
            lines.append(r["note"])
        for i, row in enumerate(r["rows"][:max_rows], 1):
            lines.append(f"\n— سجل {i} —")
            lines += [f"{c}: {str(v)[:300]}" for c, v in zip(r["columns"], row) if v not in ("", None)]
        if r["count"] > max_rows:
            lines.append(f"\nو{r['count'] - max_rows} سجل آخر في ملف Excel.")
    return "\n".join(lines)


def to_frames(found):
    import pandas as pd
    return {r["title"]: pd.DataFrame(r["rows"], columns=r["columns"]) for r in found["results"] if r["count"]}


# ---------- السحب الكامل (للوحات Visual) ----------
def pull_screen(scope, bank, d1, d2, progress=None, odoo=None):
    """سحب السدادات أو النشاط لبنك وفترة. يعيد (أعمدة، صفوف، ملاحظة)."""
    if bank not in BANKS:
        raise OdooError("بنك غير معروف.")
    o = odoo or Odoo()
    model = find_model(o, scope)
    fg = o.fields(model)
    claim = _claim_field(o, model)
    only = _screen_bank(o, model, [bank], claim)
    if only is None:
        raise OdooError("لا يوجد في هذه الشاشة Portfolio Type ولا ربط بـ Claims، فلا يمكن فلترتها حسب البنك.")
    df = (_by_label(fg, _SCREEN[scope]["date"]) or ["create_date"])[0]
    if fg.get(df, {}).get("type") == "date":
        dates = [(df, ">=", str(d1)), (df, "<=", str(d2))]
    else:
        def utc(d):
            return datetime(d.year, d.month, d.day, tzinfo=_tz()).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        dates = [(df, ">=", utc(d1)), (df, "<", utc(d2 + timedelta(days=1)))]
    domain = only + dates
    total = o.call(model, "search_count", [domain])
    if total > PULL_LIMIT:
        raise OdooError(f"الفترة فيها {total:,} سجل، وهذا كبير على اللوحة. اختر فترة أقصر.")
    ids = o.call(model, "search", [domain], {"order": "id"})
    env, names = _SCREEN[scope]["template"]
    names = [os.getenv(env, "").strip()] if os.getenv(env, "").strip() else [n.format(bank=bank) for n in names]
    paths, name, others = named_template(o, model, names)
    if paths:
        note = f"الأعمدة من قالب التصدير {name}."
    else:
        paths = list_fields(o, model)
        lead = o.fields(MODEL) if claim else {}
        paths += [f"{claim}/{k}" for k, f in lead.items() if f.get("type") in _SIMPLE and _CLAIM_EXTRA.search(f.get("string") or "")][:6]
        note = f"لم أجد قالب التصدير {names[0]}، فاستخدمت الأعمدة الظاهرة في الشاشة." + (" القوالب المتاحة: " + "، ".join(others) if others else "")
    must = [df] + _by_label(fg, _DEBITOR)[:1] + (["create_date", "create_uid"] if scope == "activity" else [])
    paths = list(dict.fromkeys(paths + [m for m in must if m in fg]))
    cols, got, gone = read_allowed(o, model, ids, paths, must, progress)
    if gone:
        note += " شلت أعمدة مفيش عليها صلاحية: " + "، ".join(gone) + "."
    return cols, [got[i] for i in ids if i in got], note

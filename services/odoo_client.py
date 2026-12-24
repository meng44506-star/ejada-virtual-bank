"""اتصال Odoo 17 بصلاحية قراءة فقط (XML-RPC).

- لا تُنفَّذ إلا عمليات القراءة المدرجة في ALLOWED_METHODS.
- لا تُطبع بيانات الدخول ولا مفتاح API في أي رسالة.
- تُكتشف الحقول والقوالب من Odoo نفسه، ولا يُفترض وجودها.
"""
import ast
import logging
import os
import xmlrpc.client

log = logging.getLogger("ejada.odoo")

MODEL = "crm.lead"  # شاشة Claims
BATCH = 1000
BANKS = {"RIB": "بنك الرياض", "SAB": "بنك ساب"}
ALLOWED_METHODS = {
    "search", "search_read", "search_count", "read", "fields_get",
    "export_data", "name_search", "read_group", "get_views",
}


class OdooError(Exception):
    pass


class _Timeout:
    @staticmethod
    def make(url, timeout):
        base = xmlrpc.client.SafeTransport if url.startswith("https") else xmlrpc.client.Transport

        class T(base):
            def make_connection(self, host):
                c = super().make_connection(host)
                c.timeout = timeout
                return c

        return T()


def _short(e):
    msg = getattr(e, "faultString", None) or str(e)
    return " ".join(msg.strip().splitlines()[-1:])[:200]


class Odoo:
    def __init__(self):
        self.url = os.getenv("ODOO_URL", "").strip().rstrip("/")
        self.db = os.getenv("ODOO_DB", "").strip()
        self.login = os.getenv("ODOO_LOGIN", "").strip()
        self.key = os.getenv("ODOO_API_KEY", "").strip()
        missing = [n for n, v in (("ODOO_URL", self.url), ("ODOO_LOGIN", self.login), ("ODOO_API_KEY", self.key)) if not v]
        if missing:
            raise OdooError("إعدادات Odoo ناقصة في Secrets: " + "، ".join(missing))
        self.companies = [int(x) for x in os.getenv("ODOO_COMPANY_IDS", "").replace(" ", "").split(",") if x.isdigit()]
        self.uid = None
        self.version = None
        self.allowed = {MODEL, "ir.exports", "ir.exports.line", "ir.actions.act_window", "ir.ui.menu", "ir.model"}
        self._fields = {}
        self._obj = None

    # ---------- الاتصال ----------
    def connect(self):
        if self.uid:
            return
        try:
            tr = lambda: _Timeout.make(self.url, 120)
            common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common", transport=tr(), allow_none=True)
            self.version = (common.version() or {}).get("server_version")
            if not self.db:
                dbs = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/db", transport=tr()).list()
                if len(dbs) != 1:
                    raise OdooError("حدد ODOO_DB في Secrets (تعذر اختيار قاعدة البيانات تلقائيًا).")
                self.db = dbs[0]
            uid = common.authenticate(self.db, self.login, self.key, {})
            if not uid:
                raise OdooError("فشل تسجيل الدخول إلى Odoo: راجع ODOO_DB واسم المستخدم ومفتاح API.")
            self.uid = uid
            self._obj = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object", transport=tr(), allow_none=True)
        except OdooError:
            raise
        except xmlrpc.client.Fault as e:
            raise OdooError("رفض Odoo الاتصال: " + _short(e))
        except (OSError, xmlrpc.client.ProtocolError) as e:
            raise OdooError("تعذر الوصول إلى Odoo (" + type(e).__name__ + ")")

    def call(self, model, method, args=None, kwargs=None):
        if method not in ALLOWED_METHODS:
            raise OdooError("عملية غير مسموحة (قراءة فقط).")
        if method != "fields_get" and model not in self.allowed:
            raise OdooError("نموذج غير مسموح: " + model)
        self.connect()
        kw = dict(kwargs or {})
        ctx = dict(kw.get("context") or {})
        if self.companies:
            ctx.setdefault("allowed_company_ids", self.companies)
        kw["context"] = ctx
        log.info("odoo call %s.%s", model, method)
        try:
            return self._obj.execute_kw(self.db, self.uid, self.key, model, method, args or [], kw)
        except xmlrpc.client.Fault as e:
            raise OdooError(f"خطأ من Odoo في {model}.{method}: " + _short(e))
        except (OSError, xmlrpc.client.ProtocolError) as e:
            raise OdooError("انقطع الاتصال بـ Odoo (" + type(e).__name__ + ")")

    # ---------- الاكتشاف ----------
    def fields(self, model):
        if model not in self._fields:
            self._fields[model] = self.call(
                model, "fields_get", [], {"attributes": ["string", "type", "relation", "selection"]}
            )
        return self._fields[model]

    def portfolio_field(self):
        fg = self.fields(MODEL)
        forced = os.getenv("ODOO_PORTFOLIO_FIELD", "").strip()
        if forced:
            if forced not in fg:
                raise OdooError(f"الحقل {forced} غير موجود في {MODEL}.")
            return forced, fg[forced]
        found = [(n, f) for n, f in fg.items() if (f.get("string") or "").strip().lower() == "portfolio type"]
        if len(found) == 1:
            return found[0]
        if not found:
            raise OdooError("لم أجد حقلًا اسمه Portfolio Type. حدد اسمه التقني في ODOO_PORTFOLIO_FIELD.")
        raise OdooError("وجدت أكثر من حقل باسم Portfolio Type: " + "، ".join(n for n, _ in found) + ". حدد واحدًا في ODOO_PORTFOLIO_FIELD.")

    def portfolio_domain(self, code, field=None):
        name, f = field or self.portfolio_field()
        t, up = f["type"], code.upper()
        if t == "selection":
            keys = [k for k, lab in f.get("selection") or [] if str(k).upper() == up or str(lab).upper() == up]
            if not keys:
                opts = "، ".join(str(lab) for _, lab in (f.get("selection") or [])[:15])
                raise OdooError(f"لا توجد قيمة {code} في Portfolio Type. المتاح: {opts}")
            return [(name, "in", keys)]
        if t in ("many2one", "many2many", "one2many"):
            rel = f["relation"]
            self.allowed.add(rel)
            res = self.call(rel, "name_search", [code], {"limit": 50})
            ids = [i for i, n in res if str(n).strip().upper() == up]
            if not ids:
                names = "، ".join(str(n) for _, n in res[:10]) or "لا شيء"
                raise OdooError(f"لا توجد قيمة اسمها {code} في Portfolio Type. أقرب النتائج: {names}")
            return [(name, "in", ids)]
        return [(name, "in", [code])]

    def action_domain(self):
        """فلتر شاشة Claims. يمكن تحديده يدويًا في ODOO_ACTION_DOMAIN إن لم تتوفر صلاحية قراءته."""
        manual = os.getenv("ODOO_ACTION_DOMAIN", "").strip()
        if manual:
            try:
                return list(ast.literal_eval(manual)), None
            except Exception:
                return [], "تعذر تفسير ODOO_ACTION_DOMAIN، لم يُطبَّق."
        aid = os.getenv("ODOO_ACTION_ID", "550").strip()
        if not aid.isdigit():
            return [], None
        try:
            r = self.call("ir.actions.act_window", "read", [[int(aid)], ["domain", "res_model"]])
        except OdooError:
            return [], "ملاحظة: مستخدم Odoo لا يملك صلاحية قراءة إعدادات شاشة Claims (قد يكون عليها فلتر مخفي). السحب تم بفلتر المحفظة فقط. قارن عدد السجلات مع Odoo، وإن اختلف أخبرني أو حدّد ODOO_ACTION_DOMAIN."
        if not r or r[0].get("res_model") != MODEL:
            return [], f"الإجراء {aid} ليس على {MODEL}، لم يُطبَّق فلتره."
        raw = r[0].get("domain") or "[]"
        try:
            d = ast.literal_eval(raw) if isinstance(raw, str) else list(raw)
            return list(d), None
        except Exception:
            return [], "تعذر تفسير فلتر شاشة Claims، لم يُطبَّق."

    def template_paths(self, template):
        ids = self.call("ir.exports", "search", [[("resource", "=", MODEL), ("name", "=", template)]])
        if not ids:
            rows = self.call("ir.exports", "search_read", [[("resource", "=", MODEL)]], {"fields": ["name"]})
            raise OdooError(f"لا يوجد قالب تصدير اسمه {template}. المتاح: " + "، ".join(r["name"] for r in rows))
        rec = self.call("ir.exports", "read", [ids[:1], ["export_fields"]])[0]
        lines = self.call("ir.exports.line", "read", [rec["export_fields"], ["name"]])
        lines.sort(key=lambda x: x["id"])
        paths = [l["name"] for l in lines]
        if not paths:
            raise OdooError(f"قالب {template} لا يحتوي حقولًا.")
        return paths

    def label(self, path):
        model, out = MODEL, []
        for p in path.split("/"):
            if p == "id":
                out.append("External ID")
                continue
            if p == ".id":
                out.append("Database ID")
                continue
            f = self.fields(model).get(p)
            if not f:
                out.append(p)
                break
            out.append(f.get("string") or p)
            model = f.get("relation") or model
        return " / ".join(out)

    # ---------- العمليات ----------
    def build_domain(self, bank):
        if bank not in BANKS:
            raise OdooError("بنك غير معروف: " + str(bank))
        ad, warn = self.action_domain()
        return ad + self.portfolio_domain(bank), warn

    def pull(self, bank, template=None, progress=None):
        """يكرر خطوات التصدير اليدوي: فلتر المحفظة ثم قالب التصدير. للقراءة فقط.

        progress (اختياري): دالة تستقبل (المسحوب، الإجمالي)."""
        import pandas as pd

        template = template or bank
        domain, warn = self.build_domain(bank)
        ids = self.call(MODEL, "search", [domain], {"order": "id"})
        paths = self.template_paths(template)
        rows = []
        for i in range(0, len(ids), BATCH):
            res = self.call(MODEL, "export_data", [ids[i:i + BATCH], paths])
            rows.extend(res.get("datas", []))
            if progress:
                progress(len(rows), len(ids))
        cols = [self.label(p) for p in paths]
        seen, uniq = {}, []
        for c in cols:  # أسماء أعمدة فريدة
            seen[c] = seen.get(c, 0) + 1
            uniq.append(c if seen[c] == 1 else f"{c} ({seen[c]})")
        df = pd.DataFrame(rows, columns=uniq)
        return df, {"records": len(ids), "template": template, "warning": warn, "fields": len(paths)}

    def diagnose(self):
        lines = []
        self.connect()
        lines.append(f"الاتصال ناجح. إصدار Odoo: {self.version} | قاعدة البيانات: {self.db}")
        try:
            name, f = self.portfolio_field()
            lines.append(f"حقل Portfolio Type: {name} (النوع: {f['type']})")
            for b in BANKS:
                d, _ = self.build_domain(b)
                lines.append(f"{BANKS[b]} ({b}): {self.call(MODEL, 'search_count', [d])} سجل نشط")
                try:
                    allc = self.call(MODEL, "search_count", [d], {"context": {"active_test": False}})
                    lines.append(f"   مع المؤرشف: {allc}")
                    if "type" in self.fields(MODEL):
                        g = self.call(MODEL, "read_group", [d, ["type"], ["type"]], {"lazy": False})
                        lines.append("   حسب النوع: " + "، ".join(f"{x.get('type')}={x.get('__count', x.get('type_count'))}" for x in g))
                except OdooError:
                    pass
        except OdooError as e:
            lines.append("تنبيه: " + str(e))
        for b in BANKS:
            try:
                lines.append(f"قالب {b}: {len(self.template_paths(b))} حقل")
            except OdooError as e:
                lines.append("تنبيه: " + str(e))
        _, warn = self.action_domain()
        if warn:
            lines.append("تنبيه: " + warn)
        return lines

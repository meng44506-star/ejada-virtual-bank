"""بيانات تبويب Visual: سحب من Odoo في الخلفية، ثم ضغطها وتمريرها لصفحة اللوحات. لا يُحفظ شيء على القرص."""
import base64
import gzip
import json
import threading
import time
from datetime import datetime

from services import odoo_screens as S
from services.odoo_client import BANKS, Odoo, OdooError

KEEP_SECONDS = 6 * 3600   # بعدها يُعاد السحب بدل النسخة المحفوظة
MAX_KEPT = 4              # عدد السحوبات المحفوظة في الذاكرة
KINDS = {"pf": "portfolio", "pay": "payments", "act": "activity"}
_jobs = {}
_lock = threading.Lock()


def pack(columns, rows):
    """يحذف الأعمدة الفارغة تمامًا ثم يضغط الجدول."""
    def ok(v):
        return v is not None and v is not False and v == v and v != ""
    keep = [j for j in range(len(columns)) if any(ok(r[j]) for r in rows)]
    data = {"columns": [str(columns[j]) for j in keep], "rows": [[r[j] if ok(r[j]) else "" for j in keep] for r in rows]}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    return base64.b64encode(gzip.compress(raw, 6)).decode("ascii")


def add_success(cols, rows):
    """يضيف عمود «المكالمات الناجحة» لبيانات النشاط بنفس نموذج التقرير."""
    import pandas as pd
    from services import activity
    df = pd.DataFrame(rows, columns=cols)
    c = activity.columns(df)
    if c["notes"] is None or c["ok"] is not None:
        return cols, rows
    ok = [int(p >= 0.5) for p in activity.label_rows(df, c)]
    return cols + [activity.COL_OK], [list(r) + [y] for r, y in zip(rows, ok)]


def _work(job, kind, bank, d1, d2):
    def prog(n, total):
        job["done"], job["total"] = n, total

    try:
        if kind == "pf":
            df, meta = Odoo().pull(bank, progress=prog)
            cols, rows, note = list(df.columns), df.values.tolist(), meta.get("warning") or ""
            when = ""
        else:
            cols, rows, note = S.pull_screen(KINDS[kind], bank, d1, d2, prog)
            when = f" من {d1} إلى {d2}"
            if kind == "act":
                cols, rows = add_success(cols, rows)
        if not rows:
            raise OdooError("لا توجد بيانات بهذه الشروط.")
        job["payload"] = {
            "id": job["id"], "kind": kind, "rows": len(rows), "note": note, "b64": pack(cols, rows),
            "name": f"{S.SCOPES[KINDS[kind]]['title']} {BANKS[bank]}{when} (Odoo {datetime.now(S._tz()):%Y-%m-%d %H:%M})",
        }
        job["state"] = "done"
    except OdooError as e:
        job.update(state="error", error=str(e))
    except Exception as e:  # لا نعرض نص الخطأ حتى لا تظهر بيانات اتصال
        job.update(state="error", error="خطأ غير متوقع أثناء السحب: " + type(e).__name__)
    job["t"] = time.time()


def start(kind, bank, d1=None, d2=None, refresh=False):
    """يبدأ السحب أو يعيد استخدام سحب حديث بنفس الشروط. يعيد مفتاح المهمة."""
    if kind not in KINDS or bank not in BANKS:
        raise OdooError("اختيار غير صحيح.")
    if kind != "pf" and (not d1 or not d2 or d1 > d2):
        raise OdooError("حدد فترة صحيحة (من / إلى).")
    key = (kind, bank) if kind == "pf" else (kind, bank, str(d1), str(d2))
    with _lock:
        cur = _jobs.get(key)
        if cur and (cur["state"] == "run" or (cur["state"] == "done" and not refresh and time.time() - cur["t"] < KEEP_SECONDS)):
            return key
        job = {"id": f"{time.time():.3f}", "state": "run", "done": 0, "total": 0, "error": "", "payload": None, "t": time.time()}
        _jobs[key] = job
        done = sorted((k for k, j in _jobs.items() if j["state"] != "run"), key=lambda k: _jobs[k]["t"])
        for k in done[:max(0, len(_jobs) - MAX_KEPT)]:
            _jobs.pop(k)
    threading.Thread(target=_work, args=(job, kind, bank, d1, d2), daemon=True, name="ejada-visual").start()
    return key


def status(key):
    return _jobs.get(key)

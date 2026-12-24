"""EJADA - ربط الموظفين بتليجرام (نسخة اختبار).

يستقبل أوامرك ويسجلها كمهام في SQLite ويرد باستلامها فقط.
لا ينفذ تقارير ولا يتصل بـ Odoo أو Excel بعد، ولا يدّعي إنجاز أي مهمة.
"""
import asyncio
import concurrent.futures
import io
import os
import re
import sqlite3
import threading
import time
import hashlib
import uuid
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from services import board, mailer, odoo_screens as S, reports as R, store
from services.odoo_client import BANKS, Odoo, OdooError

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasks.db")

EMPLOYEES = {
    "sarah": {"name": "السكرتيرة", "token_env": "TOKEN_SARAH", "calls": ("السكرتيره", "سكرتيرة", "سارة", "ساره")},
    "omar": {"name": "مسؤول Odoo", "token_env": "TOKEN_OMAR", "calls": ("مسئول Odoo", "مسؤول أودو", "مسؤول اودو", "مسئول أودو", "مسئول اودو", "عمر")},
    "saif": {"name": "Designer", "token_env": "TOKEN_SAIF", "calls": ("ديزاينر", "سيف")},
    "abkarino": {"name": "عبكرينو", "token_env": "TOKEN_ABKARINO"},
}



def call_len(text, emp):
    """طول اسم الموظف في أول الرسالة، أو 0. الأسماء القديمة تظل تعمل."""
    t = text.lower()
    for n in (emp["name"], *emp.get("calls", ())):
        for x in ("@" + n.lower(), n.lower()):
            if t.startswith(x) and not t[len(x):len(x) + 1].isalnum():
                return len(x)
    return 0


LOOP = None   # حلقة أحداث البوتات (لتنفيذ أوامر الواجهة)
APPS = {}     # employee key -> telegram Application
STATUS = {"started": False, "running": [], "skipped": [], "failed": [], "error": None}
_lock = threading.Lock()


def owner_id():
    v = os.getenv("OWNER_ID", "").strip()
    return int(v) if v.isdigit() else None


def init_db():
    with sqlite3.connect(DB) as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " employee TEXT, text TEXT, status TEXT, chat_id INTEGER, created REAL, result TEXT)"
        )
        try:
            c.execute("ALTER TABLE tasks ADD COLUMN result TEXT")
        except sqlite3.OperationalError:
            pass


def save_task(employee, text, chat_id):
    with sqlite3.connect(DB) as c:
        cur = c.execute(
            "INSERT INTO tasks (employee, text, status, chat_id, created) VALUES (?,?,?,?,?)",
            (employee, text, "pending", chat_id, time.time()),
        )
        return cur.lastrowid


def count_tasks():
    try:
        with sqlite3.connect(DB) as c:
            return c.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    except Exception:
        return 0


def finish_task(task_id, status, result):
    with sqlite3.connect(DB) as c:
        c.execute("UPDATE tasks SET status=?, result=? WHERE id=?", (status, result[:3000], task_id))


def analyze(data, filename):
    """فحص ملف Excel/CSV وإرجاع تقرير نصي. لا يخزن الملف ولا بياناته."""
    import io

    import pandas as pd

    name = (filename or "").lower()
    sheets = {}
    if name.endswith(".csv"):
        for enc in ("utf-8-sig", "cp1256", "utf-8"):
            try:
                sheets["CSV"] = pd.read_csv(io.BytesIO(data), encoding=enc, dtype=object)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("تعذر قراءة ترميز ملف CSV.")
    elif name.endswith((".xlsx", ".xlsm", ".xls")):
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, dtype=object)
    else:
        raise ValueError("صيغة غير مدعومة. أرسل ملف XLSX أو XLS أو CSV.")
    if not sheets:
        raise ValueError("الملف لا يحتوي على أوراق.")
    return profile(sheets)


def profile(sheets):
    import pandas as pd

    out = [f"تم فتح البيانات. عدد الأوراق: {len(sheets)}"]
    for sname, df in list(sheets.items())[:15]:
        rows, cols = df.shape
        lines = [f"\nورقة: {sname}\nالصفوف: {rows} | الأعمدة: {cols}"]
        if rows == 0 or cols == 0:
            lines.append("الورقة فارغة.")
            out.append("\n".join(lines))
            continue
        try:
            dup = int(df.duplicated().sum())
        except Exception:
            dup = -1
        lines.append("الصفوف المكررة بالكامل: " + (str(dup) if dup >= 0 else "تعذر الحساب"))
        for i, col in enumerate(df.columns[:40], 1):
            s_ = df[col]
            blank = s_.isna() | (s_.astype(str).str.strip() == "")
            miss = int(blank.sum())
            vals = s_[~blank]
            if len(vals) == 0:
                kind = "فارغ"
            else:
                sample = vals.head(1000)
                if all(hasattr(v, "year") and hasattr(v, "month") for v in sample):
                    kind = "تاريخ"
                elif pd.to_numeric(sample, errors="coerce").notna().mean() >= 0.95:
                    kind = "رقم"
                else:
                    kind = "نص"
            uniq = int(vals.astype(str).nunique()) if len(vals) else 0
            lines.append(f"{i}) {str(col)[:40]} | {kind} | فارغ: {miss} ({miss * 100 // rows}%) | قيم مميزة: {uniq}")
        if cols > 40:
            lines.append(f"... و{cols - 40} أعمدة أخرى لم تُعرض.")
        out.append("\n".join(lines))
    out.append("\nملاحظة: التكرار هنا للصفوف الكاملة فقط. تكرار رقم الحساب قد يكون طبيعيًا لعميل لديه أكثر من دين.")
    text = "\n".join(out)
    return [text[i:i + 3800] for i in range(0, len(text), 3800)]


def make_file_handler(key, emp):
    async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = update.effective_message
        user = update.effective_user
        oid = owner_id()
        if not msg or not msg.document or not user or oid is None or user.id != oid:
            return
        aw = awaiting_file.get(update.effective_chat.id)
        caption = (msg.caption or "").strip()
        uname = context.bot.username or ""
        private = update.effective_chat.type == "private"
        mentioned = bool(uname) and ("@" + uname.lower()) in caption.lower()
        named = call_len(caption, emp) > 0
        replied = bool(
            msg.reply_to_message
            and msg.reply_to_message.from_user
            and msg.reply_to_message.from_user.id == context.bot.id
        )
        if not (aw or private or mentioned or named or replied):
            return
        store.remember_chat(key, update.effective_chat.id)
        doc = msg.document
        if doc.file_size and doc.file_size > 15 * 1024 * 1024:
            await msg.reply_text(f"{emp['name']}: الملف أكبر من 15 ميجابايت.")
            return
        if aw:
            st = pending.get(aw["pid"])
            if st and st.get("kind"):
                try:
                    f = await doc.get_file()
                    data = bytes(await f.download_as_bytearray())
                except Exception as e:
                    await msg.reply_text(f"{emp['name']}: تعذر تنزيل الملف ({type(e).__name__}).")
                    return
                aw["files"].append((doc.file_name or "file", data))
                if st["kind"] == "wasted":
                    await msg.reply_text(f"مسؤول Odoo: استلمت الملف رقم {len(aw['files'])}. ابعت باقي الملفات أو اضغط تشغيل.",
                                         reply_markup=run_kb(aw["pid"]))
                    return
                awaiting_file.pop(update.effective_chat.id, None)
                pending.pop(aw["pid"], None)
                await run_kind(msg, st, files=aw["files"])
                return
            awaiting_file.pop(update.effective_chat.id, None)
        task_id = save_task(key, f"فحص ملف: {doc.file_name}", update.effective_chat.id)
        await msg.reply_text(f"{emp['name']}: استلمت الملف (مهمة رقم {task_id}). جارٍ الفحص...")
        try:
            f = await doc.get_file()
            data = bytes(await f.download_as_bytearray())
            parts = await asyncio.to_thread(analyze, data, doc.file_name or "")
        except ValueError as e:
            finish_task(task_id, "failed", str(e))
            await msg.reply_text(f"{emp['name']}: {e}")
            return
        except Exception as e:
            finish_task(task_id, "failed", type(e).__name__)
            await msg.reply_text(f"{emp['name']}: تعذر قراءة الملف ({type(e).__name__}).")
            return
        finish_task(task_id, "completed", parts[0])
        for part in parts:
            await msg.reply_text(part)
        await msg.reply_text(
            f"{emp['name']}: انتهى الفحص. الخطوة التالية: حدّد لي نوع التقرير والأعمدة المطلوبة وطريقة الحساب."
        )

    return handle


pending = {}
AR = "\u0621-\u064A"


def detect_bank(t):
    low = t.lower()
    rib = "الرياض" in t or re.search(r"\brib\b", low)
    sab = re.search(rf"(?<![{AR}])ساب(?![{AR}])", t) or re.search(r"\bsab\b", low)
    if rib and not sab:
        return "RIB"
    if sab and not rib:
        return "SAB"
    return None


def clean_name(t):
    t = re.sub(rf"(?<![{AR}])ساب(?![{AR}])|الرياض|\brib\b|\bsab\b|لبنك|بنك", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" :،-")
    return t or "تقرير"


def bank_kb(pid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("بنك الرياض", callback_data=f"b|RIB|{pid}"),
        InlineKeyboardButton("بنك ساب", callback_data=f"b|SAB|{pid}"),
    ]])


def source_kb(pid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📎 رفع شيت", callback_data=f"s|xlsx|{pid}"),
        InlineKeyboardButton("🔗 Odoo", callback_data=f"s|odoo|{pid}"),
    ]])


TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Riyadh"))
awaiting_date = {}  # chat_id -> pid
awaiting_file = {}  # chat_id -> {"pid", "files"}
awaiting_id = {}    # chat_id -> شاشات البحث المطلوبة (قائمة قد تكون فارغة)


def today():
    return datetime.now(TZ).date()


def detect_report(t):
    n = _an(t)
    if "مجمع" in n:
        return "pack"
    if "تدوير" in n:
        return "rotation"
    if "مساواه" in n:
        return "balance"
    if "تعميم" in n or "معممه" in n:
        return "partial"
    if re.search(r"اختلاف\s+(ال)?حال", n):
        return "conflict"
    if re.search(r"تغطيه\s+(ال)?عملا|عملا\S*\s+(ال)?(غير|مش)\s*(ال)?(مغط|متغط)", n):
        return "coverage"
    if "الوعود" in t or "وعود" in t:
        return "promises"
    if "المهدر" in t:
        return "wasted"
    if re.search(r"[اإ]همال", t):
        return "neglect"
    if re.search(r"نشاط", t) and "تقرير" in t:
        return "activity"
    return None


def find_period(t):
    """فترة بالساعة مثل «من 8 ل 12» أو «من 12:00 إلى 4». يعيد (بداية، نهاية) أو (None, None)."""
    m = re.search(r"من\s*(?:الساع[ةه]\s*)?(\d{1,2})(?::(\d{2}))?\s*(?:ل|لـ|الى|إلى|لحد|حتى)\s*(?:الساع[ةه]\s*)?(\d{1,2})(?::(\d{2}))?(?![\d/:-])", t)
    if not m:
        return None, None
    h1, m1, h2, m2 = int(m[1]), int(m[2] or 0), int(m[3]), int(m[4] or 0)
    if h2 < h1 and h2 + 12 < 24:
        h2 += 12
    try:
        return dtime(h1, m1), dtime(h2, m2)
    except ValueError:
        return None, None


def find_date(t):
    m = re.search(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}", t)
    return R.to_date(m.group(0)) if m else None


def date_kb(pid, d):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(f"📅 اليوم ({d})", callback_data=f"d|today|{pid}"),
        InlineKeyboardButton("✏️ تاريخ آخر", callback_data=f"d|other|{pid}"),
    ]])


def run_kb(pid):
    return InlineKeyboardMarkup([[InlineKeyboardButton("▶️ تشغيل التقرير", callback_data=f"r|go|{pid}")]])


def split_text(t, n=3800):
    return [t[i:i + n] for i in range(0, len(t), n)] or [""]


async def start_excel(send, pid):
    st = pending[pid]
    awaiting_file[st["chat"]] = {"pid": pid, "files": []}
    if st.get("kind") == "wasted":
        await send("مسؤول Odoo: ابعتلي ملف (أو ملفات) المكالمات، وبعد آخر ملف اضغط «تشغيل التقرير».", run_kb(pid))
    else:
        await send("مسؤول Odoo: تمام. ابعتلي ملف Excel أو CSV الآن.")


async def ask_next(send, pid):
    st = pending[pid]
    kind = st.get("kind")
    spec = R.SPEC[kind] if kind else None
    title = spec["title"] if spec else st["name"]
    if (not spec or spec["bank"]) and not st.get("bank"):
        await send(f"مسؤول Odoo: تقرير «{title}». لأي بنك؟", bank_kb(pid))
        return
    if spec and spec["date"] and not st.get("date"):
        await send(f"مسؤول Odoo: تقرير «{title}» ل{BANKS[st['bank']]}. تاريخ التقرير؟", date_kb(pid, today()))
        return
    if kind == "wasted":
        await start_excel(send, pid)
        return
    when = f" بتاريخ {st['date']}" if st.get("date") else ""
    await send(f"مسؤول Odoo: تقرير «{title}» ل{BANKS[st['bank']]}{when}. من أين أسحب البيانات؟", source_kb(pid))


# ---------- البحث عن عميل برقم الهوية ----------
def detect_scopes(t):
    n = _an(t.lower())
    if re.search(r"كل (بيانات|البيانات|شي|حاج|الشاشات)|(?<!\w)الكل(?!\w)", n):
        return list(S.SCOPES)
    out = []
    if "محفظ" in n or "portfolio" in n:
        out.append("portfolio")
    if "سداد" in n or "payment" in n:
        out.append("payments")
    if "نشاط" in n or "followup" in n or "follow up" in n:
        out.append("activity")
    return out


def is_search(t):
    """أمر بحث عن عميل: كلمة بحث أو هوية، أو رسالة فيها رقم هوية فقط."""
    if re.fullmatch(r"\s*[\d٠-٩]{8,20}\s*", t):
        return True
    n = _an(t)
    if "تقرير" in n or "ايميل" in n:
        return False
    if S.clean_id(t) and re.search(r"عميل|بيانات", n):
        return True
    return bool(re.search(r"(?<!\w)(ا?بحث|ابحثلي|دور|الهويه|هويه|هويته)(?!\w)", n))


def scope_kb(pid):
    b = lambda s: InlineKeyboardButton(f"{S.SCOPES[s]['icon']} {S.SCOPES[s]['title']}", callback_data=f"q|{s}|{pid}")
    return InlineKeyboardMarkup([[b("portfolio"), b("payments"), b("activity")],
                                 [InlineKeyboardButton("🔎 الكل", callback_data=f"q|all|{pid}")]])


async def start_search(msg, chat, idn, scopes):
    if scopes:
        await run_search(msg, chat, idn, scopes)
        return
    pid = uuid.uuid4().hex[:8]
    pending[pid] = {"search": idn, "chat": chat}
    while len(pending) > 100:
        pending.pop(next(iter(pending)))
    await msg.reply_text(f"مسؤول Odoo: أبحث عن العميل {idn} في أي شاشة؟", reply_markup=scope_kb(pid))


async def run_search(msg, chat, idn, scopes):
    names = "، ".join(S.SCOPES[s]["title"] for s in scopes)
    task_id = save_task("omar", f"بحث عن عميل (هوية تنتهي بـ {idn[-4:]}) في: {names}", chat)
    await msg.reply_text(f"مسؤول Odoo: جارٍ البحث في {names}...")
    try:
        found = await asyncio.to_thread(S.lookup, idn, scopes)
        text = S.to_text(found)
        xlsx = await asyncio.to_thread(lambda: R.to_xlsx(S.to_frames(found))) if any(r["count"] > 5 for r in found["results"]) else None
    except OdooError as e:
        finish_task(task_id, "failed", str(e))
        await msg.reply_text(f"مسؤول Odoo: تعذر البحث. {e}")
        return
    except Exception as e:
        finish_task(task_id, "failed", type(e).__name__)
        await msg.reply_text(f"مسؤول Odoo: خطأ غير متوقع أثناء البحث ({type(e).__name__}).")
        return
    failed = all(r["error"] for r in found["results"])
    finish_task(task_id, "failed" if failed else "completed", "، ".join(f"{r['title']}: {r['count']}" for r in found["results"]))
    for part in split_text(text):
        await msg.reply_text(part)
    if xlsx:
        await msg.reply_document(document=io.BytesIO(xlsx), filename=f"customer_{idn}.xlsx")


async def omar_flow(msg, task, update):
    """يعالج أوامر مسؤول Odoo الخاصة. يعيد True إذا تم التعامل مع الرسالة."""
    chat = update.effective_chat.id
    send = lambda t, rm=None: msg.reply_text(t, reply_markup=rm)
    if chat in awaiting_date:
        d = find_date(task)
        if d:
            pid = awaiting_date.pop(chat)
            if pid in pending:
                pending[pid]["date"] = d
                await ask_next(send, pid)
                return True
    low = task.lower()
    if ("اختبر" in task or "فحص" in task) and ("odoo" in low or "اودو" in task or "أودو" in task):
        await msg.reply_text("مسؤول Odoo: جارٍ اختبار الاتصال بـ Odoo...")
        try:
            lines = await asyncio.to_thread(lambda: Odoo().diagnose())
            await msg.reply_text("مسؤول Odoo:\n" + "\n".join(lines))
        except OdooError as e:
            await msg.reply_text(f"مسؤول Odoo: {e}")
        except Exception as e:
            await msg.reply_text(f"مسؤول Odoo: خطأ غير متوقع ({type(e).__name__}).")
        return True
    if chat in awaiting_id:
        scopes = awaiting_id.pop(chat)
        idn = S.clean_id(task)
        if idn:
            await start_search(msg, chat, idn, scopes or detect_scopes(task))
            return True
    if is_search(task):
        idn, scopes = S.clean_id(task), detect_scopes(task)
        if idn:
            await start_search(msg, chat, idn, scopes)
        else:
            awaiting_id[chat] = scopes
            await msg.reply_text("مسؤول Odoo: اكتب رقم هوية العميل (في الجروب ابدأ بكلمة «مسؤول Odoo»). مثال: مسؤول Odoo ابحث في السدادات عن 1012345678")
        return True
    kind = detect_report(task)
    if kind == "pack":
        await msg.reply_text("مسؤول Odoo: «مجمع التقارير» بتختار تقاريره بنفسك، فشغّله من التطبيق: صفحة التقارير.")
        return True
    if kind in R.REBALANCE:
        await msg.reply_text(f"مسؤول Odoo: تقرير «{R.SPEC[kind]['title']}» محتاج اختيارات منك (المحصلين" + (" وعملاء الاحتفاظ" if kind == "rotation" else " ومين سدد") + ")، فشغّله من التطبيق: صفحة التقارير.")
        return True
    if "تقرير" in task or kind:
        pid = uuid.uuid4().hex[:8]
        pending[pid] = {
            "kind": kind, "name": clean_name(task), "bank": detect_bank(task) if not kind or R.SPEC[kind]["bank"] else None,
            "date": find_date(task) if kind and (R.SPEC[kind]["date"] or kind == "activity") else None, "chat": chat,
            "period": find_period(task) if kind == "activity" else (None, None),
        }
        while len(pending) > 100:
            pending.pop(next(iter(pending)))
        await ask_next(send, pid)
        return True
    return False


async def run_kind(message, st, files=None, df=None):
    kind = st["kind"]
    title = R.SPEC[kind]["title"]
    task_id = save_task("omar", f"تقرير {title} {st.get('bank') or ''} {st.get('date') or ''}".strip(), st["chat"])
    try:
        res = await asyncio.to_thread(
            lambda: R.run_report(kind, files=files, df=df, bank=st.get("bank"), rdate=st.get("date"),
                                 t1=(st.get("period") or (None, None))[0], t2=(st.get("period") or (None, None))[1])
        )
    except R.ReportError as e:
        finish_task(task_id, "failed", str(e))
        await message.reply_text("مسؤول Odoo: تعذر إنشاء التقرير.\n" + str(e))
        return
    except Exception as e:
        finish_task(task_id, "failed", type(e).__name__)
        await message.reply_text(f"مسؤول Odoo: خطأ غير متوقع أثناء إنشاء التقرير ({type(e).__name__}).")
        return
    await asyncio.to_thread(store.save_report, res, kind)
    finish_task(task_id, "completed", res["text"])
    for part in split_text("مسؤول Odoo:\n" + res["text"]):
        await message.reply_text(part)
    await message.reply_document(document=io.BytesIO(res["xlsx"]), filename=res["filename"])
    await message.reply_text("مسؤول Odoo: التقرير جاهز. تقدر تحمّله أيضًا من التطبيق، أو تطلب من السكرتيرة تبعته بالبريد.")


async def run_from_odoo(message, st):
    try:
        df, meta = await asyncio.to_thread(lambda: board.fetch(st.get("kind"), st["bank"], st.get("date")))
    except OdooError as e:
        await message.reply_text(f"مسؤول Odoo: تعذر السحب من Odoo. {e}")
        return
    except Exception as e:
        await message.reply_text(f"مسؤول Odoo: خطأ غير متوقع أثناء السحب ({type(e).__name__}).")
        return
    note = f"\n{meta['warning']}" if meta["warning"] else ""
    await message.reply_text(f"مسؤول Odoo: تم سحب {meta['records']} سجل (قالب {meta['template']}). جارٍ إنشاء التقرير...{note}")
    await run_kind(message, st, df=df)


async def pull_and_report(message, st):
    bank = st["bank"]
    task_id = save_task("omar", f"سحب محفظة {bank} من Odoo ({st['name']})", st["chat"])
    try:
        df, meta = await asyncio.to_thread(lambda: Odoo().pull(bank))
        head = (
            f"مسؤول Odoo: تم سحب {meta['records']} سجل ل{BANKS[bank]} "
            f"بقالب {meta['template']} ({meta['fields']} حقل)."
        )
        if meta["warning"]:
            head += "\nتنبيه: " + meta["warning"]
        parts = await asyncio.to_thread(profile, {f"{BANKS[bank]} / قالب {meta['template']}": df})
        finish_task(task_id, "completed", head)
        await message.reply_text(head)
        for part in parts:
            await message.reply_text(part)
        if os.getenv("ALLOW_FILE_TO_TELEGRAM") == "1":
            buf = io.BytesIO()
            await asyncio.to_thread(lambda: df.to_excel(buf, index=False))
            if buf.getbuffer().nbytes <= 45 * 1024 * 1024:
                buf.seek(0)
                await message.reply_document(document=buf, filename=f"{bank}_portfolio.xlsx")
            else:
                await message.reply_text("مسؤول Odoo: الملف أكبر من حد تليجرام ولم يُرسل.")
        else:
            await message.reply_text("مسؤول Odoo: لم أرسل ملف البيانات عبر تليجرام حفاظًا على سرية المحفظة.")
        await message.reply_text("مسؤول Odoo: انتهى السحب. الخطوة التالية: حدّد لي تعريف التقرير (المؤشرات والحسابات) لأحفظه وأشغّله بضغطة.")
    except OdooError as e:
        finish_task(task_id, "failed", str(e))
        await message.reply_text(f"مسؤول Odoo: تعذر السحب. {e}")
    except Exception as e:
        finish_task(task_id, "failed", type(e).__name__)
        await message.reply_text(f"مسؤول Odoo: خطأ غير متوقع أثناء السحب ({type(e).__name__}).")


async def omar_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q:
        return
    await q.answer()
    if not q.from_user or q.from_user.id != owner_id():
        return
    try:
        action, val, pid = (q.data or "").split("|")
    except ValueError:
        return
    st = pending.get(pid)
    if not st:
        await q.edit_message_text("مسؤول Odoo: انتهت صلاحية الطلب، اكتبه من جديد.")
        return

    async def send(t, rm=None):
        try:
            await q.edit_message_text(t, reply_markup=rm)
        except Exception:
            await q.message.reply_text(t, reply_markup=rm)

    if action == "q":
        if st.get("search") and (val == "all" or val in S.SCOPES):
            pending.pop(pid, None)
            await run_search(q.message, st["chat"], st["search"], list(S.SCOPES) if val == "all" else [val])
    elif action == "b" and val in BANKS:
        st["bank"] = val
        await ask_next(send, pid)
    elif action == "d":
        if val == "today":
            st["date"] = today()
            await ask_next(send, pid)
        else:
            awaiting_date[st["chat"]] = pid
            await send("مسؤول Odoo: اكتب التاريخ بصيغة yyyy-mm-dd أو dd/mm/yyyy (في الجروب ابدأ بكلمة «مسؤول Odoo»).")
    elif action == "s" and st.get("bank"):
        if val == "xlsx":
            await start_excel(send, pid)
        elif val == "odoo":
            pending.pop(pid, None)
            await send(f"مسؤول Odoo: جارٍ سحب محفظة {BANKS[st['bank']]} من Odoo، قد يستغرق عدة دقائق...")
            if st.get("kind"):
                await run_from_odoo(q.message, st)
            else:
                await pull_and_report(q.message, st)
    elif action == "r":
        aw = awaiting_file.get(st["chat"])
        if not aw or not aw["files"]:
            await q.message.reply_text("مسؤول Odoo: لم يصلني أي ملف بعد.")
            return
        awaiting_file.pop(st["chat"], None)
        pending.pop(pid, None)
        await run_kind(q.message, st, files=aw["files"])


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
pending_mail = {}


def parse_time(t):
    m = re.search(r"(\d{1,2}):(\d{2})", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"الساع[ةه]\s*(\d{1,2})", t)
        if not m:
            return None
        h, mi = int(m.group(1)), 0
    tok = re.escape(m.group(0))
    pm = "مساء" in t or re.search(r"\bpm\b", t.lower()) or re.search(rf"{tok}\s*م(?![{AR}])", t)
    am = "صباح" in t or re.search(r"\bam\b", t.lower()) or re.search(rf"{tok}\s*ص(?![{AR}])", t)
    if pm and h < 12:
        h += 12
    if am and h == 12:
        h = 0
    return (h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def parse_mail_cmd(task):
    emails = EMAIL.findall(task)
    if not (("ابعت" in task or "ارسل" in task or "أرسل" in task) and emails):
        return None, None
    kind = detect_report(task)
    if not kind:
        return None, "السكرتيرة: أي تقرير أرسله؟ (الوعود القائمة، الإهمال، النشاط، تغطية العملاء، اختلاف الحالات، أو عدم تعميم الحالات). وللرسالة العادية اكتب: ابعتي ايميل إلى a@x.com الموضوع: ... النص: ..."
    if kind == "wasted":
        return None, "السكرتيرة: تقرير الوقت المهدر يحتاج ملفات مكالمات ولا يُسحب من Odoo تلقائيًا بعد، فلا أستطيع جدولته."
    if kind in (*R.REBALANCE, "pack"):
        return None, f"السكرتيرة: تقرير «{R.SPEC[kind]['title']}» محتاج اختيارات منك، فبيتشغل من التطبيق ومش بيتجدول."
    bank = detect_bank(task)
    if not bank:
        return None, "السكرتيرة: لأي بنك؟ اذكر بنك الرياض أو بنك ساب في الأمر."
    m = re.search(r"(?i)\bcc\b|نسخة|نسخه", task)
    to = EMAIL.findall(task[:m.start()]) if m else emails
    cc = EMAIL.findall(task[m.start():]) if m else []
    if not to:
        return None, "السكرتيرة: حدد المستلم (To) قبل كلمة نسخة."
    now_words = any(w in task for w in ("الآن", "الان", "دلوقتي", "فورا", "فوراً"))
    tm = None if now_words else parse_time(task)
    if not now_words and tm is None:
        return None, "السكرتيرة: متى أرسله؟ اكتب الساعة (مثل 10:00) أو «الآن»."
    daily = any(w in task for w in ("كل يوم", "يوميا", "يومياً", "يوميًا"))
    return {"kind": kind, "bank": bank, "to": to, "cc": cc, "now": now_words, "time": tm, "daily": daily}, None


def next_run_ts(h, mi):
    n = datetime.now(TZ)
    t = n.replace(hour=h, minute=mi, second=0, microsecond=0)
    if t <= n:
        t += timedelta(days=1)
    return t.timestamp(), t


def execute_job(job):
    rdate = today()
    df, _ = board.fetch(job["kind"], job["bank"], rdate)
    res = R.run_report(job["kind"], df=df, bank=job["bank"], rdate=rdate)
    body = (
        f"السلام عليكم،\n\nمرفق تقرير «{res['title']}» ل{BANKS[job['bank']]} بتاريخ {rdate}.\n"
        f"عدد الصفوف في التقرير: {res['rows']}.\n\nمع التحية،\nالسكرتيرة"
    )
    mailer.send_mail(job["to"], job["cc"], f"{res['title']} - {BANKS[job['bank']]} - {rdate}", body,
                     (res["filename"], res["xlsx"]))
    store.save_report(res, job["kind"])
    return res


async def run_job_notify(bot, job, late=False):
    title = R.SPEC[job["kind"]]["title"]
    try:
        res = await asyncio.to_thread(execute_job, job)
        status = f"تم الإرسال ({res['rows']} صف)"
        text = (f"✅ السكرتيرة: أرسلت تقرير «{title}» ل{BANKS[job['bank']]} إلى {', '.join(job['to'])}"
                f" ({res['rows']} صف).")
    except (OdooError, R.ReportError, mailer.MailError) as e:
        status = "فشل: " + str(e)[:200]
        text = f"❌ السكرتيرة: لم أستطع إرسال تقرير «{title}». {e}"
    except Exception as e:
        status = "فشل: " + type(e).__name__
        text = f"❌ السكرتيرة: خطأ غير متوقع أثناء إرسال التقرير ({type(e).__name__})."
    if late:
        text = "(تأخر التنفيذ عن موعده لأن التطبيق كان متوقفًا)\n" + text
    try:
        await bot.send_message(job["chat"], text[:3900])
    except Exception:
        pass
    return status


async def scheduler_loop(bot):
    while True:
        await asyncio.sleep(30)
        try:
            for job in store.due_schedules(time.time()):
                late = time.time() - job["next_run"] > 3600
                store.finish_schedule(job["id"], "جارٍ التنفيذ", time.time())
                status = await run_job_notify(bot, job, late)
                store.set_status(job["id"], status)
        except Exception:
            pass


def _an(t):
    return t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")


def parse_plain_mail(task):
    """رسالة بريد عادية: ابعتي ايميل إلى a@x.com [نسخة b@y.com] الموضوع: ... النص: ..."""
    emails = EMAIL.findall(task)
    n = _an(task)
    if not (emails and ("ابعت" in n or "ارسل" in n) and "الموضوع" in n):
        return None, None
    ms = re.search(r"الموضوع\s*[:：]\s*(.+?)(?=\s*(?:النص|المحتوي|المحتوى|الرسالة)\s*[:：]|$)", task, re.S)
    mb = re.search(r"(?:النص|المحتوى|المحتوي|الرسالة)\s*[:：]\s*(.+)$", task, re.S)
    if not ms or not mb or not ms.group(1).strip() or not mb.group(1).strip():
        return None, "السكرتيرة: اكتب الرسالة بهذه الصيغة:\nابعتي ايميل إلى a@x.com الموضوع: ... النص: ..."
    head = task[:ms.start()]
    m = re.search(r"(?i)\bcc\b|نسخة|نسخه", head)
    to = EMAIL.findall(head[:m.start()]) if m else EMAIL.findall(head)
    cc = EMAIL.findall(head[m.start():]) if m else []
    if not to:
        return None, "السكرتيرة: حدد المستلم (To) قبل كلمة الموضوع."
    return {"type": "plain", "to": to, "cc": cc, "subject": ms.group(1).strip()[:200], "body": mb.group(1).strip()[:4000]}, None


def mail_status_flags():
    return store.kv_get("mail_watch", "1") == "1"


def _utc_iso(dtv=None):
    return (dtv or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_local(iso):
    try:
        d = datetime.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).astimezone(TZ)
        return d.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return iso


def mail_notice(m):
    who = f"{m['name']} <{m['addr']}>" if m["name"] and m["addr"] else (m["addr"] or m["name"] or "غير معروف")
    t = f"📧 السكرتيرة: وصلتك رسالة جديدة\nمن: {who}\nالموضوع: {m['subject'] or '(بدون موضوع)'}\nالوقت: {_fmt_local(m['received'])} ({TZ.key})"
    if os.getenv("MAIL_PREVIEW") == "1" and m.get("preview"):
        t += "\nمعاينة: " + m["preview"][:140].replace("\n", " ")
    return t


async def mail_watch_loop(bot):
    """يراقب الوارد كل دقيقة ويبلغك بكل رسالة جديدة. أول تشغيل يبدأ من الآن دون إغراقك بالقديم."""
    await asyncio.sleep(15)
    warned = False
    while True:
        await asyncio.sleep(60)
        try:
            if not mailer.configured() or not mail_status_flags():
                continue
            last = store.kv_get("mail_last")
            if not last:
                store.kv_set("mail_last", _utc_iso())
                continue
            msgs = await asyncio.to_thread(mailer.list_inbox_since, last)
            seen = set(filter(None, store.kv_get("mail_seen", "").split(",")))
            chat = store.get_chat("sarah") or owner_id()
            for m in msgs:
                h = hashlib.sha1(m["id"].encode()).hexdigest()[:12]
                if h in seen:
                    continue
                text = mail_notice(m)
                store.add_message("sarah", "emp", text)
                if chat:
                    await bot.send_message(chat, text[:3900])
                seen.add(h)
                if m["received"] > last:
                    last = m["received"]
            store.kv_set("mail_last", last)
            store.kv_set("mail_seen", ",".join(list(seen)[-60:]))
            warned = False
        except mailer.MailError as e:
            if not warned:
                warned = True
                chat = store.get_chat("sarah") or owner_id()
                try:
                    if chat:
                        await bot.send_message(chat, f"⚠️ السكرتيرة: تعذرت مراقبة الوارد. {e}")
                except Exception:
                    pass
        except Exception:
            pass


async def sarah_flow(msg, task, update):
    chat = update.effective_chat.id
    n = _an(task)
    if ("اختبر" in n or "فحص" in n) and any(w in n for w in ("ايميل", "بريد", "outlook", "اوتلوك")):
        await msg.reply_text("السكرتيرة: جارٍ اختبار الاتصال بـ Outlook...")
        try:
            lines = await asyncio.to_thread(mailer.check_access)
            lines.append("مراقبة الوارد: " + ("مفعّلة" if mail_status_flags() else "متوقفة"))
            await msg.reply_text("السكرتيرة:\n" + "\n".join(lines))
        except mailer.MailError as e:
            await msg.reply_text(f"السكرتيرة: {e}")
        return True
    if any(w in n for w in ("ايميل", "بريد", "الوارد")) and any(w in n for w in ("تنبيه", "نبهني", "راقب", "مراقبه")):
        if any(w in n for w in ("ايقاف", "وقف", "الغ", "اطفي")):
            store.kv_set("mail_watch", "0")
            await msg.reply_text("السكرتيرة: أوقفت تنبيهات الإيميل.")
        elif any(w in n for w in ("شغل", "فعل", "تشغيل", "تفعيل")):
            store.kv_set("mail_watch", "1")
            store.kv_set("mail_last", _utc_iso())
            await msg.reply_text("السكرتيرة: فعّلت تنبيهات الإيميل. سأبلغك بكل رسالة تصل من الآن.")
        else:
            await msg.reply_text("السكرتيرة: تنبيهات الإيميل " + ("مفعّلة" if mail_status_flags() else "متوقفة") + ". اكتب «السكرتيرة ايقاف تنبيه الايميل» أو «السكرتيرة تشغيل تنبيه الايميل».")
        return True
    plain, perr = parse_plain_mail(task)
    if perr:
        await msg.reply_text(perr)
        return True
    if plain:
        sid = uuid.uuid4().hex[:8]
        pending_mail[sid] = {**plain, "chat": chat}
        while len(pending_mail) > 50:
            pending_mail.pop(next(iter(pending_mail)))
        ccl = f"\nنسخة: {', '.join(plain['cc'])}" if plain["cc"] else ""
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ أرسل الآن", callback_data=f"m|ok|{sid}"),
                                    InlineKeyboardButton("❌ إلغاء", callback_data=f"m|no|{sid}")]])
        await msg.reply_text(f"السكرتيرة: هذه الرسالة جاهزة، هل أرسلها؟\nإلى: {', '.join(plain['to'])}{ccl}\nالموضوع: {plain['subject']}\nالنص:\n{plain['body']}", reply_markup=kb)
        return True
    if re.search(r"جدول|جداول|المجدول", task):
        num = re.search(r"\d+", task)
        if num and any(w in task for w in ("الغ", "احذف", "ايقاف", "وقف")):
            n = store.cancel_schedule(int(num.group(0)))
            await msg.reply_text("السكرتيرة: " + ("ألغيت الجدولة." if n else "لا توجد جدولة نشطة بهذا الرقم."))
            return True
        items = store.list_schedules()
        if not items:
            await msg.reply_text("السكرتيرة: لا توجد جداول نشطة.")
        else:
            lines = []
            for s_ in items:
                nxt = datetime.fromtimestamp(s_["next_run"], TZ).strftime("%Y-%m-%d %H:%M")
                lines.append(f"{s_['id']}) {R.SPEC[s_['kind']]['title']} - {BANKS[s_['bank']]} إلى {', '.join(s_['to'])} "
                             f"- التالي {nxt} - {'يوميًا' if s_['daily'] else 'مرة واحدة'}")
            await msg.reply_text("السكرتيرة: الجداول النشطة:\n" + "\n".join(lines))
        return True
    spec, err = parse_mail_cmd(task)
    if err:
        await msg.reply_text(err)
        return True
    if not spec:
        return False
    sid = uuid.uuid4().hex[:8]
    pending_mail[sid] = {**spec, "chat": chat}
    while len(pending_mail) > 50:
        pending_mail.pop(next(iter(pending_mail)))
    if spec["now"]:
        when = "الآن"
    else:
        when = ("كل يوم " if spec["daily"] else "") + f"الساعة {spec['time'][0]:02d}:{spec['time'][1]:02d} ({TZ.key})"
    cc = f"\nنسخة: {', '.join(spec['cc'])}" if spec["cc"] else ""
    text = (
        f"السكرتيرة: هذا ما فهمته، هل تعتمد الإرسال؟\nالتقرير: {R.SPEC[spec['kind']]['title']} - {BANKS[spec['bank']]}\n"
        f"إلى: {', '.join(spec['to'])}{cc}\nالتوقيت: {when}\n"
        "المصدر: يُسحب من Odoo وقت الإرسال ويُنشأ بتاريخ ذلك اليوم."
    )
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ اعتمد", callback_data=f"m|ok|{sid}"),
                                InlineKeyboardButton("❌ إلغاء", callback_data=f"m|no|{sid}")]])
    await msg.reply_text(text, reply_markup=kb)
    return True


async def sarah_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q:
        return
    await q.answer()
    if not q.from_user or q.from_user.id != owner_id():
        return
    try:
        _, val, sid = (q.data or "").split("|")
    except ValueError:
        return
    job = pending_mail.pop(sid, None)
    if not job:
        await q.edit_message_text("السكرتيرة: انتهت صلاحية الطلب، اكتبه من جديد.")
        return
    if val == "no":
        await q.edit_message_text("السكرتيرة: تم الإلغاء. لم أرسل شيئًا.")
        return
    if job.get("type") == "plain":
        await q.edit_message_text("السكرتيرة: جارٍ إرسال الرسالة...")
        try:
            await asyncio.to_thread(mailer.send_mail, job["to"], job["cc"], job["subject"], job["body"], None)
            txt = f"✅ السكرتيرة: أرسلت الرسالة إلى {', '.join(job['to'])}. الموضوع: {job['subject']}"
        except mailer.MailError as e:
            txt = f"❌ السكرتيرة: لم أستطع الإرسال. {e}"
        store.add_message("sarah", "emp", txt)
        await context.bot.send_message(job["chat"], txt)
        return
    if job["now"]:
        await q.edit_message_text("السكرتيرة: جارٍ تجهيز التقرير وإرساله...")
        await run_job_notify(context.bot, job)
        return
    ts, t = next_run_ts(*job["time"])
    new_id = store.add_schedule(job["kind"], job["bank"], job["to"], job["cc"], ts, job["daily"], job["chat"])
    await q.edit_message_text(
        f"السكرتيرة: تمت الجدولة برقم {new_id}. أول إرسال: {t:%Y-%m-%d %H:%M}.\n"
        f"لإلغائها اكتب: السكرتيرة الغي الجدولة {new_id}\n"
        "تنبيه: الإرسال يعمل طالما التطبيق مستيقظًا. التأخير ممكن لو التطبيق كان نائمًا."
    )


class _WebChat:
    def __init__(self, cid):
        self.id = cid


class _WebUpdate:
    def __init__(self, cid):
        self.effective_chat = _WebChat(cid)


class WebMsg:
    """يحاكي رسالة تليجرام لأوامر قادمة من التطبيق: الردود تُرسل إلى تليجرام وتُسجَّل لعرضها في لوحة الموظف."""

    def __init__(self, bot, chat, key):
        self.bot, self.chat, self.key = bot, chat, key

    async def reply_text(self, text, reply_markup=None, **kw):
        store.add_message(self.key, "emp", text)
        return await self.bot.send_message(self.chat, str(text)[:4000], reply_markup=reply_markup)

    async def reply_document(self, document=None, filename=None, **kw):
        store.add_message(self.key, "emp", "📎 أرسلتُ ملف: " + str(filename))
        return await self.bot.send_document(self.chat, document, filename=filename)


async def _web_task(key, text, chat):
    app = APPS.get(key)
    name = EMPLOYEES[key]["name"]
    if not app:
        return False, f"{name} غير متصل حاليًا."
    msg, upd = WebMsg(app.bot, chat, key), _WebUpdate(chat)
    store.add_message(key, "user", text)
    try:
        if key == "omar" and await omar_flow(msg, text, upd):
            return True, "تم إرسال الأمر إلى مسؤول Odoo. تابع ردّه هنا وفي تليجرام."
        if key == "sarah" and await sarah_flow(msg, text, upd):
            return True, "تم إرسال الأمر إلى السكرتيرة. تابع ردّها هنا وفي تليجرام."
        tid = save_task(key, text, chat)
        await msg.reply_text(
            f"{name}: استلمت المهمة رقم {tid}.\nالمهمة: {text}\nالحالة: بانتظار التنفيذ.\n"
            "(التنفيذ الفعلي لهذه المهمة غير مفعّل بعد.)"
        )
        return True, f"سُجّلت المهمة عند {name}."
    except Exception as e:
        err = type(e).__name__
        store.add_message(key, "emp", f"تعذر الإرسال إلى تليجرام ({err}). افتح محادثة مع {name} في تليجرام واكتب له أي رسالة أولًا ثم أعد المحاولة.")
        return False, f"تعذر الإرسال إلى {name} ({err}). اكتب له أي رسالة في تليجرام أولًا."


def submit_web_task(key, text):
    """تُستدعى من التطبيق (خيط آخر). تعيد (نجح؟، رسالة)."""
    text = (text or "").strip()[:500]
    if key not in EMPLOYEES or not text:
        return False, "مهمة غير صالحة."
    if LOOP is None or key not in APPS:
        return False, "الموظف غير متصل حاليًا. راجع تبويب الموظفين والبوتات."
    chat = store.get_chat(key) or owner_id()
    if not chat:
        return False, "OWNER_ID غير مضبوط."
    fut = asyncio.run_coroutine_threadsafe(_web_task(key, text, chat), LOOP)
    try:
        return fut.result(timeout=12)
    except concurrent.futures.TimeoutError:
        return True, "الأمر قيد التنفيذ، تابع ردّ الموظف."
    except Exception as e:
        return False, "تعذر التنفيذ (" + type(e).__name__ + ")."


def make_handler(key, emp):
    async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = update.effective_message
        user = update.effective_user
        oid = owner_id()
        if not msg or not msg.text or not user or oid is None or user.id != oid:
            return
        text = msg.text.strip()
        uname = context.bot.username or ""
        private = update.effective_chat.type == "private"
        mentioned = bool(uname) and ("@" + uname.lower()) in text.lower()
        named = call_len(text, emp) > 0
        replied = bool(
            msg.reply_to_message
            and msg.reply_to_message.from_user
            and msg.reply_to_message.from_user.id == context.bot.id
        )
        if not (private or mentioned or named or replied):
            return  # الرسالة موجهة لموظف آخر
        store.remember_chat(key, update.effective_chat.id)
        task = text
        if uname:
            task = task.replace("@" + uname, "")
        task = task.strip()
        task = task[call_len(task, emp):]
        task = task.strip(" :،-\n")
        if not task:
            await msg.reply_text(f"{emp['name']}: اكتب المهمة بعد اسمي.")
            return
        if key == "omar" and await omar_flow(msg, task, update):
            return
        if key == "sarah" and await sarah_flow(msg, task, update):
            return
        task_id = save_task(key, task, update.effective_chat.id)
        await msg.reply_text(
            f"{emp['name']}: استلمت المهمة رقم {task_id}.\n"
            f"المهمة: {task}\n"
            "الحالة: بانتظار التنفيذ.\n"
            "(اختبار الربط فقط: التنفيذ الفعلي غير مفعّل بعد.)"
        )

    return handle


async def run():
    global LOOP
    LOOP = asyncio.get_running_loop()
    init_db()
    if owner_id() is None:
        STATUS["error"] = "OWNER_ID مفقود أو غير صحيح"
        return
    apps = []
    for key, emp in EMPLOYEES.items():
        token = os.getenv(emp["token_env"], "").strip().strip("\"'")
        if not token:
            STATUS["skipped"].append(emp["name"])
            continue
        app = Application.builder().token(token).build()
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, make_handler(key, emp)))
        if key == "omar":
            app.add_handler(MessageHandler(filters.Document.ALL, make_file_handler(key, emp)))
            app.add_handler(CallbackQueryHandler(omar_cb))
        if key == "sarah":
            app.add_handler(CallbackQueryHandler(sarah_cb))
        apps.append((emp["name"], app))
    if not apps:
        STATUS["error"] = "لا توجد توكنات"
        return
    started = []
    try:
        for name, app in apps:
            try:
                await app.initialize()
                await app.start()
                await app.updater.start_polling()
            except Exception as e:  # لا نعرض نص الخطأ لأنه قد يحوي التوكن
                STATUS["failed"].append(f"{name} ({type(e).__name__})")
                try:
                    await app.shutdown()
                except Exception:
                    pass
                continue
            started.append((name, app))
            for k_, e_ in EMPLOYEES.items():
                if e_["name"] == name:
                    APPS[k_] = app
            STATUS["running"].append(name)
        if not started:
            STATUS["error"] = "لم يعمل أي بوت"
            return
        sarah_app = next((a for n, a in started if n == "السكرتيرة"), None)
        if sarah_app:
            asyncio.create_task(scheduler_loop(sarah_app.bot))
            asyncio.create_task(mail_watch_loop(sarah_app.bot))
        await asyncio.Event().wait()
    except Exception as e:  # لا نعرض نص الخطأ لأنه قد يحوي التوكن
        STATUS["error"] = type(e).__name__
    finally:
        STATUS["running"] = []
        for _, app in started:
            try:
                await app.updater.stop()
                await app.stop()
                await app.shutdown()
            except Exception:
                pass


def start_background():
    """يشغّل البوتات في خيط خلفي مرة واحدة ويعيد حالة التشغيل."""
    with _lock:
        if not STATUS["started"]:
            STATUS["started"] = True
            threading.Thread(target=lambda: asyncio.run(run()), daemon=True, name="ejada-bots").start()
    return STATUS


if __name__ == "__main__":
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    print(STATUS)

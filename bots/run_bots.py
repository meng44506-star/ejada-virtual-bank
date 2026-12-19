"""EJADA - ربط الموظفين بتليجرام (نسخة اختبار).

يستقبل أوامرك ويسجلها كمهام في SQLite ويرد باستلامها فقط.
لا ينفذ تقارير ولا يتصل بـ Odoo أو Excel بعد، ولا يدّعي إنجاز أي مهمة.
"""
import asyncio
import io
import os
import re
import sqlite3
import threading
import time
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from services.odoo_client import BANKS, Odoo, OdooError

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasks.db")

EMPLOYEES = {
    "sarah": {"name": "سارة", "token_env": "TOKEN_SARAH"},
    "omar": {"name": "عمر", "token_env": "TOKEN_OMAR"},
    "saif": {"name": "سيف", "token_env": "TOKEN_SAIF"},
    "abkarino": {"name": "عبكرينو", "token_env": "TOKEN_ABKARINO"},
}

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
        caption = (msg.caption or "").strip()
        uname = context.bot.username or ""
        private = update.effective_chat.type == "private"
        mentioned = bool(uname) and ("@" + uname.lower()) in caption.lower()
        named = caption.startswith(emp["name"]) or caption.startswith("@" + emp["name"])
        replied = bool(
            msg.reply_to_message
            and msg.reply_to_message.from_user
            and msg.reply_to_message.from_user.id == context.bot.id
        )
        if not (private or mentioned or named or replied):
            return
        doc = msg.document
        if doc.file_size and doc.file_size > 15 * 1024 * 1024:
            await msg.reply_text(f"{emp['name']}: الملف أكبر من 15 ميجابايت.")
            return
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


async def omar_flow(msg, task, update):
    """يعالج أوامر عمر الخاصة. يعيد True إذا تم التعامل مع الرسالة."""
    low = task.lower()
    if ("اختبر" in task or "فحص" in task) and ("odoo" in low or "اودو" in task or "أودو" in task):
        await msg.reply_text("عمر: جارٍ اختبار الاتصال بـ Odoo...")
        try:
            lines = await asyncio.to_thread(lambda: Odoo().diagnose())
            await msg.reply_text("عمر:\n" + "\n".join(lines))
        except OdooError as e:
            await msg.reply_text(f"عمر: {e}")
        except Exception as e:
            await msg.reply_text(f"عمر: خطأ غير متوقع ({type(e).__name__}).")
        return True
    if "تقرير" in task:
        pid = uuid.uuid4().hex[:8]
        bank = detect_bank(task)
        name = clean_name(task)
        pending[pid] = {"name": name, "bank": bank, "chat": update.effective_chat.id}
        while len(pending) > 100:
            pending.pop(next(iter(pending)))
        if bank is None:
            await msg.reply_text(f"عمر: تقرير «{name}». لأي بنك؟", reply_markup=bank_kb(pid))
        else:
            await msg.reply_text(
                f"عمر: تقرير «{name}» لـ{BANKS[bank]}. من أين أسحب البيانات؟", reply_markup=source_kb(pid)
            )
        return True
    return False


async def pull_and_report(message, st):
    bank = st["bank"]
    task_id = save_task("omar", f"سحب محفظة {bank} من Odoo ({st['name']})", st["chat"])
    try:
        df, meta = await asyncio.to_thread(lambda: Odoo().pull(bank))
        head = (
            f"عمر: تم سحب {meta['records']} سجل لـ{BANKS[bank]} "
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
                await message.reply_text("عمر: الملف أكبر من حد تليجرام ولم يُرسل.")
        else:
            await message.reply_text("عمر: لم أرسل ملف البيانات عبر تليجرام حفاظًا على سرية المحفظة.")
        await message.reply_text("عمر: انتهى السحب. الخطوة التالية: حدّد لي تعريف التقرير (المؤشرات والحسابات) لأحفظه وأشغّله بضغطة.")
    except OdooError as e:
        finish_task(task_id, "failed", str(e))
        await message.reply_text(f"عمر: تعذر السحب. {e}")
    except Exception as e:
        finish_task(task_id, "failed", type(e).__name__)
        await message.reply_text(f"عمر: خطأ غير متوقع أثناء السحب ({type(e).__name__}).")


async def omar_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q:
        return
    await q.answer()
    if not q.from_user or q.from_user.id != owner_id():
        return
    try:
        kind, val, pid = (q.data or "").split("|")
    except ValueError:
        return
    st = pending.get(pid)
    if not st:
        await q.edit_message_text("عمر: انتهت صلاحية الطلب، اكتبه من جديد.")
        return
    if kind == "b" and val in BANKS:
        st["bank"] = val
        await q.edit_message_text(
            f"عمر: تقرير «{st['name']}» لـ{BANKS[val]}. من أين أسحب البيانات؟", reply_markup=source_kb(pid)
        )
    elif kind == "s" and st.get("bank"):
        pending.pop(pid, None)
        if val == "xlsx":
            await q.edit_message_text("عمر: تمام. ابعتلي ملف Excel أو CSV الآن (في الجروب اكتب «عمر» في وصف الملف).")
        elif val == "odoo":
            await q.edit_message_text(f"عمر: جارٍ سحب محفظة {BANKS[st['bank']]} من Odoo، قد يستغرق عدة دقائق...")
            await pull_and_report(q.message, st)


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
        named = text.startswith(emp["name"]) or text.startswith("@" + emp["name"])
        replied = bool(
            msg.reply_to_message
            and msg.reply_to_message.from_user
            and msg.reply_to_message.from_user.id == context.bot.id
        )
        if not (private or mentioned or named or replied):
            return  # الرسالة موجهة لموظف آخر
        task = text
        if uname:
            task = task.replace("@" + uname, "")
        task = task.strip()
        for prefix in ("@" + emp["name"], emp["name"]):
            if task.startswith(prefix):
                task = task[len(prefix):]
                break
        task = task.strip(" :،-\n")
        if not task:
            await msg.reply_text(f"{emp['name']}: اكتب المهمة بعد اسمي.")
            return
        if key == "omar" and await omar_flow(msg, task, update):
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
            STATUS["running"].append(name)
        if not started:
            STATUS["error"] = "لم يعمل أي بوت"
            return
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

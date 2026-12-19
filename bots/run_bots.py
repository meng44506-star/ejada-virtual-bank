"""EJADA - ربط الموظفين بتليجرام (نسخة اختبار).

يستقبل أوامرك ويسجلها كمهام في SQLite ويرد باستلامها فقط.
لا ينفذ تقارير ولا يتصل بـ Odoo أو Excel بعد، ولا يدّعي إنجاز أي مهمة.
"""
import asyncio
import os
import sqlite3
import threading
import time

from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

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
    out = [f"تم فتح الملف. عدد الأوراق: {len(sheets)}"]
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

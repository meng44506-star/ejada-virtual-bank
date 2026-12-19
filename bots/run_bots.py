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
            " employee TEXT, text TEXT, status TEXT, chat_id INTEGER, created REAL)"
        )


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

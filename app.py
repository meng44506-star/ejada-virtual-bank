import hmac
import os
import re
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="EJADA Virtual Bank", page_icon="🏦", layout="wide", initial_sidebar_state="collapsed")

# تمرير الأسرار من Streamlit Secrets إلى متغيرات البيئة (لا تُعرض أبدا)
try:
    for k in list(st.secrets):
        if isinstance(st.secrets[k], (str, int)):
            os.environ[k] = str(st.secrets[k])
except Exception:
    pass

from bots.run_bots import DB as TASKS_DB, start_background, submit_web_task  # noqa: E402
from services import reports as R, store  # noqa: E402
from services import mailer  # noqa: E402
from services.odoo_client import Odoo, OdooError  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
_BANK = components.declare_component("ejada_bank3d", path=os.path.join(ROOT, "web", "component"))

TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Riyadh"))
SESSION_HOURS = 8
MAX_FAILS, LOCK_SECONDS = 5, 60
NAMES = {"سارة": "sarah", "عمر": "omar", "سيف": "saif", "عبكرينو": "abkarino"}


@st.cache_resource
def boot():
    return start_background()


status = boot()  # البوتات تعمل حتى قبل تسجيل الدخول

st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;500;600;700&display=swap');
html,body,.stApp{font-family:'IBM Plex Sans Arabic',system-ui,sans-serif}
.stApp{background:radial-gradient(ellipse at 50% 0%,#0e2a55 0%,#071329 45%,#050b18 100%);color:#eaf3ff;direction:rtl}
#MainMenu,footer,[data-testid="stToolbar"],[data-testid="stDecoration"]{display:none!important}
header[data-testid="stHeader"]{background:transparent}
.block-container{max-width:100%!important;padding:.6rem 1.1rem 0!important}
h1,h2,h3,p,label,span,div{font-family:'IBM Plex Sans Arabic',system-ui,sans-serif}
[data-testid="stTextInput"] input{direction:rtl;text-align:right;background:rgba(8,20,42,.7);color:#eaf3ff;border:1px solid rgba(130,200,255,.3);border-radius:12px;padding:12px}
.stButton>button,.stDownloadButton>button,[data-testid="stFormSubmitButton"]>button{border-radius:12px;border:1px solid rgba(95,215,255,.45);background:linear-gradient(180deg,rgba(95,215,255,.28),rgba(95,215,255,.1));color:#fff;font-weight:600}
.stTabs [data-baseweb="tab-list"]{gap:6px;background:rgba(10,24,48,.6);padding:5px;border-radius:14px;border:1px solid rgba(130,200,255,.2)}
.stTabs [data-baseweb="tab"]{border-radius:10px;padding:8px 16px;color:#8ea6c9}
.stTabs [aria-selected="true"]{background:rgba(95,215,255,.2);color:#fff}
.stTabs [data-baseweb="tab-highlight"],.stTabs [data-baseweb="tab-border"]{display:none}
iframe{width:100%!important;height:calc(100vh - 170px)!important;min-height:560px;border:1px solid rgba(130,200,255,.22);border-radius:18px;background:#050b18}
.login-card{margin:7vh auto 1.2rem;max-width:420px;padding:30px 28px 10px;text-align:center;border-radius:22px;background:rgba(10,24,48,.62);border:1px solid rgba(130,200,255,.25);box-shadow:0 20px 70px rgba(0,0,0,.5)}
.login-card .lg{width:70px;height:70px;margin:0 auto 14px;border-radius:21px;background:linear-gradient(135deg,#1c64d8,#5fd7ff);display:grid;place-items:center;font-size:30px;font-weight:700;box-shadow:0 0 50px rgba(95,215,255,.45)}
.login-card h1{margin:0;letter-spacing:.3em;font-size:24px}.login-card p{color:#8ea6c9;font-size:13px;margin:6px 0 4px}
</style>
""",
    unsafe_allow_html=True,
)

PASSWORD = os.environ.get("APP_PASSWORD", "")
if not PASSWORD:
    st.error("لم يتم ضبط كلمة المرور. أضف APP_PASSWORD في Streamlit Secrets ثم أعد تشغيل التطبيق. المشروع مقفول حتى ذلك الحين.")
    st.stop()


def authed():
    t = st.session_state.get("auth_t")
    return bool(t) and (time.time() - t) < SESSION_HOURS * 3600


if not authed():
    st.session_state.pop("auth_t", None)
    st.markdown('<div class="login-card"><div class="lg">E</div><h1>EJADA</h1><p>البنك الافتراضي · تسجيل الدخول</p></div>', unsafe_allow_html=True)
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        lock = st.session_state.get("lock_until", 0)
        with st.form("login"):
            pw = st.text_input("كلمة المرور", type="password", label_visibility="collapsed", placeholder="كلمة المرور")
            go = st.form_submit_button("دخول", use_container_width=True)
        if go:
            if time.time() < lock:
                st.error(f"محاولات كثيرة. حاول بعد {int(lock - time.time())} ثانية.")
            elif hmac.compare_digest(pw.encode(), PASSWORD.encode()):
                st.session_state.update(auth_t=time.time(), fails=0)
                st.rerun()
            else:
                f = st.session_state.get("fails", 0) + 1
                st.session_state["fails"] = f
                time.sleep(1.2)
                if f >= MAX_FAILS:
                    st.session_state.update(lock_until=time.time() + LOCK_SECONDS, fails=0)
                st.error("كلمة المرور غير صحيحة.")
    st.stop()


# ============ بعد تسجيل الدخول ============
def load_tasks():
    out = {k: [] for k in NAMES.values()}
    try:
        with sqlite3.connect(TASKS_DB) as c:
            for emp, text, st_, created in c.execute("SELECT employee,text,status,created FROM tasks ORDER BY id DESC LIMIT 300"):
                if emp in out and len(out[emp]) < 25:
                    out[emp].append({"t": (text or "")[:140], "s": st_ or "pending", "c": int(created or 0)})
    except sqlite3.Error:
        pass
    return out


c1, c2, c3 = st.columns([6, 1, 1])
c1.markdown("### 🏦 إيجادة · البنك الافتراضي")
if c2.button("تحديث", use_container_width=True):
    st.rerun()
if c3.button("خروج", use_container_width=True):
    st.session_state.pop("auth_t", None)
    st.rerun()

t3d, trep, tbot = st.tabs(["🏦 البنك ثلاثي الأبعاد", "📊 التقارير", "🤖 الموظفون والبوتات"])

def load_msgs():
    return {k: store.recent_messages(k, 40) for k in NAMES.values()}


with t3d:
    bots = {NAMES[n]: True for n in status.get("running", []) if n in NAMES}
    _data = {"tasks": load_tasks(), "msgs": load_msgs(), "bots": bots, "flash": st.session_state.get("flash")}
    _val = _BANK(data=_data, key="bank3d", default=None)
    if isinstance(_val, dict) and _val.get("kind") == "task" and _val.get("nonce") != st.session_state.get("last_nonce"):
        st.session_state["last_nonce"] = _val.get("nonce")
        _ok, _msg = submit_web_task(str(_val.get("emp", "")), str(_val.get("text", "")))
        st.session_state["flash"] = {"id": _val.get("nonce"), "text": _msg, "ok": _ok}
        st.rerun()
    st.caption("للتحكم بالكيبورد اضغط على المشهد أولًا. الأسهم أو WASD للحركة، العجلة للتقريب، H للمساعدة.")

with trep:
    t_run, t_lib, t_sch = st.tabs(["تشغيل تقرير", "المكتبة", "الجدولة"])
    with t_run:
        kind = st.selectbox("التقرير", list(R.SPEC), format_func=lambda k: R.SPEC[k]["title"])
        spec = R.SPEC[kind]
        bank = st.radio("البنك", list(R.BANKS), format_func=lambda b: R.BANKS[b], horizontal=True) if spec["bank"] else None
        rdate = st.date_input("تاريخ التقرير", value=datetime.now(TZ).date()) if spec["date"] else None
        src = "ملف Excel / CSV"
        if spec["bank"]:
            src = st.radio("مصدر البيانات", ["ملف Excel / CSV", "Odoo"], horizontal=True)
        else:
            st.caption("تقرير الوقت المهدر يعمل من ملفات Excel فقط حاليًا.")
        fl = []
        if src != "Odoo":
            files = st.file_uploader("ملف Excel أو CSV", type=["xlsx", "xls", "csv"], accept_multiple_files=(kind == "wasted"))
            fl = files if isinstance(files, list) else ([files] if files else [])
        else:
            st.info(f"سيتم سحب محفظة {R.BANKS[bank]} من Odoo (قراءة فقط) ثم إنشاء التقرير.")
        MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ca, cb = st.columns(2)
        run_clicked = ca.button("سحب من Odoo وإنشاء التقرير" if src == "Odoo" else "تشغيل التقرير", disabled=(src != "Odoo" and not fl))
        raw_clicked = cb.button("سحب البيانات فقط وتحميلها Excel", disabled=(src != "Odoo")) if spec["bank"] else False
        if run_clicked or raw_clicked:
            for k_ in ("last", "raw", "pull_info"):
                st.session_state.pop(k_, None)
            try:
                if src == "Odoo":
                    with st.spinner("جارٍ السحب من Odoo، قد يستغرق عدة دقائق…"):
                        df, meta = Odoo().pull(bank)
                    st.session_state["pull_info"] = {"records": meta["records"], "template": meta["template"],
                                                     "warning": meta.get("warning"), "cols": [str(c) for c in df.columns]}
                    with st.spinner("جارٍ تجهيز ملف Excel للبيانات…"):
                        st.session_state["raw"] = {"xlsx": R.to_xlsx({"البيانات": df}), "rows": len(df),
                                                   "name": f"{bank}_portfolio_{datetime.now(TZ):%Y-%m-%d}.xlsx"}
                    if run_clicked:
                        with st.spinner("جارٍ إنشاء التقرير…"):
                            res = R.run_report(kind, df=df, bank=bank, rdate=rdate)
                        store.save_report(res, kind)
                        st.session_state["last"] = res
                else:
                    res = R.run_report(kind, files=[(f.name, f.getvalue()) for f in fl], bank=bank, rdate=rdate)
                    store.save_report(res, kind)
                    st.session_state["last"] = res
            except (R.ReportError, OdooError) as e:
                st.error(str(e))
            except Exception as e:
                st.error("خطأ غير متوقع: " + type(e).__name__)
        info = st.session_state.get("pull_info")
        if info:
            st.caption(f"تم سحب {info['records']} سجل من Odoo بقالب {info['template']}.")
            if info.get("warning"):
                st.info(info["warning"])
            with st.expander("أعمدة البيانات المسحوبة"):
                st.write("، ".join(info["cols"]))
        raw = st.session_state.get("raw")
        if raw:
            st.download_button(f"⬇️ تحميل بيانات Odoo المسحوبة Excel ({raw['rows']} صف)", raw["xlsx"], file_name=raw["name"], mime=MIME, key="dl_raw")
        last = st.session_state.get("last")
        if last:
            st.text(last["text"])
            st.download_button("⬇️ تحميل التقرير Excel", last["xlsx"], file_name=last["filename"], mime=MIME, key="dl_last")
    with t_lib:
        rows = store.list_reports(20)
        if not rows:
            st.info("لا توجد تقارير محفوظة منذ آخر تشغيل.")
        for r_ in rows:
            label = f"{r_['title']} {R.BANKS.get(r_['bank'], '')} {r_['rdate'] or ''} ({r_['rows']} صف)"
            try:
                with open(r_["path"], "rb") as fh:
                    st.download_button("تحميل: " + label, fh.read(), file_name=r_["filename"], key=f"dl{r_['id']}",
                                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            except OSError:
                st.write(label + " (الملف غير متاح)")
    with t_sch:
        items = store.list_schedules()
        if not items:
            st.info("لا توجد جداول نشطة. اطلبها من سارة في تليجرام.")
        for s_ in items:
            nxt = datetime.fromtimestamp(s_["next_run"], TZ).strftime("%Y-%m-%d %H:%M")
            st.write(f"{s_['id']}) {R.SPEC[s_['kind']]['title']} - {R.BANKS[s_['bank']]} إلى {', '.join(s_['to'])} | التالي {nxt}")

with tbot:
    if status.get("running"):
        st.success("تعمل الآن: " + "، ".join(status["running"]))
    else:
        st.warning("لا يوجد موظف يعمل حاليًا.")
    if status.get("skipped"):
        st.info("بدون توكن: " + "، ".join(status["skipped"]))
    if status.get("failed"):
        st.error("توكن غير صالح أو تعذر التشغيل: " + "، ".join(status["failed"]))
    if status.get("error"):
        st.error("خطأ: " + str(status["error"]))
    if st.button("اختبار الاتصال بـ Odoo"):
        try:
            with st.spinner("جارٍ الاختبار…"):
                st.code("\n".join(Odoo().diagnose()))
        except OdooError as e:
            st.error(str(e))
        except Exception as e:
            st.error("خطأ غير متوقع: " + type(e).__name__)
    if st.button("اختبار الاتصال بـ Outlook"):
        try:
            with st.spinner("جارٍ الاختبار…"):
                st.code("\n".join(mailer.check_access()))
        except mailer.MailError as e:
            st.error(str(e))
    with st.expander("فحص الأسرار (لا يعرض أي قيمة)"):
        for k in ("APP_PASSWORD", "OWNER_ID", "TOKEN_SARAH", "TOKEN_OMAR", "TOKEN_SAIF", "TOKEN_ABKARINO"):
            v = os.environ.get(k, "")
            if not v:
                st.write(f"{k}: غير موجود")
            elif k.startswith("TOKEN"):
                ok = re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,45}", v.strip())
                st.write(f"{k}: الصيغة {'تبدو صحيحة' if ok else 'غير صحيحة'}")
            else:
                st.write(f"{k}: موجود")
        for k in ("ODOO_URL", "ODOO_DB", "ODOO_LOGIN", "ODOO_API_KEY", "MS_TENANT_ID", "MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_SENDER"):
            st.write(f"{k}: {'موجود' if os.environ.get(k) else 'غير موجود'}")
    st.caption("البوتات تستلم الأوامر من تليجرام. قد تتوقف عند نوم التطبيق، وتُمسح المهام عند إعادة التشغيل.")

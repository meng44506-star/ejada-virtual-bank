import os
import re
import sqlite3
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st
import streamlit.components.v1 as components
from streamlit.errors import StreamlitAPIException

st.set_page_config(page_title="EJADA Virtual Bank", page_icon="🏦", layout="wide", initial_sidebar_state="collapsed")

# تمرير الأسرار من Streamlit Secrets إلى متغيرات البيئة (لا تُعرض أبدا)
try:
    for k in list(st.secrets):
        if isinstance(st.secrets[k], (str, int)):
            os.environ[k] = str(st.secrets[k])
except Exception:
    pass

from bots.run_bots import DB as TASKS_DB, detect_bank, detect_report, is_search, start_background, submit_web_task  # noqa: E402
from services import auth, chat, db, odoo_screens as S, reports as R, store, visual_data  # noqa: E402
from services import mailer  # noqa: E402
from services.odoo_client import Odoo, OdooError  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
_BANK = components.declare_component("ejada_bank3d", path=os.path.join(ROOT, "web", "component"))
_VISUAL = components.declare_component("ejada_visual", path=os.path.join(ROOT, "web", "visual"))
_CHAT = components.declare_component("ejada_chat", path=os.path.join(ROOT, "web", "chat"))
_REPORTS = components.declare_component("ejada_reports", path=os.path.join(ROOT, "web", "reports"))
_LOGIN = components.declare_component("ejada_login", path=os.path.join(ROOT, "web", "login"))

TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Riyadh"))
SESSION_HOURS = 8
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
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
header[data-testid="stHeader"]{background:transparent;pointer-events:none}
.block-container{max-width:100%!important;padding:.6rem 1.1rem 0!important}
h1,h2,h3,p,label,span,div{font-family:'IBM Plex Sans Arabic',system-ui,sans-serif}
[data-testid="stTextInput"] input{direction:rtl;text-align:right;background:rgba(8,20,42,.7);color:#eaf3ff;border:1px solid rgba(130,200,255,.3);border-radius:12px;padding:12px}
.stButton>button,.stDownloadButton>button,[data-testid="stFormSubmitButton"]>button{border-radius:12px;border:1px solid rgba(95,215,255,.45);background:linear-gradient(180deg,rgba(95,215,255,.28),rgba(95,215,255,.1));color:#fff;font-weight:600}
.stTabs [role="tablist"]{gap:6px;background:rgba(10,24,48,.6);padding:5px;border-radius:14px;border:1px solid rgba(130,200,255,.2);flex-wrap:wrap}
.stTabs [role="tab"]{border-radius:10px;padding:8px 16px;color:#a9bfdf;height:auto}
.stTabs [role="tab"] p{color:inherit}
.stTabs [role="tab"]:hover{color:#fff}
.stTabs [role="tab"][aria-selected="true"]{background:rgba(95,215,255,.2);color:#fff}
.stTabs [data-baseweb="tab-highlight"],.stTabs [data-baseweb="tab-border"]{display:none}
[data-testid="stWidgetLabel"] p,[data-testid="stCaptionContainer"] p{color:#b8cbe8}
[data-testid="stExpander"] details,[data-testid="stForm"]{background:rgba(10,24,48,.55);border:1px solid rgba(130,200,255,.22);border-radius:14px}
[data-testid="stExpander"] [data-testid="stForm"]{border:0;background:none;padding:0}
[data-testid="stExpander"] summary{background:transparent;color:#eaf3ff}
[data-testid="InputInstructions"]{display:none}
[data-testid="stCode"]{direction:ltr;text-align:left}
iframe{width:100%!important;height:calc(100vh - 170px)!important;min-height:560px;border:1px solid rgba(130,200,255,.22);border-radius:18px;background:#050b18}
iframe[title$="ejada_reports"]{height:calc(100vh - 245px)!important;min-height:500px}
iframe[title$="ejada_chat"]{position:fixed!important;left:14px;bottom:14px;width:74px;height:74px!important;min-height:0;border:0;background:transparent;z-index:999980;color-scheme:dark}
</style>
""",
    unsafe_allow_html=True,
)

if not os.environ.get("APP_PASSWORD"):
    st.error("لم يتم ضبط كلمة المرور. أضف APP_PASSWORD في Streamlit Secrets ثم أعد تشغيل التطبيق. المشروع مقفول حتى ذلك الحين.")
    st.stop()
seed_error = auth.sync_users()


# ============ تسجيل الدخول ============
def current_user():
    """المستخدم الحالي بصلاحياته، أو None لو انتهت الجلسة أو تعطل الحساب أو تغيرت كلمة مروره."""
    t, name = st.session_state.get("auth_t"), st.session_state.get("user")
    if not t or not name or time.time() - t >= SESSION_HOURS * 3600:
        return None
    u = auth.Session(name)
    return u if u.valid and u.stamp == st.session_state.get("stamp") else None


def sign_out():
    st.session_state.clear()
    st.rerun()


def login_page():
    st.markdown("<style>iframe{position:fixed!important;inset:0;height:100vh!important;height:100dvh!important;border:0;border-radius:0;z-index:999990}"
                ".stApp{overflow:hidden}</style>", unsafe_allow_html=True)
    val = st.session_state.get("login")
    if isinstance(val, dict) and val.get("kind") == "login" and val.get("nonce") != st.session_state.get("login_seen"):
        st.session_state["login_seen"] = val.get("nonce")
        name, err = auth.login(str(val.get("user", ""))[:60], str(val.get("password", ""))[:200])
        if name:
            st.session_state.update(auth_t=time.time(), user=name, stamp=auth.Session(name).stamp)
            st.session_state.pop("login_reply", None)
            st.rerun()
        st.session_state["login_reply"] = {"reply": val.get("nonce"), "error": err}
    _LOGIN(data=st.session_state.get("login_reply") or {}, key="login", default=None)
    st.stop()


me = current_user()
if me is None:
    if "user" in st.session_state:
        st.session_state.clear()
    login_page()


# ============ أدوات مشتركة ============
def refresh_me():
    """التبويبات تتحدث وحدها، فنعيد قراءة الصلاحيات في كل مرة حتى يسري أي تعديل من المدير فورًا."""
    global me
    me = current_user()
    if me is None:
        st.rerun()


def rerun_here():
    """تحديث التبويب الحالي فقط، أو الصفحة كلها لو لم يكن ذلك متاحًا."""
    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        st.rerun()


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


def load_msgs():
    return {k: store.recent_messages(k, 40) for k in NAMES.values()}


def customer_search(idn, scopes):
    """بحث بصلاحيات المستخدم الحالي. يعيد النتيجة أو يرفع OdooError."""
    scopes = [s for s in S.SCOPES if s in scopes and s in me.scopes()]
    if not scopes:
        raise OdooError("لا تملك صلاحية البحث في هذه الشاشة.")
    return S.lookup(idn, scopes, me.odoo_banks())


def command_block(emp, text):
    """سبب رفض أمر من مشرف، أو None. ردود الأوامر تصل للمدير على تليجرام، لذلك البحث يكون من تبويبه."""
    if me.admin:
        return None
    if emp == "omar" and is_search(text):
        return "للبحث عن عميل استخدم تبويب «بحث» عند عمر، النتيجة تظهر لك مباشرة."
    bank = detect_bank(text)
    if bank and bank not in me.banks:
        return f"لا تملك صلاحية على {R.BANKS[bank]}."
    if emp == "omar" and ("تقرير" in text or detect_report(text)) and not me.can("run_reports"):
        return "لا تملك صلاحية تشغيل التقارير."
    return None


# ============ التبويبات ============
@st.fragment
def bank_tab():
    refresh_me()
    if not me.can("tab_bank"):
        st.rerun()
    bots = {NAMES[n]: True for n in status.get("running", []) if n in NAMES}
    chats = me.can("see_chats")
    empty = {k: [] for k in NAMES.values()}
    data = {"tasks": load_tasks() if chats else empty, "msgs": load_msgs() if chats else empty, "bots": bots,
            "flash": st.session_state.get("flash"), "found": st.session_state.get("found"),
            "perm": {"send": me.can("send_tasks"), "chats": chats, "scopes": me.scopes()}}
    val = _BANK(data=data, key="bank3d", default=None)
    st.caption("للتحكم بالكيبورد اضغط على المشهد أولًا. الأسهم أو WASD للحركة، العجلة للتقريب، H للمساعدة. للبحث عن عميل اضغط على عمر ثم «بحث».")
    if not isinstance(val, dict) or val.get("nonce") == st.session_state.get("last_nonce"):
        return
    nonce = val.get("nonce")
    if val.get("kind") == "task" and me.can("send_tasks"):
        st.session_state["last_nonce"] = nonce
        emp, text = str(val.get("emp", "")), str(val.get("text", ""))
        why = command_block(emp, text)
        ok, msg = (False, why) if why else submit_web_task(emp, text)
        st.session_state["flash"] = {"id": nonce, "text": msg, "ok": ok}
        rerun_here()
    elif val.get("kind") == "search":
        try:
            found = customer_search(str(val.get("id", "")), list(val.get("scopes") or []))
            res = []
            for r in found["results"]:
                tot = S.payments_total(r)
                res.append({k: r[k] for k in ("title", "icon", "error", "count", "columns")}
                           | {"rows": [[str(v) for v in row] for row in r["rows"][:10]], "total": f"{tot:,.2f}" if tot is not None else ""})
            out = {"nonce": nonce, "results": res}
        except OdooError as e:
            out = {"nonce": nonce, "error": str(e)}
        except Exception as e:
            out = {"nonce": nonce, "error": "خطأ غير متوقع أثناء البحث: " + type(e).__name__}
        st.session_state.update(last_nonce=nonce, found=out)
        rerun_here()


@st.fragment
def search_tab():
    refresh_me()
    if not me.scopes():
        st.rerun()
    scopes = me.scopes()
    with st.form("find"):
        c1, c2, c3 = st.columns([3, 4, 1.2], vertical_alignment="bottom")
        idn = c1.text_input("رقم هوية العميل", placeholder="مثال: 1012345678", max_chars=20)
        pick = c2.multiselect("أبحث في", scopes, default=scopes, format_func=lambda s: f"{S.SCOPES[s]['icon']} {S.SCOPES[s]['title']}",
                              placeholder="اختر مكان البحث")
        go = c3.form_submit_button("بحث", width="stretch")
    if go:
        st.session_state.pop("find_res", None)
        if not S.clean_id(idn):
            st.error("اكتب رقم هوية صحيح (أرقام فقط).")
        elif not pick:
            st.error("اختر مكانًا واحدًا على الأقل للبحث.")
        else:
            try:
                with st.spinner("جارٍ البحث في Odoo…"):
                    found = customer_search(idn, pick)
                    frames = S.to_frames(found)
                    st.session_state["find_res"] = {"found": found, "frames": frames, "xlsx": R.to_xlsx(frames) if frames else None}
            except OdooError as e:
                st.error(str(e))
            except Exception as e:
                st.error("خطأ غير متوقع: " + type(e).__name__)
    res = st.session_state.get("find_res")
    if not res:
        return
    found = res["found"]
    h1, h2 = st.columns([4, 1.4], vertical_alignment="center")
    h1.markdown(f"#### نتيجة البحث عن {found['id']}")
    if res["xlsx"] and me.can("download"):
        h2.download_button("⬇️ تحميل النتيجة Excel", res["xlsx"], file_name=f"customer_{found['id']}.xlsx", mime=MIME, key="dl_find", width="stretch")
    for r in found["results"]:
        st.markdown(f"##### {r['icon']} {r['title']}" + (f" ({r['count']} سجل)" if r["count"] else ""))
        if r["error"]:
            st.error(r["error"])
        elif not r["count"]:
            st.info("لا توجد سجلات بهذا الرقم.")
        else:
            tot = S.payments_total(r)
            if tot is not None:
                st.metric("إجمالي السداد", f"{tot:,.2f}")
            if r["note"]:
                st.caption(r["note"])
            if r["count"] <= 3:
                for i, row in enumerate(r["rows"], 1):
                    with st.expander(f"سجل {i}", expanded=True):
                        cells = [(c, v) for c, v in zip(r["columns"], row) if v not in ("", None)]
                        cols = st.columns(3)
                        for j, (c, v) in enumerate(cells):
                            cols[j % 3].caption(str(c))
                            cols[j % 3].text(str(v))
            else:
                st.dataframe(res["frames"][r["title"]].astype(str), width="stretch", hide_index=True)


def _as_date(v):
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        return None


@st.fragment
def visual_tab():
    """الصفحة ترسل الطلب، والسحب يعمل في الخلفية، وهي تسأل عن التقدم حتى يكتمل."""
    refresh_me()
    if not me.can("tab_visual"):
        st.rerun()
    can_odoo = me.can("odoo_pull") and bool(me.banks)
    val = st.session_state.get("visual")
    req = st.session_state.get("vis_req") or {}
    if isinstance(val, dict) and val.get("nonce") != st.session_state.get("vis_nonce"):
        st.session_state["vis_nonce"] = val.get("nonce")
        if val.get("kind") == "pull":
            req = {"req": val.get("req")}
            bank = str(val.get("bank", ""))
            if not can_odoo or bank not in me.banks:
                req["error"] = "لا تملك صلاحية سحب هذا البنك من Odoo."
            else:
                try:
                    req["key"] = visual_data.start(str(val.get("data", "")), bank, _as_date(val.get("from")), _as_date(val.get("to")), bool(val.get("refresh")))
                except OdooError as e:
                    req["error"] = str(e)
        elif val.get("kind") == "got" and val.get("req") == req.get("req"):
            req = {}
        st.session_state["vis_req"] = req
    args = {"perm": {"odoo": can_odoo, "download": me.can("download"), "banks": {b: R.BANKS[b] for b in me.banks}}}
    if req.get("req"):
        job = visual_data.status(req.get("key")) or {"state": "error", "error": req.get("error") or "انتهى السحب السابق. أعد المحاولة."}
        args["job"] = {"req": req["req"], "state": job["state"], "done": job.get("done", 0), "total": job.get("total", 0), "error": job.get("error", "")}
        if job["state"] == "done":
            args["payload"] = job["payload"]
    _VISUAL(data=args, key="visual", default=None)


@st.fragment
def reports_tab():
    refresh_me()
    if not me.can("tab_reports"):
        st.rerun()
    names = [n for n, ok in (("التقارير", me.can("run_reports")), ("المكتبة", True), ("الجدولة", True)) if ok]
    tabs = dict(zip(names, st.tabs(names)))
    if "التقارير" in tabs:
        with tabs["التقارير"]:
            reports_home()
    with tabs["المكتبة"]:
        rows = [r for r in store.list_reports(20) if r["bank"] in me.banks or (not r["bank"] and (me.admin or me.can("run_reports")))]
        if not rows:
            st.info("لا توجد تقارير محفوظة منذ آخر تشغيل.")
        for r_ in rows:
            label = f"{r_['title']} {R.BANKS.get(r_['bank'], '')} {r_['rdate'] or ''} ({r_['rows']} صف)"
            if not me.can("download"):
                st.write(label)
                continue
            try:
                with open(r_["path"], "rb") as fh:
                    st.download_button("تحميل: " + label, fh.read(), file_name=r_["filename"], key=f"dl{r_['id']}", mime=MIME)
            except OSError:
                st.write(label + " (الملف غير متاح)")
    with tabs["الجدولة"]:
        items = [s for s in store.list_schedules() if s["bank"] in me.banks]
        if not items:
            st.info("لا توجد جداول نشطة. اطلبها من سارة في تليجرام.")
        for s_ in items:
            nxt = datetime.fromtimestamp(s_["next_run"], TZ).strftime("%Y-%m-%d %H:%M")
            st.write(f"{s_['id']}) {R.SPEC[s_['kind']]['title']} - {R.BANKS[s_['bank']]} إلى {', '.join(s_['to'])} | التالي {nxt}")


def reports_home():
    """الشاشة الدائرية، والضغط على أي تقرير يفتح صفحته."""
    val = st.session_state.get("reports_hub")
    if isinstance(val, dict) and val.get("nonce") != st.session_state.get("rep_nonce"):
        st.session_state["rep_nonce"] = val.get("nonce")
        if val.get("kind") == "open" and val.get("report") in R.SPEC:
            clear_report()
            st.session_state["rep_open"] = val["report"]
    kind = st.session_state.get("rep_open")
    if kind in R.SPEC:
        run_report_view(kind)
        return
    items = [{"id": k, "title": v["title"], "sub": "Excel أو Odoo" if v["bank"] and me.can("odoo_pull") else "Excel"} for k, v in R.SPEC.items()]
    _REPORTS(data={"reports": items}, key="reports_hub", default=None)


def clear_report():
    for k in ("last", "raw", "pull_info"):
        st.session_state.pop(k, None)


def run_report_view(kind):
    spec = R.SPEC[kind]
    h1, h2 = st.columns([5, 1.3], vertical_alignment="center")
    h1.markdown(f"### {spec['title']}")
    if h2.button("رجوع للتقارير", width="stretch", key="rep_back"):
        clear_report()
        st.session_state.pop("rep_open", None)
        rerun_here()
    src = "شيت Excel"
    if spec["bank"] and me.can("odoo_pull"):
        src = st.radio("هات البيانات من", ["شيت Excel", "Odoo"], horizontal=True, key=f"src_{kind}")
    elif not spec["bank"]:
        st.caption("التقرير ده يعمل من ملفات Excel فقط حاليًا. تقدر ترفع أكثر من ملف.")
    f1, f2 = st.columns(2)
    bank = f1.radio("البنك", me.banks, format_func=lambda b: R.BANKS[b], horizontal=True, key=f"bank_{kind}") if spec["bank"] else None
    rdate = f2.date_input("تاريخ التقرير", value=datetime.now(TZ).date(), key=f"date_{kind}") if spec["date"] else None
    fl = []
    if src != "Odoo":
        files = st.file_uploader("ملف Excel أو CSV", type=["xlsx", "xls", "csv"], accept_multiple_files=(kind == "wasted"), key=f"file_{kind}")
        fl = files if isinstance(files, list) else ([files] if files else [])
    else:
        st.info(f"سيتم سحب محفظة {R.BANKS[bank]} من Odoo (قراءة فقط) ثم إنشاء التقرير.")
    ca, cb = st.columns(2)
    run_clicked = ca.button("سحب من Odoo وإنشاء التقرير" if src == "Odoo" else "تشغيل التقرير", disabled=(src != "Odoo" and not fl))
    can_raw = src == "Odoo" and me.can("download")
    raw_clicked = cb.button("سحب البيانات فقط وتحميلها Excel") if can_raw else False
    if run_clicked or raw_clicked:
        clear_report()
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
    last = st.session_state.get("last")
    if last:
        st.success(f"التقرير جاهز: {last['rows']} صف")
        if me.can("download"):
            st.download_button("⬇️ تحميل التقرير Excel", last["xlsx"], file_name=last["filename"], mime=MIME, key="dl_last", type="primary")
        with st.expander("تفاصيل التقرير وخطوات الحساب"):
            st.text(last["text"])
    info = st.session_state.get("pull_info")
    if info:
        st.caption(f"تم سحب {info['records']} سجل من Odoo بقالب {info['template']}.")
        if info.get("warning"):
            st.info(info["warning"])
        with st.expander("أعمدة البيانات المسحوبة"):
            st.write("، ".join(info["cols"]))
    raw = st.session_state.get("raw")
    if raw and me.can("download"):
        st.download_button(f"⬇️ تحميل بيانات Odoo المسحوبة Excel ({raw['rows']} صف)", raw["xlsx"], file_name=raw["name"], mime=MIME, key="dl_raw")


# ---------- الشات الجماعي ----------
@st.fragment
def chat_widget():
    """أيقونة عايمة لكل المستخدمين. الصفحة تسأل عن الجديد كل ثوانٍ، والرسائل المكررة تُتجاهل برقمها."""
    refresh_me()
    val = st.session_state.get("team_chat")
    val = val if isinstance(val, dict) else {}
    data = {"me": me.username, "acked": [], "error": "",
            "note": "" if db.enabled() or not me.admin else "الرسائل محفوظة مؤقتًا. أضف DATABASE_URL في Secrets حتى لا تُمسح عند إعادة تشغيل التطبيق."}
    try:
        for m in list(val.get("out") or [])[:20]:
            chat.send(me.username, me.name, m.get("id"), m.get("text"))
            data["acked"].append(m.get("id"))
        if val.get("open") and val.get("read"):
            chat.mark_read(me.username, int(val["read"]))
        data |= chat.view(me.username, int(val.get("limit") or 200) if val.get("open") else 0)
        if not val.get("open"):
            data.pop("msgs")
    except db.DBError as e:
        data["error"] = str(e)
    except Exception as e:
        data["error"] = "خطأ غير متوقع في الشات: " + type(e).__name__
    _CHAT(data=data, key="team_chat", default=None)


# ---------- المستخدمون (المدير فقط) ----------
def access_picker(prefix, perms, banks):
    """اختيار البنوك والصلاحيات. يعيد (صلاحيات، بنوك)."""
    got_banks = st.multiselect("البنوك المسموحة", list(R.BANKS), default=banks, format_func=lambda b: R.BANKS[b], key=prefix + "banks", placeholder="اختر البنوك")
    c1, c2 = st.columns(2)
    out = []
    for col, title, group in ((c1, "يشوف إيه", auth.VIEW), (c2, "يعمل إيه", auth.DO)):
        col.markdown(f"**{title}**")
        out += [p for p, label in group.items() if col.checkbox(label, value=p in perms, key=f"{prefix}p_{p}")]
    return out, got_banks


def show_credentials():
    new = st.session_state.get("new_cred")
    if new:
        st.success("انسخ البيانات الآن وأرسلها للمشرف. كلمة المرور لا تظهر مرة أخرى.")
        st.code(f"اسم المستخدم: {new[0]}\nكلمة المرور: {new[1]}", language=None)
        if st.button("تم، أخفِ البيانات"):
            st.session_state.pop("new_cred", None)
            st.rerun()


def users_tab():
    show_credentials()
    users = auth.list_users()
    if seed_error:
        st.error(seed_error)
    if auth.is_saved():
        if users:
            st.success("كل الحسابات محفوظة، ولن تضيع عند إعادة تشغيل التطبيق.")
    elif db.enabled():
        st.error("آخر تعديل على الحسابات لم يُحفظ في قاعدة البيانات. احفظ أي حساب مرة أخرى للمحاولة من جديد.")
    else:
        st.warning("فيه تعديلات لم تُحفظ بعد. Streamlit يمسح بيانات التطبيق عند إعادة التشغيل، فانسخ السطر التالي وضعه في Secrets مكان السطر القديم "
                   "(Manage app ثم Settings ثم Secrets). فيه بصمات كلمات المرور وليس كلمات المرور نفسها.")
        st.code("USERS_JSON = '" + auth.export_json().replace("'", "\\u0027") + "'", language="toml")
    with st.expander("➕ إضافة مشرف", expanded=not users):
        preset = st.selectbox("نموذج صلاحيات جاهز (تقدر تعدّل عليه)", list(auth.PRESETS), key="nu_preset")
        with st.form("nu_form", border=False):   # نموذج واحد: كل القيم تصل معًا عند الضغط
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("الاسم", key="nu_name", placeholder="مثال: عبدالله جلال")
            uname = c2.text_input("اسم المستخدم للدخول", key="nu_user", placeholder="مثال: abdullah")
            pw = c3.text_input("كلمة المرور (اتركها فارغة لتوليدها)", key="nu_pw", type="password")
            perms, banks = access_picker(f"nu{list(auth.PRESETS).index(preset)}_", auth.PRESETS[preset], list(R.BANKS))
            go = st.form_submit_button("إنشاء الحساب")
        if go:
            pw = pw or auth.new_password()
            try:
                st.session_state["new_cred"] = (auth.create_user(uname, name, pw, perms, banks), pw)
                for k in ("nu_name", "nu_user", "nu_pw"):
                    st.session_state.pop(k, None)
                st.rerun()
            except auth.AuthError as e:
                st.error(str(e))
    for u in users:
        seen = datetime.fromtimestamp(u["last_login"], TZ).strftime("%Y-%m-%d %H:%M") if u["last_login"] else "لم يدخل بعد"
        with st.expander(f"{'🟢' if u['active'] else '⛔'} {u['name']} ({u['username']}) | آخر دخول: {seen}"):
            k = f"u_{u['username']}_"
            with st.form(k + "form", border=False):
                shown = st.text_input("الاسم", value=u["name"], key=k + "name")
                active = st.checkbox("الحساب مفعّل", value=u["active"], key=k + "active")
                perms, banks = access_picker(k, u["perms"], u["banks"])
                save = st.form_submit_button("حفظ التعديلات")
            b2, b3 = st.columns(2)
            try:
                if save:
                    auth.update_user(u["username"], shown, perms, banks, active)
                    st.rerun()
                if b2.button("كلمة مرور جديدة", key=k + "pw", width="stretch"):
                    pw = auth.new_password()
                    auth.set_password(u["username"], pw)
                    st.session_state["new_cred"] = (u["username"], pw)
                    st.rerun()
                sure = b3.checkbox("تأكيد الحذف", key=k + "sure")
                if b3.button("حذف الحساب", key=k + "del", disabled=not sure, width="stretch"):
                    auth.delete_user(u["username"])
                    st.rerun()
            except auth.AuthError as e:
                st.error(str(e))


def bots_tab():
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
    if st.button("فحص شاشات السدادات والنشاط في Odoo"):
        try:
            with st.spinner("جارٍ الفحص…"):
                o = Odoo()
                for s_ in ("payments", "activity"):
                    try:
                        st.write(f"{S.SCOPES[s_]['title']}: {S.find_model(o, s_)}")
                    except OdooError as e:
                        st.warning(str(e))
        except OdooError as e:
            st.error(str(e))
    if st.button("اختبار قاعدة البيانات (الشات والحسابات)"):
        if not db.enabled():
            st.warning("DATABASE_URL غير موجود في Secrets، فالشات والحسابات محفوظة مؤقتًا فقط.")
        else:
            try:
                n = db.run("SELECT COUNT(*) FROM chat_messages", (), True)[0][0]
                st.success(f"الاتصال ناجح. عدد رسائل الشات المحفوظة: {n}")
            except db.DBError as e:
                st.error(str(e))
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
        for k in ("ODOO_URL", "ODOO_DB", "ODOO_LOGIN", "ODOO_API_KEY", "MS_TENANT_ID", "MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_SENDER",
                  "USERS_JSON", "DATABASE_URL", "ODOO_PAYMENTS_MODEL", "ODOO_ACTIVITY_MODEL", "ODOO_ID_FIELD"):
            st.write(f"{k}: {'موجود' if os.environ.get(k) else 'غير موجود'}")
    st.caption("البوتات تستلم الأوامر من تليجرام. قد تتوقف عند نوم التطبيق، وتُمسح المهام عند إعادة التشغيل.")


# ============ الصفحة ============
c1, c2, c3 = st.columns([6, 1, 1], vertical_alignment="center")
c1.markdown("### 🏦 إيجادة · البنك الافتراضي" + ("" if me.admin else f" | {me.name}"))
if c2.button("تحديث", width="stretch"):
    st.rerun()
if c3.button("خروج", width="stretch"):
    sign_out()

PAGES = [
    ("🏦 البنك ثلاثي الأبعاد", me.can("tab_bank"), bank_tab),
    ("🔎 بحث عن عميل", bool(me.scopes()), search_tab),
    ("📊 التقارير", me.can("tab_reports"), reports_tab),
    ("📈 Visual", me.can("tab_visual"), visual_tab),
    ("🤖 الموظفون والبوتات", me.admin, bots_tab),
    ("👥 المستخدمون", me.admin, users_tab),
]
PAGES = [p for p in PAGES if p[1]]
chat_widget()
if not PAGES:
    st.warning("حسابك بدون صلاحيات عرض. اطلب من المدير تفعيلها.")
    st.stop()
for tab, (_, _, draw) in zip(st.tabs([p[0] for p in PAGES]), PAGES):
    with tab:
        draw()

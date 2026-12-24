import base64
import html
import os
import re
import sqlite3
import time
from datetime import date, datetime, time as dtime
from zoneinfo import ZoneInfo

import pandas as pd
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
from services import activity, activity_model, auth, board, chat, db, odoo_screens as S, pack, performance, rebalance, reports as R, roster, store, visual_data  # noqa: E402
from services import mailer  # noqa: E402
from services.odoo_client import Odoo, OdooError  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
_BANK = components.declare_component("ejada_bank3d", path=os.path.join(ROOT, "web", "component"))
_VISUAL = components.declare_component("ejada_visual", path=os.path.join(ROOT, "web", "visual"))
_CHAT = components.declare_component("ejada_chat", path=os.path.join(ROOT, "web", "chat"))
_REPORTS = components.declare_component("ejada_reports", path=os.path.join(ROOT, "web", "reports"))
_OVERVIEW = components.declare_component("ejada_overview", path=os.path.join(ROOT, "web", "overview"))
_COLLECT = components.declare_component("ejada_collectors", path=os.path.join(ROOT, "web", "collectors"))
_PERF = components.declare_component("ejada_performance", path=os.path.join(ROOT, "web", "performance"))
_SUPS = components.declare_component("ejada_supervisors", path=os.path.join(ROOT, "web", "performance"))     # نفس الملف بوضع المشرفين
_LOGIN = components.declare_component("ejada_login", path=os.path.join(ROOT, "web", "login"))

TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Riyadh"))
SESSION_HOURS = 8
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NAMES = {"السكرتيرة": "sarah", "مسؤول Odoo": "omar", "Designer": "saif", "عبكرينو": "abkarino"}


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
/* صفحة البحث عن عميل */
.st-key-find_page{background:linear-gradient(135deg,#101f5c 0%,#13386e 38%,#0d5573 72%,#0b6a6b 100%);border:1px solid rgba(150,220,255,.35);border-radius:22px;padding:22px 24px 26px}
.st-key-find_page [data-testid="stForm"]{background:rgba(6,14,40,.62);border:1px solid rgba(160,215,255,.38);border-radius:18px;padding:18px 20px}
.st-key-find_page [data-testid="stWidgetLabel"] p{color:#fff;font-weight:600;font-size:15px}
.st-key-find_page [data-testid="stTextInput"] input{background:#fff;color:#0b1a3a;border:2px solid #7fd8ff;font-size:18px;font-weight:600;letter-spacing:.05em}
.st-key-find_page [data-testid="stTextInput"] input::placeholder{color:#5b6b88;font-weight:400;opacity:1}
.st-key-find_page [data-testid="stFormSubmitButton"]>button{background:linear-gradient(90deg,#ffd27a,#ffb347);color:#2a1600;border:0;font-weight:700}
.st-key-find_page [data-testid="stFormSubmitButton"]>button p{color:#2a1600;font-weight:700}
.st-key-find_page h4,.st-key-find_page h4 *{color:#fff}
.fg{--a:#7fd0ff;border-radius:20px;overflow:hidden;margin:16px 0 4px;border:1px solid color-mix(in srgb,var(--a) 65%,transparent);background:#08142e;direction:rtl}
.fg.portfolio{--a:#7fd0ff}.fg.payments{--a:#5ff0b4}.fg.activity{--a:#ffcf73}
.fg header{display:flex;flex-wrap:wrap;align-items:center;gap:14px;padding:14px 20px;background:linear-gradient(270deg,color-mix(in srgb,var(--a) 52%,#08142e),#08142e 85%);font-size:20px;font-weight:700;color:#fff}
.fg header em{font-style:normal;font-size:15px;font-weight:600;background:rgba(4,10,28,.72);border-radius:20px;padding:4px 14px;color:var(--a)}
.fg details{border-top:1px solid color-mix(in srgb,var(--a) 28%,transparent)}
.fg summary{cursor:pointer;padding:11px 20px;font-weight:600;color:var(--a);font-size:15.5px}
.fg dl{margin:0;padding:4px 20px 18px;display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.fg dl div{background:linear-gradient(160deg,rgba(255,255,255,.1),rgba(255,255,255,.035));border-radius:12px;padding:9px 14px;border-inline-start:3px solid var(--a)}
.fg dt{color:#b9cdea;font-size:13px;font-weight:500}.fg dd{margin:2px 0 0;color:#fff;font-size:16px;font-weight:600;overflow-wrap:anywhere;unicode-bidi:plaintext;text-align:right}
.fg p{margin:0;padding:14px 20px;color:#dbe8fa}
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
        return "للبحث عن عميل استخدم تبويب «بحث» عند مسؤول Odoo، النتيجة تظهر لك مباشرة."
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
    st.caption("للتحكم بالكيبورد اضغط على المشهد أولًا. الأسهم أو WASD للحركة، العجلة للتقريب، H للمساعدة. للبحث عن عميل اضغط على مسؤول Odoo ثم «بحث».")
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
    with st.container(key="find_page"):
        search_view()


MAX_CARDS = 5


def found_html(r):
    """نتيجة شاشة واحدة. كل القيم تمر على html.escape لأنها من بيانات Odoo."""
    e = lambda v: html.escape(str(v))   # noqa: E731
    tot = S.payments_total(r)
    head = f"<span>{r['icon']} {e(r['title'])}</span>" + (f"<em>{r['count']} سجل</em>" if r["count"] else "")
    head += f"<em>إجمالي السداد {tot:,.2f}</em>" if tot is not None and r["count"] else ""
    if r["error"]:
        inner = f"<p>تعذر البحث: {e(r['error'])}</p>"
    elif not r["count"]:
        inner = "<p>لا توجد سجلات بهذا الرقم.</p>"
    else:
        inner = f"<p>{e(r['note'])}</p>" if r["note"] else ""
        for i, row in enumerate(r["rows"][:MAX_CARDS]):
            cells = "".join(f"<div><dt>{e(c)}</dt><dd>{e(v)}</dd></div>" for c, v in zip(r["columns"], row) if v not in ("", None))
            inner += f"<details {'open' if i == 0 else ''}><summary>سجل {i + 1}</summary><dl>{cells}</dl></details>"
        if r["count"] > MAX_CARDS:
            inner += f"<p>المعروض أحدث {MAX_CARDS} من {r['count']}. الباقي في الجدول تحت.</p>"
    return f"<section class='fg {r['scope']}'><header>{head}</header>{inner}</section>".replace("\n", " ")


def search_view():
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
        st.markdown(found_html(r), unsafe_allow_html=True)
        if r["count"] > MAX_CARDS:
            with st.expander(f"كل السجلات في جدول ({r['count']})"):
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
    _VISUAL(data=pull_args("visual"), key="visual", default=None)


def pull_args(key):
    """يعالج آخر طلب من الصفحة (visual أو overview) ويعيد ما يُرسل إليها."""
    can_odoo = me.can("odoo_pull") and bool(me.banks)
    val, kr, kn = st.session_state.get(key), key + "_req", key + "_nonce"
    req = st.session_state.get(kr) or {}
    if isinstance(val, dict) and val.get("nonce") != st.session_state.get(kn):
        st.session_state[kn] = val.get("nonce")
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
        elif val.get("kind") == "label":     # تقييم إفادات ملف Excel مرفوع في Overview
            req = {"req": val.get("req")}
            try:
                m = activity_model.get()
                req["labels"] = [int(m.prob(n) >= 0.5) for n in list(val.get("notes") or [])[:200_000]]
            except Exception as e:
                req["error"] = "تعذر تقييم الإفادات: " + type(e).__name__
        elif val.get("kind") == "got" and val.get("req") == req.get("req"):
            req = {}
        st.session_state[kr] = req
    # tick يتغير مع كل طلب: Streamlit لا يرسل للصفحة بيانات مطابقة لآخر مرة، فيتوقف سؤالها عن التقدم
    args = {"tick": st.session_state.get(kn), "perm": {"odoo": can_odoo, "download": me.can("download"), "banks": {b: R.BANKS[b] for b in me.banks}}}
    if "labels" in req:
        args["job"] = {"req": req["req"], "state": "done", "labels": req["labels"]}
    elif req.get("req"):
        job = visual_data.status(req.get("key")) or {"state": "error", "error": req.get("error") or "انتهى السحب السابق. أعد المحاولة."}
        args["job"] = {"req": req["req"], "state": job["state"], "done": job.get("done", 0), "total": job.get("total", 0), "error": job.get("error", "")}
        if job["state"] == "done":
            args["payload"] = job["payload"]
    return args


@st.fragment
def overview_tab():
    refresh_me()
    if not me.can("tab_overview"):
        st.rerun()
    _OVERVIEW(data=pull_args("overview"), key="overview", default=None)


# ---------- المحصلين ----------
def collector_tree():
    """البنوك والمشرفون والمحصلون المسموحون للمستخدم الحالي فقط."""
    w, out = me.who, {}
    for b in me.banks:
        sups = roster.get().get(b, [])
        if w["type"] == "all":
            mine = [{"name": s["name"], "full": True, "members": s["members"]} for s in sups]
        elif w.get("bank") != b:
            continue
        elif w["type"] == "team":
            mine = [{"name": s["name"], "full": True, "members": s["members"]} for s in sups if roster.key(s["name"]) == roster.key(w["name"])]
        elif w["type"] == "self":
            mine = [{"name": roster.supervisor_of(b, w["name"]) or "بدون مشرف", "full": False, "members": [roster.bare(w["name"])]}]
        else:
            continue
        if mine:
            out[b] = {"name": R.BANKS[b], "sups": mine}
    return out


def collector_ok(tree, bank, sup, who):
    s = next((x for x in tree.get(bank, {}).get("sups", []) if x["name"] == sup), None)
    if not s:
        return False
    return roster.key(who) in [roster.key(m) for m in s["members"]] if who else s["full"]


@st.fragment
def collectors_tab():
    refresh_me()
    if not me.can("tab_collectors"):
        st.rerun()
    tree = collector_tree()
    args = {"tree": tree, "can": me.can("download")}
    val = st.session_state.get("collect")
    if isinstance(val, dict) and val.get("nonce") != st.session_state.get("col_nonce"):
        st.session_state["col_nonce"] = val.get("nonce")
        kind = val.get("kind")
        if kind == "got":
            st.session_state.pop("col_file", None)
        elif kind in ("open", "refresh", "get"):
            bank, sup, who = (str(val.get(k) or "") for k in ("bank", "sup", "who"))
            allowed = collector_ok(tree, bank, sup, who)
            if allowed and kind != "get":
                st.session_state["col_view"] = (bank, sup, who)
                if os.getenv("ODOO_URL") and (kind == "refresh" or board.stale(bank)):
                    board.refresh(bank, auto=kind == "open")
            elif kind == "get":
                f = {"req": val.get("req")}
                try:
                    if not allowed or not me.can("download"):
                        raise R.ReportError("لا تملك صلاحية تحميل هذا التقرير.")
                    name, data = board.excel(bank, str(val.get("report", "")), sup, who)
                    f.update(name=name, b64=base64.b64encode(data).decode())
                except (R.ReportError, KeyError) as e:
                    f["error"] = str(e)
                st.session_state["col_file"] = f
    view = st.session_state.get("col_view")
    if view and collector_ok(tree, *view):
        args.update(key="|".join(view), cards=board.cards(*view), job=board.job(view[0]))
    args["tick"] = st.session_state.get("col_nonce")
    if st.session_state.get("col_file"):
        args["file"] = st.session_state["col_file"]
    _COLLECT(data=args, key="collect", default=None)


# ---------- أداء المحصلين ----------
def performance_scope(bank):
    """مفاتيح المحصلين المسموحين في هذا البنك: None = كل البنك، ومجموعة فارغة = لا شيء."""
    w = me.who
    if w["type"] not in ("self", "team"):
        return None
    if w["bank"] != bank:
        return set()
    return {roster.key(w["name"])} if w["type"] == "self" else set(roster.team(bank, w["name"]))


@st.fragment
def performance_tab():
    refresh_me()
    if not me.can("tab_performance"):
        st.rerun()
    performance_page("perf", "team")


@st.fragment
def supervisors_tab():
    refresh_me()
    if not sees_supervisors():
        st.rerun()
    performance_page("sups", "sups")


def sees_supervisors():
    """المقارنة لبنك الرياض، ولا تظهر لحساب مرتبط بمحصل واحد."""
    return me.can("tab_supervisors") and "RIB" in me.banks and me.who["type"] != "self"


def performance_page(key, page):
    """key: بادئة مفاتيح الجلسة. page: أداء المحصلين (team) أو المشرفين (sups)."""
    ss = st.session_state
    scope = {b: performance_scope(b) for b in me.banks}
    banks = {b: R.BANKS[b] for b in me.banks if (scope[b] is None or scope[b]) and (page == "team" or b == "RIB")}
    can_odoo = me.can("odoo_pull")
    val, req = ss.get(key), ss.get(key + "_req") or {}
    kept = ss.setdefault(key + "_res", {})      # آخر نتيجة لكل بنك، مع نطاق الصلاحية الذي حُسبت به
    for b in [b for b, (sc, _) in kept.items() if b not in banks or sc != scope[b]]:
        kept.pop(b)
    if isinstance(val, dict) and val.get("nonce") != ss.get(key + "_nonce"):
        ss[key + "_nonce"] = val.get("nonce")
        kind, bank = val.get("kind"), str(val.get("bank", ""))
        if kind == "run":
            req = {"req": val.get("req"), "bank": bank, "scope": scope.get(bank)}
            try:
                if bank not in banks:
                    raise R.ReportError("لا تملك صلاحية هذا البنك.")
                files = {k: list((val.get("files") or {}).get(k) or [])[:12] for k in ("pay", "act")} if val.get("src") == "excel" else None
                if files and page == "team" and not files["act"]:
                    raise R.ReportError("ارفع شيت النشاط.")
                if not files and not can_odoo:
                    raise R.ReportError("لا تملك صلاحية السحب من Odoo.")
                req["job"] = performance.start(bank, _as_date(val.get("from")), _as_date(val.get("to")), files, scope[bank])
            except R.ReportError as e:
                req["error"] = str(e)
        elif kind == "xlsx":
            f = {"req": val.get("req")}
            try:
                if bank not in kept or not me.can("download"):
                    raise R.ReportError("لا تملك صلاحية التحميل، أو التقرير محتاج يتسحب من جديد.")
                name, data = performance.excel(kept[bank][1], bool(val.get("jad")), page)
                f.update(name=name, b64=base64.b64encode(data).decode())
            except R.ReportError as e:
                f["error"] = str(e)
            ss[key + "_file"] = f
        elif kind == "got":
            ss.pop(key + "_file", None)
            if val.get("req") == req.get("req"):
                req = {}
        ss[key + "_req"] = req
    args = {"tick": ss.get(key + "_nonce"), "perm": {"odoo": can_odoo, "download": me.can("download"), "banks": banks}}
    if req.get("req"):
        job = performance.status(req.get("job")) or {"state": "error", "error": req.get("error") or "انتهى الطلب السابق. أعد المحاولة."}
        if job["state"] == "done" and scope.get(req["bank"], set()) == req["scope"]:
            kept[req["bank"]] = (req["scope"], job["result"])
        args["job"] = {"req": req["req"], **{k: job.get(k) or "" for k in ("state", "step", "done", "total", "error")}}
    args["page"] = page
    args["results"] = {b: r if page == "sups" else {k: v for k, v in r.items() if k not in ("sups", "kinds")} for b, (_, r) in kept.items()}
    if ss.get(key + "_file"):
        args["file"] = ss[key + "_file"]
    (_SUPS if page == "sups" else _PERF)(data=args, key=key, default=None)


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
            st.info("لا توجد جداول نشطة. اطلبها من السكرتيرة في تليجرام.")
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


def more_button(last):
    """ملف التفاصيل: الشيتات الزيادة عن التقرير وملخصه."""
    if last.get("more"):
        st.download_button("تحميل التفاصيل الإضافية", last["more"], file_name="details_" + last["filename"], mime=MIME, key="dl_more")


def clear_report():
    for k in ("last", "raw", "pull_info", "act_in", "act_learn", "reb"):
        st.session_state.pop(k, None)


CLIENT_HELP = {
    "coverage": "العملاء اللي كل حساباتهم من غير حالة. لو حساب واحد عليه حالة يبقى العميل متغطى. الحالة من Main State في الرياض وSub State في ساب.",
    "conflict": "العملاء اللي عندهم أكثر من حساب، والحالات المكتوبة على الحسابات مختلفة.",
    "partial": "العملاء اللي عندهم حساب عليه حالة وحساب تاني فاضي.",
}


def run_report_view(kind):
    if kind == "pack":
        pack_view()
        return
    if kind in R.REBALANCE:
        rebalance_view(kind)
        return
    if kind == "activity":
        activity_view()
        return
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
    if kind in CLIENT_HELP:
        st.markdown(CLIENT_HELP[kind])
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
            more_button(last)
        if last.get("summary") is not None and kind in R.CLIENT:
            st.dataframe(last["summary"], width="stretch", hide_index=True)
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


REB_HELP = {
    "rotation": "كل عميل بيروح بكل حساباته لمحصل جديد غير اللي كان معاه، والمحصلين بيبقوا متساويين في عدد العملاء، وأقرب ما يمكن في المبلغ المتبقي والحالات والمنتجات.",
    "balance": "بيتنقل أقل عدد عملاء يخلي المحصلين متساويين في العدد والمبلغ المتبقي والحالات والمنتجات. أي عميل له سداد بيفضل مع محصله.",
}


def rebalance_view(kind):
    """التدوير والمساواة: تحميل المحفظة، ثم الاختيارات، ثم التوزيع."""
    ss = st.session_state
    h1, h2 = st.columns([5, 1.3], vertical_alignment="center")
    h1.markdown(f"### {R.SPEC[kind]['title']}")
    if h2.button("رجوع للتقارير", width="stretch", key="rep_back"):
        clear_report()
        ss.pop("rep_open", None)
        rerun_here()
    st.markdown(REB_HELP[kind])
    f1, f2 = st.columns(2)
    src = f1.radio("هات البيانات من", ["شيت Excel"] + (["Odoo"] if me.can("odoo_pull") else []), horizontal=True, key=f"src_{kind}")
    bank = f2.radio("البنك", me.banks, format_func=lambda b: R.BANKS[b], horizontal=True, key=f"bank_{kind}")
    fl = st.file_uploader("شيت المحفظة", type=["xlsx", "xls", "csv"], key=f"file_{kind}") if src != "Odoo" else None
    if st.button("سحب المحفظة من Odoo" if src == "Odoo" else "قراءة الشيت", disabled=src != "Odoo" and not fl, key="reb_load"):
        clear_report()
        try:
            with st.spinner("جارٍ تجهيز البيانات…"):
                paid = None
                if src == "Odoo":
                    df, _ = Odoo().pull(bank)
                    if kind == "balance" and R.find_col(df, "Payment") is None:
                        cols, rows, _ = S.pull_screen("payments", bank, date(2015, 1, 1), datetime.now(TZ).date())
                        paid = rebalance.paid_ids(pd.DataFrame(rows, columns=cols)) if rows else set()
                else:
                    df = R._read_files([(fl.name, fl.getvalue())], R.required_columns(kind, bank))[0][2]
                ss["reb"] = {"n": time.time(), "kind": kind, "bank": bank, "df": df, "src": "Odoo" if src == "Odoo" else "Excel", "people": rebalance.collectors(df, bank), "paid": paid,
                             "need_paid": kind == "balance" and paid is None and R.find_col(df, "Payment") is None}
        except (R.ReportError, OdooError) as e:
            st.error(str(e))
        except Exception as e:
            st.error("خطأ غير متوقع: " + type(e).__name__)
    reb = ss.get("reb")
    if not reb or reb["kind"] != kind or reb["bank"] != bank:
        return
    st.success(f"تم تحميل {len(reb['df'])} حساب ل{R.BANKS[bank]}.")
    people = {p["key"]: p for p in reb["people"]}
    who = st.multiselect("المحصلين اللي هيتوزع عليهم" if kind == "rotation" else "المحصلين الداخلين في المساواة", list(people), default=[k for k, p in people.items() if p["default"]],
                         format_func=lambda k: f"{people[k]['name']} ({people[k]['n']} عميل)", key=f"reb_who_{reb['n']}")
    st.caption("لو شلت محصل من القائمة، عملاؤه هيتوزعوا على الباقيين ومش هيستلم حد." if kind == "rotation" else "المحصل اللي مش في القائمة عملاؤه مش بيتغيروا.")
    opts, ready = {"who": who, "paid": reb["paid"], "source": reb["src"]}, len(who) > 1
    teams = {}
    for k in who:
        teams.setdefault(roster.key(people[k]["sup"]), []).append(k)
    if len(teams) > 1:
        scope = st.radio("التوزيع يكون على مين؟", ["bank", "team"], index=None, horizontal=True, key=f"reb_scope_{reb['n']}",
                         format_func={"bank": "كل محصلين البنك (العميل ممكن يروح لمشرف تاني)", "team": "كل مشرف جوه فريقه بس"}.get)
        opts["scope"], ready = scope, ready and scope is not None
        if scope == "team":
            st.caption("المساواة هتبقى جوه كل فريق لوحده: " + "، ".join(f"{roster.bare(people[v[0]]['sup']) or 'بدون مشرف'} ({len(v)} محصل)" for v in teams.values()))
            if kind == "rotation" and any(len(v) == 1 for v in teams.values()):
                st.warning("في فريق فيه محصل واحد بس، فعملاؤه مش هيلاقوا محصل جديد جوه الفريق وهيفضلوا معاه.")
    if kind == "rotation":
        ans = st.radio("في عملاء احتفاظ (يفضلوا مع محصلهم وما يدخلوش التدوير)؟", ["لا", "أيوه، هرفع الشيت"], index=None, horizontal=True, key=f"reb_keep_{reb['n']}")
        ready = ready and ans is not None
        if ans and ans != "لا":
            kf = st.file_uploader("شيت عملاء الاحتفاظ: هوية العميل واسم المحصل (أي أسماء أعمدة)", type=["xlsx", "xls", "csv"], accept_multiple_files=True, key="reb_keep_file")
            opts["count_keep"] = st.checkbox("احسب عملاء الاحتفاظ ضمن المساواة (اللي عنده احتفاظ أكثر يستلم جداد أقل)", key="reb_count")
            opts["keep"] = [(f.name, f.getvalue()) for f in kf or []]
            ready = ready and bool(kf)
    elif reb["need_paid"]:
        st.warning("مفيش عمود Payment في الشيت. ارفع شيت السدادات (فيه Debitor و Payment) عشان اللي سدد يفضل مع محصله.")
        pf = st.file_uploader("شيت السدادات", type=["xlsx", "xls", "csv"], key="reb_paid_file")
        ready = ready and bool(pf)
    if st.button("شغّل " + R.SPEC[kind]["title"], disabled=not ready, type="primary", key="reb_go"):
        ss.pop("last", None)
        try:
            with st.spinner("جارٍ توزيع العملاء، ممكن ياخد دقيقة…"):
                if kind == "balance" and reb["need_paid"]:
                    opts["paid"] = rebalance.paid_ids(R._read_files([(pf.name, pf.getvalue())], ["Debitor", "Payment"])[0][2])
                res = R.run_report(kind, df=reb["df"], bank=bank, opts=opts)
                store.save_report(res, kind)
                ss["last"] = res
        except (R.ReportError, OdooError) as e:
            st.error(str(e))
        except Exception as e:
            st.error("خطأ غير متوقع: " + type(e).__name__)
    last = ss.get("last")
    if not last:
        return
    st.success(f"تقرير {last['title']} جاهز، وظهر في صفحة المحصلين. {last['notes'][0]}")
    if me.can("download"):
        st.download_button("⬇️ تحميل التقرير Excel", last["xlsx"], file_name=last["filename"], mime=MIME, key="dl_last", type="primary")
        more_button(last)
    st.dataframe(last["summary"], width="stretch", hide_index=True)
    for n in last["notes"][1:]:
        st.markdown("- " + n)
    with st.expander("خطوات الحساب"):
        st.text(last["text"])


def pack_view():
    """مجمع التقارير: اختيار التقارير أولًا، ثم المصدر، ثم ملف واحد."""
    ss = st.session_state
    h1, h2 = st.columns([5, 1.3], vertical_alignment="center")
    h1.markdown("### مجمع التقارير")
    if h2.button("رجوع للتقارير", width="stretch", key="rep_back"):
        clear_report()
        ss.pop("rep_open", None)
        rerun_here()
    bank = st.radio("البنك", me.banks, format_func=lambda b: R.BANKS[b], horizontal=True, key="pack_bank")
    ready, late = pack.choices(bank)
    c1, c2 = st.columns([5, 1.3], vertical_alignment="bottom")
    if c2.button("اختار الكل", width="stretch", key="pack_all"):
        ss[f"pack_pick_{bank}"] = ready
    pick = c1.pills("إيه التقارير اللي عايزها في المجمع؟", ready, selection_mode="multi", format_func=lambda k: R.SPEC[k]["title"], key=f"pack_pick_{bank}") or []
    if late:
        st.markdown("عشان تضيف " + " و".join(f"«{R.SPEC[k]['title']}»" for k in late) + "، شغّله الأول من صفحته، لأنه محتاج اختيارات منك.")
    if not pick:
        st.info("اختار تقرير واحد على الأقل عشان نكمل.")
        return
    port, calls = [k for k in pick if k in pack.PORTFOLIO], [k for k in pick if k in pack.CALLS]
    src, now, pf, cf, days = "شيت Excel", datetime.now(TZ).date(), None, [], (None, None)
    if port or calls:
        f1, f2 = st.columns(2)
        src = f1.radio("هات البيانات من", ["شيت Excel"] + (["Odoo"] if me.can("odoo_pull") else []), horizontal=True, key="pack_src")
        rdate = f2.date_input("تاريخ التقرير", value=now, key="pack_date")
        g1, g2 = st.columns(2)
        if src == "Odoo":
            if calls:
                days = g1.date_input("أيام المكالمات (من / إلى)", value=(now, now), max_value=now, key="pack_days")
        else:
            if port:
                pf = g1.file_uploader("شيت المحفظة: " + "، ".join(R.SPEC[k]["title"] for k in port), type=["xlsx", "xls", "csv"], key="pack_pf")
            if calls:
                cf = g2.file_uploader("شيت المكالمات (ممكن أكثر من ملف): " + "، ".join(R.SPEC[k]["title"] for k in calls), type=["xlsx", "xls", "csv"], accept_multiple_files=True, key="pack_cf")
    else:
        rdate = now
    ok = (not calls or len(days) == 2) if src == "Odoo" else (not port or pf) and (not calls or cf)
    if st.button("اسحب من Odoo واعمل المجمع" if src == "Odoo" else "اعمل المجمع", disabled=not ok, type="primary", key="pack_go"):
        clear_report()
        try:
            with st.spinner("جارٍ تجهيز المجمع، ممكن ياخد كام دقيقة…"):
                pdf = cdf = None
                if src == "Odoo":
                    pdf = Odoo().pull(bank)[0] if port else None
                    cdf = board.fetch("activity", bank, tuple(days))[0] if calls else None
                else:
                    pdf = R._read_files([(pf.name, pf.getvalue())], ["Debitor", "Salesperson"])[0][2] if port else None
                    if calls:
                        got = R._read_files([(f.name, f.getvalue()) for f in cf], ["Created on", "Created by"])
                        best = {}                   # أكبر شيت مكالمات من كل ملف
                        for name, _, d in got:
                            if name not in best or len(d) > len(best[name]):
                                best[name] = d
                        cdf = pd.concat(best.values(), ignore_index=True)
                res = pack.run(pick, bank, rdate, pdf, cdf, "Odoo" if src == "Odoo" else "Excel")
                store.save_report(res, "pack")
                ss["last"] = res
        except (R.ReportError, OdooError) as e:
            st.error(str(e))
        except Exception as e:
            st.error("خطأ غير متوقع: " + type(e).__name__)
    last = ss.get("last")
    if not last or "pivot" not in last or last["bank"] != bank:
        return
    st.success(f"المجمع جاهز: {len(last['pivot'])} تقارير في {last['rows']} صف.")
    if me.can("download"):
        st.download_button("⬇️ تحميل المجمع Excel", last["xlsx"], file_name=last["filename"], mime=MIME, key="dl_last", type="primary")
    st.dataframe(pd.DataFrame([[r["title"], r["n"], r["amt"]] for r in last["pivot"]], columns=["اسم التقرير", "عدد العملاء", "المبلغ المتبقي"]), width="stretch", hide_index=True,
                 column_config={"المبلغ المتبقي": st.column_config.NumberColumn(format="localized")})
    for n in last["notes"]:
        st.markdown("- " + n.replace("\n", " "))


PERIODS = {"اليوم كله": (None, None), "الفترة الأولى (لحد 11:59)": (dtime(0, 0), dtime(11, 59)), "الفترة الثانية (من 12:00)": (dtime(12, 0), dtime(23, 59)), "أحدد الساعة": None}


def activity_view():
    """تقرير النشاط: الفترة بالساعة، ثم التقييم والملخص، ثم مراجعة الإفادات المشكوك فيها."""
    h1, h2 = st.columns([5, 1.3], vertical_alignment="center")
    h1.markdown("### النشاط")
    if h2.button("رجوع للتقارير", width="stretch", key="rep_back"):
        clear_report()
        st.session_state.pop("rep_open", None)
        rerun_here()
    now = datetime.now(TZ).date()
    f1, f2 = st.columns(2)
    src = f1.radio("هات البيانات من", ["شيت Excel"] + (["Odoo"] if me.can("odoo_pull") else []), horizontal=True, key="act_src")
    bank = f2.radio("البنك", me.banks, format_func=lambda b: R.BANKS[b], horizontal=True, key="act_bank")
    pick = st.radio("الفترة من الساعة كام لحد الساعة كام؟ (من عمود Created on)", list(PERIODS), horizontal=True, key="act_period")
    t1, t2 = PERIODS[pick] or (None, None)
    if PERIODS[pick] is None:
        c1, c2 = st.columns(2)
        t1 = c1.time_input("من الساعة", value=dtime(8, 0), step=300, key="act_t1")
        t2 = c2.time_input("لحد الساعة (الدقيقة كلها محسوبة)", value=dtime(12, 0), step=300, key="act_t2")
    fl, days = None, None
    if src == "Odoo":
        days = st.date_input("الأيام (من / إلى)", value=(now, now), max_value=now, key="act_days")
    else:
        fl = st.file_uploader("ملف سجل المكالمات", type=["xlsx", "xls", "csv"], key="act_file")
    ready = bool(fl) if src != "Odoo" else isinstance(days, tuple) and len(days) == 2
    if st.button("سحب من Odoo وإنشاء التقرير" if src == "Odoo" else "تشغيل التقرير", disabled=not ready, key="act_go"):
        clear_report()
        try:
            if src == "Odoo":
                with st.spinner("جارٍ السحب من Odoo…"):
                    df, meta = board.fetch("activity", bank, tuple(days))
                st.session_state["pull_info"] = meta
                given = {"df": df}
            else:
                given = {"files": [(fl.name, fl.getvalue())]}
            st.session_state["act_in"] = {**given, "bank": bank, "t1": t1, "t2": t2}
            run_activity()
        except (R.ReportError, OdooError, db.DBError) as e:
            st.error(str(e))
        except Exception as e:
            st.error("خطأ غير متوقع: " + type(e).__name__)
    info, last = st.session_state.get("pull_info"), st.session_state.get("last")
    if last and last.get("summary") is not None:
        st.success(f"التقرير جاهز. الصفوف قبل الفلتر: {last['log'][0][1]}، وبعده: {last['rows']}.")
        if me.can("download"):
            st.download_button("⬇️ تحميل التقرير Excel", last["xlsx"], file_name=last["filename"], mime=MIME, key="dl_last", type="primary")
            more_button(last)
        st.dataframe(last["summary"], width="stretch", hide_index=True)
        for n in last["notes"]:
            st.caption(n)
        if info:
            st.caption(f"تم سحب {info['records']} مكالمة من Odoo. {info['template']}")
        doubt_editor(last["doubt"])
    model_panel()


def run_activity():
    given = st.session_state["act_in"]
    with st.spinner("جارٍ تقييم الإفادات وإنشاء التقرير…"):
        res = R.run_report("activity", **given)
    store.save_report(res, "activity")
    st.session_state["last"] = res


def doubt_editor(doubt):
    if not doubt:
        st.info("لا توجد إفادات مشكوك فيها في الفترة دي.")
        return
    st.markdown(f"#### إفادات محتاجة رأيك ({len(doubt)})")
    if not me.admin:
        st.caption("النموذج غير متأكد منها. المدير هو اللي يحدد تقييمها، وهي موجودة في ملف التفاصيل الإضافية.")
        return
    st.caption("النموذج غير متأكد منها. اختار التقييم الصح، وإجابتك هتبقى قاعدة على كل إفادة بنفس النص في كل التقارير الجاية.")
    df = pd.DataFrame([[t, n, round(p * 100), "ناجحة" if y else "غير ناجحة", None] for t, n, p, y in doubt[:200]],
                      columns=["الإفادة", "عدد المرات", "احتمال النجاح %", "تقييم النموذج", "رأيك"])
    vote(df, f"doubt_{len(doubt)}_{hash(doubt[0][0])}", "احفظ إجاباتي وأعد حساب التقرير")


def vote(df, key, label):
    """جدول إفادات بعمود «رأيك». الإجابة تصبح قاعدة لكل إفادة بنفس النص."""
    out = st.data_editor(df, width="stretch", hide_index=True, disabled=[c for c in df.columns if c != "رأيك"], key=key,
                         column_config={"رأيك": st.column_config.SelectboxColumn(options=["ناجحة", "غير ناجحة"]), "الإفادة": st.column_config.TextColumn(width="large")})
    if st.button(label, key=key + "_save"):
        got = [(t, v == "ناجحة") for t, v in zip(out["الإفادة"], out["رأيك"]) if v in ("ناجحة", "غير ناجحة")]
        if not got:
            st.warning("اختار رأيك في إفادة واحدة على الأقل.")
            return
        try:
            activity_model.answer(got)
            if st.session_state.get("act_in"):
                run_activity()
            rerun_here()
        except (R.ReportError, db.DBError) as e:
            st.error(str(e))


def model_panel():
    """دقة النموذج وتعليمه من ملفات جديدة (المدير فقط)."""
    m = activity_model.get()
    with st.expander("دقة التقييم وتعليم النموذج"):
        files = m.info.get("files", [])
        st.dataframe(pd.DataFrame([[f["name"], f["n"], f["acc"]] for f in files], columns=["ملف التدريب", "عدد المكالمات", "الدقة قبل ما يتعلم منه %"]),
                     width="stretch", hide_index=True)
        st.caption(f"كل رقم مقيس على ملف النموذج ماكانش شافه. إجاباتك المحفوظة: {len(m.answers)}."
                   + ("" if db.enabled() else " الحفظ مؤقت بدون DATABASE_URL."))
        if not me.admin:
            return
        up = st.file_uploader("ملف تدريب جديد (الناجحة بخلفية صفراء في Notes، أو عمود «المكالمات الناجحة» فيه 1 و0)", type=["xlsx"], key="act_train")
        if up and st.button("قِس الدقة وعلّم النموذج", key="act_learn_go"):
            try:
                items, how = activity.training_items(up.getvalue())
                with st.spinner("جارٍ القياس والتعلم…"):
                    st.session_state["act_learn"] = {**activity_model.learn(items, up.name[:60]), "how": how, "bad": activity.conflicts(items)}
            except (R.ReportError, db.DBError) as e:
                st.error(str(e))
        x = st.session_state.get("act_learn")
        if x:
            if x["seen"]:
                st.info("الملف ده النموذج اتعلم منه قبل كده، فالرقم مش مقياس حقيقي للدقة ولم يتعلم منه مرة تانية.")
            c = st.columns(5)
            for col, (k, v) in zip(c, (("الدقة", f"{x['acc']:.1f}%"), ("بعد استبعاد المكرر", f"{x['adj']:.1f}%"), ("إفادات غلط", x["wrong"]), ("مدى التأكد", f"{x['conf']:.1f}%"), ("مشكوك فيها", x["unsure"]))):
                col.metric(k, v)
            st.caption(f"طريقة التعليم في الملف: {x['how']}. عدد المكالمات {x['n']}، منها {x['pos']} ناجحة.")
            if x["wrong_list"]:
                st.dataframe(pd.DataFrame([[t, n, "ناجحة" if y else "غير ناجحة", round(p * 100)] for t, n, y, p in x["wrong_list"]],
                                          columns=["إفادة غلط فيها", "عدد المرات", "تقييمك", "احتمال النجاح عند النموذج %"]), width="stretch", hide_index=True)
            if x["bad"]:
                st.warning("إفادات متناقضة: نفس النص معلّم مرة ناجحة ومرة لأ. اختار التقييم الصح.")
                vote(pd.DataFrame([[t, p, n, None] for t, p, n in x["bad"]], columns=["الإفادة", "مرات ناجحة", "مرات غير ناجحة", "رأيك"]), "clash", "احفظ إجاباتي")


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
def access_picker(prefix, perms, banks, who):
    """اختيار البنوك والصلاحيات ومن يظهر في صفحة المحصلين. يعيد (صلاحيات، بنوك، مين)."""
    got_banks = st.multiselect("البنوك المسموحة", list(R.BANKS), default=banks, format_func=lambda b: R.BANKS[b], key=prefix + "banks", placeholder="اختر البنوك")
    c1, c2 = st.columns(2)
    out = []
    for col, title, group in ((c1, "يشوف إيه", auth.VIEW), (c2, "يعمل إيه", auth.DO)):
        col.markdown(f"**{title}**")
        out += [p for p, label in group.items() if col.checkbox(label, value=p in perms, key=f"{prefix}p_{p}")]
    c1, c2 = st.columns(2)
    types = list(auth.WHO_TYPES)
    t = c1.selectbox("يشوف مين في صفحة المحصلين؟", types, index=types.index(who["type"]), format_func=auth.WHO_TYPES.get, key=prefix + "who_t")
    people = [("self", b, m) for b, _, m in roster.rows() if m] + [("team", b, s["name"]) for b, ss in roster.get().items() for s in ss]
    now = (who["type"], who.get("bank"), who.get("name"))
    if now[1] and now not in people:
        people.append(now)
    names = [None] + people
    p = c2.selectbox("هو مين؟ (لو محصل أو مشرف)", names, index=names.index(now) if now in names else 0, key=prefix + "who_n",
                     format_func=lambda x: "اختار الاسم" if x is None else f"{x[2]} ({'مشرف' if x[0] == 'team' else 'محصل'}، {R.BANKS[x[1]]})")
    if t in ("self", "team"):
        if p is None or p[0] != t:
            return out, got_banks, {"type": "none"}
        return out, got_banks, {"type": t, "bank": p[1], "name": p[2]}
    return out, got_banks, {"type": t}


def show_credentials():
    new = st.session_state.get("new_cred")
    if new:
        st.success("انسخ البيانات الآن وأرسلها للمشرف. كلمة المرور لا تظهر مرة أخرى.")
        st.code(f"اسم المستخدم: {new[0]}\nكلمة المرور: {new[1]}", language=None)
        if st.button("تم، أخفِ البيانات"):
            st.session_state.pop("new_cred", None)
            st.rerun()


def team_editor():
    """البنوك والمشرفون والمحصلون: مصدر أسماء صفحة المحصلين."""
    with st.expander("فريق التحصيل (المشرفين والمحصلين)"):
        st.caption("عدّل الاسم في مكانه، أو ضيف صف جديد في آخر الجدول، أو احذف صف. الأسماء لازم تكون زي Odoo، والبادئة RIB II والمسافات وحالة الحروف مش مهمة.")
        df = pd.DataFrame([[R.BANKS[b], s, m] for b, s, m in roster.rows()], columns=["البنك", "المشرف", "المحصل"])
        out = st.data_editor(df, num_rows="dynamic", width="stretch", hide_index=True, key="team_ed",
                             column_config={"البنك": st.column_config.SelectboxColumn(options=list(R.BANKS.values()), required=True)})
        if st.button("حفظ الفريق", key="team_save"):
            code = {v: k for k, v in R.BANKS.items()}
            try:
                roster.save([(code.get(b), s or "", m or "") for b, s, m in out.fillna("").itertuples(index=False)])
                st.session_state.pop("team_ed", None)
                st.rerun()
            except (ValueError, db.DBError) as e:
                st.error(str(e))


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
    team_editor()
    with st.expander("➕ إضافة مستخدم (مشرف أو محصل)", expanded=not users):
        preset = st.selectbox("نموذج صلاحيات جاهز (تقدر تعدّل عليه)", list(auth.PRESETS), key="nu_preset")
        with st.form("nu_form", border=False):   # نموذج واحد: كل القيم تصل معًا عند الضغط
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("الاسم", key="nu_name", placeholder="مثال: عبدالله جلال")
            uname = c2.text_input("اسم المستخدم للدخول", key="nu_user", placeholder="مثال: abdullah")
            pw = c3.text_input("كلمة المرور (اتركها فارغة لتوليدها)", key="nu_pw", type="password")
            start_who = {"type": {"مشرف كامل": "all", "محصل (تقاريره فقط)": "self", "مشرف (تقارير فريقه فقط)": "team"}.get(preset, "none")}
            perms, banks, who = access_picker(f"nu{list(auth.PRESETS).index(preset)}_", auth.PRESETS[preset], list(R.BANKS), start_who)
            go = st.form_submit_button("إنشاء الحساب")
        if go:
            pw = pw or auth.new_password()
            try:
                st.session_state["new_cred"] = (auth.create_user(uname, name, pw, perms, banks, who), pw)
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
                perms, banks, who = access_picker(k, u["perms"], u["banks"], u["who"])
                save = st.form_submit_button("حفظ التعديلات")
            b2, b3 = st.columns(2)
            try:
                if save:
                    auth.update_user(u["username"], shown, perms, banks, active, who)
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
                  "USERS_JSON", "DATABASE_URL", "ODOO_PAYMENTS_MODEL", "ODOO_ACTIVITY_MODEL", "ODOO_ID_FIELD",
                  "ODOO_PAYMENTS_TEMPLATE", "ODOO_ACTIVITY_TEMPLATE"):
            st.write(f"{k}: {'موجود' if os.environ.get(k) else 'غير موجود'}")
    st.caption("البوتات تستلم الأوامر من تليجرام. قد تتوقف عند نوم التطبيق، وتُمسح المهام عند إعادة التشغيل.")


# ============ الصفحة ============
c1, c2, c3 = st.columns([6, 1, 1], vertical_alignment="center")
c1.markdown("### 🏦 إجادة · البنك الافتراضي" + ("" if me.admin else f" | {me.name}"))
if c2.button("تحديث", width="stretch"):
    st.rerun()
if c3.button("خروج", width="stretch"):
    sign_out()

PAGES = [
    ("🏦 البنك ثلاثي الأبعاد", me.can("tab_bank"), bank_tab),
    ("📌 Overview", me.can("tab_overview"), overview_tab),
    ("🧑‍💼 المحصلين", me.can("tab_collectors"), collectors_tab),
    ("🏆 أداء المحصلين", me.can("tab_performance"), performance_tab),
    ("👔 المشرفين", sees_supervisors(), supervisors_tab),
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

import os
import time

import streamlit as st

st.set_page_config(page_title="EJADA Virtual Bank", layout="wide")

# تمرير الأسرار من Streamlit Secrets إلى متغيرات البيئة (لا تُعرض أبدا)
for k in list(st.secrets):
    if isinstance(st.secrets[k], (str, int)):
        os.environ[k] = str(st.secrets[k])

from bots.run_bots import count_tasks, start_background  # noqa: E402


@st.cache_resource
def boot():
    return start_background()


status = boot()

st.title("EJADA Virtual Bank")
st.subheader("حالة بوتات تليجرام")
if status.get("running", []):
    st.success("تعمل الآن: " + "، ".join(status.get("running", [])))
else:
    st.warning("لا يوجد موظف يعمل حاليًا.")
if status.get("skipped", []):
    st.info("بدون توكن: " + "، ".join(status.get("skipped", [])))
if status.get("failed", []):
    st.error("توكن غير صالح أو تعذر التشغيل: " + "، ".join(status.get("failed", [])))
if status.get("error"):
    st.error("خطأ: " + str(status.get("error")))
if not status.get("running", []) and not status.get("failed", []) and not status.get("error"):
    n = st.session_state.get("tries", 0)
    if n < 6:
        st.session_state["tries"] = n + 1
        st.info("جارٍ تشغيل البوتات...")
        time.sleep(3)
        st.rerun()
with st.expander("فحص صيغة الأسرار (لا يعرض أي قيمة)"):
    import re

    for k in ("OWNER_ID", "TOKEN_SARAH", "TOKEN_OMAR", "TOKEN_SAIF", "TOKEN_ABKARINO"):
        v = os.environ.get(k, "")
        if not v:
            st.write(f"{k}: غير موجود")
        elif k == "OWNER_ID":
            st.write(f"{k}: {'صيغة صحيحة' if v.strip().isdigit() else 'غير صحيح، يجب أن يكون أرقامًا فقط'}")
        else:
            ok = re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,45}", v.strip())
            st.write(f"{k}: الطول {len(v)}، الصيغة {'تبدو صحيحة' if ok else 'غير صحيحة'}")
    for k in ("ODOO_URL", "ODOO_DB", "ODOO_LOGIN", "ODOO_API_KEY"):
        st.write(f"{k}: {'موجود' if os.environ.get(k) else 'غير موجود'}")

st.divider()
st.header("التقارير")
_pw = os.environ.get("APP_PASSWORD", "")
if not _pw:
    st.warning("لحماية بيانات البنوك، أضف APP_PASSWORD في Secrets لتفعيل قسم التقارير.")
else:
    import hmac
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from services import reports as R, store

    _ok = hmac.compare_digest(st.text_input("كلمة المرور", type="password"), _pw)
    if not _ok:
        st.info("أدخل كلمة المرور لعرض التقارير.")
    else:
        t_run, t_lib, t_sch = st.tabs(["تشغيل تقرير", "المكتبة", "الجدولة"])
        with t_run:
            kind = st.selectbox("التقرير", list(R.SPEC), format_func=lambda k: R.SPEC[k]["title"])
            spec = R.SPEC[kind]
            bank = st.radio("البنك", list(R.BANKS), format_func=lambda b: R.BANKS[b], horizontal=True) if spec["bank"] else None
            rdate = st.date_input("تاريخ التقرير", value=datetime.now(ZoneInfo("Asia/Riyadh")).date()) if spec["date"] else None
            files = st.file_uploader("ملف Excel أو CSV", type=["xlsx", "xls", "csv"], accept_multiple_files=(kind == "wasted"))
            fl = files if isinstance(files, list) else ([files] if files else [])
            if st.button("تشغيل التقرير", disabled=not fl):
                try:
                    res = R.run_report(kind, files=[(f.name, f.getvalue()) for f in fl], bank=bank, rdate=rdate)
                    store.save_report(res, kind)
                    st.session_state["last"] = res
                except R.ReportError as e:
                    st.session_state.pop("last", None)
                    st.error(str(e))
                except Exception as e:
                    st.session_state.pop("last", None)
                    st.error("خطأ غير متوقع: " + type(e).__name__)
            last = st.session_state.get("last")
            if last:
                st.text(last["text"])
                st.download_button("تحميل Excel", last["xlsx"], file_name=last["filename"],
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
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
                nxt = datetime.fromtimestamp(s_["next_run"], ZoneInfo("Asia/Riyadh")).strftime("%Y-%m-%d %H:%M")
                st.write(f"{s_['id']}) {R.SPEC[s_['kind']]['title']} - {R.BANKS[s_['bank']]} إلى {', '.join(s_['to'])} | التالي {nxt}")
st.caption(f"عدد المهام المسجلة منذ آخر تشغيل: {count_tasks()}")
st.caption(
    "وضع اختبار: البوتات تستلم الأوامر وتسجلها فقط، ولا تنفذ تقارير بعد. "
    "قد تتوقف عند نوم التطبيق أو إعادة تشغيله، وتُمسح المهام وقتها."
)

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
st.caption(f"عدد المهام المسجلة منذ آخر تشغيل: {count_tasks()}")
st.caption(
    "وضع اختبار: البوتات تستلم الأوامر وتسجلها فقط، ولا تنفذ تقارير بعد. "
    "قد تتوقف عند نوم التطبيق أو إعادة تشغيله، وتُمسح المهام وقتها."
)

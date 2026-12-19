import os

import streamlit as st

st.set_page_config(page_title="EJADA Virtual Bank", layout="wide")

# تمرير الأسرار من Streamlit Secrets إلى متغيرات البيئة (لا تُعرض أبدا)
for k in ("OWNER_ID", "TOKEN_SARAH", "TOKEN_OMAR", "TOKEN_SAIF", "TOKEN_ABKARINO"):
    if k in st.secrets:
        os.environ[k] = str(st.secrets[k])

from bots.run_bots import count_tasks, start_background  # noqa: E402


@st.cache_resource
def boot():
    return start_background()


status = boot()

st.title("EJADA Virtual Bank")
st.subheader("حالة بوتات تليجرام")
if status["running"]:
    st.success("تعمل الآن: " + "، ".join(status["running"]))
else:
    st.warning("لا يوجد موظف يعمل حاليًا.")
if status["skipped"]:
    st.info("بدون توكن: " + "، ".join(status["skipped"]))
if status["failed"]:
    st.error("توكن غير صالح أو تعذر التشغيل: " + "، ".join(status["failed"]))
if status["error"]:
    st.error("خطأ: " + str(status["error"]))
st.caption(f"عدد المهام المسجلة منذ آخر تشغيل: {count_tasks()}")
st.caption(
    "وضع اختبار: البوتات تستلم الأوامر وتسجلها فقط، ولا تنفذ تقارير بعد. "
    "قد تتوقف عند نوم التطبيق أو إعادة تشغيله، وتُمسح المهام وقتها."
)

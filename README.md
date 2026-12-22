# EJADA Virtual Bank

تطبيق Streamlit: بنك افتراضي ثلاثي الأبعاد + بوتات تليجرام للموظفين + التقارير + Odoo.

## الملفات
- `app.py` — التطبيق (شاشة دخول بكلمة سر، المبنى ثلاثي الأبعاد، التقارير، حالة البوتات).
- `bots/run_bots.py` — بوتات تليجرام (سارة، عمر، سيف، عبكرينو).
- `services/` — محرك التقارير، الاتصال بـ Odoo (قراءة فقط)، التخزين، بريد Outlook، وفيه:
  - `odoo_screens.py` — البحث برقم الهوية في المحفظة والسدادات والنشاط، وسحب السدادات والنشاط.
  - `visual_data.py` — سحب بيانات تبويب Visual في الخلفية.
  - `auth.py` — المستخدمون والصلاحيات.
  - `chat.py` و`db.py` — الشات الجماعي والتخزين الدائم.
- `web/component/index.html` — صفحة المبنى ثلاثي الأبعاد (مكوّن ثنائي الاتجاه مع Streamlit).
- `web/login/index.html` — صفحة تسجيل الدخول.
- `web/reports/index.html` — شاشة التقارير الدائرية. أي تقرير يُضاف إلى `SPEC` في `services/reports.py` يظهر فيها تلقائيًا.
- `web/chat/index.html` — أيقونة ونافذة الشات.
- `web/visual/index.html` — صفحة اللوحات (Visual)، ومكتباتها في `web/visual/vendor/`.
- `web/component/models/` — موديلات الموظفين (GLB).

## الأسرار المطلوبة في Streamlit Secrets
```
APP_PASSWORD = "..."
OWNER_ID = "..."
TOKEN_SARAH = "..."
TOKEN_OMAR = "..."
TOKEN_SAIF = "..."
TOKEN_ABKARINO = "..."
ODOO_URL = "https://ejada.sa"
ODOO_LOGIN = "..."
ODOO_API_KEY = "..."
ODOO_COMPANY_IDS = "2"
```
Outlook (سارة): `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_SENDER`.
اختياري: `MAIL_PREVIEW = "1"` لإظهار معاينة قصيرة لنص الرسالة في تنبيهات الإيميل.
اختياري: `ODOO_DB`, `ODOO_ACTION_DOMAIN`, `TZ_NAME`, `ALLOW_FILE_TO_TELEGRAM`, و`MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_SENDER` (Outlook).

## البحث برقم الهوية
- تليجرام: `عمر ابحث عن 1012345678` ثم اختر الشاشة، أو مباشرة `عمر ابحث في السدادات عن 1012345678`.
- التطبيق: اضغط على عمر ثم تبويب «بحث»، أو من تبويب «بحث عن عميل».
- شاشتا السدادات والنشاط تُكتشفان تلقائيًا. لو ظهرت رسالة بعدم التعرف، افتح الشاشة في Odoo وانسخ ما بعد `model=` في الرابط وضعه في Secrets:
```
ODOO_PAYMENTS_MODEL = "..."
ODOO_ACTIVITY_MODEL = "..."
```
اختياري: `ODOO_ID_FIELD` (الاسم التقني لحقل ID Number).

## التخزين الدائم (الشات وحسابات المشرفين)
Streamlit Cloud يمسح ملفات التطبيق عند إعادة التشغيل، لذلك الشات والحسابات تُحفظ في قاعدة PostgreSQL خارجية:
1. أنشئ مشروعًا على Neon (neon.com) أو أي مزود PostgreSQL، وانسخ رابط الاتصال (Connection string).
2. ضعه في Secrets، مع الأسطر العادية وقبل أي قسم يبدأ بقوس:
```
DATABASE_URL = "postgresql://..."
```
3. أعد تشغيل التطبيق، ثم من تبويب «الموظفون والبوتات» اضغط «اختبار قاعدة البيانات».
الجداول تُنشأ تلقائيًا، والحسابات الموجودة في `USERS_JSON` تُنقل إليها مرة واحدة. بدون `DATABASE_URL` كل شيء يعمل، لكن الحفظ مؤقت.

## المستخدمون
- المدير: اسم المستخدم `admin` (أو قيمة `ADMIN_USER`) وكلمة المرور `APP_PASSWORD`. ترك الاسم فارغًا يعني المدير.
- المشرفون: من تبويب «المستخدمون». مع `DATABASE_URL` الحفظ تلقائي. بدونه: بعد أي تعديل انسخ سطر `USERS_JSON` إلى Secrets حتى لا تضيع الحسابات عند إعادة التشغيل.
  ضعه مع الأسطر العادية، قبل أي قسم يبدأ بقوس مثل `[name]`.

لا ترفع أي أسرار إلى GitHub.

# EJADA Virtual Bank

تطبيق Streamlit: بنك افتراضي ثلاثي الأبعاد + بوتات تليجرام للموظفين + التقارير + Odoo.

## الملفات
- `app.py` — التطبيق (شاشة دخول بكلمة سر، المبنى ثلاثي الأبعاد، التقارير، حالة البوتات).
- `bots/run_bots.py` — بوتات تليجرام (سارة، عمر، سيف، عبكرينو).
- `services/` — محرك التقارير، الاتصال بـ Odoo (قراءة فقط)، التخزين، بريد Outlook.
- `web/component/index.html` — صفحة المبنى ثلاثي الأبعاد (مكوّن ثنائي الاتجاه مع Streamlit).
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

لا ترفع أي أسرار إلى GitHub.

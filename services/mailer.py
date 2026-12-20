"""إرسال بريد Outlook عبر Microsoft Graph (تطبيق مسجّل في Azure، صلاحية Mail.Send).

الأسرار المطلوبة: MS_TENANT_ID و MS_CLIENT_ID و MS_CLIENT_SECRET و MS_SENDER (صندوق المرسل).
تنبيه: صلاحية Mail.Send من نوع Application تسمح بالإرسال من أي صندوق ما لم تُقيَّد
بسياسة Application Access Policy في Exchange، وننصح بتقييدها بصندوق واحد.
"""
import base64
import os

import httpx

MAX_ATTACH = 3_000_000  # حد الإرفاق المباشر في Graph تقريبًا


class MailError(Exception):
    pass


def configured():
    return all(os.getenv(k, "").strip() for k in ("MS_TENANT_ID", "MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_SENDER"))


def send_mail(to, cc, subject, body, attachment=None):
    if not configured():
        raise MailError("إعدادات Outlook ناقصة في Secrets: MS_TENANT_ID, MS_CLIENT_ID, MS_CLIENT_SECRET, MS_SENDER")
    if attachment and len(attachment[1]) > MAX_ATTACH:
        raise MailError("حجم المرفق أكبر من 3 ميجابايت، يلزم أسلوب إرسال آخر.")
    tenant = os.environ["MS_TENANT_ID"].strip()
    try:
        tok = httpx.post(
            f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
            data={"client_id": os.environ["MS_CLIENT_ID"].strip(), "client_secret": os.environ["MS_CLIENT_SECRET"].strip(),
                  "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"},
            timeout=30,
        )
    except httpx.HTTPError as e:
        raise MailError("تعذر الاتصال بـ Microsoft (" + type(e).__name__ + ")")
    if tok.status_code != 200:
        raise MailError("فشل الحصول على إذن Microsoft Graph، راجع بيانات التطبيق في Azure.")
    msg = {
        "subject": subject,
        "body": {"contentType": "Text", "content": body},
        "toRecipients": [{"emailAddress": {"address": a}} for a in to],
        "ccRecipients": [{"emailAddress": {"address": a}} for a in cc],
    }
    if attachment:
        msg["attachments"] = [{
            "@odata.type": "#microsoft.graph.fileAttachment", "name": attachment[0],
            "contentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "contentBytes": base64.b64encode(attachment[1]).decode(),
        }]
    sender = os.environ["MS_SENDER"].strip()
    try:
        r = httpx.post(
            f"https://graph.microsoft.com/v1.0/users/{sender}/sendMail",
            headers={"Authorization": "Bearer " + tok.json()["access_token"]},
            json={"message": msg, "saveToSentItems": True}, timeout=60,
        )
    except httpx.HTTPError as e:
        raise MailError("تعذر الاتصال بـ Microsoft Graph (" + type(e).__name__ + ")")
    if r.status_code != 202:
        raise MailError(f"رفض Microsoft Graph الإرسال (HTTP {r.status_code}).")

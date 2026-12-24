"""Outlook عبر Microsoft Graph (تطبيق مسجّل في Azure بصلاحيات Application).

الأسرار: MS_TENANT_ID و MS_CLIENT_ID و MS_CLIENT_SECRET و MS_SENDER (البريد الذي تُرسل منه السكرتيرة وتراقبه).
الصلاحيات: Mail.Send للإرسال و Mail.Read لقراءة الوارد (Application + موافقة المسؤول).
تنبيه: صلاحيات Application تشمل كل صناديق المؤسسة ما لم يُقيّدها مسؤول Exchange بسياسة Application Access Policy.
"""
import base64
import os
import time

import httpx

MAX_ATTACH = 3_000_000
GRAPH = "https://graph.microsoft.com/v1.0"
_tok = {"v": None, "exp": 0.0}


class MailError(Exception):
    pass


def configured():
    return all(os.getenv(k, "").strip() for k in ("MS_TENANT_ID", "MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_SENDER"))


def _req(method, url, **kw):
    try:
        return httpx.request(method, url, timeout=kw.pop("timeout", 30), **kw)
    except httpx.HTTPError as e:
        raise MailError("تعذر الاتصال بـ Microsoft (" + type(e).__name__ + ")")


def _token():
    if not configured():
        raise MailError("إعدادات Outlook ناقصة في Secrets: MS_TENANT_ID, MS_CLIENT_ID, MS_CLIENT_SECRET, MS_SENDER")
    if _tok["v"] and time.time() < _tok["exp"] - 120:
        return _tok["v"]
    r = _req("POST", f"https://login.microsoftonline.com/{os.environ['MS_TENANT_ID'].strip()}/oauth2/v2.0/token",
             data={"client_id": os.environ["MS_CLIENT_ID"].strip(), "client_secret": os.environ["MS_CLIENT_SECRET"].strip(),
                   "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"})
    if r.status_code != 200:
        raise MailError("فشل الحصول على إذن Microsoft Graph، راجع TENANT_ID وCLIENT_ID وقيمة السر في Azure.")
    j = r.json()
    _tok.update(v=j["access_token"], exp=time.time() + int(j.get("expires_in", 3000)))
    return _tok["v"]


def _graph(method, path, **kw):
    r = _req(method, GRAPH + path, headers={"Authorization": "Bearer " + _token()}, **kw)
    if r.status_code in (401, 403):
        raise MailError("لا توجد صلاحية كافية في Microsoft Graph (Mail.Send / Mail.Read)، أو لم تُمنح موافقة المسؤول بعد.")
    if r.status_code == 404:
        raise MailError("الصندوق MS_SENDER غير موجود، راجع عنوان البريد.")
    return r


def _sender():
    return os.environ["MS_SENDER"].strip()


def send_mail(to, cc, subject, body, attachment=None):
    if attachment and len(attachment[1]) > MAX_ATTACH:
        raise MailError("حجم المرفق أكبر من 3 ميجابايت، يلزم أسلوب إرسال آخر.")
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
    r = _graph("POST", f"/users/{_sender()}/sendMail", json={"message": msg, "saveToSentItems": True}, timeout=60)
    if r.status_code != 202:
        raise MailError(f"رفض Microsoft Graph الإرسال (HTTP {r.status_code}).")


def list_inbox_since(since_iso, top=25):
    """رسائل الوارد التي وصلت بعد وقت معيّن (UTC بصيغة 2026-01-01T10:00:00Z)، من الأقدم إلى الأحدث."""
    r = _graph("GET", f"/users/{_sender()}/mailFolders/inbox/messages", params={
        "$filter": f"receivedDateTime gt {since_iso}", "$orderby": "receivedDateTime asc", "$top": str(top),
        "$select": "id,subject,from,receivedDateTime,bodyPreview"})
    if r.status_code != 200:
        raise MailError(f"تعذر قراءة الوارد (HTTP {r.status_code}).")
    out = []
    for m in r.json().get("value", []):
        ea = ((m.get("from") or {}).get("emailAddress") or {})
        out.append({"id": m.get("id", ""), "subject": m.get("subject") or "", "name": ea.get("name") or "",
                    "addr": ea.get("address") or "", "received": m.get("receivedDateTime") or "",
                    "preview": m.get("bodyPreview") or ""})
    return out


def check_access():
    """يفحص الإذن وقراءة الوارد. الإرسال يُختبر بإرسال فعلي بعد موافقتك."""
    lines = []
    _token()
    lines.append("الإذن من Microsoft: ناجح")
    r = _graph("GET", f"/users/{_sender()}/mailFolders/inbox", params={"$select": "totalItemCount,unreadItemCount"})
    if r.status_code == 200:
        j = r.json()
        lines.append(f"قراءة الوارد ({_sender()}): ناجحة — الرسائل {j.get('totalItemCount')}، غير المقروءة {j.get('unreadItemCount')}")
    else:
        lines.append(f"قراءة الوارد: فشلت (HTTP {r.status_code}) — تأكد من منح Mail.Read")
    return lines

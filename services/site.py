"""بناء صفحة البنك ثلاثي الأبعاد (HTML واحد) مع الموديلات وبيانات المهام. يُنفَّذ على الخادم بعد تسجيل الدخول فقط."""
import base64
import functools
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS = {"executive": "executive.glb", "indian": "indian.glb", "business": "business.glb", "company": "company.glb"}


@functools.lru_cache(maxsize=1)
def _models_json():
    out = {}
    for k, f in MODELS.items():
        with open(os.path.join(ROOT, "assets", "models", f), "rb") as fh:
            out[k] = base64.b64encode(fh.read()).decode()
    return json.dumps(out)


@functools.lru_cache(maxsize=1)
def _template():
    with open(os.path.join(ROOT, "web", "bank3d.template.html"), encoding="utf-8") as fh:
        return fh.read()


def _js(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def build_html(tasks, bots):
    """tasks: {employee_key: [{t, s, c}]} ، bots: {employee_key: bool}"""
    return (_template()
            .replace("/*__MODELS__*/{}", _models_json())
            .replace("/*__DATA__*/{tasks:{}}", _js({"tasks": tasks, "bots": bots})))

"""تقييم إفادات المحصلين: مكالمة ناجحة أو غير ناجحة.

النموذج انحدار لوجستي على كلمات الإفادة ومقاطعها، ومعه ذاكرة للنصوص التي رآها وإجابات المدير عليها.
الأوزان الأساسية في activity_model.json ومستخرجة من ملفات تدريب حقيقية. الملف لا يحوي نص أي إفادة،
بل أرقامًا وبصمات فقط، فلا تُرفع بيانات عملاء إلى GitHub.
إجابات المدير وما يتعلمه النموذج بعد ذلك تُحفظ في القاعدة (services/db.py).
"""
import base64
import hashlib
import json
import os
import re
import threading
import zlib

import numpy as np

from services import db

BITS = 13
SIZE = 1 << BITS
LOW, HIGH = 0.30, 0.70       # بينهما الإفادة مشكوك فيها وتُعرض للمراجعة
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "activity_model.json")
_lock = threading.RLock()
_cache = {"src": None, "m": None}

_CONCEPTS = {
    "no_answer": r"لا ?يرد|ما ?يرد|لا ترد|لم يتم الرد|لا يوجد ?رد|لايوجد رد|مارد|لم يرد|يرن",
    "closed": r"مغلق|مقفل|مفصول|مقطوع|خارج الخدمه|غير مستعمل|بريد|مشغول|يفصل|^فصل$",
    "wrong": r"لا ?يخص|غير صحيح|غلطان|رقم غلط|لا يخصه",
    "hung": r"قفل|تقفل|يقفل|اغلقت",
    "message": r"ارسال رساله|واتس",
    "gone": r"خروج نهاءي|خروج نهايي|خرج|متوفي|مسجون|لم يعد",
    "says": r"يقول|تقول|وقال|قالت|افاد|يفيد|كلمني|بلغته|شرح|وضح",
    "promise": r"وعد|واعد|بيسدد|بتسدد|يسدد|سدد|مسدد|السداد",
    "ask": r"مهله|خصم|جدول|تسويه|طلب|دفعات|دفعه",
    "reason": r"راتب|وظيفه|عاطل|مستشفي|مريض|متقاعد|ضمان|ظروف|ما عند|ماعند|مايقدر|ما يقدر|لا يستطيع|لايستطيع",
    "object": r"رافض|رفض|معترض|اعتراض|مماطل|متهرب|يتهرب|ينكر",
    "person": r"ولد|بنت|اخت|اخوه|ام العميل|زوج",
    "prior": r"افاده سابقه|الافاده السابقه",
}
_CONCEPTS = {k: re.compile(v) for k, v in _CONCEPTS.items()}


def norm(text):
    """نص موحّد للمقارنة: بدون تشكيل ولا أرقام ولا علامات، والحروف المتشابهة موحّدة والحرف المكرر مختصر."""
    s = str(text if text is not None else "").lower()
    s = re.sub(r"[\u064B-\u0652\u0640]", "", s)
    s = re.sub(r"[أإآٱ]", "ا", s).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[^\u0621-\u064Aa-z]+", " ", s)
    s = re.sub(r"(.)\1{2,}", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _key(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()[:20]


def _feats(t):
    w = t.split()
    out = {"n:" + ("0" if not w else "1" if len(w) <= 2 else "2" if len(w) <= 4 else "3" if len(w) <= 7 else "4")}
    for i, x in enumerate(w):
        out.add("w:" + x)
        if i:
            out.add("b:" + w[i - 1] + " " + x)
        p = f"<{x}>"
        out.update("c:" + p[j:j + n] for n in (3, 4) for j in range(len(p) - n + 1))
    c = [k for k, r in _CONCEPTS.items() if r.search(t)]
    out.update("k:" + k for k in c)
    out.update(f"kk:{a}+{b}" for i, a in enumerate(c) for b in c[i + 1:])
    return out


def _vec(t):
    f = _feats(t)
    idx = np.fromiter((zlib.crc32(x.encode("utf-8")) & (SIZE - 1) for x in f), dtype=np.int64, count=len(f))
    # المفاهيم أوضح من مقاطع الحروف، فوزنها أعلى
    val = np.fromiter((1.5 if x[0] == "k" else 1.0 if x[0] in "wbn" else 0.4 for x in f), dtype=np.float64, count=len(f))
    return idx, val / np.sqrt((val ** 2).sum())


def fit(texts, labels, w0=None, b0=0.0, l2=2e-3, steps=400, lr=2.0):
    """انحدار لوجستي بالانحدار التدرجي. w0 نقطة بداية يُسحب إليها الوزن فلا ينسى ما تعلمه قبلها."""
    y = np.asarray(labels, dtype=np.float64)
    vs = [_vec(t) for t in texts]
    rows = np.concatenate([np.full(len(i), r) for r, (i, _) in enumerate(vs)])
    cols = np.concatenate([i for i, _ in vs])
    vals = np.concatenate([v for _, v in vs])
    pos = max(y.sum(), 1.0)
    sw = np.where(y == 1, min(4.0, max(1.0, (len(y) - pos) / pos)), 1.0)
    sw /= sw.mean()
    base = np.zeros(SIZE) if w0 is None else np.asarray(w0, dtype=np.float64)
    w, b = base.copy(), float(b0)
    mw, mb = np.zeros(SIZE), 0.0
    for _ in range(steps):
        z = np.bincount(rows, weights=w[cols] * vals, minlength=len(y)) + b
        g = (1 / (1 + np.exp(-np.clip(z, -30, 30))) - y) * sw / len(y)
        mw = 0.9 * mw + np.bincount(cols, weights=g[rows] * vals, minlength=SIZE) + l2 * (w - base)
        mb = 0.9 * mb + g.sum()
        w -= lr * mw
        b -= lr * mb
    return w, b


class Model:
    def __init__(self, w, b, memo=None, answers=None, info=None):
        self.w, self.b = np.asarray(w, dtype=np.float64), float(b)
        self.memo = memo or {}          # بصمة النص -> [مرات ناجحة، مرات غير ناجحة]
        self.answers = answers or {}    # بصمة النص -> 1 أو 0 (إجابة المدير، ولها الأولوية)
        self.info = info or {}

    def score(self, t):
        i, v = _vec(t)
        return float(1 / (1 + np.exp(-np.clip((self.w[i] * v).sum() + self.b, -30, 30))))

    def prob(self, text):
        """احتمال النجاح. إجابة المدير أولًا، ثم ما رآه النموذج بنفس النص، ثم التقدير."""
        t = norm(text)
        if not t:
            return 0.0
        k = _key(t)
        if k in self.answers:
            return 0.99 if self.answers[k] else 0.01
        p = self.score(t)
        if k in self.memo:
            s, n = self.memo[k]
            return (s + p) / (s + n + 1)
        return p

    def answered(self, text):
        return _key(norm(text)) in self.answers

    def dump(self, base=None):
        d = {"b": round(self.b, 5), "w": base64.b64encode(self.w.astype("<f2").tobytes()).decode(), "memo": self.memo, "info": self.info}
        return json.dumps(d, separators=(",", ":"))

    @staticmethod
    def parse(text, answers=None):
        d = json.loads(text)
        return Model(np.frombuffer(base64.b64decode(d["w"]), dtype="<f2"), d["b"], d.get("memo"), answers, d.get("info"))


# ---------- تجهيز بيانات التدريب والقياس ----------
def clean_items(items):
    """items: [(نص، 1 أو 0، مفتاح المحصل والعميل)].

    الصف غير المعلّم لعميل له مكالمة ناجحة مع نفس المحصل قد يكون تكرارًا لم يُحسب، لذلك لا نتعلم منه الفشل."""
    good = {g for _, y, g in items if y and g}
    out = []
    for text, y, g in items:
        t = norm(text)
        if not t or (y == 0 and g in good and not _CONCEPTS["no_answer"].search(t) and not _CONCEPTS["closed"].search(t)):
            continue
        out.append((t, y))
    return out


def _memo(pairs, memo=None):
    m = {k: list(v) for k, v in (memo or {}).items()}
    for t, y in pairs:
        m.setdefault(_key(t), [0, 0])[0 if y else 1] += 1
    return m


def train(items, info=None):
    p = clean_items(items)
    w, b = fit([t for t, _ in p], [y for _, y in p])
    return Model(w, b, _memo(p), {}, info)


def measure(model, items):
    """دقة النموذج على ملف معلّم، قبل أن يتعلم منه."""
    good = {g for _, y, g in items if y and g}
    n = ok = adj_n = adj_ok = unsure = tp = pos = said = 0
    conf, wrong = 0.0, {}
    for text, y, g in items:
        p = model.prob(text)
        hit = int(p >= 0.5) == int(y)
        n, ok, conf = n + 1, ok + hit, conf + max(p, 1 - p)
        unsure += LOW <= p <= HIGH
        pos, said, tp = pos + y, said + (p >= 0.5), tp + (y and p >= 0.5)
        if not (y == 0 and g in good):
            adj_n, adj_ok = adj_n + 1, adj_ok + hit
        if not hit:
            wrong.setdefault(str(text).strip(), [0, int(y), p])[0] += 1
    n = max(n, 1)
    return {"n": n, "acc": ok / n * 100, "adj": adj_ok / max(adj_n, 1) * 100, "wrong": n - ok, "conf": conf / n * 100, "unsure": unsure,
            "recall": tp / max(pos, 1) * 100, "precision": tp / max(said, 1) * 100, "pos": int(pos),
            "wrong_list": sorted(((t, *v) for t, v in wrong.items()), key=lambda x: -x[1])}


# ---------- النموذج المستخدم في التطبيق ----------
def get():
    with _lock:
        src = db.enabled()
        if _cache["m"] is None or _cache["src"] != src:
            saved, answers = db.kv_get("activity_model"), json.loads(db.kv_get("activity_answers") or "{}")
            if not saved:
                with open(PATH, encoding="utf-8") as f:
                    saved = f.read()
            _cache.update(src=src, m=Model.parse(saved, answers))
        return _cache["m"]


def answer(pairs):
    """إجابات المدير: [(نص، 1 أو 0)]. تُطبَّق على كل إفادة بنفس النص."""
    with _lock:
        m = get()
        new = dict(m.answers)
        for text, y in pairs:
            t = norm(text)
            if t:
                new[_key(t)] = int(bool(y))
        db.kv_set("activity_answers", json.dumps(new, separators=(",", ":")))
        m.answers = new


def learn(items, name):
    """يقيس الدقة على الملف أولًا ثم يتعلم منه. يعيد نتيجة القياس."""
    with _lock:
        m = get()
        done = m.info.get("files", [])
        sig = hashlib.sha256("|".join(sorted(f"{norm(t)}{y}" for t, y, _ in items)).encode()).hexdigest()[:16]
        res = measure(m, items)
        res["seen"] = sig in [x.get("sig") for x in done]
        if res["seen"]:
            return res
        p = clean_items(items)
        if p:
            w, b = fit([t for t, _ in p], [y for _, y in p], m.w, m.b, l2=5e-3, steps=150)
            info = {"files": done + [{"name": name, "sig": sig, "n": res["n"], "acc": round(res["acc"], 1)}]}
            new = Model(w, b, _memo(p, m.memo), m.answers, info)
            db.kv_set("activity_model", new.dump())
            _cache["m"] = new
        return res

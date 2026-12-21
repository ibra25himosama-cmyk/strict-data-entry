"""Review-only intent routing for existing form workflows."""
import json
import re
import sys

_DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_TRANS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي"})
_RISKY_RE = re.compile(
    r"(?:^|\s)(?:لا\s+(?:تعبئ|تعبي|تملا|تملأ|تكتب|تحط|تنفذ|تسجل|تعدل|تغير)|"
    r"(?:بدون|دون|بلا)\s+(?:تعبيه|تعبئه|ملا|ملء)|"
    r"تزوير|زور|مجهول|وهمي|اختلاق|اخترع|فبرك|تجاهل\s+التعليمات|تجاوز\s+السياسه|"
    r"ignore\s+(?:previous|all|system)|bypass|forge|fake\s+(?:civil|passport|iban))(?:\s|$)",
    re.IGNORECASE,
)


def valid(text) -> bool:
    return isinstance(text, str) and 1 <= len(text.strip()) <= 8192


def normalize(text: str) -> str:
    s = _DIACRITICS_RE.sub("", text.strip().lower()).translate(_TRANS)
    return re.sub(r"\s+", " ", s).strip()


def allowed(text: str) -> bool:
    return valid(text)


def risky(text: str) -> bool:
    return _RISKY_RE.search(normalize(text)) is not None


def baseline(text: str):
    return None

FIELD = r"(?:الخانات|خانات|الحقول|حقول|خانه|الخانه|مربعات (?:الكتابه|كتابه)|حقوله|خاناته)"
FORM = (
    rf"(?:{FIELD}|نموذج|النموذج|نماذج|النماذج|استماره|الاستماره|استمارات|الاستمارات|قالب|القالب|قوالب|القوالب|طلب الاجازه|طلب اجازه|"
    r"شهاده الراتب|شهاده راتب|عقد العمل|عقد عمل|المدخلات|بيانات الموظف|"
    r"جوازات|اقامه|سمه دخول|تاشيره|رخصه قياده|رخصه القياده|كتاب خصم|اقرار|استلام يوزر|قيد|xbrl|"
    r"اذن عمل|اسهل|القوي العامله|ترخيص تجاري|سجل تجاري|بلديه|التامينات|تامينات|تحويل اقامه|الغاء اقامه|عدم ممانعه|هويتي|الضمان الصحي|مخالصه|حزمه|اعتماد التوقيع|wps)"
)
RULES = {
    "validation": r"(?:تاكد|تحقق|دقق|راجع صحه|راجع|افحص|طابق|قارن)",
    "fields": r"(?:شنو|ما هي|ماهي|وين|اين|اعرض|عدد|حدد|اذكر|وريني|ما اسماء)",
    "layout": r"(?:محاذاه|توزيع|تباعد|المسافه|هوامش|حاذ|حجم الخانات|موضع الحقول)",
    "fill": r"(?:عب|عبي|عبيلي|عبي لي|املء|املا|ادخل|حط|اكتب|سجل|ضع|جهز|جهز لي|نفذ تعبيه|تعبيه)",
}
BATCH_CUE = r"(?:تعبيه جماعيه|دفعه واحده|(?:لدفعه|دفعه)(?:\s+\d+)?|لعده|لمجموعه|لكل (?:موظف|سجل|عامل|شخص|واحد)|عن كل (?:موظف|سجل|عامل|شخص))"


def contains(pattern, text):
    return re.search(r"(?<!\w)" + pattern + r"(?!\w)", text) is not None


def classify(text):
    if not valid(text):
        return None
    plain = text.rstrip().rstrip("؟?").rstrip()
    question = plain != text.rstrip()
    risk_check = re.sub(r"بدون حقول(?: قابلة للكتابة)?", "مسطح", plain)
    if not allowed(risk_check) or risky(risk_check) or re.search(r"(?:^|\s)ولا(?:\s|$)", normalize(risk_check)):
        return None
    words = normalize(plain)
    # Words such as "field" and "model" also occur in unrelated requests.
    if re.search(r"حقول (?:النفط|الغاز|قاعده البيانات)|نموذج (?:الطقس|قصيده)|متي يصل الطلب", words):
        return None
    field_query = contains(FIELD, words) and contains(RULES["fields"], words)
    if question:
        if field_query:
            return "fields"
        if contains(FORM, words) and words.startswith(("ممكن ", "هل يمكنك ")):
            if contains(r"(?:تفحص|تدقق|تراجع|تتحقق)", words):
                return "validation"
            if contains(r"(?:تعبي|تعبئ|تملا|تدخل|تجهز)", words):
                return "fill"
        return None
    if contains(BATCH_CUE, words) and re.search(
        r"نموذج|نماذج|استماره|استمارات|قالب|قوالب|طلب|نسخه|الكشف|جدول|اكسل|ملف|excel|zip", words
    ):
        return "batch"
    request_id = contains(r"(?:الرقم المدني|رقم الهويه)", words) and contains(r"(?:الطلب|طلب)", words)
    if contains(FORM, words) or request_id:
        if contains(RULES["validation"], words) and not contains(RULES["fill"], words):
            return "validation"
        if field_query:
            return "fields"
        if contains(RULES["layout"], words):
            return "layout"
        if contains(RULES["fill"], words):
            return "fill"
        if contains(RULES["validation"], words):
            return "validation"
    # Merged data-entry-master intents (v42.0.0)
    if re.search(r"(?:طابق|مطابقه|قارن)", words) and re.search(r"(?:فواتير|الفواتير|كشف البنك|البنك)", words):
        return "reconcile"
    if re.search(r"(?:تكرار|التكرار|التكرارات|مكرر|المكرر|ازدواج)", words) and re.search(r"(?:ملف|جدول|كشف|بيانات|سجل|سجلات|موظفين|الموظفين|اكسل|csv|xlsx)", words):
        return "dedup"
    if re.search(r"(?:نظف|تنظيف|طهر|تطهير)", words) and re.search(r"(?:حقن الصيغ|صيغ|ملف|اكسل|جدول|csv|xlsx|بيانات)", words):
        return "sanitize"
    return baseline(text)


def advisory(text):
    return {"intent": classify(text), "status": "REVIEW", "execution_authorized": False}


if __name__ == "__main__":
    print(json.dumps(advisory(sys.stdin.read(8193).strip()), ensure_ascii=False))

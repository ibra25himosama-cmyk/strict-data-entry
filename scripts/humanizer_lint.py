"""Read-only AI-tell prose linter & fact-preservation checker for English and Arabic drafts."""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Tuple

__version__ = "7.0.0"

_pg_root = str(Path(__file__).resolve().parents[1])
if _pg_root not in sys.path:
    sys.path.insert(0, _pg_root)
import portable_guard  # noqa: E402

MAX_FILE_BYTES = 10 * 1024 * 1024

_AR_DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_AR_NORM_MAP = str.maketrans("أإآىةکی", "ااايهكي")
_AR_DIGITS_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ACTIVE_YUAAD_RE = re.compile(r"[وف]?(?:[يت][َُ]?ع[ّ]?ِ|[يت][َُ]?عِ[ّ]?)د[ّ]?")

_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})([^\n]*)$")
_BACKTICK_RUN_RE = re.compile(r"`+")

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_YAML_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_AR_PRES_B_OR_BIDI_RE = re.compile(r"[\uFE70-\uFEFC\u202A-\u202E\u2066-\u2069]")
_CURRENCY_CODE_RE = re.compile(r"\b(?:KWD|USD|EUR|GBP|SAR|AED|QAR|BHD|OMR|JPY|CHF|CAD|AUD)\b")
_ABBREV_DOT_RE = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|U\.S|U\.K|U\.S\.A)\.", re.I)

_DECORATIVE_HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,4}[ \t]+[^\n]*[\U0001F300-\U0001FAFF\u2190-\u21FF\u2600-\u27BF]", re.M)
_HR_DIVIDER_RE = re.compile(r"^[ \t]{0,3}(?:---|___|\*\*\*)[ \t]*$", re.M)
_INLINE_CODE_TOKEN_RE = re.compile(r"`([^`\n]{2,60})`")
_AR_QUOTE_SPAN_RE = re.compile(r"«([^»\n]{4,120})»")
_CITATION_TOKEN_RE = re.compile(r"\[(?:\^\d+|\d+(?:\.\d+)*)\]")
_MD_REL_LINK_RE = re.compile(r"\[[^\]\n]+\]\((?!https?://)([^)\s]+)\)")
_MD_TABLE_LINE_RE = re.compile(r"^[ \t]*\|[^\n]*\|[ \t]*$", re.M)
_MD_BLOCKQUOTE_LINE_RE = re.compile(r"^[ \t]{0,3}>[^\n]*$", re.M)
_MD_HEADING_LINE_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+[^\n]*$", re.M)
_BOLD_LABEL_LIST_RE = re.compile(r"^\s*[-*]\s+\*\*[^*\n]{2,40}(?::\*\*|\*\*:)[ \t]+", re.M)
_REPEATED_WORD_RE = re.compile(r"(?<![A-Za-z\u0621-\u064A])([A-Za-z]{2,}|[\u0621-\u064A]{2,})[ \t]+\1(?![A-Za-z\u0621-\u064A])", re.I)
_EXCESS_EXCL_RE = re.compile(r"!{2,}")

_FACT_TOKEN_RE = re.compile(
    r"(?:https?://[^\s<>()\"']+"
    r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    r"|\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b"
    r"|\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b"
    r"|\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"
    r"|\bv?\d+(?:\.\d+){2,}\b"
    r"|(?<![A-Za-z0-9])-\d+(?:,\d{3})*(?:\.\d+)?%?"
    r"|[$€£¥]\d+(?:,\d{3})*(?:\.\d+)?"
    r"|%\d+(?:\.\d+)?"
    r"|\b\d+(?:,\d{3})+(?:\.\d+)?%?"
    r"|\b\d+(?:\.\d+)?(?:[ \t]*%)?)"
)

PROFILE_RULES: Dict[str, Dict[str, Any]] = {
    "general": {"ignore": set(), "severity_overrides": {}},
    "executive": {"ignore": {"em_dash_overuse"}, "severity_overrides": {}},
    "academic": {
        "ignore": {"passive_cluster", "em_dash_overuse"},
        "severity_overrides": {
            "borrowed_authority": "high",
            "ar_vague_attribution": "high",
            "academic_boilerplate": "high",
        },
    },
    "docs": {
        "ignore": {"bold_label_list", "passive_cluster", "excess_hr_dividers"},
        "severity_overrides": {"tutorial_scaffolding": "high"},
    },
    "marketing": {
        "ignore": {"bold_label_list"},
        "severity_overrides": {"sales_language": "weak"},
    },
    "social": {
        "ignore": set(),
        "severity_overrides": {
            "ar_social_slop": "high",
            "staged_runup": "high",
            "ar_staged_opener": "high",
        },
    },
}


def _strip_inline_code_spans(text: str) -> str:
    """Linear-time O(N) CommonMark-style inline code span stripper (multi-line & ReDoS-safe)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "`" not in text:
        return text
    runs = [(m.start(), m.end(), m.end() - m.start()) for m in _BACKTICK_RUN_RE.finditer(text)]
    if len(runs) < 2:
        return text
    by_len: Dict[int, List[int]] = {}
    for idx, (_, _, length) in enumerate(runs):
        by_len.setdefault(length, []).append(idx)
    pos_in_len: Dict[int, int] = {k: 0 for k in by_len}
    parts: List[str] = []
    cursor = 0
    i = 0
    n_runs = len(runs)
    while i < n_runs:
        start, end, length = runs[i]
        idx_list = by_len[length]
        p = pos_in_len[length]
        while p < len(idx_list) and idx_list[p] <= i:
            p += 1
        pos_in_len[length] = p
        if p < len(idx_list):
            close_idx = idx_list[p]
            close_end = runs[close_idx][1]
            if "\n\n" in text[end:runs[close_idx][0]]:
                i += 1
                continue
            parts.append(text[cursor:start])
            parts.append(" ")
            cursor = close_end
            i = close_idx + 1
        else:
            i += 1
    parts.append(text[cursor:])
    return "".join(parts)


_CONFUSABLE_MAP = str.maketrans({
    "\u0430": "a", "\u0410": "A", "\u0435": "e", "\u0415": "E",
    "\u043e": "o", "\u041e": "O", "\u0440": "p", "\u0420": "P",
    "\u0441": "c", "\u0421": "C", "\u0443": "y", "\u0423": "Y",
    "\u0445": "x", "\u0425": "X", "\u0456": "i", "\u0406": "I",
    "\u0455": "s", "\u0405": "S", "\u04bb": "h", "\u0458": "j",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v", "\u03c4": "t",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0501": "d", "\u0500": "D", "\u217c": "l", "\u2174": "v",
    "\u04cf": "l", "\u04c0": "I", "\u0251": "a", "\u0261": "g",
    "\u043a": "k", "\u043c": "m", "\u0442": "t", "\u0454": "e",
    "\u0457": "i", "\u03b2": "b", "\u03b7": "n", "\u03c5": "u",
    "\u03c7": "x",
    "\u0585": "o", "\u051d": "w", "\u13aa": "A",
})
_FILLER_CHARS = {"\u034f", "\u3164", "\u2800", "\u115f", "\u1160", "\uffa0"}


def _is_arabic_diacritic(cp: int) -> bool:
    return (0x0610 <= cp <= 0x061A) or (0x064B <= cp <= 0x065F) or cp == 0x0670 or (0x06D6 <= cp <= 0x06ED)


def _is_arabic_letter_or_diacritic(ch: str) -> bool:
    cp = ord(ch)
    if _is_arabic_diacritic(cp):
        return True
    return (
        (0x0620 <= cp <= 0x064A)
        or (0x066E <= cp <= 0x06D5)
        or (0x0750 <= cp <= 0x077F)
        or (0x08A0 <= cp <= 0x08FF)
        or (0xFB50 <= cp <= 0xFDFF)
        or (0xFE70 <= cp <= 0xFEFF)
    )


def _strip_invisible_cf(text: str) -> str:
    """Strip Unicode format/zero-width chars (Cf), fillers, variation selectors, non-Arabic combining marks, and fold homoglyphs."""
    pre_chars: List[str] = []
    for ch in text:
        cp = ord(ch)
        cat = unicodedata.category(ch)
        if cat == "Mn" and not _is_arabic_diacritic(cp):
            continue
        if _is_arabic_diacritic(cp):
            prev_ch = pre_chars[-1] if pre_chars else ""
            if not (prev_ch and _is_arabic_letter_or_diacritic(prev_ch)):
                continue
        pre_chars.append(ch)
    nfkc = unicodedata.normalize("NFKC", "".join(pre_chars))
    out: List[str] = []
    for ch in nfkc:
        cp = ord(ch)
        if unicodedata.category(ch) == "Cf" or ch in _FILLER_CHARS:
            continue
        if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
            continue
        if unicodedata.category(ch) == "Mn" and not _is_arabic_diacritic(cp):
            continue
        if _is_arabic_diacritic(cp):
            prev_ch = out[-1] if out else ""
            if not (prev_ch and _is_arabic_letter_or_diacritic(prev_ch)):
                continue
        out.append(ch)
    return "".join(out).translate(_CONFUSABLE_MAP)


def _strip_fenced_code_blocks(text: str) -> str:
    """Strip line-anchored fenced code blocks matching exact fence character and >= opening length."""
    out_lines: List[str] = []
    pending_lines: List[str] = []
    fence_char = ""
    fence_len = 0
    for line in text.splitlines(keepends=True):
        stripped_nl = line.rstrip("\r\n")
        if not fence_char:
            m = _FENCE_OPEN_RE.match(stripped_nl)
            if m:
                marker, info = m.group(1), m.group(2)
                if marker[0] == "`" and "`" in info:
                    out_lines.append(line)
                else:
                    fence_char = marker[0]
                    fence_len = len(marker)
                    pending_lines = [line]
            else:
                out_lines.append(line)
        else:
            pending_lines.append(line)
            close_m = re.match(
                rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$",
                stripped_nl,
            )
            if close_m:
                out_lines.append(" \n" if line.endswith("\n") else " ")
                pending_lines = []
                fence_char = ""
                fence_len = 0
    if pending_lines:
        out_lines.extend(pending_lines)
    return "".join(out_lines)


def _strip_code_spans(text: str) -> str:
    return _strip_inline_code_spans(_strip_fenced_code_blocks(text))


def _normalize_arabic(text: str) -> str:
    no_tatweel = text.replace("\u0640", "")
    masked = _ACTIVE_YUAAD_RE.sub("يجهز", no_tatweel)
    return _AR_DIACRITICS_RE.sub("", masked).translate(_AR_NORM_MAP)


# (name, severity, compiled_regex, fix_hint)
EN_PATTERNS: List[Tuple[str, str, re.Pattern[str], str]] = [
    ("not_x_but_y", "high", re.compile(r"\b(?:not\s+just\b.{1,80}?\bbut\b|it['’]s\s+not\b.{1,60}?,\s*it['’]s\b|this\s+does\s+not\s+mean\b.{1,60}?\.\s*it\s+means\b)", re.I | re.S), "State the positive claim directly without staged contrast."),
    ("pseudo_deep", "high", re.compile(r"\b(?:at\s+its\s+core|what\s+really\s+matters|the\s+real\s+question\s+is|is\s+the\s+(?:currency|architecture|mirror)\s+of)\b", re.I), "Replace vague aphorism with the concrete mechanism or fact."),
    ("staged_runup", "high", re.compile(r"\b(?:let['’]s\s+dive\s+in|here['’]s\s+the\s+thing|here['’]s\s+what\s+you\s+need\s+to\s+know|in\s+today['’]s\s+fast-paced\s+world|the\s+thing\s+is|the\s+hard\s+part\s+is|it['’]s\s+worth\s+noting|it\s+is\s+worth\s+mentioning|as\s+mentioned\s+earlier|in\s+light\s+of\s+the\s+above|needless\s+to\s+say|when\s+it\s+comes\s+to|in\s+conclusion)\b|\bhonestly\?", re.I), "Delete the run-up and open directly with the substance."),
    ("ai_stock_vocab", "high", re.compile(r"\b(?:delve[sd]?|crucial|pivotal|landscape|tapestry|testament|underscore[sd]?|showcase[sd]?|interplay|intricate|vibrant|meticulously|bolstered|garner(?:ed|s|ing)?|foster(?:ed|s|ing)?|align(?:s|ed|ing)?\s+with|robust|game-changer|leverage[sd]?|utilize[sd]?|streamline[sd]?|seamless(?:ly)?|cutting-edge|holistic|synergy|paradigm|empower(?:ed|s|ing)?|unlock(?:ed|s|ing)?|elevate[sd]?|cornerstone|spearhead(?:ed|s|ing)?|realm|beacon|multifaceted|ever-evolving|invaluable|paramount|myriad|cultivat(?:e|ed|es|ing)|resonates?\s+with|navigate\s+(?:the\s+)?(?:complexities|landscape|challenges))\b", re.I), "Swap stock AI buzzwords for plain, specific verbs/nouns (keep literal technical/financial terms)."),
    ("inflated_significance", "high", re.compile(r"\b(?:marks\s+a\s+pivotal\s+moment|stands\s+as\s+a\s+testament|evolving\s+landscape|continues\s+to\s+thrive|the\s+future\s+looks\s+bright)\b", re.I), "End on the last concrete fact instead of inflated significance."),
    ("stacked_qualifiers", "medium", re.compile(r"\b(?:could\s+potentially|might\s+arguably|may\s+possibly|it\s+is\s+important\s+to\s+note\s+that|it\s+should\s+be\s+noted\s+that)\b", re.I), "Cut hedging filler and state the actual certainty level once."),
    ("transition_filler", "medium", re.compile(r"\b(?:moving\s+forward|going\s+forward|that\s+being\s+said|with\s+that\s+in\s+mind|at\s+the\s+end\s+of\s+the\s+day|all\s+in\s+all)\b", re.I), "Drop the filler transition and state the next point directly."),
    ("shallow_ing_tail", "medium", re.compile(r",\s*(?:highlighting|underscoring|symbolizing|fostering|reflecting|showcasing)\b", re.I), "Cut unsupported participial tail or state the concrete consequence."),
    ("sales_language", "medium", re.compile(r"\b(?:nestled\s+in\s+the\s+heart\s+of|breathtaking|must-visit|stunning|rich\s+cultural\s+heritage|groundbreaking|transformative|revolutionize[sd]?|unleash(?:ed|es|ing)?|redefine[sd]?|next-generation|unprecedented|game-changing|state-of-the-art|world-class|best-in-class)\b", re.I), "Replace promotional adjectives with verifiable details."),
    ("borrowed_authority", "medium", re.compile(r"\b(?:experts\s+argue|observers\s+cite|analysts\s+note|industry\s+leaders\s+agree|studies\s+show)\b", re.I), "Name the specific source and claim, or remove."),
    ("false_agency", "medium", re.compile(r"\bthe\s+(?:data|code|metrics|decision|system|architecture|report)\s+(?:tells\s+us|speaks\s+to|emerges|demands|invites)\b", re.I), "Name the human actor or state the plain observation instead of false agency."),
    ("academic_boilerplate", "medium", re.compile(r"\b(?:to\s+the\s+best\s+of\s+our\s+knowledge|paves?\s+the\s+way\s+for\s+future\s+research|rigorous\s+and\s+comprehensive|careful\s+and\s+rigorous)\b", re.I), "Cut manuscript boilerplate and state the concrete contribution or method."),
    ("tutorial_scaffolding", "medium", re.compile(r"\b(?:let['’]s\s+walk\s+through|in\s+this\s+(?:guide|tutorial|article),?\s+we(?:'ll|\s+will)\s+(?:explore|walk\s+through|dive\s+into))\b", re.I), "Skip tutorial-script scaffolding and start directly with the steps or concept."),
    ("avoiding_is_are", "weak", re.compile(r"\b(?:serves\s+as|stands\s+as|functions\s+as|boasts)\b", re.I), "Use plain 'is', 'are', or 'has'."),
    ("passive_cluster", "weak", re.compile(r"\b(?:is|are|was|were|been)\s+(?:designed|implemented|utilized|leveraged|handled|processed|stored|managed|created|updated|completed|generated|built|tested|deployed|reviewed|analyzed|evaluated|monitored)\b", re.I), "Restore the actor/subject where active voice is clearer."),
    ("wordy_filler", "weak", re.compile(r"\b(?:in\s+order\s+to|due\s+to\s+the\s+fact\s+that|at\s+this\s+point\s+in\s+time|in\s+the\s+event\s+that)\b", re.I), "Tighten wordy prepositional filler (use 'to', 'because', 'now', 'if')."),
    ("curly_quotes", "weak", re.compile(r"[“”]"), "Normalize curly quotes to straight quotes if required by target format."),
    ("chatbot_wrapper", "high", re.compile(r"^(?:sure,?\s+i\s+can\s+help|certainly!?|absolutely!?|of\s+course!?|(?:great|excellent)\s+question!?|you(?:'re| are)\s+absolutely\s+right!?|that(?:'s| is)\s+a\s+great\s+point!?|here\s+is\s+an\s+overview|i\s+hope\s+this\s+helps|let\s+me\s+know\s+if)", re.I | re.M), "Remove conversational chatbot wrapper completely."),
    ("cutoff_disclaimer", "high", re.compile(r"\b(?:as\s+of\s+\d{4}|not\s+widely\s+documented|as\s+an\s+ai)\b", re.I), "Remove AI/cutoff disclaimers; state only verified facts."),
    ("email_cliche", "medium", re.compile(r"\b(?:hope\s+this\s+(?:email|message)\s+finds\s+you\s+well|do\s+not\s+hesitate\s+to\s+reach\s+out|thank\s+you\s+for\s+your\s+patience\s+and\s+understanding|take\s+this\s+opportunity\s+to)\b", re.I), "Cut stiff email boilerplate and open/close directly."),
    ("em_dash_overuse", "weak", re.compile(r"(?:—|(?<=\s)–(?=\s|$)|(?<!\S)–(?=\s|$)|(?<!\S)--(?=\s|$)|(?<=\s)--(?=\s|$)|(?<=\w)--(?=\w))"), "Replace excess dashes with periods, commas, or parentheses."),
]

AR_PATTERNS: List[Tuple[str, str, re.Pattern[str], str]] = [
    ("ar_staged_opener", "high", re.compile(r"(?:في\s+عالمنا\s+المعاصر|في\s+عصرنا\s+الحالي|في\s+عصر\s+التكنولوجيا|في\s+عالم\s+اليوم(?:\s+المتسارع)?|في\s+ظل\s+التطورات(?:\s+(?:المتسارعه|الراهنه|الحاليه|المتلاحقه))?|مما\s+لا\s+شك\s+فيه|مما\s+لا\s+ريب\s+فيه|في\s+الختام|شهدت\s+الاونه\s+الاخيره|علي\s+الرغم\s+من\s+كل\s+التحديات)"), "ابدأ مباشرة بالحدث أو الفكرة الأساسية دون تمهيد معلب."),
    ("ar_pillar_cliche", "high", re.compile(r"(?:ركيزه\s+اساسيه|حجر\s+الزاويه|نقله\s+نوعيه|[يت]ضع\s+حجر\s+الاساس|[يت]شكل\s+علامه\s+فارقه|[يت]مثل\s+اضافه\s+نوعيه|[يت]عد\s+بمثابه)"), "استبدل العبارة المستهلكة بدور الشيء الفعلي أو أثره المحدد."),
    ("ar_repetitive_connector", "medium", re.compile(r"(?:علاوه\s+علي\s+ذلك|فضلا\s+عن\s+ذلك)"), "اربط الجمل منطقياً أو استخدم «كما» و«أيضاً» باعتدال."),
    ("ar_yuaad_opener", "high", re.compile(r"(?:^|[^\w\u0621-\u064A])(?:[وف]?يعد|[وف]?تعد|[وف]?يعتبر|[وف]?تعتبر)\s+[^.،\n]{1,80}?\s+(?:من\s+(?:ابرز|اهم|اكثر|افضل|اعظم)|ركيزه|حجر\s+الزاويه|عنصرا\s+اساسيا|خطوه\s+محوريه|محوريا|لافتا\s+للنظر|في\s+اطار\s+الجهود\s+المبذوله|انطلاقا\s+من\s+حرص\S*|بما\s+يضمن\s+تحقيق|يسعي\s+جاهدا\s+الي|يشكل\s+خطوه\s+(?:هامه|مهمه)\s+نحو)"), "قدّم المعلومة بفعل مباشر بدلاً من صيغة «يُعدّ ... من أبرز»."),
    ("ar_not_only_but", "high", re.compile(r"ليست?\s+فقط\s+.{1,120}?\s+بل\b", re.S), "اذكر المعنى المباشر دون ثنائية «ليس فقط ... بل» المتكلفة."),
    ("ar_meta_filler", "medium", re.compile(r"(?:تجدر\s+الاشاره|في\s+نهايه\s+المطاف|لا\s+يقتصر\s+الامر\s+علي|بشكل\s+ملحوظ|يساهم\s+في\s+تعزيز|يلعب\s+دورا\s+محوريا|في\s+هذا\s+السياق|بلا\s+شك|خطوه\s+محوريه|مستقبل\s+(?:مشرق|واعد|اكثر\s+اشراقا)|يمثل\s+هذا\s+التطور|لافتا\s+للنظر|في\s+اطار\s+الجهود\s+المبذوله|انطلاقا\s+من\s+حرص\S*|بما\s+يضمن\s+تحقيق|يسعي\s+جاهدا\s+الي|يشكل\s+خطوه\s+(?:هامه|مهمه)\s+نحو)"), "احذف الحشو اللفظي وابقِ على المعلومة المباشرة."),
    ("ar_empty_emphasis", "medium", re.compile(r"(?:(?:من\s+|وال|و)?جدير\s+بالذكر|من\s+الاهميه\s+بمكان|مما\s+لا\s+يدع\s+مجالا\s+للشك|في\s+حقيقه\s+الامر|علي\s+صعيد\s+اخر|من\s+هذا\s+المنطلق|وبطبيعه\s+الحال|في\s+نهايه\s+اليوم|بكل\s+تاكيد|دون\s+ادني\s+شك|لا\s+يمكن\s+انكار\s+ان)"), "احذف عبارة التأكيد الفارغة وادخل في المعلومة مباشرة."),
    ("ar_chatbot_wrapper", "high", re.compile(r"(?:^|\n)\s*(?:بالتاكيد[!؟:]?|يسعدني\s+مساعدتك|سؤال\s+رائع|اليك\s+(?:ملخص|الاجابه)|اتمني\s+ان\s+يكون\s+هذا\s+مفيدا)"), "احذف مقدمات وخواتيم الدردشة الآلية بالكامل."),
    ("ar_calque_cliche", "high", re.compile(r"(?:[يت]لعب(?:\s+\S+){0,3}\s+دورا\s+(?:حيويا|محوريا)|[يت]سلط(?:\s+\S+){0,3}\s+الضوء\s+علي|[يت]مهد(?:\s+\S+){0,3}\s+الطريق\s+ل|تحت\s+مظله|[يت]عكس(?:\s+\S+){0,3}\s+التزاما\s+راسخا|[يت]سهم\s+بشكل\s+(?:كبير|فعال)\s+في|[يت]فتح\s+الباب\s+امام)"), "استبدل التركيب المترجم حرفياً بفعل عربي أصيل (يُبرز، يُتيح، يُثبت، يُعزز)."),
    ("ar_synonym_pair", "medium", re.compile(r"(?:الشامل\s+والمتكامل|الفعاله\s+والمثمره|التحديات\s+والصعوبات|الابتكار\s+والابداع|التطوير\s+والتحسين|الاهميه\s+القصوي\s+والدور\s+المحوري)"), "اكتفِ بأدق الكلمتين واحذف الترادف الحشوي."),
    ("ar_triad_cliche", "weak", re.compile(r"(?:الكفاءه\s+والفعاليه\s+والجوده|التطوير\s+والتحديث\s+والابتكار|التعاون\s+والتكامل\s+والتنسيق|الاستدامه\s+والنمو\s+والازدهار)"), "اختصر الثلاثية المعلبة إلى العنصر الفعلي المقصود."),
    ("ar_inflated_noun", "high", re.compile(r"(?:طفره\s+نوعيه|قفزه\s+نوعيه|منظومه\s+متكامله|خارطه\s+طريق|نقطه\s+تحول\s+مفصليه|رؤيه\s+ثاقبه|بيئه\s+حاضنه|افاق\s+جديده|تحول\s+جذري|علي\s+نحو\s+غير\s+مسبوق|بصوره\s+غير\s+مسبوقه|يشهد\s+تطورا\s+متسارعا|في\s+عصر\s+الرقمنه|اقصي\s+استفاده\s+ممكنه|بذل\s+قصاري\s+الجهد|علي\s+اكمل\s+وجه|باعلي\s+معايير\s+الجوده)"), "سمِّ الإجراء أو النتيجة الفعلية بدلاً من التهويل اللفظي."),
    ("ar_formulaic_transition", "medium", re.compile(r"(?:انطلاقا\s+من\s+هذا|في\s+ضوء\s+ما\s+سبق|خلاصه\s+القول|بات\s+من\s+الواضح|لا\s+يخفي\s+علي\s+احد|وفي\s+هذا\s+الاطار|وفي\s+ذات\s+السياق|من\s+ناحيه\s+اخري)"), "احذف الرابط الآلي وانتقل مباشرة إلى النتيجة أو السبب."),
    ("ar_weak_periphrasis", "weak", re.compile(r"(?:تم\s+القيام\s+ب|يتم\s+العمل\s+علي|تعمل\s+علي\s+تعزيز|يقوم\s+ب(?:تنفيذ|تطوير|اعداد)|(?:تم|يتم|تتم|جري|يجري)\s+\S+(?:\s+\S+){0,3}\s+من\s+قبل\b)"), "استبدل التركيب المترهل بالفعل المباشر (نفّذ، طوّر، أعدّ، عزّز)."),
    ("ar_email_cliche", "medium", re.compile(r"(?:امل\s+ان\s+يصلك\s+بريدي|لا\s+تتردد\s+في\s+التواصل|نشكركم\s+علي\s+حسن\s+تعاونكم\s+وتفهمكم|اود\s+ان\s+اغتنم\s+هذه\s+الفرصه)"), "احذف قوالب المراسلات المترجمة وابدأ بالطلب أو المعلومة مباشرة."),
    ("ar_throat_clearing", "medium", re.compile(r"(?:يمكن\s+القول\s+ان|لا\s+بد\s+من\s+الاشاره\s+الي|من\s+الضروري\s+ان\s+نشير\s+الي|من\s+المهم\s+ان\s+ندرك\s+ان)"), "ادخل في المعلومة مباشرة دون مقدمات تمهيدية مثل «يمكن القول» أو «من المهم أن ندرك»."),
    ("ar_vague_scope", "medium", re.compile(r"(?:في\s+شتي\s+المجالات|في\s+مختلف\s+الميادين|علي\s+الصعيدين\s+المحلي\s+والعالمي|بشكل\s+او\s+باخر|بكل\s+معني\s+الكلمه)"), "حدّد المجال أو النطاق الفعلي بدلاً من التعميمات الفضفاضة."),
    ("ar_vague_attribution", "medium", re.compile(r"(?:يري\s+الخبراء|يؤكد\s+المختصون|يشير\s+المراقبون|يجمع\s+المحللون|تشير\s+الدراسات\s+الي)"), "سمِّ المصدر أو الدراسة أو الخبير المحدد، أو احذف الإحالة المبهمة."),
    ("ar_social_slop", "medium", re.compile(r"(?:السر\s+يكمن\s+في|الحقيقه\s+التي\s+لا\s+يخبرك\s+بها\s+احد|دعني\s+اخبرك|اليك\s+السبب|ببساطه\s+شديده|البيانات\s+تخبرنا|القرار\s+يفرض\s+نفسه)"), "احذف قوالب التشويق المصطنعة والفاعلية الزائفة وادخل في المعلومة أو الواقعة مباشرة."),
]

_AR_PUNCT_TELL_RE = re.compile(r"[\u0621-\u064A][ \t]*[,;?](?=\s|$)")


def _detect_lang(text: str) -> str:
    ar_count = len(re.findall(r"[\u0621-\u064A]", text))
    en_count = len(re.findall(r"[A-Za-z]", text))
    if ar_count == 0 and en_count == 0:
        return "unknown"
    if ar_count > 0 and en_count > 0:
        ratio = min(ar_count, en_count) / max(ar_count, en_count)
        if ratio >= 0.2:
            return "mixed"
    return "ar" if ar_count >= en_count else "en"


def _match_lines(text: str, rx: re.Pattern[str]) -> List[int]:
    lines: List[int] = []
    for m in rx.finditer(text):
        ln = text.count("\n", 0, m.start()) + 1
        if ln not in lines:
            lines.append(ln)
        if len(lines) >= 5:
            break
    return lines


def lint_text(
    text: Any,
    lang: str = "auto",
    ignore_patterns: set[str] | None = None,
    min_severity: str = "weak",
    strict: bool = False,
    profile: str = "general",
) -> Dict[str, Any]:
    if not isinstance(text, str):
        return {
            "status": "FAIL",
            "execution_authorized": False,
            "errors": ["invalid_input_type:expected_str"],
            "tell_count": 0,
            "tells": [],
        }
    prof_cfg = PROFILE_RULES.get(profile, PROFILE_RULES["general"])
    effective_ignore = set(prof_cfg["ignore"])
    if ignore_patterns:
        effective_ignore |= ignore_patterns
    sev_overrides: Dict[str, str] = prof_cfg["severity_overrides"]

    no_fm = _YAML_FRONTMATTER_RE.sub("", text)
    raw_prose = _MD_BLOCKQUOTE_LINE_RE.sub("", _HTML_COMMENT_RE.sub("", _strip_code_spans(no_fm)))
    prose_text = _strip_invisible_cf(raw_prose)
    findings: List[Dict[str, Any]] = []
    pres_bidi_matches = _AR_PRES_B_OR_BIDI_RE.findall(raw_prose)
    if pres_bidi_matches:
        findings.append({
            "pattern": "ar_presentation_or_bidi",
            "severity": "high",
            "count": len(pres_bidi_matches),
            "hint": "Remove Arabic presentation forms or hidden bidi override characters.",
        })
    dec_heads = _DECORATIVE_HEADING_RE.findall(prose_text)
    if dec_heads:
        findings.append({
            "pattern": "decorative_headings",
            "severity": "medium",
            "count": len(dec_heads),
            "samples": [h.strip() for h in dec_heads[:3]],
            "lines": _match_lines(prose_text, _DECORATIVE_HEADING_RE),
            "hint": "Remove decorative emojis or arrows from headings; use plain headings.",
        })
    bold_list_matches = _BOLD_LABEL_LIST_RE.findall(prose_text)
    if bold_list_matches:
        findings.append({
            "pattern": "bold_label_list",
            "severity": "medium",
            "count": len(bold_list_matches),
            "samples": [m.strip() for m in bold_list_matches[:3]],
            "lines": _match_lines(prose_text, _BOLD_LABEL_LIST_RE),
            "hint": "Convert decorative bold-label bullets into clean prose or unbolded items.",
        })
    rep_words = [m.group(0) for m in _REPEATED_WORD_RE.finditer(prose_text)]
    if rep_words:
        findings.append({
            "pattern": "repeated_word",
            "severity": "medium",
            "count": len(rep_words),
            "samples": rep_words[:3],
            "lines": _match_lines(prose_text, _REPEATED_WORD_RE),
            "hint": "Remove accidental consecutive duplicate word (e.g., 'the the', 'في في').",
        })
    excl_matches = _EXCESS_EXCL_RE.findall(prose_text)
    if excl_matches:
        findings.append({
            "pattern": "excess_exclamation",
            "severity": "weak",
            "count": len(excl_matches),
            "samples": excl_matches[:3],
            "lines": _match_lines(prose_text, _EXCESS_EXCL_RE),
            "hint": "Replace repeated exclamation marks (!!/!!!) with a period or single '!'.",
        })
    hr_matches = _HR_DIVIDER_RE.findall(prose_text)
    cluster_min = 2 if strict else 3
    if len(hr_matches) >= cluster_min:
        findings.append({
            "pattern": "excess_hr_dividers",
            "severity": "weak",
            "count": len(hr_matches),
            "lines": _match_lines(prose_text, _HR_DIVIDER_RE),
            "hint": "Remove repeated horizontal rule (---) dividers between sections.",
        })
    curly_finding: Dict[str, Any] | None = None
    if lang in ("auto", "en"):
        for name, sev, rx, hint in EN_PATTERNS:
            matches = rx.findall(prose_text)
            if name in ("em_dash_overuse", "passive_cluster"):
                if len(matches) >= cluster_min:
                    findings.append({"pattern": name, "severity": sev, "count": len(matches), "lines": _match_lines(prose_text, rx), "hint": hint})
            elif name == "curly_quotes":
                if matches:
                    curly_finding = {"pattern": name, "severity": sev, "count": len(matches), "samples": matches[:3], "lines": _match_lines(prose_text, rx), "hint": hint}
            elif matches:
                findings.append({"pattern": name, "severity": sev, "count": len(matches), "samples": matches[:3], "lines": _match_lines(prose_text, rx), "hint": hint})
    if lang in ("auto", "ar"):
        ar_text = _normalize_arabic(prose_text)
        for name, sev, rx, hint in AR_PATTERNS:
            matches = rx.findall(ar_text)
            if matches:
                findings.append({"pattern": name, "severity": sev, "count": len(matches), "samples": [m.strip() for m in matches[:3]], "lines": _match_lines(ar_text, rx), "hint": hint})
        punct_matches = _AR_PUNCT_TELL_RE.findall(prose_text)
        if punct_matches:
            findings.append({
                "pattern": "ar_punctuation_tells",
                "severity": "weak",
                "count": len(punct_matches),
                "samples": [m.strip() for m in punct_matches[:3]],
                "lines": _match_lines(prose_text, _AR_PUNCT_TELL_RE),
                "hint": "استخدم علامات الترقيم العربية (، و ؛ و ؟) بدلاً من اللاتينية (, و ; و ?) في النص العربي.",
            })
    if curly_finding is not None and findings:
        findings.append(curly_finding)
    if effective_ignore:
        findings = [f for f in findings if f["pattern"] not in effective_ignore]
    if sev_overrides:
        for f in findings:
            if f["pattern"] in sev_overrides:
                f["severity"] = sev_overrides[f["pattern"]]
    sev_rank = {"high": 0, "medium": 1, "weak": 2}
    max_rank = sev_rank.get(min_severity, 2)
    if max_rank < 2:
        findings = [f for f in findings if sev_rank.get(f.get("severity", "medium"), 1) <= max_rank]
    tell_total = sum(f["count"] for f in findings)
    top_fixes = [
        {
            "pattern": f["pattern"],
            "severity": f["severity"],
            "lines": f.get("lines", []),
            "hint": f.get("hint", ""),
        }
        for f in sorted(findings, key=lambda x: (sev_rank.get(x.get("severity", "medium"), 1), -x.get("count", 0)))[:3]
    ]
    return {
        "status": "PASS" if tell_total == 0 else "WARN",
        "execution_authorized": False,
        "detected_lang": _detect_lang(prose_text),
        "profile": profile,
        "word_count": len(text.split()),
        "tell_count": tell_total,
        "tells": findings,
        "top_fixes": top_fixes,
    }


def _extract_fact_tokens(text: str) -> Counter[str]:
    fenced_stripped = _strip_fenced_code_blocks(text)
    tokens: List[str] = []
    for ic in _INLINE_CODE_TOKEN_RE.findall(fenced_stripped):
        tokens.append(f"CODE:{ic.strip()}")
    for qs in _AR_QUOTE_SPAN_RE.findall(fenced_stripped):
        tokens.append(f"QUOTE:{qs.strip()}")
    for ct in _CITATION_TOKEN_RE.findall(fenced_stripped):
        tokens.append(f"CITE:{ct}")
    for ml in _MD_REL_LINK_RE.findall(fenced_stripped):
        tokens.append(f"LINK:{ml}")
    cleaned = _strip_invisible_cf(_strip_inline_code_spans(fenced_stripped)).translate(_AR_DIGITS_MAP)
    cleaned = cleaned.replace("\u066b", ".").replace("\u066c", ",").replace("\u066a", "%").replace("\u2212", "-")
    for m in _FACT_TOKEN_RE.finditer(cleaned):
        tok = m.group(0).rstrip(".,;:)")
        if not tok:
            continue
        if tok.startswith("%") and len(tok) > 1:
            tok = tok[1:] + "%"
        if tok.endswith("%"):
            tok = re.sub(r"[ \t]+%", "%", tok)
        if "@" in tok and not tok.startswith("http"):
            tok = tok.lower()
        if re.fullmatch(r"-?\d+(?:,\d{3})+(?:\.\d+)?%?", tok):
            tok = tok.replace(",", "")
        tokens.append(tok)
    for cm in _CURRENCY_CODE_RE.finditer(cleaned):
        tokens.append(f"CURR:{cm.group(0)}")
    return Counter(tokens)


def verify_fact_preservation(before: Any, after: Any) -> Dict[str, Any]:
    """Read-only check verifying numbers, dates, URLs, emails, IBANs, inline code, and «...» quotes are preserved."""
    if not isinstance(before, str) or not isinstance(after, str):
        return {
            "status": "FAIL",
            "execution_authorized": False,
            "errors": ["invalid_input_type:expected_str"],
            "missing_tokens": [],
            "added_tokens": [],
        }
    c_before = _extract_fact_tokens(before)
    c_after = _extract_fact_tokens(after)
    missing = sorted((c_before - c_after).elements())
    added = sorted((c_after - c_before).elements())
    return {
        "status": "PASS" if not missing and not added else "WARN",
        "execution_authorized": False,
        "before_token_count": sum(c_before.values()),
        "after_token_count": sum(c_after.values()),
        "missing_tokens": missing,
        "added_tokens": added,
    }


def _read_safe_text(path_str: str) -> tuple[str | None, str | None]:
    p = Path(path_str)
    if portable_guard.has_symlink_in_path(p):
        return None, "symlink_input_forbidden"
    try:
        if not p.is_file():
            return None, "read_error:not a regular file"
        if p.stat().st_size > MAX_FILE_BYTES:
            return None, "file_too_large"
        return p.read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"read_error:{exc}"


def _norm_starter(word: str) -> str:
    w = word.lower().translate(_AR_NORM_MAP)
    if len(w) >= 4 and w[0] in ("و", "ف") and "\u0621" <= w[1] <= "\u064a":
        w = w[1:]
    return w


def audit_rhythm(text: str) -> Dict[str, Any]:
    """Measure sentence-length burstiness, vocabulary diversity (TTR), paragraph density, reading time, and repeated starters (EN/AR)."""
    if not isinstance(text, str):
        return {"status": "FAIL", "execution_authorized": False, "error": "text_must_be_string"}
    no_fm = _YAML_FRONTMATTER_RE.sub("", text)
    prose_only = _MD_HEADING_LINE_RE.sub("", _HR_DIVIDER_RE.sub("", _MD_BLOCKQUOTE_LINE_RE.sub("", _MD_TABLE_LINE_RE.sub("", _strip_code_spans(no_fm)))))
    prose_only = _AR_DIACRITICS_RE.sub("", prose_only).translate(_AR_DIGITS_MAP).replace("\u066b", ".")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", prose_only) if p.strip()]
    para_word_counts = [len(re.findall(r"[A-Za-z0-9\u0621-\u064A]+", p)) for p in paragraphs]
    para_word_counts = [c for c in para_word_counts if c > 0]
    long_paras = sum(1 for c in para_word_counts if c > 120)

    prose_only = _ABBREV_DOT_RE.sub(lambda m: m.group(0).replace(".", ""), prose_only)
    prose_only = re.sub(r"(?<=\d)\.(?=\d)", "_DOT_", prose_only)
    raw_sents = [s.strip() for s in re.split(r"[.!؟?\n]+", prose_only) if s.strip()]
    lengths: List[int] = []
    starters: List[str] = []
    all_words: List[str] = []
    for s in raw_sents:
        words = re.findall(r"[A-Za-z0-9\u0621-\u064A]+", s)
        if not words:
            continue
        lengths.append(len(words))
        starters.append(_norm_starter(words[0]))
        all_words.extend(w.lower().translate(_AR_NORM_MAP) for w in words)
    n = len(lengths)
    if n == 0:
        return {
            "status": "PASS",
            "sentence_count": 0,
            "avg_words": 0.0,
            "word_std_dev": 0.0,
            "ttr": 0.0,
            "short_sentences": 0,
            "long_sentences": 0,
            "paragraph_count": len(para_word_counts),
            "long_paragraphs": long_paras,
            "reading_time_sec": 0,
            "repeated_starter_runs": 0,
            "monotone_rhythm": False,
            "execution_authorized": False,
        }
    total_words = sum(lengths)
    avg = total_words / n
    var = sum((x - avg) ** 2 for x in lengths) / n
    std = round(var ** 0.5, 2)
    ttr = round(len(set(all_words)) / total_words, 3) if total_words else 0.0
    short_s = sum(1 for x in lengths if x <= 8)
    long_s = sum(1 for x in lengths if x > 35)
    reading_time_sec = max(1, round(total_words * 60 / 200))
    rep_runs = 0
    run_len = 1
    for i in range(1, len(starters)):
        if starters[i] == starters[i - 1]:
            run_len += 1
            if run_len == 3:
                rep_runs += 1
        else:
            run_len = 1
    monotone = (n >= 4 and std < 1.5) or rep_runs > 0
    return {
        "status": "WARN" if monotone else "PASS",
        "sentence_count": n,
        "avg_words": round(avg, 2),
        "word_std_dev": std,
        "ttr": ttr,
        "short_sentences": short_s,
        "long_sentences": long_s,
        "paragraph_count": len(para_word_counts),
        "long_paragraphs": long_paras,
        "reading_time_sec": reading_time_sec,
        "repeated_starter_runs": rep_runs,
        "monotone_rhythm": monotone,
        "execution_authorized": False,
    }


def score_naturalness(lint_res: Dict[str, Any], rhythm_res: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Compute a 0-100 naturalness score and grade (A/B/C/D) from lint and rhythm audits."""
    tells_list = lint_res.get("tells") or []
    if tells_list:
        weights = {"high": 14, "medium": 10, "weak": 4}
        raw_penalty = sum(int(f.get("count", 0)) * weights.get(f.get("severity", "medium"), 12) for f in tells_list)
        penalty = min(75, raw_penalty)
        tells = int(lint_res.get("tell_count", sum(int(f.get("count", 0)) for f in tells_list)))
    else:
        tells = int(lint_res.get("tell_count", 0))
        penalty = min(75, tells * 12)
    if rhythm_res and rhythm_res.get("monotone_rhythm"):
        penalty += 15
    if rhythm_res and rhythm_res.get("long_paragraphs", 0) > 0:
        penalty += min(10, int(rhythm_res["long_paragraphs"]) * 5)
    score = max(0, 100 - penalty)
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else "D"
    return {
        "score": score,
        "grade": grade,
        "tell_count": tells,
        "monotone_rhythm": bool(rhythm_res.get("monotone_rhythm")) if rhythm_res else False,
        "long_paragraphs": int(rhythm_res.get("long_paragraphs", 0)) if rhythm_res else 0,
        "execution_authorized": False,
    }


def format_summary(res: Dict[str, Any]) -> str:
    """Format a compact human-readable diagnostic summary."""
    sc = res.get("naturalness", {})
    rhy = res.get("rhythm", {})
    lines = [
        f"Status: {res.get('status')} | Score: {sc.get('score', '?')}/100 ({sc.get('grade', '?')}) | Lang: {res.get('detected_lang', '?')} | Profile: {res.get('profile', 'general')}",
        f"Words: {res.get('word_count', 0)} (~{rhy.get('reading_time_sec', 0)}s) | Tells: {res.get('tell_count', 0)} | Sentences: {rhy.get('sentence_count', 0)} (avg {rhy.get('avg_words', 0)}w, std {rhy.get('word_std_dev', 0)}, TTR {rhy.get('ttr', 0)}) | Paragraphs: {rhy.get('paragraph_count', 0)} (long: {rhy.get('long_paragraphs', 0)})",
    ]
    for fx in res.get("top_fixes", []):
        ln = f"L{','.join(map(str, fx['lines']))}" if fx.get("lines") else "-"
        lines.append(f"- [{fx.get('severity')}] {fx.get('pattern')} ({ln}): {fx.get('hint')}")
    return "\n".join(lines)


def format_compare_summary(res: Dict[str, Any]) -> str:
    """Format a compact human-readable before/after comparison summary."""
    nb = res.get("naturalness_before", {})
    na = res.get("naturalness_after", {})
    delta = res.get("score_delta", 0)
    sign = "+" if delta > 0 else ""
    fp = res.get("fact_preservation", {})
    la = res.get("lint_after", {})
    lines = [
        f"Compare Status: {res.get('status')} | Score: {nb.get('score', '?')} -> {na.get('score', '?')} ({sign}{delta}) | Grade: {na.get('grade', '?')}",
        f"Tells: {res.get('tells_before', '?')} -> {la.get('tell_count', 0)} (removed {res.get('tells_removed', 0)}) | Facts Preserved: {fp.get('status')} (before {fp.get('before_token_count', 0)} -> after {fp.get('after_token_count', 0)})",
    ]
    if fp.get("missing_tokens"):
        lines.append(f"- Missing tokens: {', '.join(fp['missing_tokens'])}")
    if fp.get("added_tokens"):
        lines.append(f"- Added tokens: {', '.join(fp['added_tokens'])}")
    return "\n".join(lines)


def audit_directory(
    dir_path: str,
    lang: str = "auto",
    ignore_patterns: set[str] | None = None,
    min_severity: str = "weak",
    strict: bool = False,
    profile: str = "general",
) -> Dict[str, Any]:
    """Batch-audit all .md and .txt files under a directory (read-only, symlink-safe)."""
    d = Path(dir_path)
    if portable_guard.has_symlink_in_path(d) or not d.is_dir():
        return {"status": "FAIL", "execution_authorized": False, "errors": ["invalid_or_symlink_directory"]}
    files = sorted(p for p in d.rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt") and not portable_guard.has_symlink_in_path(p))[:100]
    results: List[Dict[str, Any]] = []
    for f in files:
        txt, err = _read_safe_text(str(f))
        if err is not None or txt is None:
            results.append({"file": f.relative_to(d).as_posix(), "status": "FAIL", "error": err})
            continue
        lr = lint_text(txt, lang=lang, ignore_patterns=ignore_patterns, min_severity=min_severity, strict=strict, profile=profile)
        rh = audit_rhythm(txt)
        sc = score_naturalness(lr, rh)
        results.append({
            "file": f.relative_to(d).as_posix(),
            "status": lr["status"],
            "score": sc["score"],
            "grade": sc["grade"],
            "tell_count": lr["tell_count"],
        })
    scores = [r["score"] for r in results if "score" in r]
    avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0
    any_warn = any(r["status"] != "PASS" for r in results)
    return {
        "status": "WARN" if any_warn else "PASS",
        "execution_authorized": False,
        "profile": profile,
        "file_count": len(results),
        "avg_score": avg_score,
        "files": results,
    }


def format_dir_summary(res: Dict[str, Any]) -> str:
    lines = [f"Dir Status: {res.get('status')} | Profile: {res.get('profile', 'general')} | Files: {res.get('file_count', 0)} | Avg Score: {res.get('avg_score', 0)}/100"]
    for f in res.get("files", []):
        lines.append(f"- {f.get('file')}: {f.get('status')} | Score {f.get('score', '?')} ({f.get('grade', '?')}) | Tells: {f.get('tell_count', 0)}")
    return "\n".join(lines)


def format_markdown_report(res: Dict[str, Any]) -> str:
    """Format a lint, compare, or directory result as a clean Markdown report."""
    if "files" in res:
        lines = [
            f"### Humanizer Directory Report ({res.get('status')})",
            "",
            f"- **Files:** {res.get('file_count', 0)} | **Average Score:** {res.get('avg_score', 0)}/100 | **Profile:** `{res.get('profile', 'general')}`",
            "",
            "| File | Status | Score | Tells |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for f in res.get("files", []):
            lines.append(f"| `{f.get('file')}` | {f.get('status')} | {f.get('score', '?')} ({f.get('grade', '?')}) | {f.get('tell_count', 0)} |")
        return "\n".join(lines)
    if "fact_preservation" in res:
        nb, na = res.get("naturalness_before", {}), res.get("naturalness_after", {})
        fp = res.get("fact_preservation", {})
        lines = [
            f"### Humanizer Compare Report ({res.get('status')})",
            "",
            "| Metric | Before | After |",
            "| :--- | :--- | :--- |",
            f"| Naturalness | {nb.get('score', '?')}/100 ({nb.get('grade', '?')}) | {na.get('score', '?')}/100 ({na.get('grade', '?')}) |",
            f"| AI Tells | {res.get('tells_before', '?')} | {res.get('lint_after', {}).get('tell_count', 0)} |",
            f"| Fact Tokens | {fp.get('before_token_count', 0)} | {fp.get('after_token_count', 0)} ({fp.get('status')}) |",
        ]
        return "\n".join(lines)
    sc = res.get("naturalness", {})
    rhy = res.get("rhythm", {})
    lines = [
        f"### Humanizer Lint Report ({res.get('status')})",
        "",
        f"- **Score:** {sc.get('score', '?')}/100 ({sc.get('grade', '?')}) | **Language:** {res.get('detected_lang', '?')} | **Profile:** `{res.get('profile', 'general')}`",
        f"- **Words:** {res.get('word_count', 0)} (~{rhy.get('reading_time_sec', 0)}s) | **Tells:** {res.get('tell_count', 0)} | **TTR:** {rhy.get('ttr', 0)} | **Long Paragraphs:** {rhy.get('long_paragraphs', 0)}",
    ]
    if res.get("top_fixes"):
        lines.append("")
        for fx in res["top_fixes"]:
            lines.append(f"- **[{fx.get('severity')}] `{fx.get('pattern')}`:** {fx.get('hint')}")
    return "\n".join(lines)


def _emit(payload: Dict[str, Any], compact: bool) -> None:
    if compact:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only prose AI-tell linter & fact-preservation checker (EN/AR).")
    ap.add_argument("text_file", nargs="?", help="Path to UTF-8 text or markdown file.")
    ap.add_argument("--stdin", action="store_true", help="Read UTF-8 draft text from stdin.")
    ap.add_argument("--dir", metavar="DIR", help="Batch-audit all .md and .txt files in a directory.")
    ap.add_argument("--compare", metavar="AFTER_FILE", help="Compare rewritten file against text_file for fact preservation and lint.")
    ap.add_argument("--rhythm-only", action="store_true", help="Run sentence-rhythm and burstiness audit only.")
    ap.add_argument("--score-only", action="store_true", help="Emit 0-100 naturalness score and grade only.")
    ap.add_argument("--lang", choices=["auto", "ar", "en"], default="auto", help="Filter lint patterns by language (default: auto).")
    ap.add_argument("--profile", choices=sorted(PROFILE_RULES.keys()), default="general", help="Domain profile for rule carve-outs and severity tuning (default: general).")
    ap.add_argument("--ignore-pattern", default="", help="Comma-separated pattern names to suppress.")
    ap.add_argument("--min-severity", choices=["weak", "medium", "high"], default="weak", help="Minimum severity to report (default: weak).")
    ap.add_argument("--strict", action="store_true", help="Lower cluster threshold from 3 to 2 for dashes, passive voice, and HR dividers.")
    ap.add_argument("--fail-under", type=int, default=None, metavar="SCORE", help="Exit non-zero if naturalness score is below SCORE.")
    ap.add_argument("--summary", action="store_true", help="Emit a human-readable summary instead of JSON.")
    ap.add_argument("--markdown", action="store_true", help="Emit a Markdown report instead of JSON.")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    ap.add_argument("--list-patterns", action="store_true", help="List all supported pattern names, languages, and severities.")
    ap.add_argument("--version", action="version", version=f"humanizer_lint {__version__}")
    args = ap.parse_args(argv)

    if args.list_patterns:
        patterns = [
            {"pattern": "ar_presentation_or_bidi", "lang": "ar", "severity": "high"},
            {"pattern": "decorative_headings", "lang": "any", "severity": "medium"},
            {"pattern": "bold_label_list", "lang": "any", "severity": "medium"},
            {"pattern": "repeated_word", "lang": "any", "severity": "medium"},
            {"pattern": "excess_exclamation", "lang": "any", "severity": "weak"},
            {"pattern": "excess_hr_dividers", "lang": "any", "severity": "weak"},
            {"pattern": "ar_punctuation_tells", "lang": "ar", "severity": "weak"},
        ]
        patterns.extend({"pattern": n, "lang": "en", "severity": s} for n, s, _, _ in EN_PATTERNS)
        patterns.extend({"pattern": n, "lang": "ar", "severity": s} for n, s, _, _ in AR_PATTERNS)
        _emit({"version": __version__, "profiles": sorted(PROFILE_RULES.keys()), "count": len(patterns), "patterns": patterns}, args.compact)
        return 0

    if args.dir:
        ignored = {p.strip() for p in args.ignore_pattern.split(",") if p.strip()} if args.ignore_pattern else None
        res = audit_directory(args.dir, lang=args.lang, ignore_patterns=ignored, min_severity=args.min_severity, strict=args.strict, profile=args.profile)
        if args.markdown and res.get("status") != "FAIL":
            print(format_markdown_report(res))
        elif args.summary and res.get("status") != "FAIL":
            print(format_dir_summary(res))
        else:
            _emit(res, args.compact)
        if res.get("status") == "FAIL":
            return 1
        if args.fail_under is not None:
            return 0 if res.get("avg_score", 0) >= args.fail_under else 1
        return 0 if res.get("status") == "PASS" else 1

    if args.stdin:
        content = sys.stdin.read(MAX_FILE_BYTES + 1)
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            _emit({"status": "FAIL", "execution_authorized": False, "errors": ["file_too_large"]}, args.compact)
            return 1
    elif args.text_file:
        content, err = _read_safe_text(args.text_file)
        if err is not None:
            _emit({"status": "FAIL", "execution_authorized": False, "errors": [err]}, args.compact)
            return 1
    else:
        _emit({"status": "FAIL", "execution_authorized": False, "errors": ["missing_input:provide_text_file_or_stdin"]}, args.compact)
        return 1

    ignored = {p.strip() for p in args.ignore_pattern.split(",") if p.strip()} if args.ignore_pattern else None

    if args.compare:
        after_content, err2 = _read_safe_text(args.compare)
        if err2 is not None:
            _emit({"status": "FAIL", "execution_authorized": False, "errors": [err2]}, args.compact)
            return 1
        lint_before = lint_text(content, lang=args.lang, ignore_patterns=ignored, min_severity=args.min_severity, strict=args.strict, profile=args.profile)
        rhy_before = audit_rhythm(content)
        sc_before = score_naturalness(lint_before, rhy_before)
        lint_res = lint_text(after_content, lang=args.lang, ignore_patterns=ignored, min_severity=args.min_severity, strict=args.strict, profile=args.profile)
        rhy_after = audit_rhythm(after_content)
        sc_after = score_naturalness(lint_res, rhy_after)
        fact_res = verify_fact_preservation(content, after_content)
        overall = "PASS" if (lint_res["status"] == "PASS" and fact_res["status"] == "PASS") else "WARN"
        res = {
            "status": overall,
            "execution_authorized": False,
            "profile": args.profile,
            "lint_after": lint_res,
            "rhythm_after": rhy_after,
            "tells_before": lint_before["tell_count"],
            "tells_removed": lint_before["tell_count"] - lint_res["tell_count"],
            "naturalness_before": sc_before,
            "naturalness_after": sc_after,
            "score_delta": sc_after["score"] - sc_before["score"],
            "fact_preservation": fact_res,
        }
        if args.markdown:
            print(format_markdown_report(res))
        elif args.summary:
            print(format_compare_summary(res))
        else:
            _emit(res, args.compact)
        if args.fail_under is not None and sc_after["score"] < args.fail_under:
            return 1
        return 0 if overall == "PASS" else 1

    if args.rhythm_only:
        res = audit_rhythm(content)
        _emit(res, args.compact)
        return 0 if res["status"] == "PASS" else 1

    res = lint_text(content, lang=args.lang, ignore_patterns=ignored, min_severity=args.min_severity, strict=args.strict, profile=args.profile)
    rhy = audit_rhythm(content)
    sc = score_naturalness(res, rhy)
    if args.score_only:
        _emit(sc, args.compact)
        threshold = args.fail_under if args.fail_under is not None else 75
        return 0 if sc["score"] >= threshold else 1
    res["rhythm"] = rhy
    res["naturalness"] = sc
    if args.markdown:
        print(format_markdown_report(res))
    elif args.summary:
        print(format_summary(res))
    else:
        _emit(res, args.compact)
    if args.fail_under is not None:
        return 0 if sc["score"] >= args.fail_under else 1
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

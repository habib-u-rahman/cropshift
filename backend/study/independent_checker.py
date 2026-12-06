"""Independent, standalone fact-checker for AI-agronomist-style outputs.

This is a SEPARATE, independently written implementation from
app/advisor/verify.py and deliberately does NOT import it (not even
app.data.crop_repo) -- the point of this module is to give RQ3 a second,
independent judge of whether a generated answer is well-supported, so it
must not share code (and therefore not share bugs) with the system being
evaluated. It only depends on two plain data files that are not "the
verifier": app/data/crop_names.json (the 6-language crop-name glossary,
treated here as pure data) and a caller-supplied `facts` dict.

Run standalone with no app import:
    python -m study.independent_checker --help

WHAT IT CHECKS
--------------
Given a piece of generated text, a target language code, and a `facts`
dict (the structured numbers/crops/sources an answer is supposed to be
grounded in), `check_text()` returns:

  - claims               every number the text makes, with its detected
                          unit and nearest crop mention, and whether that
                          number matches something in `facts`
  - unsupported_numbers  the subset of claims whose number does not match
                          any value in `facts` within a 5% relative
                          tolerance
  - wrong_crops          crop names mentioned (in any of the 6 supported
                          languages) that are not among the crops `facts`
                          says are actually in play
  - invented_facts       named sources/claims of the form "according to
                          X" / "data shows X" etc. where X is not among
                          the sources `facts` says were actually used.
                          Citation-intro phrases are recognized in all 6
                          languages (en/es/fr/sw prefix-style; ar prefix-
                          style). KNOWN LIMITATIONS: (1) Urdu's common
                          citation grammar is a POSTPOSITION ("World Bank
                          کے مطابق") which a prefix regex can't catch, so
                          Urdu citation detection only fires on the few
                          prefix-style markers that do exist (e.g. "بقول")
                          -- real coverage for Urdu is lower than the other
                          5 languages; (2) `allowed_sources` is matched
                          against the literal source string, so a source
                          named in its OWN language (e.g. Arabic "الفاو"
                          for "FAO") will not match a Latin-script entry
                          like "FAO-56" and will be (incorrectly) flagged
                          as invented -- there's no cross-script source
                          glossary analogous to crop_names.json.
  - wrong_language_script  whether the text's dominant script doesn't
                          match the expected target language's script
                          family (and, best-effort, whether Arabic-script
                          text looks like the wrong one of ur/ar)
  - english_fragments    runs of English text embedded in a non-English
                          answer (for Arabic-script targets, any Latin
                          run; for other Latin-script targets, recognized
                          English stopwords/phrases only, since Spanish,
                          French and Swahili also use the Latin alphabet)

NUMBER PARSING
--------------
Numbers are recognized in four digit scripts: Western (0-9), Arabic-Indic
(U+0660-0669), Extended Arabic-Indic/Urdu (U+06F0-06F9), and with either a
decimal point or a decimal comma. Because a bare comma is genuinely
ambiguous between "decimal comma" (es/fr convention: "12,5" = 12.5) and
"thousands separator" (en convention: "1,234" = 1234), this module applies
the documented heuristic in `_normalize_number_token`: if both '.' and ','
appear, whichever comes LAST is the decimal separator; if only ',' appears
and it is followed by exactly 3 digits with nothing after, it is treated
as a thousands separator (dropped), otherwise as a decimal comma.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

STUDY_DIR = Path(__file__).resolve().parent
BACKEND_DIR = STUDY_DIR.parent
CROP_NAMES_FILE = BACKEND_DIR / "app" / "data" / "crop_names.json"

SUPPORTED_LANGUAGES = ("en", "ur", "es", "fr", "ar", "sw")
NUMBER_TOLERANCE_REL = 0.05  # 5%, per spec

# ---------------------------------------------------------------------------
# Digit / number normalization
# ---------------------------------------------------------------------------

_ARABIC_INDIC = {chr(0x0660 + i): str(i) for i in range(10)}
_EXT_ARABIC_INDIC = {chr(0x06F0 + i): str(i) for i in range(10)}
_DIGIT_MAP = {**_ARABIC_INDIC, **_EXT_ARABIC_INDIC}
_ARABIC_DECIMAL_SEP = "٫"  # Arabic decimal separator ٫
_ARABIC_THOUSANDS_SEP = "٬"  # Arabic thousands separator ٬

# Matches a run of digits (any supported script) with optional separators
# and a leading sign, e.g. "12.5", "1,234", "١٢٫٥", "۱۲۳٬۴۵۶".
_RAW_NUMBER_RE = re.compile(
    r"(?<![\w])[-+]?"
    r"[0-9٠-٩۰-۹]+"
    r"(?:[.,٫٬][0-9٠-٩۰-۹]+)*"
)
_LIST_MARKER_RE = re.compile(r"(?m)^\s*\d+[.)]\s+")
_SLOT_LABEL_RE = re.compile(r"(?i)\bY\d\b")
_FAO56_LABEL_RE = re.compile(r"(?i)\bFAO-?56\b")

# Small structural integers that are scale/label markers, not data claims
# (a "2-year rotation", "Y1"/"Y2" already stripped above, "3 tips", list
# numbering, and "X/100" scale scores).
STRUCTURAL_NUMBERS = {1.0, 2.0, 3.0, 4.0, 100.0}


def _normalize_digits(text: str) -> str:
    return "".join(_DIGIT_MAP.get(ch, ch) for ch in text)


def _normalize_number_token(token: str) -> float | None:
    """Converts one raw matched number token (after digit-script
    normalization) into a float, resolving the decimal-vs-thousands
    separator ambiguity. Returns None if the token doesn't parse."""
    t = token.replace(_ARABIC_THOUSANDS_SEP, "").replace(_ARABIC_DECIMAL_SEP, ".")
    sign = ""
    if t and t[0] in "+-":
        sign, t = t[0], t[1:]

    has_dot = "." in t
    has_comma = "," in t
    try:
        if has_dot and has_comma:
            # Whichever separator appears last is the decimal point.
            if t.rfind(",") > t.rfind("."):
                int_part, _, frac_part = t.replace(".", "").rpartition(",")
                t = f"{int_part}.{frac_part}"
            else:
                int_part, _, frac_part = t.replace(",", "").rpartition(".")
                t = f"{int_part}.{frac_part}"
        elif has_comma:
            int_part, _, frac_part = t.rpartition(",")
            if len(frac_part) == 3 and "," not in int_part:
                # Looks like a thousands group ("1,234"): drop the comma.
                t = int_part + frac_part
            else:
                t = f"{int_part}.{frac_part}"
        # else: plain '.' decimal or integer -- use as-is.
        return float(sign + t)
    except ValueError:
        return None


def _extract_numbers_with_spans(text: str) -> list[tuple[float, int, int]]:
    """Returns (value, start, end) for every number claim in `text`,
    after stripping list markers, Y1/Y2 slot labels, and FAO-56 labels
    (which are source/structure labels, not numeric claims)."""
    cleaned = _normalize_digits(text)
    cleaned = _LIST_MARKER_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    cleaned = _SLOT_LABEL_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    cleaned = _FAO56_LABEL_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    out = []
    for m in _RAW_NUMBER_RE.finditer(cleaned):
        val = _normalize_number_token(m.group(0))
        if val is not None:
            out.append((val, m.start(), m.end()))
    return out


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------

# Longest-first so "kg/ha" matches before "kg", etc.
_UNIT_TOKENS = [
    "mm/day", "kg/ha", "t/ha", "l/ha", "mm", "cm", "km", "kg", "ha", "°c",
    "deg c", "days", "day", "%", "g",
]
_UNIT_RE = re.compile(
    r"\s*(" + "|".join(re.escape(u) for u in _UNIT_TOKENS) + r")\b",
    re.IGNORECASE,
)


def _unit_after(text: str, end: int) -> str | None:
    m = _UNIT_RE.match(text[end : end + 12])
    return m.group(1).lower() if m else None


# ---------------------------------------------------------------------------
# Crop names (data file, not the app's verifier)
# ---------------------------------------------------------------------------


def _load_crop_names() -> dict[str, dict[str, str]]:
    with open(CROP_NAMES_FILE, encoding="utf-8") as f:
        return json.load(f)


def _find_crop_mentions(text: str, crop_names: dict[str, dict[str, str]]) -> list[tuple[str, int, int]]:
    """Returns (crop_id, start, end) for every crop name mention found in
    any of the 6 languages. Names shorter than 3 characters are skipped
    (too easily a false-positive substring of an unrelated word in short
    scripts, mirroring the same precaution needed in app/advisor/verify.py
    for Urdu "جو")."""
    lowered = text.lower()
    hits = []
    for crop_id, names in crop_names.items():
        for name in names.values():
            name_l = name.lower().strip()
            if len(name_l) < 3:
                continue
            start = 0
            while True:
                idx = lowered.find(name_l, start)
                if idx == -1:
                    break
                hits.append((crop_id, idx, idx + len(name_l)))
                start = idx + len(name_l)
    return hits


# ---------------------------------------------------------------------------
# Facts comparison
# ---------------------------------------------------------------------------


def _flatten_fact_numbers(obj) -> set[float]:
    numbers: set[float] = set()
    if isinstance(obj, bool):
        return numbers
    if isinstance(obj, (int, float)):
        numbers.add(round(float(obj), 4))
    elif isinstance(obj, dict):
        for v in obj.values():
            numbers |= _flatten_fact_numbers(v)
    elif isinstance(obj, list):
        for v in obj:
            numbers |= _flatten_fact_numbers(v)
    return numbers


def _number_is_supported(n: float, allowed: set[float]) -> bool:
    if n in STRUCTURAL_NUMBERS:
        return True
    for a in allowed:
        tol = max(1e-9, abs(a) * NUMBER_TOLERANCE_REL)
        if abs(n - a) <= tol:
            return True
    return False


def _allowed_crop_ids(facts: dict) -> set[str]:
    allowed: set[str] = set()
    allowed |= set(facts.get("per_crop", {}).keys())
    allowed |= set(facts.get("current_crops", []))
    allowed |= set(facts.get("rotation_crops", []))
    allowed |= set(facts.get("allowed_crops", []))
    return allowed


def _allowed_sources(facts: dict) -> set[str]:
    allowed: set[str] = set(facts.get("sources", []))
    for d in facts.get("data_sources", []):
        if isinstance(d, dict) and d.get("status", "ok") == "ok":
            allowed.add(d.get("source", ""))
        elif isinstance(d, str):
            allowed.add(d)
    allowed.discard("")
    return allowed


# ---------------------------------------------------------------------------
# "Invented facts": named-source claims not backed by `facts`
# ---------------------------------------------------------------------------

#  Citation-intro phrases, one alternation per supported language family.
# Latin-script languages (en/es/fr/sw) share one regex because the named
# entity that follows is captured by its Latin capitalization pattern
# ("NASA POWER", "Banque Mondiale"); Arabic-script languages (ur/ar) need a
# separate regex because Arabic script has no case distinction, so the
# named entity is instead captured as a short run of Arabic-script words.
_CITATION_INTRO_LATIN = (
    r"according to|based on|data from|source\s*:|per|citing"  # en
    r"|seg[uú]n|de acuerdo con|basado en|fuente\s*:"  # es
    r"|selon|d['’]apr[eè]s|bas[ée] sur|source\s*:"  # fr
    r"|kulingana na|kwa mujibu wa|kutoka kwa|chanzo\s*:"  # sw
)
# An optional leading article/connector ("the", "el/la/los/las", "le/la/
# les", "ya") between the intro phrase and the named entity itself, e.g.
# "according to THE World Bank" / "Selon LA Banque Mondiale" / "Kulingana
# na Benki YA Dunia" -- without this, the capture group (which requires an
# immediate uppercase word) misses the entity entirely.
_OPTIONAL_ARTICLE = r"(?:(?:the|el|la|los|las|le|les|ya)\s+)?"
_CITATION_RE_LATIN = re.compile(
    rf"(?i:{_CITATION_INTRO_LATIN})\s+(?i:{_OPTIONAL_ARTICLE})([A-Z][A-Za-z0-9&'.-]*(?:\s+(?:(?i:{_OPTIONAL_ARTICLE}))?[A-Z][A-Za-z0-9&'.-]*)*)"
)

# Only prefix-style Arabic-script citation phrases are covered (the named
# source follows the marker, as in English). Urdu's common citation
# grammar is a POSTPOSITION ("World Bank کے مطابق" = source-name FIRST,
# marker after) which a prefix regex structurally can't catch -- "بقول" is
# kept because it is itself used prefix-style in Urdu/Persian-influenced
# usage ("بقول عالمی بینک"). This is a deliberate, documented gap, not an
# oversight: see module docstring.
_CITATION_INTRO_ARABIC = r"حسب|بحسب|بقول|استناداً?\s*إلى|وفقاً?\s*لل?"
# One Arabic/Urdu "word": anything but whitespace, digits (any script), or
# common Arabic punctuation -- punctuation in Arabic script is routinely
# attached directly to the previous word with no space (e.g. "الدولي،"),
# so excluding it from the word-character class (rather than relying on a
# preceding \s) is what actually stops the capture at the clause boundary.
_ARABIC_WORD = r"[^\s،؛؟٫٬٪.,!?;:\"'«»ـ…0-9٠-٩۰-۹]+"
_CITATION_RE_ARABIC = re.compile(
    rf"(?:{_CITATION_INTRO_ARABIC})\s*((?:{_ARABIC_WORD})(?:\s+(?:{_ARABIC_WORD})){{0,1}})"
)


def _normalize_source_name(s: str) -> str:
    """Lowercases and collapses any run of non-alphanumeric characters to a
    single space, so "NASA POWER" (as a model would write it in prose),
    "nasa_power" (the app's raw internal source id) and "FAO-56" / "FAO 56"
    all compare equal. Leaves non-Latin (e.g. Arabic/Urdu) letters as-is --
    there's no case-folding to do, and allowed_sources is expected to list
    source names in their canonical (usually Latin/English) form."""
    return re.sub(r"[^a-z0-9؀-ۿ]+", " ", s.lower()).strip()


def _find_invented_facts(text: str, allowed_sources: set[str], target_lang: str) -> list[dict]:
    allowed_norm = {_normalize_source_name(s) for s in allowed_sources}
    pattern = _CITATION_RE_ARABIC if target_lang in _ARABIC_SCRIPT_LANGS else _CITATION_RE_LATIN
    invented = []
    for m in pattern.finditer(text):
        named = m.group(1).strip().rstrip(".,،۔")
        named_norm = _normalize_source_name(named)
        if named_norm and not any(named_norm in s or s in named_norm for s in allowed_norm):
            invented.append({"text": m.group(0), "named_source": named, "span": [m.start(), m.end()]})
    return invented


# ---------------------------------------------------------------------------
# Script / language detection
# ---------------------------------------------------------------------------

_LATIN_SCRIPT_LANGS = {"en", "es", "fr", "sw"}
_ARABIC_SCRIPT_LANGS = {"ur", "ar"}

# Letters that occur in Urdu but essentially never in standard Arabic
# prose -- a lightweight, best-effort signal (not a full script detector)
# for telling ur and ar apart once we already know the text is
# Arabic-script.
_URDU_ONLY_LETTERS = set("ٹڈڑںہے")


def _script_of_char(ch: str) -> str | None:
    if ch.isalpha():
        try:
            name = unicodedata.name(ch)
        except ValueError:
            return None
        if "ARABIC" in name:
            return "arabic"
        if "LATIN" in name:
            return "latin"
    return None


def _dominant_script(text: str) -> str | None:
    counts = {"latin": 0, "arabic": 0}
    for ch in text:
        s = _script_of_char(ch)
        if s:
            counts[s] += 1
    if counts["latin"] == 0 and counts["arabic"] == 0:
        return None
    return max(counts, key=counts.get)


def _check_language_script(text: str, target_lang: str) -> dict:
    dominant = _dominant_script(text)
    expected = "latin" if target_lang in _LATIN_SCRIPT_LANGS else "arabic"
    mismatch = dominant is not None and dominant != expected
    sub_type_note = None
    if not mismatch and target_lang in _ARABIC_SCRIPT_LANGS and dominant == "arabic":
        urdu_letter_count = sum(1 for ch in text if ch in _URDU_ONLY_LETTERS)
        if target_lang == "ur" and urdu_letter_count == 0 and len(text) > 200:
            sub_type_note = "expected Urdu but found no Urdu-specific letters (ٹ/ڈ/ڑ/ں/ہ/ے) in a long text -- may actually be Arabic"
        elif target_lang == "ar" and urdu_letter_count > 0:
            sub_type_note = f"expected Arabic but found {urdu_letter_count} Urdu-specific letter occurrence(s) -- may actually be Urdu"
    return {
        "expected_language": target_lang,
        "expected_script": expected,
        "dominant_script": dominant,
        "mismatch": mismatch,
        "subtype_note": sub_type_note,
    }


# ---------------------------------------------------------------------------
# English fragments inside a non-English answer
# ---------------------------------------------------------------------------

# Deliberately short and high-precision: common English function words /
# short agronomy-register words that are not plausible as loanwords or
# crop/unit tokens in es/fr/sw running text. Not exhaustive by design --
# false negatives are safer here than flooding every Latin-script answer
# with false positives from genuine cognates (e.g. Spanish "potato" is not
# "potato").
_ENGLISH_STOPWORDS = {
    "the", "and", "is", "are", "will", "should", "with", "for", "this",
    "that", "not", "yield", "soil", "water", "wheat", "rice",
    "maize", "crop", "farmer", "season", "because", "however", "please",
    "recommend", "recommended", "fertilizer", "sowing",
    # Deliberately NOT included even though they look distinctly English:
    # "rotation" and "irrigation" are spelled IDENTICALLY in French (a true
    # cognate, not leaked English), so including them caused a false
    # positive on perfectly normal French text (see fr_03 in
    # checker_testset.json / rq3_checker_validation.csv).
}
_WORD_RE = re.compile(r"[A-Za-z]+")


def _find_english_fragments(text: str, target_lang: str) -> list[dict]:
    if target_lang == "en":
        return []
    fragments: list[dict] = []
    if target_lang in _ARABIC_SCRIPT_LANGS:
        # Any run of 2+ Latin letters is suspicious in an Arabic-script
        # answer (short 1-letter runs are often stray punctuation/OCR noise
        # rather than real English words, so they're excluded).
        for m in re.finditer(r"[A-Za-z]{2,}", text):
            fragments.append({"text": m.group(0), "span": [m.start(), m.end()]})
    else:
        for m in _WORD_RE.finditer(text):
            if m.group(0).lower() in _ENGLISH_STOPWORDS:
                fragments.append({"text": m.group(0), "span": [m.start(), m.end()]})
    return fragments


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def check_text(text: str, target_lang: str, facts: dict, crop_names: dict[str, dict[str, str]] | None = None) -> dict:
    if target_lang not in SUPPORTED_LANGUAGES:
        raise ValueError(f"unsupported language {target_lang!r}, expected one of {SUPPORTED_LANGUAGES}")
    crop_names = crop_names if crop_names is not None else _load_crop_names()

    allowed_numbers = _flatten_fact_numbers(facts)
    allowed_crop_ids = _allowed_crop_ids(facts)
    allowed_sources = _allowed_sources(facts)

    crop_mentions = _find_crop_mentions(text, crop_names)

    def _nearest_crop(pos: int) -> str | None:
        best, best_dist = None, None
        for crop_id, cstart, cend in crop_mentions:
            dist = min(abs(pos - cstart), abs(pos - cend))
            if best_dist is None or dist < best_dist:
                best, best_dist = crop_id, dist
        return best

    claims = []
    for value, start, end in _extract_numbers_with_spans(text):
        supported = _number_is_supported(value, allowed_numbers)
        claims.append(
            {
                "value": value,
                "raw": text[start:end],
                "span": [start, end],
                "unit": _unit_after(text, end),
                "nearest_crop": _nearest_crop(start),
                "supported": supported,
            }
        )
    unsupported_numbers = [c for c in claims if not c["supported"]]

    wrong_crops = []
    seen_wrong = set()
    for crop_id, start, end in crop_mentions:
        if crop_id not in allowed_crop_ids and crop_id not in seen_wrong:
            seen_wrong.add(crop_id)
            wrong_crops.append({"crop_id": crop_id, "mention": text[start:end], "span": [start, end]})

    invented_facts = _find_invented_facts(text, allowed_sources, target_lang)
    wrong_language_script = _check_language_script(text, target_lang)
    english_fragments = _find_english_fragments(text, target_lang)

    return {
        "claims": claims,
        "unsupported_numbers": unsupported_numbers,
        "wrong_crops": wrong_crops,
        "invented_facts": invented_facts,
        "wrong_language_script": wrong_language_script,
        "english_fragments": english_fragments,
        "has_any_issue": bool(
            unsupported_numbers
            or wrong_crops
            or invented_facts
            or wrong_language_script["mismatch"]
            or english_fragments
        ),
    }


def _cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("text_file", help="path to a text file containing the answer to check")
    parser.add_argument("facts_file", help="path to a JSON file with the facts the answer should be grounded in")
    parser.add_argument("--lang", required=True, choices=SUPPORTED_LANGUAGES)
    args = parser.parse_args()

    text = Path(args.text_file).read_text(encoding="utf-8")
    facts = json.loads(Path(args.facts_file).read_text(encoding="utf-8"))
    result = check_text(text, args.lang, facts)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    _cli()

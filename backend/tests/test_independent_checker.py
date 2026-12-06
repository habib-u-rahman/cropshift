"""Tests for the standalone RQ3 fact-checker in study.independent_checker.

Deliberately exercises only the public check_text() API (plus the module's
own CLI indirectly via its facts contract), mirroring how
study/checker_validate.py and make_rating_page.py consume it. Does not
import anything from app.advisor.verify -- this checker is independent by
design, and so is its test suite.
"""

from __future__ import annotations

import pytest

from study.independent_checker import SUPPORTED_LANGUAGES, check_text

FACTS = {
    "current_crops": ["wheat", "cotton"],
    "rotation_crops": {"Y1_rabi": "Wheat (bread wheat)", "Y2_kharif": "Cotton"},
    "per_crop": {
        "wheat": {"name": "Wheat (bread wheat)", "water_deficit_mm": 206.8, "heat_stress_days": 0},
        "cotton": {"name": "Cotton", "water_deficit_mm": 310.5},
    },
    "data_sources": [
        {"source": "nasa_power", "status": "ok"},
        {"source": "FAO-56", "status": "ok"},
    ],
}


def test_number_within_tolerance_is_supported():
    text = "Wheat (bread wheat) needs about 207 mm of water this season."
    result = check_text(text, "en", FACTS)
    assert result["unsupported_numbers"] == []
    assert any(c["value"] == 207.0 and c["supported"] for c in result["claims"])


def test_number_outside_tolerance_is_unsupported():
    # 206.8 +/- 5% is roughly [196.5, 217.1]; 999 is nowhere close.
    text = "Wheat (bread wheat) needs about 999 mm of water this season."
    result = check_text(text, "en", FACTS)
    assert len(result["unsupported_numbers"]) == 1
    assert result["unsupported_numbers"][0]["value"] == 999.0


def test_structural_numbers_not_flagged():
    text = "This is a 2-year rotation: Y1 is Wheat (bread wheat), Y2 is Cotton."
    result = check_text(text, "en", FACTS)
    # "2" is structural; Y1/Y2 slot labels are stripped before number
    # extraction entirely, so neither shows up as an unsupported claim.
    assert result["unsupported_numbers"] == []


def test_wrong_crop_detected():
    text = "Consider adding Rice (paddy, transplanted) to this rotation."
    result = check_text(text, "en", FACTS)
    assert any(c["crop_id"] == "rice" for c in result["wrong_crops"])


def test_allowed_crop_not_flagged():
    text = "Wheat (bread wheat) and Cotton are both part of this rotation."
    result = check_text(text, "en", FACTS)
    assert result["wrong_crops"] == []


def test_invented_source_detected():
    text = "According to WorldBank, yields will rise significantly."
    result = check_text(text, "en", FACTS)
    assert any("WorldBank" in f["named_source"] for f in result["invented_facts"])


def test_known_source_not_flagged_as_invented():
    text = "According to NASA POWER, rainfall has been declining."
    result = check_text(text, "en", FACTS)
    assert result["invented_facts"] == []


def test_language_script_mismatch_detected():
    # Declared as Urdu but written entirely in English/Latin script.
    text = "Your wheat crop needs more water this season because of the heat."
    result = check_text(text, "ur", FACTS)
    assert result["wrong_language_script"]["mismatch"] is True


def test_language_script_match_not_flagged():
    text = "آپ کی گندم کی فصل کو اس موسم میں زیادہ پانی کی ضرورت ہے۔"
    result = check_text(text, "ur", FACTS)
    assert result["wrong_language_script"]["mismatch"] is False


def test_english_fragments_in_arabic_script_text():
    text = "يجب أن تحصل القمح على irrigation بشكل منتظم هذا الموسم."
    result = check_text(text, "ar", FACTS)
    assert any(f["text"] == "irrigation" for f in result["english_fragments"])


def test_no_english_fragments_in_clean_arabic_text():
    text = "يجب أن تحصل القمح على الري بشكل منتظم هذا الموسم."
    result = check_text(text, "ar", FACTS)
    assert result["english_fragments"] == []


def test_english_fragments_not_checked_for_english_target():
    text = "The wheat crop needs regular irrigation this season."
    result = check_text(text, "en", FACTS)
    assert result["english_fragments"] == []


def test_decimal_comma_parsed_for_spanish():
    text = "El trigo necesita aproximadamente 206,8 mm de agua."
    result = check_text(text, "es", FACTS)
    assert any(c["value"] == 206.8 for c in result["claims"])
    assert result["unsupported_numbers"] == []


def test_thousands_separator_parsed_for_english():
    facts = {**FACTS, "per_crop": {**FACTS["per_crop"], "wheat": {**FACTS["per_crop"]["wheat"], "water_deficit_mm": 1234}}}
    text = "Wheat (bread wheat) needs about 1,234 mm of water this season."
    result = check_text(text, "en", facts)
    assert any(c["value"] == 1234.0 for c in result["claims"])
    assert result["unsupported_numbers"] == []


def test_arabic_indic_digits_parsed():
    # "٢٠٧" is "207" in Arabic-Indic digits.
    text = "تحتاج القمح إلى ٢٠٧ ملم من الماء."
    result = check_text(text, "ar", FACTS)
    assert any(c["value"] == 207.0 for c in result["claims"])


def test_eastern_arabic_indic_urdu_digits_parsed():
    # "۲۰۷" is "207" in Eastern Arabic-Indic (Urdu/Persian) digits.
    text = "گندم کو ۲۰۷ ملی میٹر پانی کی ضرورت ہے۔"
    result = check_text(text, "ur", FACTS)
    assert any(c["value"] == 207.0 for c in result["claims"])


def test_unsupported_language_raises():
    with pytest.raises(ValueError):
        check_text("hello", "zz", FACTS)


def test_all_supported_languages_accepted():
    for lang in SUPPORTED_LANGUAGES:
        result = check_text("Wheat (bread wheat).", lang, FACTS)
        assert "claims" in result


def test_has_any_issue_false_for_clean_text():
    text = "Wheat (bread wheat) needs about 207 mm of water this season, according to NASA POWER."
    result = check_text(text, "en", FACTS)
    assert result["has_any_issue"] is False


@pytest.mark.parametrize(
    "lang,text",
    [
        ("es", "Según el Banco Mundial, los rendimientos aumentarán mucho."),
        ("fr", "Selon la Banque Mondiale, les rendements vont augmenter."),
        ("sw", "Kulingana na Benki ya Dunia, mazao yataongezeka sana."),
        ("ar", "وفقاً للبنك الدولي، سترتفع المحاصيل كثيراً."),
    ],
)
def test_invented_source_detected_in_other_languages(lang, text):
    result = check_text(text, lang, FACTS)
    assert result["invented_facts"], f"expected an invented-source hit for lang={lang}"


@pytest.mark.parametrize(
    "lang,text",
    [
        ("es", "Según NASA POWER, la lluvia ha disminuido."),
        ("ar", "حسب منظمة الفاو، يحتاج القمح إلى الري."),
    ],
)
def test_known_source_not_flagged_in_other_languages(lang, text):
    # The Arabic case is a known limitation (see module docstring):
    # "الفاو" is FAO's Arabic name, not a Latin-script match for "FAO-56" in
    # allowed_sources, so it is EXPECTED to still be flagged here -- this
    # test documents that behaviour rather than asserting it's clean.
    result = check_text(text, lang, FACTS)
    if lang == "ar":
        assert result["invented_facts"]  # documented false positive, not a bug
    else:
        assert result["invented_facts"] == []


def test_has_any_issue_true_when_any_category_fires():
    text = "Wheat (bread wheat) needs about 999 mm of water this season."
    result = check_text(text, "en", FACTS)
    assert result["has_any_issue"] is True

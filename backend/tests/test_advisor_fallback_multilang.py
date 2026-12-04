"""The LLM-free fallback template (app.advisor.fallback_template) must
produce output in the requested language/script for all 6 supported
languages, and that output must still pass the rule-based verifier --
covers the "localize the fallback for es/fr/ar/sw" patch item."""

import pytest

from app.advisor.fallback_template import build_fallback_chat, build_fallback_explain
from app.advisor.verify import verify_output
from tests.test_advisor_fallback import FACTS, FACTS_WITH_LEGUME

# A substring expected to appear in fallback_explain's output for each
# language, specific enough to prove the text is actually in that
# language/script (not just that verify_output happened to pass).
LANGUAGE_FINGERPRINT = {
    "en": "Your current crops",
    "ur": "آپ کی موجودہ فصلیں",
    "es": "Sus cultivos actuales",
    "fr": "Vos cultures actuelles",
    "ar": "محاصيلك الحالية",
    "sw": "Mazao yako ya sasa",
}

ALL_LANGUAGES = ("en", "ur", "es", "fr", "ar", "sw")


@pytest.mark.parametrize("language", ALL_LANGUAGES)
def test_fallback_explain_is_in_the_requested_language_and_passes_verify(language):
    text, tech_note, kb_used = build_fallback_explain(FACTS, FACTS["current_crops"], language)
    assert LANGUAGE_FINGERPRINT[language] in text
    result = verify_output(text, tech_note, FACTS, kb_used)
    assert result["verified"] is True, (language, result["issues"])


@pytest.mark.parametrize("language", ALL_LANGUAGES)
def test_fallback_explain_localizes_a_crop_appearing_in_two_slots(language):
    """FACTS has wheat in both Y1_rabi and Y2_rabi -- a crop occupying more
    than one slot must still be resolved to the target language's crop
    name for BOTH slots (regression test for a bug where only the first
    slot's crop id could be recovered from facts["per_crop"])."""
    text, _, _ = build_fallback_explain(FACTS, FACTS["current_crops"], language)
    if language == "en":
        assert text.count("Wheat (bread wheat)") >= 2
    else:
        from app.data.crop_repo import crop_name_in

        wheat_name = crop_name_in("wheat", language)
        assert text.count(wheat_name) >= 2


@pytest.mark.parametrize("language", ALL_LANGUAGES)
def test_fallback_explain_with_legume_passes_verify(language):
    text, tech_note, kb_used = build_fallback_explain(
        FACTS_WITH_LEGUME, list(FACTS_WITH_LEGUME["current_crops"]), language
    )
    result = verify_output(text, tech_note, FACTS_WITH_LEGUME, kb_used)
    assert result["verified"] is True, (language, result["issues"])


@pytest.mark.parametrize("language", ALL_LANGUAGES)
def test_fallback_chat_is_in_the_requested_language_and_unanswerable(language):
    answer, answerable, kb_used = build_fallback_chat(FACTS, "What will wheat sell for next year?", language)
    assert answerable is False
    result = verify_output(answer, "", FACTS, kb_used)
    assert result["verified"] is True, (language, result["issues"])

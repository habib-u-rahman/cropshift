"""Verifies that app.advisor.verify's number check catches a deliberately
wrong number in each of the 6 supported languages, not just English/Urdu --
the number check itself is language-agnostic (plain digit regex, with
Arabic-Indic digit normalisation), but the extension-officer-mention check
needs a correct phrase per language or every non-English/Urdu case would
fail for the wrong reason and mask whether the number check actually ran."""

import pytest

from app.advisor.verify import verify_output

FACTS = {
    "location": {"lat": 0.5, "lon": 35.3},
    "current_crops": ["maize"],
    "rotation_crops": {"Y1_kharif": "Maize"},
    "per_crop": {
        "maize": {
            "name": "Maize",
            "slot": "Y1_kharif",
            "family": "Poaceae",
            "n_fixing": False,
            "residue_contribution": "high",
            "data_available": True,
            "water_deficit_mm": 120.5,
            "heat_stress_days": 2,
        }
    },
    "rotation_score": {
        "base_score_0_100": 61.0,
        "priority_weighted_score_0_100": 61.0,
        "sub_scores": {"water_fit": 70.0, "heat_risk": 75.0, "soil_health": 50.0, "soil_suitability": 65.0},
        "reasons": ["A workable rotation."],
        "warnings": [],
    },
    "stress_test": {"data_available": False},
    "soil": {"data_available": False},
    "climate_shift": {"data_available": False},
    "data_sources": [{"source": "nasa_power", "status": "ok"}, {"source": "cropshift_rotation_optimizer", "status": "ok"}],
}

KB_USED: list[dict] = []

# (language, correct text mentioning the real number 120.5, extension-officer phrase)
CASES = [
    (
        "en",
        "This rotation grows Maize. Expect a water deficit of about 120.5 mm. "
        "Confirm this plan with your local extension officer before making changes.",
        "999.9 mm",
    ),
    (
        "ur",
        "اس فصل کی ترتیب میں مکئی شامل ہے۔ پانی کی کمی تقریباً 120.5 ملی میٹر متوقع ہے۔ "
        "کسی بھی تبدیلی سے پہلے اپنے مقامی زرعی توسیعی اہلکار سے تصدیق کریں۔",
        "999.9",
    ),
    (
        "es",
        "Esta rotación incluye maíz. Se espera un déficit de agua de unos 120.5 mm. "
        "Confirme este plan con su agente de extensión agrícola local antes de hacer cambios.",
        "999.9 mm",
    ),
    (
        "fr",
        "Cette rotation comprend du maïs. Un déficit hydrique d'environ 120.5 mm est attendu. "
        "Confirmez ce plan avec votre agent de vulgarisation agricole local avant d'agir.",
        "999.9 mm",
    ),
    (
        "ar",
        "تشمل هذه الدورة الزراعية الذرة. يُتوقع عجز مائي يبلغ حوالي 120.5 ملم. "
        "يرجى تأكيد هذه الخطة مع موظف الإرشاد الزراعي المحلي قبل إجراء أي تغييرات.",
        "999.9",
    ),
    (
        "sw",
        "Mzunguko huu una mahindi. Upungufu wa maji unatarajiwa kuwa karibu 120.5 mm. "
        "Thibitisha mpango huu na afisa ugani wako wa eneo lako kabla ya kufanya mabadiliko.",
        "999.9 mm",
    ),
]


@pytest.mark.parametrize("language,correct_text,wrong_fragment", CASES)
def test_verifier_passes_correct_number_in_each_language(language, correct_text, wrong_fragment):
    result = verify_output(correct_text, "", FACTS, KB_USED)
    assert result["verified"] is True, (language, result["issues"])


@pytest.mark.parametrize("language,correct_text,wrong_fragment", CASES)
def test_verifier_catches_a_wrong_number_in_each_language(language, correct_text, wrong_fragment):
    broken_text = correct_text.replace("120.5", wrong_fragment.split()[0])
    result = verify_output(broken_text, "", FACTS, KB_USED)
    assert result["verified"] is False, (language, "expected a flagged issue but text passed verification")
    assert any("number" in issue for issue in result["issues"]), (language, result["issues"])

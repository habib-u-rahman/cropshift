"""Deterministic, LLM-free fallback. Used only when the LLM write+rewrite
path still fails verification after one rewrite -- guarantees the advisor
always returns *something* grounded strictly in `facts`, with no network
dependency, so it also powers demo mode and any Groq outage.

English and Urdu templates below were written and reviewed directly.
The Spanish, French, Arabic and Swahili templates were produced by this
assistant from the English/Urdu originals without a native-speaker review
-- they are machine-translated, pending native-speaker review, and should
be checked by a fluent speaker before any user-facing launch in those
languages. All four still pass the same rule-based verifier
(app.advisor.verify) as English/Urdu: every number comes from `facts`,
crop names come from app/data/crop_names.json, and the extension-officer/
no-guarantee lines use the same fixed phrases app.advisor.verify checks
for in each language.
"""

from __future__ import annotations

from app.advisor.kb import load_kb
from app.data.crop_repo import crop_name_in, crops_by_id

EXT_OFFICER_LINE = {
    "en": "As always, confirm this plan with your local extension officer before making changes.",
    "ur": "ہمیشہ کی طرح، کوئی تبدیلی کرنے سے پہلے اپنے مقامی زرعی توسیعی اہلکار سے اس منصوبے کی تصدیق کریں۔",
    "es": "Como siempre, confirme este plan con su agente de extensión agrícola local antes de hacer cambios.",
    "fr": "Comme toujours, confirmez ce plan avec votre agent de vulgarisation agricole local avant de faire des changements.",
    "ar": "كما هو الحال دائما، يرجى تأكيد هذه الخطة مع موظف الإرشاد الزراعي المحلي قبل إجراء أي تغييرات.",
    "sw": "Kama kawaida, thibitisha mpango huu na afisa ugani wako wa eneo lako kabla ya kufanya mabadiliko.",
}

NO_GUARANTEE_LINE = {
    "en": "This is guidance to consider, not a guarantee of yield or income.",
    "ur": "یہ غور کرنے کے لیے رہنمائی ہے، پیداوار یا آمدنی کی ضمانت نہیں۔",
    "es": "Esto es orientación a tener en cuenta, no una garantía de rendimiento o ingresos.",
    "fr": "Ceci est une indication à prendre en compte, pas une garantie de rendement ou de revenu.",
    "ar": "هذا إرشاد للنظر فيه، ولا يعتبر ضمانا للعائد أو الدخل.",
    "sw": "Huu ni mwongozo wa kuzingatia, si uhakika wa mazao au mapato.",
}

# Fixed sentence templates, one set of placeholders per language. {crops},
# {rotation}, {base}/{weighted}, {delta}, {warnings}, {i}/{text}/{source}
# are always filled from `facts` or from app/data/crop_names.json -- never
# invented -- so this stays a strictly-grounded template, not free text.
PHRASES = {
    "en": {
        "current_crops": "Your current crops: {crops}.",
        "no_crops_given": "none given",
        "rotation": "Recommended 2-year sequence: {rotation}.",
        "rotation_fallow": "no crops (fallow)",
        "scores": "Overall score {base:.0f}/100, and {weighted:.0f}/100 weighted to your stated priorities.",
        "climate_known": "In the recent period, mean max temperature has shifted by about {delta:.1f}°C versus the baseline period.",
        "climate_unknown": "Climate trend data wasn't available for this location.",
        "watch_out": "Watch out for: {warnings}.",
        "tips_header": "Three practical tips:",
        "tip": "{i}. {text} (source: {source})",
        "join_sep": ", ",
        "warning_sep": "; ",
    },
    "ur": {
        "current_crops": "آپ کی موجودہ فصلیں: {crops}۔",
        "no_crops_given": "کوئی نہیں بتائی گئیں",
        "rotation": "تجویز کردہ دو سالہ ترتیب: {rotation}۔",
        "rotation_fallow": "کوئی فصل نہیں (کھیت خالی)",
        "scores": "مجموعی سکور {base:.0f}/100 اور آپ کی ترجیحات کے مطابق وزنی سکور {weighted:.0f}/100 ہے۔",
        "climate_known": "حالیہ دورانیے میں زیادہ سے زیادہ درجہ حرارت بنیادی دورانیے کے مقابلے میں تقریباً {delta:.1f}°C تبدیل ہوا ہے۔",
        "climate_unknown": "اس مقام کے لیے موسمیاتی رجحان کا ڈیٹا دستیاب نہیں تھا۔",
        "watch_out": "دھیان رہے: {warnings}۔",
        "tips_header": "تین عملی مشورے:",
        "tip": "{i}. ({source})",
        "join_sep": "، ",
        "warning_sep": "؛ ",
    },
    "es": {
        "current_crops": "Sus cultivos actuales: {crops}.",
        "no_crops_given": "ninguno indicado",
        "rotation": "Secuencia de 2 años recomendada: {rotation}.",
        "rotation_fallow": "sin cultivos (barbecho)",
        "scores": "Puntuación general {base:.0f}/100, y {weighted:.0f}/100 ponderada según sus prioridades indicadas.",
        "climate_known": "En el período reciente, la temperatura máxima media ha cambiado en aproximadamente {delta:.1f}°C respecto al período de referencia.",
        "climate_unknown": "No había datos de tendencia climática disponibles para esta ubicación.",
        "watch_out": "Tenga en cuenta: {warnings}.",
        "tips_header": "Tres consejos prácticos:",
        "tip": "{i}. ({source})",
        "join_sep": ", ",
        "warning_sep": "; ",
    },
    "fr": {
        "current_crops": "Vos cultures actuelles : {crops}.",
        "no_crops_given": "aucune indiquée",
        "rotation": "Séquence de 2 ans recommandée : {rotation}.",
        "rotation_fallow": "aucune culture (jachère)",
        "scores": "Score global {base:.0f}/100, et {weighted:.0f}/100 pondéré selon vos priorités indiquées.",
        "climate_known": "Au cours de la période récente, la température maximale moyenne a varié d'environ {delta:.1f}°C par rapport à la période de référence.",
        "climate_unknown": "Les données de tendance climatique n'étaient pas disponibles pour cet emplacement.",
        "watch_out": "À surveiller : {warnings}.",
        "tips_header": "Trois conseils pratiques :",
        "tip": "{i}. ({source})",
        "join_sep": ", ",
        "warning_sep": "; ",
    },
    "ar": {
        "current_crops": "محاصيلك الحالية: {crops}.",
        "no_crops_given": "لم يُذكر أي محصول",
        "rotation": "التسلسل الموصى به لمدة سنتين: {rotation}.",
        "rotation_fallow": "بلا محاصيل (أرض بور)",
        "scores": "النتيجة الإجمالية {base:.0f}/100، والنتيجة الموزونة حسب أولوياتك المذكورة {weighted:.0f}/100.",
        "climate_known": "في الفترة الأخيرة، تغيّر متوسط درجة الحرارة القصوى بحوالي {delta:.1f}°م مقارنة بفترة الأساس.",
        "climate_unknown": "لم تكن بيانات اتجاه المناخ متوفرة لهذا الموقع.",
        "watch_out": "يُرجى الانتباه إلى: {warnings}.",
        "tips_header": "ثلاث نصائح عملية:",
        "tip": "{i}. ({source})",
        "join_sep": "، ",
        "warning_sep": "؛ ",
    },
    "sw": {
        "current_crops": "Mazao yako ya sasa: {crops}.",
        "no_crops_given": "hayajatolewa",
        "rotation": "Mzunguko wa miaka 2 unaopendekezwa: {rotation}.",
        "rotation_fallow": "hakuna mazao (shamba tupu)",
        "scores": "Alama ya jumla {base:.0f}/100, na alama {weighted:.0f}/100 kulingana na vipaumbele vyako ulivyotaja.",
        "climate_known": "Katika kipindi cha hivi karibuni, wastani wa joto la juu umebadilika kwa karibu {delta:.1f}°C ikilinganishwa na kipindi cha msingi.",
        "climate_unknown": "Data ya mwelekeo wa hali ya hewa haikuwepo kwa eneo hili.",
        "watch_out": "Zingatia: {warnings}.",
        "tips_header": "Vidokezo vitatu vya vitendo:",
        "tip": "{i}. ({source})",
        "join_sep": ", ",
        "warning_sep": "; ",
    },
}

SLOT_LABELS = {
    "en": {"Y1_kharif": "Y1 kharif", "Y1_rabi": "Y1 rabi", "Y2_kharif": "Y2 kharif", "Y2_rabi": "Y2 rabi"},
    "ur": {"Y1_kharif": "سال 1 خریف", "Y1_rabi": "سال 1 ربیع", "Y2_kharif": "سال 2 خریف", "Y2_rabi": "سال 2 ربیع"},
    "es": {"Y1_kharif": "Año 1 kharif", "Y1_rabi": "Año 1 rabi", "Y2_kharif": "Año 2 kharif", "Y2_rabi": "Año 2 rabi"},
    "fr": {"Y1_kharif": "Année 1 kharif", "Y1_rabi": "Année 1 rabi", "Y2_kharif": "Année 2 kharif", "Y2_rabi": "Année 2 rabi"},
    "ar": {"Y1_kharif": "السنة 1 خريف", "Y1_rabi": "السنة 1 ربيع", "Y2_kharif": "السنة 2 خريف", "Y2_rabi": "السنة 2 ربيع"},
    "sw": {"Y1_kharif": "Mwaka 1 kharif", "Y1_rabi": "Mwaka 1 rabi", "Y2_kharif": "Mwaka 2 kharif", "Y2_rabi": "Mwaka 2 rabi"},
}


def _kb_by_source(source: str) -> dict | None:
    for entry in load_kb():
        if entry["source"] == source:
            return entry
    return None


def select_fallback_kb(facts: dict) -> list[dict]:
    """Deterministically picks up to 4 KB entries most relevant to this
    rotation's sub-scores, in a fixed priority order."""
    sub_scores = facts.get("rotation_score", {}).get("sub_scores", {})
    legumes = [c for c, meta in facts.get("per_crop", {}).items() if meta.get("n_fixing")]

    priority: list[str] = []
    if sub_scores.get("water_fit", 100) < 75:
        priority.append("FAO guidance on water-saving irrigation practices")
    if sub_scores.get("heat_risk", 100) < 75:
        priority.append("Agronomic research on heat stress at flowering")
    if legumes:
        priority.append("Agronomic guidance on legume nitrogen fixation")
    priority.append("Agronomic guidance on crop diversity and pest-cycle breaks")
    priority.append("FAO guidance on crop residues and soil organic matter")
    priority.append("FAO conservation agriculture")

    picked, seen = [], set()
    for source in priority:
        entry = _kb_by_source(source)
        if entry and entry["source"] not in seen:
            picked.append(entry)
            seen.add(entry["source"])
        if len(picked) == 4:
            break
    return picked


def _crop_id_from_display_name(display_name: str) -> str | None:
    """facts["rotation_crops"] is {slot: display_name}, already resolved to
    an English display name before `facts` was built. To render a slot's
    crop name in another language we need the crop id -- recovered here by
    matching the display name back against the crop library, rather than
    via facts["per_crop"][crop_id]["slot"] (that mapping is lossy when the
    same crop occupies more than one slot, e.g. wheat in both rabi slots of
    a 2-year rotation: per_crop only has one entry per crop id, so it can
    only remember one of those slots)."""
    for cid, crop in crops_by_id().items():
        if crop["name"] == display_name:
            return cid
    return None


def _rotation_line(facts: dict, language: str) -> str:
    rotation_crops = facts.get("rotation_crops", {})
    if not rotation_crops:
        return PHRASES[language]["rotation_fallow"]
    slot_labels = SLOT_LABELS[language]
    sep = PHRASES[language]["join_sep"]
    parts = []
    for slot, display_name in rotation_crops.items():
        crop_id = _crop_id_from_display_name(display_name)
        name = crop_name_in(crop_id, language) if crop_id else display_name
        parts.append(f"{slot_labels.get(slot, slot)}: {name}")
    return sep.join(parts)


def _current_crops_line(current_crop_ids: list[str], language: str) -> str:
    sep = PHRASES[language]["join_sep"]
    names = [crop_name_in(cid, language) for cid in current_crop_ids]
    return sep.join(names) if names else PHRASES[language]["no_crops_given"]


def build_fallback_explain(facts: dict, current_crops: list[str], language: str) -> tuple[str, str, list[dict]]:
    phrases = PHRASES.get(language, PHRASES["en"])
    kb_used = select_fallback_kb(facts)
    sub_scores = facts["rotation_score"]["sub_scores"]
    base_score = facts["rotation_score"]["base_score_0_100"]
    weighted_score = facts["rotation_score"]["priority_weighted_score_0_100"]
    warnings = facts["rotation_score"].get("warnings", [])
    climate = facts.get("climate_shift", {})

    lines = [
        phrases["current_crops"].format(crops=_current_crops_line(current_crops, language)),
        phrases["rotation"].format(rotation=_rotation_line(facts, language)),
        phrases["scores"].format(base=base_score, weighted=weighted_score),
    ]
    if climate.get("data_available"):
        lines.append(phrases["climate_known"].format(delta=climate.get("delta_tmax_c", 0)))
    else:
        lines.append(phrases["climate_unknown"])
    if warnings:
        lines.append(phrases["watch_out"].format(warnings=phrases["warning_sep"].join(warnings)))
    lines.append(phrases["tips_header"])
    if language == "en":
        for i, entry in enumerate(kb_used[:3], start=1):
            lines.append(phrases["tip"].format(i=i, text=entry["statement"], source=entry["source"]))
    else:
        # Non-English KB statements aren't translated (the knowledge base
        # itself is English-only) -- cite the source label only, same as
        # the original Urdu template, rather than pasting untranslated
        # English sentences into a non-English paragraph.
        for i, entry in enumerate(kb_used[:3], start=1):
            lines.append(phrases["tip"].format(i=i, source=entry["source"]))
    lines.append(NO_GUARANTEE_LINE.get(language, NO_GUARANTEE_LINE["en"]))
    lines.append(EXT_OFFICER_LINE.get(language, EXT_OFFICER_LINE["en"]))
    farmer_text = "\n".join(lines)

    technical_note = (
        f"Rotation sub-scores: water_fit={sub_scores['water_fit']:.0f}, heat_risk={sub_scores['heat_risk']:.0f}, "
        f"soil_health={sub_scores['soil_health']:.0f}, soil_suitability={sub_scores['soil_suitability']:.0f}. "
        f"Base score {base_score:.0f}/100. KB basis: {', '.join(e['source'] for e in kb_used)}. "
        f"Template fallback (automated rewrite did not pass fact-check). {EXT_OFFICER_LINE['en']}"
    )
    return farmer_text, technical_note, kb_used


CHAT_UNANSWERABLE = {
    "en": "I couldn't verify a confident answer to that from this farm's facts. "
    "Please ask about rainfall, temperature shifts, soil, or the recommended rotation for this farm. ",
    "ur": "میں اس سوال کا تصدیق شدہ جواب اس فارم کے حقائق سے نہیں دے سکا۔ "
    "براہ کرم بارش، درجہ حرارت کی تبدیلی، مٹی، یا تجویز کردہ فصل کی ترتیب کے بارے میں پوچھیں۔ ",
    "es": "No pude verificar una respuesta segura a eso con los datos de esta finca. "
    "Por favor pregunte sobre la lluvia, los cambios de temperatura, el suelo o la rotación recomendada para esta finca. ",
    "fr": "Je n'ai pas pu vérifier une réponse fiable à partir des données de cette ferme. "
    "Veuillez poser une question sur les précipitations, les variations de température, le sol ou la rotation recommandée pour cette ferme. ",
    "ar": "لم أتمكن من تأكيد إجابة موثوقة لذلك من واقع بيانات هذه المزرعة. "
    "يرجى السؤال عن الأمطار، أو تغيرات درجة الحرارة، أو التربة، أو الدورة الزراعية الموصى بها لهذه المزرعة. ",
    "sw": "Sikuweza kuthibitisha jibu la kuaminika kwa hilo kutoka kwa taarifa za shamba hili. "
    "Tafadhali uliza kuhusu mvua, mabadiliko ya joto, udongo, au mzunguko wa mazao unaopendekezwa kwa shamba hili. ",
}


def build_fallback_chat(facts: dict, question: str, language: str) -> tuple[str, bool, list[dict]]:
    kb_used = select_fallback_kb(facts)
    answer = CHAT_UNANSWERABLE.get(language, CHAT_UNANSWERABLE["en"]) + EXT_OFFICER_LINE.get(
        language, EXT_OFFICER_LINE["en"]
    )
    return answer, False, kb_used

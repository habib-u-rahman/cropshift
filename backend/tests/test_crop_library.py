"""Schema/consistency tests for the global crop library
(app/data/crops.json + app/data/crop_names.json), and the per-crop lookup
tables in app.data.crop_repo that the rotation engine depends on."""

from app.data.crop_repo import (
    INCOME_PROXY,
    SOWING_START,
    crops_by_id,
    load_crop_names,
    load_crops,
)

REQUIRED_SCALAR_FIELDS = [
    "id",
    "name",
    "family",
    "n_fixing",
    "season",
    "sowing_window",
    "duration_days",
    "critical_temp_c",
    "heat_sensitive_stage",
    "ph_min",
    "ph_max",
    "residue_contribution",
    "rooting_depth_m",
]

REQUIRED_LANGUAGES = ("en", "ur", "es", "fr", "ar", "sw")


def test_crop_library_has_at_least_22_crops():
    crops = load_crops()
    assert len(crops) >= 22
    ids = [c["id"] for c in crops]
    assert len(ids) == len(set(ids)), "duplicate crop id"


def test_every_crop_has_the_required_fields_and_valid_season():
    for crop in load_crops():
        for field in REQUIRED_SCALAR_FIELDS:
            assert field in crop, f"{crop.get('id')} missing '{field}'"
        assert crop["season"] in ("kharif", "rabi", "either")
        assert isinstance(crop["texture_preference"], list) and crop["texture_preference"]
        assert crop["residue_contribution"] in ("low", "medium", "high")
        assert crop["ph_min"] < crop["ph_max"]
        assert crop["duration_days"] > 0
        assert crop["rooting_depth_m"] > 0


def test_every_crop_has_kc_stages_covering_initial_development_mid_late():
    for crop in load_crops():
        stages = {s["stage"] for s in crop["kc_stages"]}
        assert stages == {"initial", "development", "mid", "late"}, crop["id"]
        for stage in crop["kc_stages"]:
            assert stage["length_days"] > 0
            assert 0 <= stage["kc"] <= 1.3


def test_every_crop_has_sourced_temperature_and_rainfall_ranges():
    for crop in load_crops():
        topt, tabs = crop["temp_optimal_c"], crop["temp_absolute_c"]
        assert topt["min"] < topt["max"], crop["id"]
        assert tabs["min"] < tabs["max"], crop["id"]
        # The absolute range must contain the optimal range -- "optimal" is
        # a narrower band inside what the crop can merely survive.
        assert tabs["min"] <= topt["min"] and topt["max"] <= tabs["max"], crop["id"]

        rain = crop["rainfall_seasonal_mm"]
        assert rain["absolute_min"] <= rain["optimal_min"] <= rain["optimal_max"] <= rain["absolute_max"], crop["id"]

        sources = crop["sources"]
        for key in ("temp_optimal_c", "temp_absolute_c", "rainfall_seasonal_mm"):
            assert key in sources, f"{crop['id']} missing a source note for '{key}'"
            entry = sources[key]
            assert entry.get("text"), f"{crop['id']}.{key} source has no text"
            assert isinstance(entry.get("verify"), bool)


def test_every_crop_appears_in_sowing_start_and_income_proxy():
    """SOWING_START is a hard dependency: app.science.rotation_engine does a
    plain dict lookup by crop id with no default, so a crop missing here
    would crash the optimiser the moment it's selected as a candidate."""
    for crop in load_crops():
        assert crop["id"] in SOWING_START, f"{crop['id']} missing from SOWING_START"
        month, day = SOWING_START[crop["id"]]
        assert 1 <= month <= 12 and 1 <= day <= 31
        assert crop["id"] in INCOME_PROXY, f"{crop['id']} missing from INCOME_PROXY"


def test_crops_by_id_matches_load_crops():
    by_id = crops_by_id()
    assert set(by_id.keys()) == {c["id"] for c in load_crops()}


def test_crop_names_glossary_covers_every_crop_in_all_6_languages():
    crops = load_crops()
    names = load_crop_names()
    for crop in crops:
        cid = crop["id"]
        assert cid in names, f"{cid} missing from crop_names.json"
        for lang in REQUIRED_LANGUAGES:
            assert names[cid].get(lang), f"{cid} missing a '{lang}' name"
        # English glossary entry should match the crop's canonical name.
        assert names[cid]["en"] == crop["name"]

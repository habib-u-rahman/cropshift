"""backend/study/config.py must produce kwargs that score_all_rotations
actually accepts, so every study script (run_sites.py, run_rotations.py,
run_advisor.py) really does run with identical settings."""

import sys
from pathlib import Path

# backend/study/ is a sibling of backend/app/, not a package under app/ --
# add backend/ to sys.path the same way `python -m study.x` would resolve
# it when run from the backend/ directory (see backend/pytest.ini's
# pythonpath = . and README's "python -m study.run_sites").
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from study.config import DEFAULT_PRIORITIES, STRESS_SCENARIOS, rotation_engine_kwargs  # noqa: E402

from app.science.rotation_engine import score_all_rotations, stress_test_rotations  # noqa: E402


def test_default_priorities_sum_to_one_across_the_weighted_sliders():
    weighted_keys = ["save_water", "build_soil", "lower_climate_risk", "stay_close_to_current"]
    assert abs(sum(DEFAULT_PRIORITIES[k] for k in weighted_keys) - 1.0) < 1e-9
    assert DEFAULT_PRIORITIES["income_proxy"] is None


def test_stress_scenarios_are_mild_to_severe_temp_and_rain_pairs():
    assert STRESS_SCENARIOS == [(1.5, -15.0), (3.0, -25.0)]
    for delta_temp_c, rainfall_change_pct in STRESS_SCENARIOS:
        assert delta_temp_c > 0
        assert rainfall_change_pct < 0


def test_rotation_engine_kwargs_are_accepted_by_score_all_rotations():
    kwargs = rotation_engine_kwargs(
        climatology=None, soil_layers=None, current_crops=[], lat=1.0, top_n=5
    )
    result = score_all_rotations(**kwargs)
    assert len(result["top"]) == 5
    assert "seasons_used" in result  # proves use_detected_seasons=True actually took effect
    # climatology=None, so no climate-fit restriction can be computed, but
    # it should still run cleanly rather than raise.
    assert result["candidates_evaluated"] > 0


def test_rotation_engine_kwargs_are_accepted_by_stress_test_rotations_for_each_scenario():
    for delta_temp_c, rainfall_change_pct in STRESS_SCENARIOS:
        kwargs = rotation_engine_kwargs(
            climatology=None,
            soil_layers=None,
            current_crops=[],
            lat=1.0,
            delta_temp_c=delta_temp_c,
            rainfall_change_pct=rainfall_change_pct,
            top_n=5,
        )
        result = stress_test_rotations(**kwargs)
        assert len(result["results"]) == 5


def test_overrides_take_precedence_over_the_fixed_study_defaults():
    kwargs = rotation_engine_kwargs(
        climatology=None, soil_layers=None, current_crops=[], lat=1.0, top_n=5, restrict_to_climate_fit=False
    )
    assert kwargs["restrict_to_climate_fit"] is False

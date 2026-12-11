from __future__ import annotations

import pytest

from ade_insight.diagnostics.refrigeration import (
    RefrigerationSample,
    analyse_refrigeration_sample,
    gauge_bar_to_abs_bar,
)


class FakeThermoProvider:
    def saturation_temperature_c(
        self,
        *,
        refrigerant: str,
        pressure_kpa_abs: float,
        quality: float,
    ) -> float:
        if quality == 1.0:
            return -10.0
        return 40.0


def test_gauge_bar_to_abs_bar_adds_atmospheric_pressure():
    assert round(gauge_bar_to_abs_bar(2.0), 5) == 3.01325


def test_refrigeration_analysis_flags_low_charge_pattern():
    sample = RefrigerationSample(
        refrigerant="R290",
        suction_pressure_bar_g=1.0,
        liquid_pressure_bar_g=9.0,
        suction_line_temp_c=8.0,
        liquid_line_temp_c=38.0,
    )

    result = analyse_refrigeration_sample(sample, FakeThermoProvider())

    assert result.metrics["superheat_k"] == 18.0
    assert result.metrics["subcooling_k"] == 2.0
    assert result.findings[0]["code"] == "possible_low_charge"


class GlideFakeThermoProvider:
    """Suction side (< 1000 kPa): dew -10, bubble -14. Liquid side: bubble 38, dew 42."""

    source_name = "fake"

    def saturation_temperature_c(self, *, refrigerant, pressure_kpa_abs, quality):
        if pressure_kpa_abs < 1000.0:
            return -10.0 if quality == 1.0 else -14.0
        return 42.0 if quality == 1.0 else 38.0


def _full_sample(**overrides):
    values = {
        "refrigerant": "R452A",
        "suction_pressure_bar_g": 2.5,
        "liquid_pressure_bar_g": 18.0,
        "suction_line_temp_c": -4.0,
        "liquid_line_temp_c": 34.0,
        "ambient_temp_c": 30.0,
        "evaporator_air_in_c": -2.0,
        "evaporator_air_out_c": -6.0,
        "condenser_air_in_c": 32.0,
        "condenser_air_out_c": 40.0,
        "discharge_temp_c": 75.0,
    }
    values.update(overrides)
    return RefrigerationSample(**values)


def test_all_metrics_use_documented_definitions():
    from ade_insight.diagnostics.refrigeration import METRIC_INFO

    r = analyse_refrigeration_sample(_full_sample(), GlideFakeThermoProvider())
    m = r.metrics

    assert m["evaporating_temp_c"] == -10.0  # dew
    assert m["condensing_temp_c"] == 38.0  # bubble
    assert m["evaporator_glide_k"] == 4.0
    assert m["condenser_glide_k"] == 4.0
    assert m["superheat_k"] == 6.0  # -4 - (-10 dew)
    assert m["subcooling_k"] == 4.0  # 38 bubble - 34
    assert m["temperature_lift_k"] == 52.0  # 42 dew - (-10 dew)
    assert m["discharge_superheat_k"] == 33.0  # 75 - 42 dew
    assert m["evaporator_air_delta_k"] == 4.0  # air-on -2 - air-off -6
    assert m["condenser_air_delta_k"] == 8.0  # air-off 40 - air-on 32
    assert m["evaporator_td_k"] == 8.0  # air-on -2 - (-10 dew)
    assert m["evaporator_approach_k"] == 4.0  # air-off -6 - (-10 dew)
    assert m["condenser_split_k"] == 10.0  # 42 dew - air-on 32
    assert m["condenser_air_recirculation_k"] == 2.0  # air-on 32 - ambient 30
    assert set(m) == set(METRIC_INFO)  # every metric is documented
    assert r.findings[0]["code"] == "no_rule_triggered"
    assert r.thermo_source == "fake"
    assert r.threshold_preset == "Default"


def test_optional_metrics_are_none_without_inputs():
    sample = RefrigerationSample(
        refrigerant="R290",
        suction_pressure_bar_g=2.0,
        liquid_pressure_bar_g=13.0,
        suction_line_temp_c=0.0,
        liquid_line_temp_c=35.0,
    )
    m = analyse_refrigeration_sample(sample, GlideFakeThermoProvider()).metrics
    for key in (
        "discharge_superheat_k",
        "evaporator_air_delta_k",
        "condenser_air_delta_k",
        "evaporator_td_k",
        "evaporator_approach_k",
        "condenser_split_k",
        "condenser_air_recirculation_k",
    ):
        assert m[key] is None, key


def test_air_delta_findings_explain_measurement():
    r = analyse_refrigeration_sample(
        _full_sample(evaporator_air_out_c=-3.0, condenser_air_out_c=52.0),
        GlideFakeThermoProvider(),
    )
    by_code = {f["code"]: f for f in r.findings}
    evap = by_code["low_evaporator_air_delta"]
    cond = by_code["high_condenser_air_delta"]
    assert "air-on − air-off" in evap["title"] and "1.0 K colder" in evap["detail"]
    assert "air-off − air-on" in cond["title"] and "20.0 K warmer" in cond["detail"]


def test_custom_thresholds_are_applied_and_recorded():
    from ade_insight.diagnostics.refrigeration import DiagnosticThresholds

    strict = DiagnosticThresholds(name="Strict", high_pressure_ratio_above=4.0)
    r = analyse_refrigeration_sample(_full_sample(), GlideFakeThermoProvider(), strict)
    assert r.findings[0]["code"] == "high_pressure_ratio"
    assert r.threshold_preset == "Strict"


@pytest.mark.parametrize(
    ("refrigerant", "discharge", "flagged"),
    [
        ("R290", 80.0, False),  # design 100 - 20 K margin = 80: at the limit is fine
        ("R290", 80.1, True),
        ("R404A", 85.0, True),
        ("R452A", 79.0, False),
        ("R600a", 75.0, False),  # design 95 - 20 = 75
        ("R600a", 75.5, True),
        ("R134a", 81.0, True),  # unknown refrigerant falls back to 100 degC design max
    ],
)
def test_high_discharge_temperature_rule(refrigerant, discharge, flagged):
    r = analyse_refrigeration_sample(
        _full_sample(refrigerant=refrigerant, discharge_temp_c=discharge),
        GlideFakeThermoProvider(),
    )
    codes = [f["code"] for f in r.findings]
    assert ("high_discharge_temperature" in codes) == flagged


def test_high_discharge_detail_states_limit_and_margin():
    r = analyse_refrigeration_sample(
        _full_sample(refrigerant="R600a", discharge_temp_c=90.0), GlideFakeThermoProvider()
    )
    f = next(f for f in r.findings if f["code"] == "high_discharge_temperature")
    assert "90.0 °C > 75 °C safe limit" in f["detail"]
    assert "R600A design max 95 °C − 20 K safety margin" in f["detail"]


def test_discharge_rule_skipped_without_discharge_reading():
    r = analyse_refrigeration_sample(_full_sample(discharge_temp_c=None), GlideFakeThermoProvider())
    assert all(f["code"] != "high_discharge_temperature" for f in r.findings)


def test_air_side_duty_hand_calculation():
    from ade_insight.diagnostics.refrigeration import air_side_duty_w

    # 3600 m3/h = 1 m3/s; rho at 20 degC = 101325 / (287.05 * 293.15) = 1.2041 kg/m3
    # Q = 1.2041 * 1.0 * 1006 * 5 K = 6056.7 W
    assert air_side_duty_w(3600.0, 20.0, 15.0) == pytest.approx(6056.7, abs=0.5)
    assert air_side_duty_w(3600.0, 20.0, 25.0) == pytest.approx(6056.7, abs=0.5)  # sign-free
    assert air_side_duty_w(None, 20.0, 15.0) is None


def test_airflow_metrics_from_sample():
    r = analyse_refrigeration_sample(
        _full_sample(evaporator_airflow_m3h=850.0, condenser_airflow_m3h=1400.0),
        GlideFakeThermoProvider(),
    )
    m = r.metrics
    # evap: rho(-2 degC) = 1.3018; 1.3018 * 850/3600 * 1006 * 4 K = 1236.9 W
    assert m["evaporator_air_capacity_w"] == pytest.approx(1236.9, abs=0.5)
    # cond: rho(32 degC) = 1.1568; 1.1568 * 1400/3600 * 1006 * 8 K = 3620.4 W
    assert m["condenser_heat_rejection_w"] == pytest.approx(3620.4, abs=0.5)

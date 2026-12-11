from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ade_insight.diagnostics.channels import channel_frame, f_number, map_system_channels
from ade_insight.diagnostics.electrical import (
    ElectricalThresholds,
    analyse_electrical_diagnostics,
    compressor_state,
    power_factor_losses,
)
from ade_insight.diagnostics.system import analyse_system

T0 = pd.Timestamp("2026-01-01 00:00", tz="Europe/London")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("F1", 1),
        ("f 9", 9),
        ("F09", 9),
        ("F9a", 9),
        ("F9 B", 9),
        ("F10", 10),
        ("F10c", 10),
        ("suction comp", 11),
        ("Comp Head", 12),
        ("compressor casing", 12),
        ("F", None),
        ("Fan", None),
        ("ROOM TEMP 1", None),
        ("F9_1", None),
    ],
)
def test_f_number(name, expected):
    assert f_number(name) == expected


def test_map_channels_averages_multi_probe_and_warns_on_duplicates():
    cmap = map_system_channels(["Time", "F9a", "F9b", "F9c", "F10", "F6", "F3", "F03", "1"])
    assert cmap.columns["evaporator_air_in_c"] == ["F9a", "F9b", "F9c"]
    assert cmap.columns["evaporator_air_out_c"] == ["F10"]
    assert cmap.unmapped_f_columns == ["F6"]
    assert len(cmap.warnings) == 1 and "F3" in cmap.warnings[0]

    df = pd.DataFrame({"time": [T0], "F9a": [10.0], "F9b": [12.0], "F9c": [14.0], "F10": [5.0]})
    frame = channel_frame(df, map_system_channels(df.columns))
    assert frame["evaporator_air_in_c"].iloc[0] == pytest.approx(12.0)
    assert frame["evaporator_air_in_spread_k"].iloc[0] == pytest.approx(4.0)


def _power(on_off_minutes: list[tuple[int, int]], *, pf=0.9, volts=230.0, hz=50.0, dt_s=10):
    """Repeating cycles of (on, off) minutes; on = 200 W, off = 10 W."""
    rows, t = [], T0
    for on_min, off_min in on_off_minutes:
        for minutes, watts in ((on_min, 200.0), (off_min, 10.0)):
            for _ in range(int(minutes * 60 / dt_s)):
                rows.append((t, watts, pf if watts > 50 else 0.3, volts, hz))
                t += pd.Timedelta(seconds=dt_s)
    df = pd.DataFrame(
        rows, columns=["time", "power_W", "power_factor", "voltage_V", "frequency_Hz"]
    )
    df["current_A"] = df["power_W"] / (df["voltage_V"] * df["power_factor"])
    return df


def test_compressor_state_excludes_settle_time():
    state = compressor_state(_power([(0, 5), (10, 5)]), ElectricalThresholds())
    on = state[state["compressor_on"]]
    assert len(on) == 60
    assert int(on["steady"].sum()) == 48  # first 2 min (12 x 10 s) excluded


def test_electrical_ok_cycle_has_no_findings():
    diag = analyse_electrical_diagnostics(_power([(10, 10)] * 6))
    s = diag.summary
    assert s["starts"] == 6
    assert s["runtime_percent"] == pytest.approx(50.0, abs=1)
    assert s["mean_on_minutes"] == pytest.approx(10.0)
    assert s["mean_off_minutes"] == pytest.approx(10.0)
    assert s["frequency"]["nominal"] == 50.0
    assert diag.findings == []
    assert len(diag.start_events) == 6


def test_short_cycling_flagged_at_12_starts_per_hour():
    diag = analyse_electrical_diagnostics(_power([(2, 3)] * 24))  # 12 starts / hour
    assert "short_cycling" in {f.code for f in diag.findings}
    diag = analyse_electrical_diagnostics(_power([(3, 3)] * 20))  # 10 starts / hour
    assert "short_cycling" not in {f.code for f in diag.findings}


@pytest.mark.parametrize(
    ("volts", "hz", "codes"),
    [
        (230.0, 50.0, set()),
        (225.0, 50.0, {"voltage_out_of_range"}),  # 230 V −2 % = 225.4 V
        (235.0, 60.0, {"voltage_out_of_range"}),
        (230.0, 50.6, {"frequency_out_of_range"}),  # 50 Hz +1 % = 50.5 Hz
        (230.0, 59.5, set()),  # nominal auto-detected as 60 Hz
    ],
)
def test_supply_band_checks(volts, hz, codes):
    diag = analyse_electrical_diagnostics(_power([(10, 10)] * 3, volts=volts, hz=hz))
    assert {f.code for f in diag.findings} == codes


def test_low_power_factor_states_losses_vs_098():
    diag = analyse_electrical_diagnostics(_power([(10, 10)] * 3, pf=0.6))
    (finding,) = [f for f in diag.findings if f.code == "low_power_factor"]
    assert "0.98" in finding.detail and "+63 %" in finding.detail and "+167 %" in finding.detail
    loss = diag.summary["power_factor_losses"]
    assert loss["current_A"] == pytest.approx(200 / (230 * 0.6))
    assert loss["apparent_power_at_ref_VA"] == pytest.approx(200 / 0.98)


def test_power_factor_losses_hand_values():
    loss = power_factor_losses(0.5, 230.0, 230.0, 0.98)
    assert loss["current_A"] == pytest.approx(2.0)
    assert loss["current_increase_pct"] == pytest.approx(96.0)
    assert loss["cable_loss_increase_pct"] == pytest.approx(284.16)
    assert loss["reactive_power_var"] == pytest.approx(230.0 * np.sqrt(3))


def _temps(power: pd.DataFrame) -> pd.DataFrame:
    on = power["power_W"] > 50
    n = len(power)
    return pd.DataFrame(
        {
            "time": power["time"],
            "F1": np.where(on, -20.0, 0.0),
            "F2": np.where(on, -14.0, 0.0),
            "F3": np.where(on, 70.0, 30.0),
            "F4": np.full(n, 35.0),
            "F5": np.full(n, 34.5),
            "F7": np.full(n, 26.0),
            "F8": np.full(n, 36.0),
            "F9a": np.full(n, 4.0),
            "F9b": np.full(n, 6.0),
            "F10": np.full(n, -1.0),
            "suction comp": np.where(on, 2.0, 10.0),
            "ROOM TEMP 1": np.full(n, 25.0),
        }
    )


def test_analyse_system_steady_means_and_combined_metrics():
    power = _power([(10, 10)] * 6)
    result = analyse_system(
        power,
        _temps(power),
        refrigerant="R290",
        evaporator_airflow_m3h=600.0,
        condenser_airflow_m3h=900.0,
    )
    r, m = result.readings, result.metrics
    assert r["evaporator_inlet_temp_c"] == pytest.approx(-20.0)  # off samples excluded
    assert r["evaporator_air_in_c"] == pytest.approx(5.0)  # F9a/F9b averaged
    assert result.reading_spread_k["evaporator_air_in_c"] == pytest.approx(2.0)
    assert m["evaporator_refrigerant_delta_k"] == pytest.approx(6.0)
    assert m["suction_line_gain_k"] == pytest.approx(16.0)
    assert m["filter_drier_delta_k"] == pytest.approx(0.5)
    assert m["condenser_air_recirculation_k"] == pytest.approx(1.0)
    assert m["compressor_power_w"] == pytest.approx(200.0)
    assert m["cop_estimate"] == pytest.approx(m["evaporator_air_capacity_w"] / 200.0)
    assert m["energy_balance_pct"] is not None
    assert [f["code"] for f in result.findings] == ["no_rule_triggered"]
    assert result.warnings == []


def test_analyse_system_flags_drier_and_swapped_evaporator_probes():
    power = _power([(10, 10)] * 3)
    temps = _temps(power).rename(columns={"F1": "F2", "F2": "F1"})
    temps["F5"] = 30.0
    codes = {f["code"] for f in analyse_system(power, temps).findings}
    assert {"filter_drier_restriction", "evaporator_outlet_colder_than_inlet"} <= codes


def test_analyse_system_warns_when_logs_do_not_overlap():
    power = _power([(10, 10)] * 3)
    temps = _temps(power)
    temps["time"] = temps["time"] + pd.Timedelta(days=2)
    result = analyse_system(power, temps)
    assert any("clock offset" in w for w in result.warnings)
    assert all(v is None for v in result.readings.values())


def test_power_parser_reads_supply_frequency():
    from pathlib import Path

    from ade_insight.io.power_txt import parse_power_txt_si

    path = Path(__file__).parent / "data/Tec_50_60_CC4_M1_energy_ListMeas-20251203092727-001.txt"
    hz = parse_power_txt_si(path)["frequency_Hz"].dropna()
    assert len(hz) > 1000
    assert 49.5 < hz.mean() < 50.5

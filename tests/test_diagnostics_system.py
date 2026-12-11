from __future__ import annotations

from pathlib import Path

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
    assert s["starts"] == 5  # the run in progress when the log begins is not a start
    assert s["runtime_percent"] == pytest.approx(50.0, abs=1)
    assert s["mean_on_minutes"] == pytest.approx(10.0)
    assert s["mean_off_minutes"] == pytest.approx(10.0)
    assert s["frequency"]["nominal"] == 50.0
    assert diag.findings == []
    assert len(diag.start_events) == 5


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
    from ade_insight.io.power_txt import parse_power_txt_si

    path = Path(__file__).parent / "data/Tec_50_60_CC4_M1_energy_ListMeas-20251203092727-001.txt"
    hz = parse_power_txt_si(path)["frequency_Hz"].dropna()
    assert len(hz) > 1000
    assert 49.5 < hz.mean() < 50.5


# --- Level 2: pressure log ----------------------------------------------------------------

SAMPLE_PRESSURE_LOG = Path(__file__).parent / "data/SavedData_20-01-26___14-53-46.csv"


def test_parse_pressure_log_sample_file():
    from ade_insight.io.pressure_log import LIQUID, SUCTION, parse_pressure_log

    log, rep = parse_pressure_log(SAMPLE_PRESSURE_LOG)
    assert len(log) == 1911
    assert rep.units == {SUCTION: "bar abs", LIQUID: "bar abs"}
    assert rep.warnings == []
    assert "Milliseconds" in rep.time_source
    assert log["time"].iloc[0] == pd.Timestamp("2026-01-20 09:35:21.240", tz="Europe/London")
    assert log[SUCTION].iloc[0] == pytest.approx(2.313)  # BarA: no atmospheric offset
    assert log[LIQUID].iloc[-1] == pytest.approx(4.439)


@pytest.mark.parametrize(
    ("header", "value", "expected_abs"),
    [
        ("Suction pressure (barg)", 1.0, 2.01325),
        ("Suction pressure (BarA)", 1.0, 1.0),
        ("Suction pressure (kPa)", 100.0, 1.0),  # loggers record absolute
        ("Suction pressure (bar)", 1.0, 1.0),
        ("Suction pressure", 1.0, 1.0),
        ("Suction pressure (psig)", 14.5038, 2.01325),
    ],
)
def test_parse_pressure_log_units(tmp_path, header, value, expected_abs):
    from ade_insight.io.pressure_log import SUCTION, parse_pressure_log

    f = tmp_path / "p.csv"
    f.write_text(
        f"Date,Time,{header},Liquid line pressure (barg)\n"
        f"20/01/26,09:00:00,{value},5\n20/01/26,09:00:10,{value},5\n"
    )
    log, _ = parse_pressure_log(f)
    assert log[SUCTION].iloc[0] == pytest.approx(expected_abs, abs=1e-4)
    assert log["time"].iloc[0].day == 20


def test_analyse_pressure_log_sample_r600a():
    from ade_insight.diagnostics.pressure import analyse_pressure_log
    from ade_insight.diagnostics.thermo_tables import TableThermoProvider
    from ade_insight.io.pressure_log import parse_pressure_log

    log, _ = parse_pressure_log(SAMPLE_PRESSURE_LOG)
    a = analyse_pressure_log(log, "R600a", TableThermoProvider())
    s = a.summary
    assert s["running_state_source"].startswith("pressure difference")
    assert s["starts"] == 4
    minutes = [r["minutes"] for r in s["runs"]]
    assert minutes == pytest.approx([38.8, 0.5, 31.3, 1.7], abs=0.2)  # 13:52 start ~30 s
    assert 20 < s["runtime_percent"] < 25  # runs end at the suction minimum, not equalisation
    assert -28 < s["steady"]["evaporating_temp_c"] < -25
    assert 34 < s["steady"]["condensing_temp_c"] < 37
    assert s["transducer_offset"]["offset_bar"] == pytest.approx(0.022, abs=0.005)
    codes = [f.code for f in a.findings]
    assert codes == ["very_short_runs", "high_pressure_ratio"]
    assert "20 Jan 13:52:50" in a.findings[0].detail
    assert a.warnings == []
    assert a.timeseries["evaporating_temp_c"].notna().all()


def test_transducer_offset_flagged():
    from ade_insight.diagnostics.pressure import analyse_pressure_log
    from ade_insight.diagnostics.thermo_tables import TableThermoProvider
    from ade_insight.io.pressure_log import LIQUID, SUCTION

    t = pd.date_range(T0, periods=360, freq="10s")
    running = np.arange(360) < 120  # 20 min on, 40 min off
    log = pd.DataFrame(
        {
            "time": t,
            SUCTION: np.where(running, 0.6, 2.2),
            LIQUID: np.where(running, 4.6, 2.0),  # high side reads 0.2 bar low at rest
        }
    )
    a = analyse_pressure_log(log, "R600a", TableThermoProvider())
    assert "pressure_transducer_offset" in [f.code for f in a.findings]
    assert a.summary["transducer_offset"]["offset_bar"] == pytest.approx(0.2)


def test_analyse_system_level2_full_metrics():
    from ade_insight.diagnostics.thermo_tables import TableThermoProvider
    from ade_insight.io.pressure_log import LIQUID, SUCTION

    power = _power([(10, 10)] * 6)
    on = (power["power_W"] > 50).to_numpy()
    pressure = pd.DataFrame(
        {
            "time": power["time"],
            SUCTION: np.where(on, 0.6, 2.0),
            LIQUID: np.where(on, 4.6, 2.0),
        }
    )
    thermo = TableThermoProvider()
    result = analyse_system(
        power, _temps(power), refrigerant="R600a", pressure=pressure, thermo=thermo
    )
    m = result.metrics
    evap = thermo.saturation_temperature_c(refrigerant="R600a", pressure_kpa_abs=60.0, quality=1.0)
    cond = thermo.saturation_temperature_c(refrigerant="R600a", pressure_kpa_abs=460.0, quality=0.0)
    assert m["evaporating_temp_c"] == pytest.approx(evap)
    assert m["superheat_k"] == pytest.approx(2.0 - evap)  # F11 (suction comp) = 2 °C
    assert m["evaporator_superheat_k"] == pytest.approx(-14.0 - evap)  # F2
    assert m["subcooling_k"] == pytest.approx(cond - 35.0)  # F4
    assert m["pressure_ratio"] == pytest.approx(4.6 / 0.6)
    assert m["compressor_power_w"] == pytest.approx(200.0)
    assert result.pressure["running_state_source"] == "power log"
    ts = result.timeseries
    steady = ts[ts["steady"]]
    assert steady["compressor_superheat_k"].mean() == pytest.approx(2.0 - evap)
    assert "timeseries" not in result.to_dict()


def test_analyse_system_level2_without_suction_probe_gives_saturation_only():
    from ade_insight.diagnostics.thermo_tables import TableThermoProvider
    from ade_insight.io.pressure_log import LIQUID, SUCTION

    power = _power([(10, 10)] * 3)
    pressure = pd.DataFrame({"time": power["time"], SUCTION: 0.6, LIQUID: 4.6})
    temps = _temps(power).drop(columns=["suction comp"])
    result = analyse_system(
        power, temps, refrigerant="R600a", pressure=pressure, thermo=TableThermoProvider()
    )
    assert result.metrics["evaporating_temp_c"] is not None
    assert "superheat_k" not in result.metrics
    assert any("F11" in w for w in result.warnings)


def test_very_short_run_flagged_from_power():
    diag = analyse_electrical_diagnostics(_power([(0, 10), (1, 10), (10, 10)]))
    (finding,) = [f for f in diag.findings if f.code == "very_short_runs"]
    assert "(60 s)" in finding.detail


def test_cli_pressure_log_writes_outputs(tmp_path):
    from typer.testing import CliRunner

    from ade_insight.cli.app import app

    res = CliRunner().invoke(
        app,
        [
            "diagnostics",
            "pressure-log",
            str(SAMPLE_PRESSURE_LOG),
            "--refrigerant",
            "R600a",
            "--out-dir",
            str(tmp_path),
        ],
    )
    assert res.exit_code == 0, res.output
    assert "Very short compressor runs" in res.output
    for name in ("summary.json", "timeseries.csv", "pressure_timeseries.png"):
        assert (tmp_path / name).stat().st_size > 0


def test_freezer_preset_accepts_r600a_freezer_pressure_ratio():
    from ade_insight.diagnostics.pressure import analyse_pressure_log
    from ade_insight.diagnostics.refrigeration import THRESHOLD_PRESETS
    from ade_insight.diagnostics.thermo_tables import TableThermoProvider
    from ade_insight.io.pressure_log import parse_pressure_log

    log, _ = parse_pressure_log(SAMPLE_PRESSURE_LOG)
    a = analyse_pressure_log(
        log, "R600a", TableThermoProvider(), thresholds=THRESHOLD_PRESETS["Freezer"]
    )
    assert [f.code for f in a.findings] == ["very_short_runs"]


IRREGULAR = [(10, 7), (8, 12), (15, 5), (6, 9), (12, 11), (9, 6), (11, 14), (7, 8)]


def _pressure_from_power(power: pd.DataFrame, clock_error_s: float) -> pd.DataFrame:
    """Pressure log of the same run, recorded by a logger whose clock is `clock_error_s` out."""
    from ade_insight.io.pressure_log import LIQUID, SUCTION

    on = (power["power_W"] > 50).to_numpy()
    return pd.DataFrame(
        {
            "time": power["time"] + pd.Timedelta(seconds=clock_error_s),
            SUCTION: np.where(on, 0.6, 2.0),
            LIQUID: np.where(on, 4.6, 2.0),
        }
    )


def test_estimate_time_offset_from_compressor_starts():
    from ade_insight.diagnostics.pressure import estimate_time_offset

    power = _power(IRREGULAR)
    state = compressor_state(power, ElectricalThresholds())
    sync = estimate_time_offset(_pressure_from_power(power, -437.0), state)
    assert sync["offset_s"] == pytest.approx(437.0, abs=10)
    assert sync["matched_starts"] == 7


def test_analyse_system_pressure_offset_manual_and_auto():
    from ade_insight.diagnostics.thermo_tables import TableThermoProvider

    power = _power(IRREGULAR)
    pressure = _pressure_from_power(power, -437.0)
    kw = {"refrigerant": "R600a", "pressure": pressure, "thermo": TableThermoProvider()}

    unsynced = analyse_system(power, _temps(power), **kw)
    assert any("+437 s" in w for w in unsynced.warnings)

    auto = analyse_system(power, _temps(power), auto_sync_pressure=True, **kw)
    sync = auto.pressure["time_sync"]
    assert sync["total_offset_s"] == pytest.approx(437.0, abs=10)
    assert not any("out from the power log" in w for w in auto.warnings)
    assert auto.metrics["pressure_ratio"] == pytest.approx(4.6 / 0.6)

    manual = analyse_system(power, _temps(power), pressure_offset_s=430.0, **kw)
    assert manual.pressure["time_sync"]["offset_s"] == pytest.approx(7.0, abs=10)
    assert manual.metrics["pressure_ratio"] == pytest.approx(4.6 / 0.6)

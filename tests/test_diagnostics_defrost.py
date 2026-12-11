from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ade_insight.diagnostics.electrical import analyse_electrical_diagnostics

T0 = pd.Timestamp("2026-01-01 00:00", tz="Europe/London")
DT = 10  # s

# (power W, PF, reactive var)
LOADS = {
    "comp": (200.0, 0.90, 97.0),
    "heater": (150.0, 0.998, 8.0),
    "off": (12.0, 0.45, 24.0),
    "zero": (0.0, np.nan, 0.0),
}


def _log(segments: list[tuple[str, float]], *, compressor_pf: float | None = None) -> pd.DataFrame:
    rows, t = [], T0
    for kind, minutes in segments:
        p, pf, q = LOADS[kind]
        if kind == "comp" and compressor_pf is not None:
            pf, q = compressor_pf, p * np.tan(np.arccos(compressor_pf))
        for _ in range(round(minutes * 60 / DT)):
            rows.append((t, p, pf, q, 230.0, 50.0))
            t += pd.Timedelta(seconds=DT)
    df = pd.DataFrame(
        rows,
        columns=[
            "time",
            "power_W",
            "power_factor",
            "reactive_power_var",
            "voltage_V",
            "frequency_Hz",
        ],
    )
    df["current_A"] = df["power_W"] / (230.0 * df["power_factor"].fillna(1.0))
    return df


NORMAL = [("comp", 10), ("off", 8)]


def _electric_defrost_day(heater_minutes: float = 14) -> list[tuple[str, float]]:
    """Cycles, then a run cut short by the defrost, heater, drip, recovery, cycles."""
    return [
        *NORMAL * 6,
        ("comp", 1),  # cut short by the defrost timer
        ("heater", heater_minutes),
        ("zero", 6),  # drip
        ("comp", 30),  # recovery pull-down
        ("off", 8),
        *NORMAL * 6,
    ]


def test_electric_defrost_separated_from_compressor():
    power = _log(_electric_defrost_day())
    d = analyse_electrical_diagnostics(power)
    s = d.summary
    ev = d.defrost_events
    assert list(ev["type"]) == ["electric"]
    assert ev["heater_minutes"].iloc[0] == pytest.approx(14, abs=0.2)
    assert ev["off_minutes"].iloc[0] == pytest.approx(6, abs=0.2)
    assert ev["heater_energy_Wh"].iloc[0] == pytest.approx(150 * 14 / 60, rel=0.02)
    assert s["defrost"]["heater_power_W"] == pytest.approx(150)
    # Heater samples are not compressor running; PF/power are the compressor's alone.
    assert s["steady_power_factor"] == pytest.approx(0.90)
    assert s["steady_power_W"] == pytest.approx(200)
    assert not (d.state["compressor_on"] & d.state["defrost_heater"]).any()
    # Typical cycle ignores the interrupted run and the recovery run.
    assert s["mean_on_minutes"] == pytest.approx(10, abs=0.2)
    assert s["mean_off_minutes"] == pytest.approx(8, abs=0.2)
    events = d.start_events
    assert events["ended_by_defrost"].sum() == 1
    assert events.loc[events["after_defrost"], "on_minutes"].iloc[0] == pytest.approx(30, abs=0.2)
    # The 1-minute run before the defrost is not a failed start; recovery is not steady.
    assert "very_short_runs" not in {f.code for f in d.findings}
    assert not (d.state["steady"] & d.state["recovery"]).any()


def test_defrost_interval_and_energy_share():
    power = _log(_electric_defrost_day() * 3)
    s = analyse_electrical_diagnostics(power).summary["defrost"]
    assert s["electric_defrosts"] == 3
    hours = sum(m for _, m in _electric_defrost_day()) / 60
    assert s["mean_interval_hours"] == pytest.approx(hours, abs=0.02)
    assert 0 < s["heater_energy_percent"] < 100


def test_unity_pf_compressor_is_not_split_and_warns():
    d = analyse_electrical_diagnostics(_log(_electric_defrost_day(), compressor_pf=0.99))
    assert len(d.defrost_events) == 0
    assert any("close to unity" in w for w in d.summary["warnings"])


def _evaporator(power: pd.DataFrame, warm_from: pd.Timestamp, warm_to: pd.Timestamp, peak: float):
    t = pd.to_datetime(power["time"])
    temp = np.where((t >= warm_from) & (t <= warm_to), peak, -25.0)
    return pd.Series(temp, index=t)


def _natural_day() -> list[tuple[str, float]]:
    return [*NORMAL * 6, ("off", 45), ("comp", 30), ("off", 8), *NORMAL * 6]


def _natural_off_window(power: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = T0 + pd.Timedelta(minutes=6 * 18)
    return start + pd.Timedelta(minutes=20), start + pd.Timedelta(minutes=40)


def test_natural_defrost_confirmed_by_evaporator_temperature():
    power = _log(_natural_day())
    a, b = _natural_off_window(power)
    d = analyse_electrical_diagnostics(power, evaporator_temp=_evaporator(power, a, b, 6.0))
    ev = d.defrost_events
    assert list(ev["type"]) == ["natural"] and list(ev["confidence"]) == ["confirmed"]
    assert ev["off_minutes"].iloc[0] == pytest.approx(8 + 45, abs=0.3)  # joins the last off
    assert ev["max_evaporator_temp_c"].iloc[0] == pytest.approx(6.0)
    assert d.summary["defrost"]["recovery_runs_excluded"] == 1


def test_long_off_without_thaw_is_not_a_defrost():
    power = _log(_natural_day())
    a, b = _natural_off_window(power)
    d = analyse_electrical_diagnostics(power, evaporator_temp=_evaporator(power, a, b, -5.0))
    assert len(d.defrost_events) == 0


def test_natural_defrost_without_probes_is_probable():
    d = analyse_electrical_diagnostics(_log(_natural_day()))
    assert list(d.defrost_events["confidence"]) == ["probable"]


def test_electric_defrost_that_never_thaws_is_flagged():
    power = _log(_electric_defrost_day())
    heater_start = T0 + pd.Timedelta(minutes=6 * 18 + 1)
    evap = _evaporator(power, heater_start, heater_start + pd.Timedelta(minutes=14), -3.0)
    d = analyse_electrical_diagnostics(power, evaporator_temp=evap)
    (finding,) = [f for f in d.findings if f.code == "incomplete_defrost"]
    assert "-3.0 °C" in finding.detail


def test_recorded_l1_test_has_six_hourly_electric_defrosts():
    from pathlib import Path

    from ade_insight.io.power_txt import parse_power_txt_si

    path = Path(__file__).parent / "data/Tec_CC4_L1_energy_ListMeas-20251003150730-002.txt"
    d = analyse_electrical_diagnostics(parse_power_txt_si(path))
    s = d.summary["defrost"]
    assert s["electric_defrosts"] == 7 and s["natural_defrosts"] == 0
    assert s["mean_interval_hours"] == pytest.approx(6.0, abs=0.1)
    assert s["heater_power_W"] == pytest.approx(146, abs=2)
    assert d.summary["steady_power_factor"] < 0.95  # heater (PF ~1) excluded
    assert "very_short_runs" not in {f.code for f in d.findings}


def test_energy_results_exclude_defrost_heater():
    from ade_insight.core.energy import compute_energy_results
    from ade_insight.diagnostics.defrost import defrost_heater_mask

    t = pd.date_range("2026-01-01", periods=360, freq="10s")
    on = np.r_[np.ones(120), np.zeros(60), np.ones(60), np.zeros(120)].astype(bool)
    heater = np.r_[np.zeros(180), np.ones(60), np.zeros(120)].astype(bool)  # 10 min heater
    df = pd.DataFrame(
        {
            "time": t,
            "power_W": np.where(heater, 150.0, np.where(on, 120.0, 5.0)),
            "power_factor": np.where(heater, 0.998, np.where(on, 0.80, 0.4)),
        }
    )
    mask = defrost_heater_mask(df, 50.0)
    assert mask.sum() == 60
    base = compute_energy_results(df, window_name="w", resample_seconds=10)
    r = compute_energy_results(df, window_name="w", resample_seconds=10, exclude=mask)
    assert r.kwh == pytest.approx(base.kwh)  # heater energy still counted
    assert r.mean_power_on_w == pytest.approx(120.0)
    assert r.mean_power_factor_on == pytest.approx(0.80)
    assert r.runtime_percent == pytest.approx(100 * 120 / 300)
    assert r.excluded_hours == pytest.approx(10 / 60)


def test_isolated_voltage_dips_are_removed_not_flagged():
    from ade_insight.diagnostics.electrical import _band_check

    v = pd.Series([230.0] * 50 + [220.0] + [230.0] * 50 + [221.0, 222.0] + [230.0] * 50)
    band = _band_check(v, 230.0, 2.0, transient_max_samples=2)
    assert band["transients_removed"] == 2
    assert band["outside_pct"] == 0.0 and band["min"] == 230.0
    sustained = _band_check(
        pd.Series([230.0] * 50 + [220.0] * 3 + [230.0] * 50), 230.0, 2.0, transient_max_samples=2
    )
    assert sustained["transients_removed"] == 0 and sustained["outside_pct"] > 0

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ade_insight.core.align_bsen22041 import align_bsen22041_by_test_start
from ade_insight.core.energy import compute_energy_results
from ade_insight.core.products import (
    check_food_temps_against_target,
    classify_cabinet_by_food_mean,
    classify_climate_class,
    classify_food_class,
    compute_energy_label,
    saec_constants,
)
from ade_insight.io.power_txt import parse_power_txt_si
from ade_insight.io.temp_csv import parse_temp_rh_csv
from ade_insight.standards.bsen22041.runner import run_bsen22041

DATA = Path(__file__).parent / "data"
TZ = "Europe/London"

# ---------------------------------------------------------------------------
# products: classification, SAEC, labels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mean", "expected"),
    [(None, None), (float("nan"), None), ("abc", None), (-5.01, "freezer"), (-5.0, "fridge")],
)
def test_classify_cabinet_by_food_mean(mean, expected):
    assert classify_cabinet_by_food_mean(mean) == expected


def test_saec_constants():
    assert saec_constants("freezer") == (5.840, 2380.0)
    assert saec_constants("fridge") == (2.555, 1790.0)


@pytest.mark.parametrize(
    ("eei", "label"),
    [(14.99, "A+"), (15.0, "A"), (24.99, "A"), (25.0, "B"), (35.0, "C"), (49.99, "C"), (50.0, "D")],
)
def test_compute_energy_label_band_edges(eei, label):
    assert compute_energy_label(eei) == label


def test_check_food_temps_within_fridge_range_has_no_warnings():
    assert (
        check_food_temps_against_target(
            cabinet_class="fridge", overall_min_c=0.0, overall_mean_c=3.0, overall_max_c=4.5
        )
        == []
    )


def test_check_food_temps_missing_stats():
    w = check_food_temps_against_target(
        cabinet_class="fridge", overall_min_c=float("nan"), overall_mean_c=3.0, overall_max_c=4.0
    )
    assert w == ["Food temperature stats unavailable (cannot check target range)."]


def test_freezer_pack_colder_than_minus_18_is_fine():
    # Each pack reaches <= -18 °C and never exceeds -15 °C; colder overall is not a failure.
    w = check_food_temps_against_target(
        cabinet_class="freezer",
        overall_min_c=-24.0,
        overall_mean_c=-20.0,
        overall_max_c=-15.0,
        per_probe_min_c={"1": -24.0, "2": -18.0},
        per_probe_max_c={"1": -19.0, "2": -15.0},
    )
    assert w == []


def test_freezer_pack_not_reaching_minus_18_is_flagged_by_pack():
    w = check_food_temps_against_target(
        cabinet_class="freezer",
        overall_min_c=-20.0,
        overall_mean_c=-18.5,
        overall_max_c=-14.5,
        per_probe_min_c={"1": -20.0, "2": -17.5},
        per_probe_max_c={"1": -16.0, "2": -14.5},
    )
    assert len(w) == 2
    assert "coldest point" in w[0] and "2 (-17.50°C)" in w[0] and "1 (" not in w[0]
    assert "warmest point" in w[1] and "2 (-14.50°C)" in w[1]


def test_freezer_falls_back_to_overall_without_per_probe():
    assert (
        check_food_temps_against_target(
            cabinet_class="freezer", overall_min_c=-19.0, overall_mean_c=-17.0, overall_max_c=-15.5
        )
        == []
    )


def test_classify_food_class_m1_and_l1():
    m1, _ = classify_food_class(
        overall_min_c=0.0, overall_mean_c=3.0, overall_max_c=5.2, per_probe_max_c=[5.2]
    )
    assert m1 == "M1"
    l1, _ = classify_food_class(
        overall_min_c=-21.0,
        overall_mean_c=-19.5,
        overall_max_c=-17.0,
        per_probe_max_c=[-17.0, -18.0],
        per_probe_min_c=[-20.0, -18.2],
    )
    assert l1 == "L1"


@pytest.mark.parametrize(
    ("t", "rh", "expected", "warns"),
    [
        (30.0, 55.0, "CC4", False),
        (40.5, 42.0, "CC5", False),
        (20.4, 47.5, "CC0", False),
        (25.0, 62.9, "CC3", False),
        (35.9, 72.1, "CC7", False),
        (28.7, 55.0, "CC4", True),  # 1.3 K low: inside ±1 K + 0.5 K probe tolerance
        (28.2, 55.0, None, True),  # 1.8 K low
        (30.0, 51.5, None, True),  # RH 3.5 % low
        (None, 55.0, None, True),
    ],
)
def test_classify_climate_class(t, rh, expected, warns):
    cls, warnings = classify_climate_class(ambient_mean_c=t, rh_mean_percent=rh)
    assert cls == expected
    assert bool(warnings) == warns


def test_climate_class_miss_names_nearest_class():
    _, w = classify_climate_class(ambient_mean_c=28.2, rh_mean_percent=55.07)
    assert w == [
        (
            "No climate class met. Nearest is CC4 (30°C, 55% relative humidity): room temperature "
            "28.20°C is 1.80 K below 30°C (limit ±1.5 K incl. probe tolerance)."
        )
    ]


@pytest.mark.parametrize(
    ("mn", "mx", "expected"),
    [
        (0.0, 4.0, "M0"),
        (0.0, 4.5, "M0"),  # probe tolerance
        (0.0, 4.6, "M1"),
        (3.06, 5.28, "M1"),
        (-1.4, 5.0, "M1"),
        (0.0, 6.4, "M2"),
        (0.0, 6.6, None),
        (-1.6, 3.0, None),
    ],
)
def test_classify_m_classes(mn, mx, expected):
    cls, _ = classify_food_class(
        overall_min_c=mn, overall_mean_c=(mn + mx) / 2, overall_max_c=mx, per_probe_max_c=[mx]
    )
    assert cls == expected


# ---------------------------------------------------------------------------
# io: parsers
# ---------------------------------------------------------------------------

_POWER_HEADER = (
    " Record_No       V_1   Unit       I_2   Unit          P_3   Unit         VA_4   Unit"
    "        VHz_5   Unit         PF_7   Unit        VAR_7   Unit        IHz_8   Unit"
    "                   Time"
)


def _power_row(n: int, i: str, i_unit: str, p: str, p_unit: str, ihz: str, ts: str) -> str:
    return (
        f"     {n}       231.47      V       {i}     {i_unit}       {p}      {p_unit}"
        f"       169.40     VA       49.912     Hz       0.9133 (null)      +68.977    var"
        f"       {ihz}     Hz    {ts}"
    )


def test_parse_power_txt_units_and_error_tokens(tmp_path):
    f = tmp_path / "power.txt"
    f.write_text(
        "\n".join(
            [
                "Date:2025/10/07",
                "Time:19:11:54",
                "**********TestResult**********",
                _POWER_HEADER,
                _power_row(1, "731.86", "mA", "154.72", "W", "49.917", "2025/10/07-19:11:54"),
                _power_row(2, "1.2000", "A", "0.2000", "kW", "Error", "2025/10/07-19:12:04"),
            ]
        ),
        encoding="utf-8",
    )

    df = parse_power_txt_si(f, tz=TZ)

    assert len(df) == 2
    assert str(df["time"].dt.tz) == TZ
    assert df["time"].iloc[0] == pd.Timestamp("2025-10-07 19:11:54", tz=TZ)
    assert df["current_A"].tolist() == pytest.approx([0.73186, 1.2])
    assert df["power_W"].tolist() == pytest.approx([154.72, 200.0])
    assert df["voltage_V"].iloc[0] == pytest.approx(231.47)
    assert df["power_factor"].iloc[0] == pytest.approx(0.9133)


def test_parse_power_txt_time_offset(tmp_path):
    f = tmp_path / "power.txt"
    f.write_text(
        "\n".join(
            [
                _POWER_HEADER,
                _power_row(1, "731.86", "mA", "154.72", "W", "49.9", "2025/10/07-19:11:54"),
            ]
        ),
        encoding="utf-8",
    )
    df = parse_power_txt_si(f, tz=TZ, time_offset_seconds=30)
    assert df["time"].iloc[0] == pd.Timestamp("2025-10-07 19:12:24", tz=TZ)


def test_parse_temp_csv_excel_days_utc(tmp_path):
    # 45936.5 = 2025-10-06 12:00:00 UTC = 13:00 BST
    f = tmp_path / "temp.csv"
    f.write_text(
        "Time,1,2,ROOM TEMP 1,RH161\n45936.5,-18.0,-19.0,30.0,55.0\n45936.5001157407,-18.1,-19.1,30.1,55.1\n",
        encoding="utf-8",
    )

    df, rep = parse_temp_rh_csv(f, tz=TZ, numeric_time_is_utc=True, time_base="excel_days")

    assert len(df) == 2
    assert str(df["time"].dt.tz) == TZ
    assert df["time"].iloc[0] == pd.Timestamp("2025-10-06 13:00:00", tz=TZ)
    assert (df["time"].iloc[1] - df["time"].iloc[0]).total_seconds() == pytest.approx(10, abs=1e-3)
    assert df["1"].tolist() == [-18.0, -18.1]
    assert rep.warnings == []


# ---------------------------------------------------------------------------
# core: energy + alignment on synthetic data
# ---------------------------------------------------------------------------


def test_compute_energy_results_square_wave():
    # 1 h at 10 s: alternating 10 min at 200 W (on) / 10 min at 10 W (off).
    n = 360
    power = np.where((np.arange(n) // 60) % 2 == 0, 200.0, 10.0)
    df = pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=n, freq="10s", tz=TZ), "power_W": power}
    )

    r = compute_energy_results(df, window_name="w", resample_seconds=10)

    assert r.duration_hours == pytest.approx(1.0)
    assert r.coverage_frac == pytest.approx(1.0)
    assert r.kwh == pytest.approx((200.0 * 0.5 + 10.0 * 0.5) / 1000.0)
    assert r.kwh_per_day == pytest.approx(r.kwh * 24.0)
    assert r.runtime_frac == pytest.approx(0.5)
    assert r.mean_power_on_w == pytest.approx(200.0)
    assert r.mean_power_off_w == pytest.approx(10.0)
    assert r.compressor_off_threshold_w == pytest.approx(40.0)


def test_compute_energy_results_requires_columns():
    with pytest.raises(ValueError, match="power_W"):
        compute_energy_results(pd.DataFrame({"time": []}), window_name="w")


def _synthetic_logs(start: str, hours: int = 72) -> tuple[pd.DataFrame, pd.DataFrame]:
    t = pd.date_range(start, periods=hours * 360, freq="10s", tz=TZ)
    temp = pd.DataFrame({"time": t, "1": 3.0, "ROOM TEMP 1": 30.0})
    power = pd.DataFrame({"time": t, "power_W": 100.0})
    return temp, power


def test_align_windows_full_coverage():
    temp, power = _synthetic_logs("2026-01-01 00:00:00")
    temp_w, power_w, qc = align_bsen22041_by_test_start(
        temp, power, test_start_time="2026-01-02 00:00:00", tz=TZ, resample_seconds=10
    )

    assert set(temp_w) == {"stable_24h", "test_48h", "test_first_24h", "test_last_24h"}
    assert qc.expected_rows["test_48h"] == 48 * 360
    assert qc.expected_rows["test_last_24h"] == 24 * 360
    assert all(v == 0.0 for v in qc.temp_missing_frac.values())
    assert all(v == 0.0 for v in qc.power_missing_frac.values())
    assert power_w["test_last_24h"]["time"].iloc[0] == pd.Timestamp("2026-01-03 00:00:00", tz=TZ)


def test_align_reports_missing_power_before_logger_start():
    temp, power = _synthetic_logs("2026-01-01 00:00:00")
    power = power[power["time"] >= pd.Timestamp("2026-01-01 12:00:00", tz=TZ)]
    _, _, qc = align_bsen22041_by_test_start(
        temp, power, test_start_time="2026-01-02 00:00:00", tz=TZ, resample_seconds=10
    )
    assert qc.power_missing_frac["stable_24h"] == pytest.approx(0.5)
    assert qc.power_missing_frac["test_last_24h"] == 0.0


def test_align_warns_only_for_checked_power_windows_with_tolerance():
    temp, power = _synthetic_logs("2026-01-01 00:00:05")  # starts 5 s after the stable window
    power = power[power["time"] >= pd.Timestamp("2026-01-02 12:00:00", tz=TZ)]
    _, _, strict = align_bsen22041_by_test_start(
        temp, power, test_start_time="2026-01-02 00:00:00", tz=TZ, resample_seconds=10
    )
    assert any(w.startswith("Temp does not fully cover 'stable_24h'") for w in strict.warnings)
    assert any("Power missing" in w and "'stable_24h'" in w for w in strict.warnings)
    _, _, qc = align_bsen22041_by_test_start(
        temp,
        power,
        test_start_time="2026-01-02 00:00:00",
        tz=TZ,
        resample_seconds=10,
        power_windows={"test_last_24h"},
        coverage_tolerance_s=300,
    )
    assert qc.warnings == []
    assert qc.power_missing_frac["stable_24h"] == 1.0  # still measured, just not warned


def test_align_off_grid_test_start():
    # A test start that is not a multiple of resample_seconds past midnight must still align.
    temp, power = _synthetic_logs("2026-01-01 00:00:00", hours=73)
    _, power_w, qc = align_bsen22041_by_test_start(
        temp, power, test_start_time="2026-01-02 00:00:05", tz=TZ, resample_seconds=10
    )
    assert all(v == 0.0 for v in qc.temp_missing_frac.values())
    assert all(v == 0.0 for v in qc.power_missing_frac.values())
    last = power_w["test_last_24h"]
    assert last["time"].iloc[0] == pd.Timestamp("2026-01-03 00:00:05", tz=TZ)
    assert last["power_W"].eq(100.0).all()


# ---------------------------------------------------------------------------
# End-to-end regression on recorded test data (golden values from v0.2.0+ main)
# ---------------------------------------------------------------------------

GOLDEN = {
    "L1": {
        "temp": "Tc_50Hz_L1_CC4.csv",
        "power": "Tec_CC4_L1_energy_ListMeas-20251003150730-002.txt",
        "test_start": "2025-10-07 14:00:00",
        "kwh_per_day": 2.6739478184430028,
        "runtime_percent": 66.1893875586572,  # defrost heater excluded
        "cabinet_class": "freezer",
        "SAEC": 2882.24,
        "AEC": 975.990953731696,
        "EEI_percent": 33.862237486527704,
        "label": "B",
        "food_class": "L1",
        "climate_class": "CC4",
        "food_mean_c": -19.308583048321758,
        "gradient_c_per_m": 0.2854231712962985,
    },
    "M1": {
        "temp": "Tc_50_60Hz _CC4_M1_temp.csv",
        "power": "Tec_50_60_CC4_M1_energy_ListMeas-20251203092727-001.txt",
        "test_start": "2025-12-03 15:00:00",
        "kwh_per_day": 1.1525672945100762,
        "runtime_percent": 16.486613433536874,  # defrost heater excluded
        "cabinet_class": "fridge",
        "SAEC": 2009.73,
        "AEC": 420.6870624961778,
        "EEI_percent": 20.932516432365432,
        "label": "A",
        "food_class": "M1",
        "climate_class": None,  # ambient mean 28.2 °C is outside CC4 tolerance
        "food_mean_c": 3.921302384259259,
        "gradient_c_per_m": 0.1179094837962964,
    },
}


@pytest.fixture(scope="module", params=sorted(GOLDEN))
def golden_run(request, tmp_path_factory):
    case = request.param
    g = GOLDEN[case]
    result = run_bsen22041(
        temp_file=DATA / g["temp"],
        power_file=DATA / g["power"],
        test_start=g["test_start"],
        out_dir=tmp_path_factory.mktemp(f"bsen_{case}"),
        stamp="run",
        product_name="VCS",
    )
    return g, result


@pytest.mark.slow
def test_golden_coverage_gate(golden_run):
    _, r = golden_run
    assert r.passed_coverage_gate
    assert r.failed_reasons == []


@pytest.mark.slow
def test_golden_energy_and_eei(golden_run):
    g, r = golden_run
    s = r.summary
    rel = 1e-9
    assert s["power_results"]["kwh_per_day"] == pytest.approx(g["kwh_per_day"], rel=rel)
    assert s["power_results"]["runtime_percent"] == pytest.approx(g["runtime_percent"], rel=rel)

    p = s["product"]
    assert p["cabinet_class"] == g["cabinet_class"]
    assert p["SAEC"] == pytest.approx(g["SAEC"], rel=rel)
    assert p["AEC"] == pytest.approx(g["AEC"], rel=rel)
    assert p["EEI_percent"] == pytest.approx(g["EEI_percent"], rel=rel)
    assert p["label"] == g["label"]
    assert p["food_mean_c"] == pytest.approx(g["food_mean_c"], rel=rel)

    # Internal consistency: AEC = kWh/day * 365, EEI = AEC / SAEC
    assert p["AEC"] == pytest.approx(s["power_results"]["kwh_per_day"] * 365.0)
    assert p["EEI_percent"] == pytest.approx(p["AEC"] / p["SAEC"] * 100.0)
    m, n = saec_constants(p["cabinet_class"])
    assert p["SAEC"] == pytest.approx(m * p["net_volume_l"] + n)


@pytest.mark.slow
def test_golden_classification_and_gradient(golden_run):
    g, r = golden_run
    s = r.summary
    assert s["food_class"] == g["food_class"]
    assert s["climate_class"] == g["climate_class"]
    assert s["ambient_gradient"]["gradient_c_per_m"] == pytest.approx(
        g["gradient_c_per_m"], rel=1e-9
    )
    assert s["detected_columns"]["food"] == [str(i) for i in range(1, 9)]
    target = [w for w in s["warnings"]["classification"] if "target range" in w or "Freezer" in w]
    if g["cabinet_class"] == "freezer":
        assert target == []  # every L1 pack reaches <= -18 °C and stays <= -15 °C


@pytest.mark.slow
def test_golden_outputs_written(golden_run):
    _, r = golden_run
    for name in ("summary.json", "power_results.json", "energy_label.csv"):
        assert (r.results_dir / name).is_file()
    assert r.summary_path.is_file()
    label_csv = pd.read_csv(r.results_dir / "energy_label.csv")
    assert not math.isnan(label_csv["EEI_percent"].iloc[0])

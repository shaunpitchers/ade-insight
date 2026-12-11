from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ade_insight.core.probe_calibration import (
    CalibrationSet,
    apply_calibration,
    calibration_from_options,
    format_calibration_lines,
    load_calibration_csv,
    manual_offset,
)

DATA = Path(__file__).parent / "data"


def _cal_file(tmp_path: Path) -> Path:
    f = tmp_path / "cal.csv"
    f.write_text(
        "Probe,Reading (°C),Reference (°C),Tolerance (K),Certificate,Date\n"
        "1,-20.0,-20.2,0.5,CERT-001,2026-06-01\n"
        "1,0.0,0.1,,,\n"
        "1,20.0,20.3,,,\n"
        "F3,50.0,50.4,0.5,CERT-002,2026-06-02\n"
        "ROOM TEMP 1,25.0,25.9,0.5,CERT-003,2026-06-03\n",
        encoding="utf-8",
    )
    return f


def test_load_multi_point_calibration(tmp_path):
    cal = load_calibration_csv(_cal_file(tmp_path))
    p1 = cal.probes["1"]
    assert p1.points == ((-20.0, -20.2), (0.0, 0.1), (20.0, 20.3))
    assert (p1.certificate, p1.date, p1.tolerance_k) == ("CERT-001", "2026-06-01", 0.5)
    # interpolated between points, held constant outside the calibrated range
    np.testing.assert_allclose(
        p1.offset_k(np.array([-30, -20, -10, 0, 10, 30])), [-0.2, -0.2, -0.05, 0.1, 0.2, 0.3]
    )
    assert cal.probes["F3"].offset_k(np.array([10.0, 90.0])).tolist() == pytest.approx([0.4, 0.4])


def test_calibration_file_needs_probe_reading_reference(tmp_path):
    f = tmp_path / "bad.csv"
    f.write_text("Probe,Value\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="reading"):
        load_calibration_csv(f)


def test_manual_offset_blocked_beyond_tolerance():
    assert manual_offset("1", 0.5, tolerance_k=0.5).offset_k(np.array([3.0])).tolist() == [0.5]
    with pytest.raises(ValueError, match="outside its ±0.5 K tolerance"):
        manual_offset("1", -0.6)
    with pytest.raises(ValueError, match="wider than the ±0.5 K maximum"):
        manual_offset("1", 0.6, tolerance_k=0.8)
    with pytest.raises(ValueError, match="greater than 0"):
        manual_offset("1", 0.1, tolerance_k=0)


def test_apply_calibration_report_and_manual_precedence(tmp_path):
    df = pd.DataFrame(
        {"time": [0, 1], "1": [-10.0, 0.0], "F3": [60.0, 60.0], "ROOM TEMP 1": [25.0, 25.0]}
    )
    cal = load_calibration_csv(_cal_file(tmp_path)).with_manual(
        [manual_offset("F3", -0.2, note="checked in ice bath")]
    )
    out, rep = apply_calibration(df, cal)
    assert out["1"].tolist() == pytest.approx([-10.05, 0.1])
    assert out["F3"].tolist() == pytest.approx([59.8, 59.8])  # manual replaced the certificate
    assert out["ROOM TEMP 1"].tolist() == pytest.approx([25.9, 25.9])
    assert df["1"].tolist() == [-10.0, 0.0]  # input untouched
    by_probe = {a["probe"]: a for a in rep.applied}
    assert by_probe["F3"]["source"] == "manual"
    assert by_probe["1"]["offset_min_k"] == pytest.approx(-0.05)
    assert by_probe["1"]["offset_max_k"] == pytest.approx(0.1)
    # ROOM TEMP 1 certificate correction 0.9 K > ±0.5 K tolerance: applied but flagged
    assert any("ROOM TEMP 1" in w and "exceeds" in w for w in rep.warnings)

    lines = format_calibration_lines(rep.to_dict())
    assert lines[0].startswith("Corrections applied")
    assert any("F3: -0.20 K — manual override (checked in ice bath)" in line for line in lines)
    assert any(
        "1: -0.05 to +0.10 K — certificate CERT-001 2026-06-01, 3 point(s)" in line
        for line in lines
    )


def test_apply_calibration_warns_for_missing_probe_and_range():
    df = pd.DataFrame({"time": [0, 1], "1": [-40.0, 0.0]})
    cal = CalibrationSet(
        {
            "1": load_like("1", ((-20.0, -20.1), (0.0, 0.0))),
            "9": load_like("9", ((0.0, 0.1),)),
        }
    )
    _, rep = apply_calibration(df, cal)
    assert any("'9': no such column" in w for w in rep.warnings)
    assert any("beyond the calibrated range" in w for w in rep.warnings)


def load_like(probe, points):
    from ade_insight.core.probe_calibration import ProbeCalibration

    return ProbeCalibration(probe=probe, points=points, tolerance_k=0.5)


def test_no_calibration_is_a_no_op():
    df = pd.DataFrame({"time": [0], "1": [1.0]})
    out, rep = apply_calibration(df, None)
    assert out is df and rep.applied == [] and format_calibration_lines(rep.to_dict()) == []


def test_calibration_from_cli_options(tmp_path):
    cal = calibration_from_options(None, ["1=+0.3", "ROOM TEMP 1=-0.3:0.4"])
    assert cal.probes["1"].points == ((0.0, 0.3),) and cal.probes["1"].tolerance_k == 0.5
    assert cal.probes["ROOM TEMP 1"].tolerance_k == 0.4
    assert calibration_from_options(None, None) is None
    with pytest.raises(ValueError, match="outside"):
        calibration_from_options(None, ["1=0.7"])
    with pytest.raises(ValueError, match="PROBE=OFFSET"):
        calibration_from_options(None, ["0.3"])
    with pytest.raises(ValueError, match="numbers"):
        calibration_from_options(None, ["1=abc"])


@pytest.mark.slow
def test_bsen22041_uses_corrected_food_temperatures(tmp_path):
    from ade_insight.standards.bsen22041.runner import run_bsen22041

    kwargs = {
        "temp_file": DATA / "Tc_50Hz_L1_CC4.csv",
        "power_file": DATA / "Tec_CC4_L1_energy_ListMeas-20251003150730-002.txt",
        "test_start": "2025-10-07 14:00:00",
    }
    base = run_bsen22041(**kwargs, out_dir=tmp_path / "a")
    cal = calibration_from_options(None, ["1=+0.4", "2=-0.3"])
    corrected = run_bsen22041(**kwargs, out_dir=tmp_path / "b", probe_calibration=cal)

    assert next(iter(corrected.summary)) == "probe_calibration"  # top of the summary
    assert [a["probe"] for a in corrected.summary["probe_calibration"]["applied"]] == ["1", "2"]
    b = base.summary["temp_summary"]["test_last_24h"]["per_probe"]
    c = corrected.summary["temp_summary"]["test_last_24h"]["per_probe"]
    for probe, delta in (("1", 0.4), ("2", -0.3), ("4", 0.0)):
        for stat in ("min", "mean", "max"):
            assert c[probe][stat] == pytest.approx(b[probe][stat] + delta, abs=1e-6)
    # energy is untouched
    assert (
        corrected.summary["power_results"]["kwh_per_day"]
        == base.summary["power_results"]["kwh_per_day"]
    )


def test_manual_offsets_dialog_validates(qapp_offscreen):
    from ade_insight.gui.probe_calibration import ManualOffsetsDialog

    d = ManualOffsetsDialog([manual_offset("1", 0.2, note="x")], ["1", "2", "F3"])
    assert [c.probe for c in d.offsets()] == ["1"]
    d._add_row("2", 0.9, 0.5, "")
    with pytest.raises(ValueError, match="outside"):
        d.offsets()
    d.table.removeRow(1)
    d._add_row("1", 0.1, 0.5, "")
    with pytest.raises(ValueError, match="listed twice"):
        d.offsets()


@pytest.fixture
def qapp_offscreen():
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


WORKBOOK = DATA / "ADE-3044-A-five point Pt100 Calibration worksheet 08-26.xlsx"


def test_workbook_reads_each_chamber():
    from ade_insight.core.calibration_workbook import load_calibration_workbook, workbook_chambers

    assert workbook_chambers(WORKBOOK) == ["1", "2", "3"]
    c1 = load_calibration_workbook(WORKBOOK, 1)
    assert c1.label == "ADE-3044-A (08-26), Chamber 1" and len(c1.probes) == 128
    te001 = c1.probes["Te001"]
    assert te001.status == "Calibrated" and te001.error_after_k == pytest.approx(0.1143, abs=1e-4)
    # check points -1/5/30 °C: reads 0.114 K cold at -1 °C, held below it
    assert te001.residual_error_k(-19.0) == pytest.approx(-0.1143, abs=1e-4)
    assert c1.probes["Te066"].fault == "short circuit"
    assert c1.probes["Te092"].fault == "open circuit"
    assert c1.probes["Te083"].second_rate
    with pytest.raises(ValueError, match="no sheet for chamber 4"):
        load_calibration_workbook(WORKBOOK, 4)


def test_workbook_flags_chamber3_slope_formula_errors():
    from ade_insight.core.calibration_workbook import load_calibration_workbook

    c3 = load_calibration_workbook(WORKBOOK, "3")
    te070 = c3.probes["Te070"]
    assert te070.slope_formula_mismatch
    assert te070.sheet_slope == pytest.approx(1.7539, abs=1e-3)
    assert te070.fitted_slope == pytest.approx(1.0013, abs=1e-3)
    assert not c3.probes["Te001"].slope_formula_mismatch


def test_chamber_assessment_limits_and_warnings(tmp_path):
    t = pd.date_range("2026-10-01", periods=3, freq="1h")
    df = pd.DataFrame(
        {"time": t, "1": [-19.0, -19.2, -19.1], "2": [4.0] * 3, "F3": [50.0] * 3, "F4": [3.0] * 3}
    )
    map_file = tmp_path / "map.csv"
    map_file.write_text("column,probe_id\n1,Te001\n2,Te105\nF3,Te066\n", encoding="utf-8")
    cal = calibration_from_options(
        None,
        None,
        workbook=WORKBOOK,
        chamber="1",
        probe_map=["F4=Te107"],
        probe_map_file=map_file,
    )
    out, rep = apply_calibration(df, cal)
    pd.testing.assert_frame_equal(out, df)  # already corrected in the logger: no change
    by = {p["probe"]: p for p in rep.probes}
    assert by["1"]["residual_at_test_k"] == pytest.approx(-0.114, abs=1e-3)
    assert by["1"]["nearest_check_c"] == -1
    text = " | ".join(rep.warnings)
    assert "F3 = Te066 was faulty at calibration (short circuit)" in text
    assert "2 = Te105: max error after calibration 0.62 K exceeds the Adande ±0.5 K" in text
    assert "F4 = Te107: max error after calibration 0.94 K exceeds the BS EN 22041" in text
    lines = format_calibration_lines(rep.to_dict())
    assert lines[0].startswith("Probe calibration: ADE-3044-A (08-26), Chamber 1")
    assert any(line.startswith("- 1 = Te001: Calibrated") for line in lines)


def test_chamber_calibration_age_warnings():
    t_old = pd.DataFrame({"time": pd.date_range("2025-10-01", periods=2, freq="1h"), "1": [0, 0]})
    cal = calibration_from_options(
        None, None, workbook=WORKBOOK, chamber="2", probe_map=["1=Te001"]
    )
    _, rep = apply_calibration(t_old, cal)
    assert any("predates calibration" in w for w in rep.warnings)
    t_late = t_old.assign(time=pd.date_range("2027-10-01", periods=2, freq="1h"))
    _, rep = apply_calibration(t_late, cal)
    assert any("14 months old" in w for w in rep.warnings)
    with pytest.raises(ValueError, match="chamber ID"):
        calibration_from_options(None, None, workbook=WORKBOOK)


def test_probe_map_dialog_and_box(qapp_offscreen, tmp_path):
    from ade_insight.core.calibration_workbook import load_calibration_workbook
    from ade_insight.gui.probe_calibration import ProbeCalibrationBox, ProbeMapDialog

    chamber = load_calibration_workbook(WORKBOOK, "1")
    d = ProbeMapDialog({"1": "Te001"}, ["1", "2", "F3"], chamber)
    assert d.table.item(0, 2).text() == "Calibrated, max error 0.11 K"
    d._combo(2).setCurrentText("Te066")
    assert d.table.item(2, 2).text() == "FAULTY (short circuit)"
    assert d.mapping() == {"1": "Te001", "F3": "Te066"}
    d._combo(1).setCurrentText("Te001")
    with pytest.raises(ValueError, match="assigned to both"):
        d.mapping()

    box = ProbeCalibrationBox(lambda: ["1", "2"])
    box.workbook.setText(str(WORKBOOK))
    box._load_chambers()
    assert [box.chamber.itemText(i) for i in range(box.chamber.count())] == ["1", "2", "3"]
    box.chamber.setCurrentText("2")
    box.probe_map = {"1": "Te001"}
    cal = box.calibration()
    assert cal.chamber.chamber == "2" and cal.probe_map == {"1": "Te001"}

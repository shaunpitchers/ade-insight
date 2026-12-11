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
    assert lines[0].startswith("Probe calibration applied")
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
    cal = calibration_from_options(None, ["1=+0.3", "ROOM TEMP 1=-0.8:1.0"])
    assert cal.probes["1"].points == ((0.0, 0.3),) and cal.probes["1"].tolerance_k == 0.5
    assert cal.probes["ROOM TEMP 1"].tolerance_k == 1.0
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

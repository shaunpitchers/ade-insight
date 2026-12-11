from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"
TEMP = DATA / "Tc_50Hz_L1_CC4.csv"
POWER = DATA / "Tec_CC4_L1_energy_ListMeas-20251003150730-002.txt"
WORKBOOK = DATA / "ADE-3044-A-five point Pt100 Calibration worksheet 08-26.xlsx"


@pytest.fixture
def window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication([])
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(str(a[1:])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(str(a[1:])))
    from ade_insight.gui.app import MainWindow

    w = MainWindow()
    yield w
    w.close()
    app.processEvents()


def test_drop_routes_files_and_updates_steps(window):
    w = window
    assert "required" in w.steps.item(0).text()
    assert w.place_file(TEMP).startswith("temperature log")
    assert w.place_file(POWER).startswith("power log")
    assert w.place_file(WORKBOOK).startswith("calibration workbook")
    assert w.temp_path.text() == str(TEMP) and w.power_path.text() == str(POWER)
    assert w.combo_ta.currentText() == "ROOM TEMP 1"  # columns filled from the header
    assert "✓" in w.steps.item(0).text()
    assert "Chamber 1" in w.steps.item(1).text()
    # a pressure log switches to diagnostics
    assert w.place_file(DATA / "SavedData_20-01-26___14-53-46.csv").startswith("pressure log")
    assert w.analysis_mode.currentData() == "diagnostics"
    assert w.diagnostics.inputs.pressure_file.text().endswith("14-53-46.csv")


def test_project_round_trip_and_recent(window, tmp_path):
    from ade_insight.core.probe_calibration import manual_offset
    from ade_insight.gui.app import MainWindow
    from ade_insight.gui.project import recent_projects

    w = window
    w.place_file(TEMP)
    w.place_file(POWER)
    w.place_file(WORKBOOK)
    w.probe_cal.chamber.setCurrentText("2")
    w.probe_cal.probe_map = {"1": "Te001", "F3": "Te012"}
    w.probe_cal.manual = [manual_offset("2", -0.3, note="ice point")]
    w.test_start.setText("2025-10-07 14:00:00")
    w.probe_distance_m.setValue(3.25)
    w.combo_rh.setCurrentText("RH162")
    w.diagnostics.inputs.pressure_offset.setText("-42")
    path = w.save_project(tmp_path / "L1 test")
    assert path.name == "L1 test.adeproj"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["ade_insight_project"] == 1 and data["calibration"]["chamber"] == "2"
    assert recent_projects() == [str(path.resolve())]

    w2 = MainWindow()
    assert w2.open_project(path)
    assert w2.temp_path.text() == str(TEMP) and w2.test_start.text() == "2025-10-07 14:00:00"
    assert w2.probe_distance_m.value() == 3.25 and w2.combo_rh.currentText() == "RH162"
    cal = w2.probe_cal.calibration()
    assert cal.chamber.chamber == "2" and cal.probe_map == {"1": "Te001", "F3": "Te012"}
    assert cal.probes["2"].points[0][1] == -0.3 and cal.probes["2"].note == "ice point"
    assert w2.diagnostics.inputs.pressure_offset.text() == "-42"
    assert w2.project_label.text() == "Project: L1 test.adeproj"
    w2.close()


def test_open_rejects_non_project(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    bad = tmp_path / "x.adeproj"
    bad.write_text("{}", encoding="utf-8")
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: shown.append(a[2]))
    assert not window.open_project(bad)
    assert "not an ADE Insight project" in shown[0]


def test_summary_cards_from_bsen_summary():
    pytest.importorskip("PySide6.QtWidgets")
    from ade_insight.gui.summary_cards import summary_tiles, summary_warnings

    summary = {
        "power_results": {"kwh_per_day": 2.674, "runtime_percent": 66.19},
        "product": {"label": "C", "EEI_percent": 35.1, "AEC": 976.0},
        "test_designation": "CC4 L1",
        "food_class": "L1",
        "climate_class": None,
        "warnings": {"qc": ["gap"], "temp_parse": [], "classification": ["ambient high"]},
        "probe_calibration": {"warnings": ["Te105 over limit"]},
    }
    tiles = summary_tiles(summary)
    assert [t[0] for t in tiles] == ["Energy label", "Energy", "Runtime", "Classification"]
    assert tiles[0][1] == "C" and tiles[1][1] == "2.674 kWh/day"
    assert tiles[3][3] == "warn"  # climate class not met
    assert summary_warnings(summary) == [
        "Probe calibration: Te105 over limit",
        "Coverage: gap",
        "ambient high",
    ]

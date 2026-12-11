from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET

import pytest

from ade_insight.diagnostics.refrigeration import RefrigerationSample
from ade_insight.diagnostics.run import run_refrigeration_diagnostic
from ade_insight.diagnostics.schematic import (
    DEFAULT_METRIC_ELEMENT_IDS,
    DEFAULT_SAMPLE_ELEMENT_IDS,
    DEFAULT_SCHEMATIC_SVG,
    FINDING_COMPONENT_IDS,
    schematic_status_from_findings,
)
from ade_insight.diagnostics.thermo_tables import TableThermoProvider

READINGS = {
    "suction_pressure_bar_g": 2.2,
    "liquid_pressure_bar_g": 17.5,
    "suction_line_temp_c": -8.0,
    "liquid_line_temp_c": 35.0,
    "discharge_temp_c": 75.0,
    "ambient_temp_c": 30.0,
    "evaporator_air_in_c": -1.0,
    "evaporator_air_out_c": -5.0,
    "condenser_air_in_c": 31.0,
    "condenser_air_out_c": 52.0,  # 21 K rise -> high condenser air delta warning
}


def _ids(svg_path) -> set[str]:
    return {el.attrib["id"] for el in ET.parse(svg_path).getroot().iter() if "id" in el.attrib}


def test_default_schematic_has_every_mapped_element():
    ids = _ids(DEFAULT_SCHEMATIC_SVG)
    assert set(DEFAULT_METRIC_ELEMENT_IDS.values()) <= ids
    assert set(DEFAULT_SAMPLE_ELEMENT_IDS.values()) <= ids
    assert "diagnostic_summary_label" in ids
    assert {c for comps in FINDING_COMPONENT_IDS.values() for c in comps} <= ids


def test_status_from_findings_most_severe_wins():
    status = schematic_status_from_findings(
        [
            {"code": "low_evaporator_air_delta", "severity": "notice"},
            {"code": "possible_low_charge", "severity": "warning"},
            {"code": "no_rule_triggered", "severity": "ok"},
        ]
    )
    assert status == {"evaporator": "warning", "suction_line": "warning"}


def test_run_writes_summary_and_annotated_schematic(tmp_path):
    sample = RefrigerationSample(refrigerant="R452A", **READINGS)
    out = run_refrigeration_diagnostic(sample, TableThermoProvider(), out_dir=tmp_path)

    summary = json.loads(out.summary_path.read_text(encoding="utf-8"))
    assert summary["findings"][0]["code"] == "high_condenser_air_delta"
    assert summary["threshold_preset"] == "Default"

    svg = out.schematic_path.read_text(encoding="utf-8")
    assert "ns0:" not in svg  # default namespace preserved, renders in Qt/browsers
    root = ET.fromstring(svg)
    by_id = {el.attrib["id"]: el for el in root.iter() if "id" in el.attrib}
    assert by_id["condenser_split_label"].text == f"{summary['metrics']['condenser_split_k']:.1f} K"
    assert by_id["condenser"].attrib["data-status"] == "warning"
    # Measured readings appear in the callouts, with units
    assert by_id["suction_pressure_input_label"].text == "2.20 bar g"
    assert by_id["liquid_line_temp_input_label"].text == "35.0 °C"
    assert by_id["condenser_air_off_label"].text == "52.0 °C"
    assert by_id["refrigerant_label"].text == "R452A"
    assert by_id["evaporator_airflow_label"].text == "—"  # not provided
    assert by_id["diagnostic_summary_label"].text.startswith("WARNING: High condenser air")


def test_run_without_schematic(tmp_path):
    sample = RefrigerationSample(refrigerant="R290", **READINGS)
    out = run_refrigeration_diagnostic(
        sample, TableThermoProvider(), out_dir=tmp_path, schematic_svg=None
    )
    assert out.schematic_path is None
    assert out.summary_path.is_file()


@pytest.fixture
def qapp():
    pytest.importorskip("PySide6.QtSvgWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_gui_panel_runs_and_shows_results(qapp, tmp_path, monkeypatch):
    from ade_insight.gui import diagnostics_panel

    monkeypatch.setattr(
        diagnostics_panel, "get_thermo_provider", lambda _root=None: TableThermoProvider()
    )
    errors: list[str] = []
    monkeypatch.setattr(diagnostics_panel.QMessageBox, "critical", lambda *a: errors.append(a[2]))

    panel = diagnostics_panel.DiagnosticsPanel()
    panel.inputs.refrigerant.setCurrentText("R452A")
    for key, value in READINGS.items():
        panel.inputs.fields[key].setText(str(value))

    run_dir = panel.run(tmp_path)

    assert errors == []
    assert (run_dir / "summary.json").is_file()
    assert (run_dir / "schematic.svg").is_file()
    table = panel.results.metrics_table
    labels = [table.item(r, 0).text() for r in range(table.rowCount())]
    assert "Condenser split" in labels
    assert panel.results.findings_box.count() == 1


def test_gui_panel_reports_missing_required_field(qapp, tmp_path, monkeypatch):
    from ade_insight.gui import diagnostics_panel

    errors: list[str] = []
    monkeypatch.setattr(diagnostics_panel.QMessageBox, "critical", lambda *a: errors.append(a[2]))
    panel = diagnostics_panel.DiagnosticsPanel()
    assert panel.run(tmp_path) is None
    assert errors == ["Suction pressure is required."]

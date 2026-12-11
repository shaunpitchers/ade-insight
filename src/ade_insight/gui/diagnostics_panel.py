from __future__ import annotations

import datetime as dt
import html
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ade_insight.core.probe_calibration import CalibrationSet, format_calibration_lines
from ade_insight.diagnostics.electrical import ElectricalThresholds
from ade_insight.diagnostics.refrigeration import (
    METRIC_INFO,
    THRESHOLD_PRESETS,
    RefrigerationSample,
)
from ade_insight.diagnostics.run import (
    DiagnosticRunOutput,
    SystemRunOutput,
    run_refrigeration_diagnostic,
    run_system_diagnostic,
)
from ade_insight.diagnostics.schematic import DEFAULT_SCHEMATIC_SVG, STATUS_COLOURS
from ade_insight.diagnostics.system import SYSTEM_METRIC_INFO
from ade_insight.diagnostics.thermo import get_thermo_provider
from ade_insight.diagnostics.thermo_tables import available_refrigerants

# (field, label, required, tooltip)
_PRESSURES = [
    (
        "suction_pressure_bar_g",
        "Suction pressure",
        True,
        "Gauge pressure at the compressor suction.",
    ),
    (
        "liquid_pressure_bar_g",
        "High-side pressure",
        True,
        "Gauge pressure just before the condenser.",
    ),
]
_LINE_TEMPS = [
    (
        "suction_line_temp_c",
        "Suction line",
        True,
        "Pipe temperature at the suction pressure point.",
    ),
    ("liquid_line_temp_c", "Liquid line", True, "Pipe temperature at the liquid pressure point."),
    ("discharge_temp_c", "Discharge line", False, "Pipe temperature at the compressor discharge."),
]
_AIR_TEMPS = [
    ("ambient_temp_c", "Ambient (room)", False, "Room ambient, away from the condenser discharge."),
    ("product_space_temp_c", "Product space", False, "Cabinet / product space air temperature."),
    ("evaporator_air_in_c", "Evaporator air-on", False, "Air entering the evaporator coil."),
    ("evaporator_air_out_c", "Evaporator air-off", False, "Air leaving the evaporator coil."),
    ("condenser_air_in_c", "Condenser air-on", False, "Air entering the condenser coil."),
    ("condenser_air_out_c", "Condenser air-off", False, "Air leaving the condenser coil."),
]
_AIRFLOWS = [
    (
        "evaporator_airflow_m3h",
        "Evaporator airflow",
        False,
        "Volumetric air flow through the evaporator coil. With air-on/off gives sensible capacity.",
    ),
    (
        "condenser_airflow_m3h",
        "Condenser airflow",
        False,
        "Volumetric air flow through the condenser coil. With air-on/off gives heat rejection.",
    ),
]


def format_metric(key: str, value: float | None) -> str:
    if value is None:
        return "—"
    if key == "pressure_ratio":
        return f"{value:.2f}:1"
    if key.endswith("_bar_abs") or key == "cop_estimate":
        return f"{value:.2f}"
    if key.endswith("_pct"):
        return f"{value:+.0f}"
    return f"{value:.1f}"


# Metrics table order (matches the schematic column); anything else follows.
_METRIC_ORDER = [
    "evaporating_temp_c",
    "condensing_temp_c",
    "superheat_k",
    "evaporator_superheat_k",
    "subcooling_k",
    "discharge_superheat_k",
    "pressure_ratio",
    "temperature_lift_k",
    "condenser_split_k",
    "condenser_air_delta_k",
    "condenser_air_recirculation_k",
    "condenser_heat_rejection_w",
    "filter_drier_delta_k",
    "evaporator_td_k",
    "evaporator_approach_k",
    "evaporator_air_delta_k",
    "evaporator_air_capacity_w",
    "evaporator_refrigerant_delta_k",
    "suction_line_gain_k",
    "compressor_power_w",
    "cop_estimate",
    "energy_balance_pct",
]

SOURCE_FILES = "files"
SOURCE_MANUAL = "manual"
_TIME_FORMAT_HINT = "YYYY-MM-DD HH:MM (optional)"


class DiagnosticsInputs(QWidget):
    """Diagnostics inputs: the test's log files, or one set of manually entered readings."""

    def __init__(self) -> None:
        super().__init__()
        self.fields: dict[str, QLineEdit] = {}
        self._labels: dict[str, str] = {}

        self.source = QComboBox()
        self.source.addItem("Test files", SOURCE_FILES)
        self.source.setToolTip(
            "Test files: the test's power TXT and temperature CSV (F1–F12), plus an optional "
            "pressure log. Manual readings: one set of gauge readings typed in."
        )
        self.source.addItem("Manual readings", SOURCE_MANUAL)
        self.source.currentIndexChanged.connect(self._on_source_changed)

        self.refrigerant = QComboBox()
        self.refrigerant.setEditable(True)
        self.refrigerant.addItems(available_refrigerants())
        self.refrigerant.setToolTip(
            "Built-in: R290, R600A, R404A, R452A. Other names need REFPROP configured."
        )
        self.preset = QComboBox()
        self.preset.addItems(list(THRESHOLD_PRESETS))
        self.preset.setToolTip("Diagnostic threshold set (system type).")

        self.refprop_root = QLineEdit()
        self.refprop_root.setPlaceholderText("optional: REFPROP folder (else built-in tables)")
        self.schematic_svg = QLineEdit()
        self.schematic_svg.setPlaceholderText("built-in single-stage schematic")

        system_box = QGroupBox("System")
        system_form = QFormLayout(system_box)
        system_form.addRow("Refrigerant:", self.refrigerant)
        system_form.addRow("System type:", self.preset)
        system_form.addRow("REFPROP:", self._with_browse(self.refprop_root, self._pick_refprop))
        system_form.addRow("Schematic SVG:", self._with_browse(self.schematic_svg, self._pick_svg))

        source_box = QGroupBox("Source")
        source_form = QFormLayout(source_box)
        source_form.addRow("Diagnose from:", self.source)

        self.files_box = self._files_group()

        self.manual_box = QWidget()
        manual_layout = QVBoxLayout(self.manual_box)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        manual_layout.addWidget(self._group("Pressures (bar g)", _PRESSURES))
        manual_layout.addWidget(self._group("Refrigerant line temperatures (°C)", _LINE_TEMPS))
        manual_layout.addWidget(self._group("Air temperatures (°C)", _AIR_TEMPS))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.addWidget(source_box)
        layout.addWidget(system_box)
        layout.addWidget(self.files_box)
        layout.addWidget(self.manual_box)
        layout.addWidget(self._group("Airflow (m³/h)", _AIRFLOWS, bottom=0.0, top=1e6))
        layout.addStretch(1)
        self._on_source_changed()

    def _files_group(self) -> QGroupBox:
        box = QGroupBox("Test files")
        form = QFormLayout(box)
        self.power_file = QLineEdit()
        self.power_file.setPlaceholderText("required: power analyser TXT")
        self.temp_file = QLineEdit()
        self.temp_file.setPlaceholderText("required: temperature CSV with F1–F12")
        self.pressure_file = QLineEdit()
        self.pressure_file.setPlaceholderText("optional: pressure logger CSV (absolute)")
        self.pressure_offset = QLineEdit("0")
        validator = QDoubleValidator(-1e7, 1e7, 1, self)
        validator.setLocale(QLocale.c())
        self.pressure_offset.setValidator(validator)
        self.pressure_offset.setToolTip(
            "Seconds added to the pressure logger clock to line it up with the power analyser."
        )
        self.auto_sync = QCheckBox("Auto-sync from compressor starts")
        self.auto_sync.setChecked(True)
        self.auto_sync.setToolTip(
            "Match compressor starts in the pressure log (pressure difference) with starts in "
            "the power log and apply the remaining offset (needs at least 3 matches)."
        )
        self.window_start = QLineEdit()
        self.window_start.setPlaceholderText(_TIME_FORMAT_HINT)
        self.window_end = QLineEdit()
        self.window_end.setPlaceholderText(_TIME_FORMAT_HINT)
        self.nominal_voltage = QLineEdit("230")
        v_validator = QDoubleValidator(1, 1000, 1, self)
        v_validator.setLocale(QLocale.c())
        self.nominal_voltage.setValidator(v_validator)
        self.nominal_voltage.setToolTip("Supply voltage band is nominal ±2 %.")
        self.tz = QLineEdit("Europe/London")

        form.addRow("Power TXT *:", self._with_browse(self.power_file, self._pick_power))
        form.addRow("Temperature CSV *:", self._with_browse(self.temp_file, self._pick_temp))
        form.addRow("Pressure log:", self._with_browse(self.pressure_file, self._pick_pressure))
        form.addRow("Pressure offset (s):", self.pressure_offset)
        form.addRow("", self.auto_sync)
        form.addRow("Window start:", self.window_start)
        form.addRow("Window end:", self.window_end)
        form.addRow("Nominal voltage (V):", self.nominal_voltage)
        form.addRow("Timezone:", self.tz)
        return box

    def mode(self) -> str:
        return self.source.currentData()

    def _state_widgets(self) -> dict[str, QWidget]:
        named = {
            "source": self.source,
            "refrigerant": self.refrigerant,
            "preset": self.preset,
            "refprop_root": self.refprop_root,
            "schematic_svg": self.schematic_svg,
            "power_file": self.power_file,
            "temp_file": self.temp_file,
            "pressure_file": self.pressure_file,
            "pressure_offset_s": self.pressure_offset,
            "auto_sync": self.auto_sync,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "nominal_voltage": self.nominal_voltage,
            "tz": self.tz,
        }
        return {**named, **{f"field.{k}": w for k, w in self.fields.items()}}

    def state(self) -> dict:
        from ade_insight.gui.project import capture

        return capture(self._state_widgets())

    def set_state(self, state: dict) -> list[str]:
        """Restore from a project ({'reset': True} clears the file inputs)."""
        from ade_insight.gui.project import restore

        if state.get("reset"):
            for w in (self.power_file, self.temp_file, self.pressure_file):
                w.clear()
            self.pressure_offset.setText("0")
            for w in (self.window_start, self.window_end):
                w.clear()
            return []
        skipped = restore(self._state_widgets(), state)
        return [f"diagnostics input '{k}'" for k in skipped]

    def _on_source_changed(self) -> None:
        files = self.mode() == SOURCE_FILES
        self.files_box.setVisible(files)
        self.manual_box.setVisible(not files)

    def set_test(
        self,
        *,
        power: str,
        temp: str,
        start: pd.Timestamp | None = None,
        end: pd.Timestamp | None = None,
        tz: str | None = None,
    ) -> None:
        """Prefill from a BS EN 22041 run (same files, chosen window)."""
        self.source.setCurrentIndex(self.source.findData(SOURCE_FILES))
        self.power_file.setText(power)
        self.temp_file.setText(temp)
        self.window_start.setText(start.strftime("%Y-%m-%d %H:%M") if start is not None else "")
        self.window_end.setText(end.strftime("%Y-%m-%d %H:%M") if end is not None else "")
        if tz:
            self.tz.setText(tz)

    def _pick_file(self, edit: QLineEdit, title: str, pattern: str) -> None:
        f, _ = QFileDialog.getOpenFileName(self, title, "", pattern)
        if f:
            edit.setText(f)

    def _pick_power(self) -> None:
        self._pick_file(self.power_file, "Select power TXT", "Text (*.txt);;All files (*)")

    def _pick_temp(self) -> None:
        self._pick_file(self.temp_file, "Select temperature CSV", "CSV (*.csv);;All files (*)")

    def _pick_pressure(self) -> None:
        self._pick_file(self.pressure_file, "Select pressure log", "CSV (*.csv);;All files (*)")

    def _time(self, edit: QLineEdit, label: str) -> pd.Timestamp | None:
        text = edit.text().strip()
        if not text:
            return None
        try:
            t = pd.Timestamp(text)
        except ValueError as e:
            raise ValueError(f"{label}: '{text}' is not a date/time (YYYY-MM-DD HH:MM).") from e
        return t.tz_localize(self.tz.text().strip() or "Europe/London") if t.tz is None else t

    def _existing(self, edit: QLineEdit, label: str, *, required: bool) -> Path | None:
        text = edit.text().strip()
        if not text:
            if required:
                raise ValueError(f"{label} is required.")
            return None
        path = Path(text)
        if not path.is_file():
            raise ValueError(f"{label} not found: {path}")
        return path

    def file_inputs(self) -> dict:
        """Keyword arguments for run_system_diagnostic (without thermo/out_dir/thresholds)."""
        start = self._time(self.window_start, "Window start")
        end = self._time(self.window_end, "Window end")
        if start is not None and end is not None and end <= start:
            raise ValueError("Window end must be after window start.")
        pressure = self._existing(self.pressure_file, "Pressure log", required=False)
        refrigerant = self.refrigerant.currentText().strip()
        if pressure is not None and not refrigerant:
            raise ValueError("Refrigerant is required with a pressure log.")
        return {
            "power_path": self._existing(self.power_file, "Power TXT", required=True),
            "temp_path": self._existing(self.temp_file, "Temperature CSV", required=True),
            "pressure_path": pressure,
            "refrigerant": refrigerant or None,
            "evaporator_airflow_m3h": self._value("evaporator_airflow_m3h", False),
            "condenser_airflow_m3h": self._value("condenser_airflow_m3h", False),
            "start": start,
            "end": end,
            "pressure_offset_s": float(self.pressure_offset.text() or 0),
            "auto_sync_pressure": self.auto_sync.isChecked(),
            "tz": self.tz.text().strip() or "Europe/London",
            "electrical_thresholds": ElectricalThresholds(
                nominal_voltage_v=float(self.nominal_voltage.text() or 230)
            ),
        }

    def _with_browse(self, edit: QLineEdit, handler: Callable[[], None]) -> QHBoxLayout:
        row = QHBoxLayout()
        btn = QPushButton("…")
        btn.setToolTip("Browse…")
        btn.setFixedWidth(36)
        btn.clicked.connect(handler)
        row.addWidget(edit, 1)
        row.addWidget(btn)
        return row

    def _group(
        self,
        title: str,
        spec: list[tuple[str, str, bool, str]],
        *,
        bottom: float = -200.0,
        top: float = 500.0,
    ) -> QGroupBox:
        box = QGroupBox(title)
        form = QFormLayout(box)
        validator = QDoubleValidator(bottom, top, 3, self)
        validator.setLocale(QLocale.c())  # always accept "." as the decimal separator
        for key, label, required, tip in spec:
            edit = QLineEdit()
            edit.setValidator(validator)
            edit.setPlaceholderText("required" if required else "optional")
            edit.setToolTip(tip)
            lbl = QLabel(f"{label}{' *' if required else ''}:")
            lbl.setToolTip(tip)
            form.addRow(lbl, edit)
            self.fields[key] = edit
            self._labels[key] = label
        return box

    def _pick_refprop(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select REFPROP folder")
        if d:
            self.refprop_root.setText(d)

    def _pick_svg(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Select schematic SVG", "", "SVG (*.svg)")
        if f:
            self.schematic_svg.setText(f)

    def _value(self, key: str, required: bool) -> float | None:
        text = self.fields[key].text().strip()
        if not text:
            if required:
                raise ValueError(f"{self._labels[key]} is required.")
            return None
        try:
            return float(text)
        except ValueError as e:
            raise ValueError(f"{self._labels[key]}: '{text}' is not a number.") from e

    def sample(self) -> RefrigerationSample:
        refrigerant = self.refrigerant.currentText().strip()
        if not refrigerant:
            raise ValueError("Refrigerant is required.")
        values = {
            key: self._value(key, required)
            for key, _label, required, _tip in (*_PRESSURES, *_LINE_TEMPS, *_AIR_TEMPS, *_AIRFLOWS)
        }
        return RefrigerationSample(refrigerant=refrigerant, **values)

    def schematic_path(self) -> Path:
        text = self.schematic_svg.text().strip()
        return Path(text) if text else DEFAULT_SCHEMATIC_SVG


class DiagnosticsResults(QWidget):
    """Findings, then tabs: schematic + metrics, plots, compressor starts, details."""

    def __init__(self) -> None:
        super().__init__()
        self.source_label = QLabel("Choose a source, fill in the inputs and press Run.")
        self.source_label.setStyleSheet("color:#555;")
        self.source_label.setWordWrap(True)  # long output paths must not widen the window
        self.findings = QTextBrowser()
        self.findings.setOpenLinks(False)
        self.findings.setMinimumHeight(60)

        self.schematic = QSvgWidget()
        self.schematic.renderer().setAspectRatioMode(Qt.KeepAspectRatio)
        self.schematic.setMinimumHeight(220)

        self.metrics_table = self._table(["Metric", "Value", "Unit"])
        self.starts_table = self._table(
            [
                "Start",
                "On (min)",
                "Off before (min)",
                "First power (W)",
                "First current (A)",
                "Note",
            ]
        )
        self.defrost_table = self._table(
            [
                "Start",
                "Type",
                "Heater (min)",
                "Off / drip (min)",
                "Heater (Wh)",
                "Max evaporator (°C)",
                "Since previous (h)",
            ]
        )
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)

        splitter = QSplitter(Qt.Vertical)
        splitter.addWidget(self.schematic)
        splitter.addWidget(self.metrics_table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([600, 300])  # schematic gets most of the height by default

        self.tabs = QTabWidget()
        self.tabs.addTab(splitter, "Schematic && metrics")
        self.tabs.addTab(self.starts_table, "Compressor starts")
        self.tabs.addTab(self.defrost_table, "Defrosts")
        self.tabs.addTab(self.details, "Details")

        # Findings above the tabs in a draggable split; findings scroll when there are many.
        body = QSplitter(Qt.Vertical)
        body.setChildrenCollapsible(False)
        body.addWidget(self.findings)
        body.addWidget(self.tabs)
        body.setStretchFactor(1, 1)
        body.setSizes([150, 650])

        layout = QVBoxLayout(self)
        layout.addWidget(self.source_label)
        layout.addWidget(body, 1)

    @staticmethod
    def _table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(headers)):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        return table

    def add_tab(self, widget: QWidget, title: str, index: int = 1) -> None:
        self.tabs.insertTab(index, widget, title)

    def clear(self) -> None:
        self.findings.clear()
        self.metrics_table.setRowCount(0)
        self.starts_table.setRowCount(0)
        self.defrost_table.setRowCount(0)
        self.details.clear()
        self.schematic.load(b"")

    def _show_findings(self, findings: list[dict[str, str]]) -> None:
        self.findings.setHtml(findings_html(findings))

    def _show_metrics(self, metrics: dict[str, float | None]) -> None:
        info_all = {**METRIC_INFO, **SYSTEM_METRIC_INFO}
        order = {k: i for i, k in enumerate(_METRIC_ORDER)}
        rows = sorted(
            ((k, v) for k, v in metrics.items() if k in info_all),
            key=lambda kv: order.get(kv[0], len(order)),
        )
        self.metrics_table.setRowCount(len(rows))
        for i, (key, value) in enumerate(rows):
            info = info_all[key]
            cells = [info.label, format_metric(key, value), info.unit]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                tip = info.definition if value is not None else f"{info.definition} (input missing)"
                item.setToolTip(tip)
                if col == 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.metrics_table.setItem(i, col, item)

    def _show_schematic(self, path: Path | None) -> None:
        if path is not None:
            self.schematic.load(str(path))
            self.schematic.renderer().setAspectRatioMode(Qt.KeepAspectRatio)

    def show_output(self, out: DiagnosticRunOutput) -> None:
        self.clear()
        r = out.result
        self.source_label.setText(
            f"Manual readings   |   Thermo source: {r.thermo_source or 'unknown'}   |   "
            f"System type: {r.threshold_preset}   |   Saved: {out.summary_path.parent.parent.name}"
        )
        self._show_findings(r.findings)
        self._show_metrics(r.metrics)
        self._show_schematic(out.schematic_path)
        self.details.setPlainText("Manual readings: no time series, cycles or channel mapping.")

    def show_system_output(self, out: SystemRunOutput) -> None:
        self.clear()
        r = out.result
        parts = [f"Test files {r.window['start'][:16]} → {r.window['end'][:16]}"]
        if r.pressure is not None:
            parts.append(f"Thermo source: {r.thermo_source or 'unknown'}")
        cal = (r.probe_calibration or {}).get("applied") or []
        if cal:
            parts.append(f"Probe calibration: {len(cal)} probe(s), see Details")
        parts += [
            f"System type: {r.threshold_preset}",
            f"Saved: {out.summary_path.parent.parent.name}",
        ]
        self.source_label.setText("   |   ".join(parts))
        self._show_findings(r.findings)
        self._show_metrics(r.metrics)
        self._show_schematic(out.schematic_path)
        self._show_starts(r.start_events)
        self._show_defrosts(r.defrost_events)
        self.details.setPlainText(system_details_text(r))

    def _show_defrosts(self, events: pd.DataFrame | None) -> None:
        if events is None:
            return

        def num(v: object, fmt: str) -> str:
            return "—" if v is None or pd.isna(v) else format(v, fmt)

        self.defrost_table.setRowCount(len(events))
        for i, row in enumerate(events.itertuples(index=False)):
            kind = row.type if row.confidence == "confirmed" else f"{row.type} (probable)"
            cells = [
                f"{row.start:%Y-%m-%d %H:%M:%S}",
                kind,
                num(row.heater_minutes, ".1f") if row.type == "electric" else "—",
                num(row.off_minutes, ".1f"),
                num(row.heater_energy_Wh, ".1f") if row.type == "electric" else "—",
                num(row.max_evaporator_temp_c, ".1f"),
                num(row.hours_since_previous, ".2f"),
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col > 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.defrost_table.setItem(i, col, item)

    def _show_starts(self, events: pd.DataFrame | None) -> None:
        if events is None:
            return
        self.starts_table.setRowCount(len(events))
        for i, row in enumerate(events.itertuples(index=False)):
            cells = [
                f"{row.start_time:%Y-%m-%d %H:%M:%S}",
                f"{row.on_minutes:.1f}" if row.complete else f"{row.on_minutes:.1f} (log end)",
                "—" if pd.isna(row.off_minutes_before) else f"{row.off_minutes_before:.1f}",
                f"{row.first_power_W:.0f}",
                "—" if pd.isna(row.first_current_A) else f"{row.first_current_A:.2f}",
                "after defrost"
                if row.after_defrost
                else ("cut short by defrost" if row.ended_by_defrost else ""),
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if 0 < col < 5:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.starts_table.setItem(i, col, item)


def findings_html(findings: list[dict[str, str]]) -> str:
    """Findings as rich text: a coloured severity bar beside title and detail."""
    rows = []
    for f in findings:
        colour = STATUS_COLOURS.get(f["severity"], "#2f3b52")
        rows.append(
            f'<tr><td width="5" bgcolor="{colour}"></td><td style="padding:4px 8px;">'
            f"<b>{html.escape(f['severity'].upper())}: {html.escape(f['title'])}</b><br>"
            f"{html.escape(f['detail'])}</td></tr>"
        )
    return (
        '<table cellspacing="0" cellpadding="0" width="100%">'
        + ('<tr><td colspan="2" height="6"></td></tr>'.join(rows))
        + "</table>"
    )


def system_details_text(r) -> str:
    """Plain-text detail for a SystemDiagnosticResult: channels, readings, electrical, sync."""
    lines = format_calibration_lines(r.probe_calibration)
    if lines:
        lines.append("")
    lines.append("CHANNELS (temperature file)")
    lines += [f"  {name}: {', '.join(cols)}" for name, cols in r.channels.items()] or ["  none"]
    lines += ["", "STEADY-RUNNING READINGS (°C, first 2 min after each start excluded)"]
    for key, value in r.readings.items():
        spread = r.reading_spread_k.get(key)
        extra = f"  (probe spread {spread:.1f} K)" if spread is not None else ""
        lines.append(f"  {key}: {'—' if value is None else f'{value:.1f}'}{extra}")
    e = r.electrical
    lines += ["", "ELECTRICAL"]
    for key in (
        "duration_hours",
        "starts",
        "starts_per_hour",
        "runtime_percent",
        "mean_on_minutes",
        "mean_off_minutes",
        "steady_power_W",
        "steady_current_A",
        "steady_voltage_V",
        "steady_power_factor",
        "off_power_W",
        "max_start_current_A",
    ):
        v = e.get(key)
        lines.append(
            f"  {key}: {'—' if v is None else (f'{v:.3g}' if isinstance(v, float) else v)}"
        )
    d = e.get("defrost") or {}
    if d:
        lines += ["", "DEFROST (heater samples are not compressor running; recovery runs excluded)"]
        for key, v in d.items():
            lines.append(
                f"  {key}: {'—' if v is None else (f'{v:.3g}' if isinstance(v, float) else v)}"
            )
    for key in ("voltage", "frequency"):
        band = e.get(key) or {}
        if band.get("samples"):
            lines.append(
                f"  {key}: mean {band['mean']:.2f}, range {band['min']:.2f}–{band['max']:.2f}, "
                f"limits {band['low']:.2f}–{band['high']:.2f}, outside {band['outside_pct']:.2f} %"
                + (
                    f" ({band['transients_removed']} isolated transient(s) removed)"
                    if band.get("transients_removed")
                    else ""
                )
            )
    if r.pressure is not None:
        sync = r.pressure.get("time_sync", {})
        lines += ["", "PRESSURE LOG"]
        lines.append(
            f"  clock offset applied: {sync.get('total_offset_s', 0):+.0f} s "
            f"(manual {sync.get('manual_offset_s', 0):+.0f} s, auto "
            f"{sync.get('auto_offset_applied_s', 0):+.0f} s); matched "
            f"{sync.get('matched_starts', 0)}/{sync.get('pressure_starts', 0)} starts"
        )
        offset = r.pressure.get("transducer_offset", {})
        if offset.get("offset_bar") is not None:
            lines.append(
                f"  transducer zero check: suction − high side {offset['offset_bar']:+.3f} bar"
            )
    if r.warnings:
        lines += ["", "WARNINGS"] + [f"  {w}" for w in r.warnings]
    return "\n".join(lines)


class DiagnosticsPanel:
    """Owns the diagnostics input form and results view; MainWindow places the two widgets."""

    def __init__(
        self,
        log: Callable[[str], None] | None = None,
        on_plots: Callable[[list[tuple[str, Path]]], None] | None = None,
    ) -> None:
        self.inputs = DiagnosticsInputs()
        self.results = DiagnosticsResults()
        self._log = log or (lambda _s: None)
        self._on_plots = on_plots or (lambda _p: None)

    def prepare_job(
        self, out_root: Path, *, calibration: CalibrationSet | None = None
    ) -> Callable[[Callable[[float | None, str], None]], Any]:
        """Read and validate the inputs on the UI thread (raises ValueError), and return a
        job that runs the analysis without touching widgets."""
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = out_root / stamp / "diagnostics"
        schematic = self.inputs.schematic_path()
        if not schematic.is_file():
            raise ValueError(f"Schematic SVG not found: {schematic}")
        thresholds = THRESHOLD_PRESETS[self.inputs.preset.currentText()]
        refprop = self.inputs.refprop_root.text().strip() or None

        if self.inputs.mode() == SOURCE_FILES:
            kwargs = self.inputs.file_inputs()
            self._log(f"Diagnosing test files: {kwargs['power_path'].name}, ...")

            def job(report: Callable[[float | None, str], None]) -> Any:
                report(None, "Loading logs and analysing")
                thermo = get_thermo_provider(refprop) if kwargs["pressure_path"] else None
                return run_system_diagnostic(
                    **kwargs,
                    thermo=thermo,
                    thresholds=thresholds,
                    out_dir=out_dir,
                    schematic_svg=schematic,
                    probe_calibration=calibration,
                )

            return job

        sample = self.inputs.sample()

        def manual_job(report: Callable[[float | None, str], None]) -> Any:
            report(None, "Analysing readings")
            return run_refrigeration_diagnostic(
                sample,
                get_thermo_provider(refprop),
                out_dir=out_dir,
                thresholds=thresholds,
                schematic_svg=schematic,
            )

        return manual_job

    def show_result(self, out: Any) -> Path:
        """Display a finished diagnostic (UI thread). Returns the output folder."""
        if isinstance(out, SystemRunOutput):
            self.results.show_system_output(out)
            self._on_plots(list(out.plots.items()))
            for w in out.result.warnings:
                self._log(f"Diagnostics warning: {w}")
        else:
            self.results.show_output(out)
            self._on_plots([])
        self._log(f"Diagnostics written to {out.summary_path.parent}")
        return out.summary_path.parent

    def run(
        self,
        out_root: Path,
        parent: QWidget | None = None,
        *,
        calibration: CalibrationSet | None = None,
    ) -> Path | None:
        """Synchronous validate, analyse and display. Returns the output folder, or None."""
        try:
            out = self.prepare_job(out_root, calibration=calibration)(lambda *_: None)
        except (ValueError, OSError, RuntimeError, KeyError) as e:
            self._log(f"Diagnostics ERROR: {e}")
            QMessageBox.critical(parent, "Diagnostics", str(e))
            return None
        return self.show_result(out)

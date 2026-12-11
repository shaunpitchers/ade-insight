from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ade_insight.diagnostics.refrigeration import (
    METRIC_INFO,
    THRESHOLD_PRESETS,
    RefrigerationSample,
)
from ade_insight.diagnostics.run import DiagnosticRunOutput, run_refrigeration_diagnostic
from ade_insight.diagnostics.schematic import DEFAULT_SCHEMATIC_SVG, STATUS_COLOURS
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
    ("liquid_pressure_bar_g", "Liquid pressure", True, "Gauge pressure in the liquid line."),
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
    if key.endswith("_bar_abs"):
        return f"{value:.2f}"
    return f"{value:.1f}"


class DiagnosticsInputs(QWidget):
    """Form for one set of refrigeration readings."""

    def __init__(self) -> None:
        super().__init__()
        self.fields: dict[str, QLineEdit] = {}
        self._labels: dict[str, str] = {}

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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.addWidget(system_box)
        layout.addWidget(self._group("Pressures (bar g)", _PRESSURES))
        layout.addWidget(self._group("Refrigerant line temperatures (°C)", _LINE_TEMPS))
        layout.addWidget(self._group("Air temperatures (°C)", _AIR_TEMPS))
        layout.addWidget(self._group("Airflow (m³/h)", _AIRFLOWS, bottom=0.0, top=1e6))
        layout.addStretch(1)

    def _with_browse(self, edit: QLineEdit, handler: Callable[[], None]) -> QHBoxLayout:
        row = QHBoxLayout()
        btn = QPushButton("Browse…")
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
    """Findings, annotated schematic and metrics table."""

    def __init__(self) -> None:
        super().__init__()
        self.source_label = QLabel("Enter readings and press Run.")
        self.source_label.setStyleSheet("color:#555;")
        self.source_label.setWordWrap(True)  # long output paths must not widen the window
        self.findings_box = QVBoxLayout()
        self.findings_box.setSpacing(6)

        self.schematic = QSvgWidget()
        self.schematic.renderer().setAspectRatioMode(Qt.KeepAspectRatio)
        self.schematic.setMinimumHeight(220)

        self.metrics_table = QTableWidget(0, 3)
        self.metrics_table.setHorizontalHeaderLabels(["Metric", "Value", "Unit"])
        self.metrics_table.verticalHeader().setVisible(False)
        self.metrics_table.setAlternatingRowColors(True)
        self.metrics_table.setEditTriggers(QTableWidget.NoEditTriggers)
        header = self.metrics_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)

        splitter = QSplitter(Qt.Vertical)
        splitter.addWidget(self.schematic)
        splitter.addWidget(self.metrics_table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([600, 300])  # schematic gets most of the height by default

        layout = QVBoxLayout(self)
        layout.addWidget(self.source_label)
        layout.addLayout(self.findings_box)
        layout.addWidget(splitter, 1)

    def clear(self) -> None:
        while self.findings_box.count():
            item = self.findings_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.metrics_table.setRowCount(0)
        self.schematic.load(b"")

    def show_output(self, out: DiagnosticRunOutput) -> None:
        self.clear()
        r = out.result
        self.source_label.setText(
            f"Thermo source: {r.thermo_source or 'unknown'}   |   "
            f"System type: {r.threshold_preset}   |   Saved: {out.summary_path.parent.parent.name}"
        )
        for f in r.findings:
            colour = STATUS_COLOURS.get(f["severity"], "#2f3b52")
            card = QLabel(f"<b>{f['severity'].upper()}: {f['title']}</b><br>{f['detail']}")
            card.setWordWrap(True)
            card.setTextFormat(Qt.RichText)
            card.setStyleSheet(
                f"background:#ffffff; border:1px solid #e4e6ef; border-left:5px solid {colour};"
                "border-radius:6px; padding:6px 8px;"
            )
            self.findings_box.addWidget(card)

        rows = [(k, v) for k, v in r.metrics.items() if k in METRIC_INFO]
        self.metrics_table.setRowCount(len(rows))
        for i, (key, value) in enumerate(rows):
            info = METRIC_INFO[key]
            cells = [info.label, format_metric(key, value), info.unit]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                tip = info.definition if value is not None else f"{info.definition} (input missing)"
                item.setToolTip(tip)
                if col == 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.metrics_table.setItem(i, col, item)

        if out.schematic_path is not None:
            self.schematic.load(str(out.schematic_path))
            self.schematic.renderer().setAspectRatioMode(Qt.KeepAspectRatio)


class DiagnosticsPanel:
    """Owns the diagnostics input form and results view; MainWindow places the two widgets."""

    def __init__(self, log: Callable[[str], None] | None = None) -> None:
        self.inputs = DiagnosticsInputs()
        self.results = DiagnosticsResults()
        self._log = log or (lambda _s: None)

    def run(self, out_root: Path, parent: QWidget | None = None) -> Path | None:
        """Validate, analyse and display. Returns the output folder, or None on error."""
        try:
            sample = self.inputs.sample()
            schematic = self.inputs.schematic_path()
            if not schematic.is_file():
                raise ValueError(f"Schematic SVG not found: {schematic}")
            thermo = get_thermo_provider(self.inputs.refprop_root.text().strip() or None)
            thresholds = THRESHOLD_PRESETS[self.inputs.preset.currentText()]
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            out = run_refrigeration_diagnostic(
                sample,
                thermo,
                out_dir=out_root / stamp / "diagnostics",
                thresholds=thresholds,
                schematic_svg=schematic,
            )
        except (ValueError, OSError, RuntimeError) as e:
            self._log(f"Diagnostics ERROR: {e}")
            QMessageBox.critical(parent, "Diagnostics", str(e))
            return None

        self.results.show_output(out)
        self._log(f"Diagnostics written to {out.summary_path.parent}")
        return out.summary_path.parent

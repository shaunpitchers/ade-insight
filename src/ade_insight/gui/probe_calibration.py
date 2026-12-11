from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ade_insight.core.probe_calibration import (
    DEFAULT_TOLERANCE_K,
    CalibrationSet,
    ProbeCalibration,
    load_calibration_csv,
    manual_offset,
)


class ManualOffsetsDialog(QDialog):
    """Table of manual per-probe offsets; each must lie within the probe's tolerance."""

    HEADERS = ("Probe", "Offset (K)", "Tolerance ± (K)", "Reason")

    def __init__(
        self, offsets: list[ProbeCalibration], probes: list[str], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Manual probe offsets")
        self.resize(620, 360)
        self._probes = probes
        self.result_offsets: list[ProbeCalibration] = list(offsets)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for cal in offsets:
            self._add_row(cal.probe, cal.points[0][1], cal.tolerance_k, cal.note or "")

        add = QPushButton("Add probe")
        add.clicked.connect(lambda: self._add_row("", 0.0, DEFAULT_TOLERANCE_K, ""))
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self._remove_selected)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        hint = QLabel(
            "Corrected = reading + offset. An offset larger than the probe's tolerance is "
            "rejected. A manual offset replaces any certificate correction for that probe."
        )
        hint.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table, 1)
        layout.addLayout(row)
        layout.addWidget(buttons)

    def _add_row(self, probe: str, offset: float, tolerance: float | None, note: str) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        combo = QComboBox()
        combo.setEditable(True)
        combo.addItems(self._probes)
        combo.setCurrentText(probe)
        self.table.setCellWidget(r, 0, combo)
        self.table.setItem(r, 1, QTableWidgetItem(f"{offset:+.2f}"))
        tol = DEFAULT_TOLERANCE_K if tolerance is None else tolerance
        self.table.setItem(r, 2, QTableWidgetItem(f"{tol:g}"))
        self.table.setItem(r, 3, QTableWidgetItem(note))

    def _remove_selected(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)

    def offsets(self) -> list[ProbeCalibration]:
        """Validated offsets from the table. Raises ValueError on a bad row."""
        out: list[ProbeCalibration] = []
        seen: set[str] = set()
        for r in range(self.table.rowCount()):
            probe = self.table.cellWidget(r, 0).currentText().strip()
            if not probe:
                raise ValueError(f"Row {r + 1}: choose a probe.")
            if probe in seen:
                raise ValueError(f"Probe {probe} is listed twice.")
            seen.add(probe)
            try:
                offset = float(self.table.item(r, 1).text())
                tol = float(self.table.item(r, 2).text())
            except (AttributeError, ValueError) as e:
                raise ValueError(f"Row {r + 1}: offset and tolerance must be numbers.") from e
            note = self.table.item(r, 3).text().strip() if self.table.item(r, 3) else ""
            out.append(manual_offset(probe, offset, tolerance_k=tol, note=note))
        return out

    def _accept(self) -> None:
        try:
            self.result_offsets = self.offsets()
        except ValueError as e:
            QMessageBox.warning(self, "Manual probe offsets", str(e))
            return
        self.accept()


class ProbeCalibrationBox(QGroupBox):
    """Calibration file + manual offsets, shared by every analysis mode."""

    def __init__(self, probe_columns: Callable[[], list[str]]) -> None:
        super().__init__("Probe calibration")
        self._probe_columns = probe_columns
        self.manual: list[ProbeCalibration] = []

        self.file = QLineEdit()
        self.file.setPlaceholderText("optional: calibration CSV (probe, reading, reference)")
        browse = QPushButton("…")
        browse.setFixedWidth(36)
        browse.setToolTip("Browse…")
        browse.clicked.connect(self._pick)
        self.manual_label = QLabel()
        edit = QPushButton("Manual offsets…")
        edit.clicked.connect(self._edit_manual)

        file_row = QHBoxLayout()
        file_row.addWidget(self.file, 1)
        file_row.addWidget(browse)
        manual_row = QHBoxLayout()
        manual_row.addWidget(self.manual_label, 1)
        manual_row.addWidget(edit)
        form = QFormLayout(self)
        form.addRow("Certificate data:", file_row)
        form.addRow("Manual:", manual_row)
        self._refresh()

    def _refresh(self) -> None:
        if not self.manual:
            self.manual_label.setText("none")
        else:
            self.manual_label.setText(
                ", ".join(f"{c.probe} {c.points[0][1]:+.2f} K" for c in self.manual)
            )

    def _pick(self) -> None:
        f, _ = QFileDialog.getOpenFileName(
            self, "Select probe calibration CSV", "", "CSV (*.csv);;All files (*)"
        )
        if f:
            self.file.setText(f)

    def _edit_manual(self) -> None:
        dialog = ManualOffsetsDialog(self.manual, self._probe_columns(), self)
        if dialog.exec():
            self.manual = dialog.result_offsets
            self._refresh()

    def calibration(self) -> CalibrationSet | None:
        """The combined calibration, or None. Raises ValueError on an unreadable file."""
        text = self.file.text().strip()
        base = CalibrationSet()
        if text:
            path = Path(text)
            if not path.is_file():
                raise ValueError(f"Probe calibration file not found: {path}")
            base = load_calibration_csv(path)
        combined = base.with_manual(self.manual)
        return combined or None

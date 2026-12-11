from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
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

from ade_insight.core.calibration_workbook import (
    ChamberCalibration,
    load_calibration_workbook,
    workbook_chambers,
)
from ade_insight.core.probe_calibration import (
    DEFAULT_TOLERANCE_K,
    CalibrationSet,
    ProbeCalibration,
    load_calibration_csv,
    load_probe_map,
    manual_offset,
    save_probe_map,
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


class ProbeMapDialog(QDialog):
    """Assign probe IDs (Te001…) from the chamber calibration to temperature-file columns."""

    HEADERS = ("Column", "Probe ID", "Calibration")

    def __init__(
        self,
        mapping: dict[str, str],
        columns: list[str],
        chamber: ChamberCalibration | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Probe IDs")
        self.resize(640, 520)
        self._chamber = chamber
        self.result_map: dict[str, str] = dict(mapping)
        ids = sorted(chamber.probes) if chamber else []
        self._ids = ids

        cols = list(columns) + [c for c in mapping if c not in columns]
        self.table = QTableWidget(len(cols), len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        for r, col in enumerate(cols):
            item = QTableWidgetItem(col)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 0, item)
            combo = QComboBox()
            combo.setEditable(True)
            combo.addItems(["", *ids])
            combo.setCurrentText(mapping.get(col, ""))
            combo.currentTextChanged.connect(lambda _t, row=r: self._update_status(row))
            self.table.setCellWidget(r, 1, combo)
            self._update_status(r)

        hint = QLabel(
            "Logged data is already corrected by the logger. Probe IDs are used to check each "
            "probe against its annual calibration (limits and warnings). Save the map to reuse "
            "it for the same chamber set-up."
        )
        hint.setWordWrap(True)
        load = QPushButton("Load map…")
        load.clicked.connect(self._load)
        save = QPushButton("Save map…")
        save.clicked.connect(self._save)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: [self._combo(r).setCurrentText("") for r in range(len(cols))])
        for b in (load, save, clear):
            b.setObjectName("secondary")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        for b in (load, save, clear):
            row.addWidget(b)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table, 1)
        layout.addLayout(row)
        layout.addWidget(buttons)

    def _combo(self, row: int) -> QComboBox:
        return self.table.cellWidget(row, 1)

    def _update_status(self, row: int) -> None:
        pid = self._combo(row).currentText().strip() if self._combo(row) else ""
        text = ""
        if pid and self._chamber is not None:
            rec = self._chamber.probes.get(pid)
            if rec is None:
                text = "not in this chamber's calibration"
            elif rec.fault:
                text = f"FAULTY ({rec.fault})"
            else:
                err = "" if rec.error_after_k is None else f", max error {rec.error_after_k:.2f} K"
                text = f"{rec.status or 'no status'}{err}"
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(row, 2, item)

    def mapping(self) -> dict[str, str]:
        out: dict[str, str] = {}
        used: dict[str, str] = {}
        for r in range(self.table.rowCount()):
            col = self.table.item(r, 0).text()
            pid = self._combo(r).currentText().strip()
            if not pid:
                continue
            if pid in used:
                raise ValueError(f"Probe ID {pid} is assigned to both {used[pid]} and {col}.")
            used[pid] = col
            out[col] = pid
        return out

    def _load(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Load probe map", "", "CSV (*.csv)")
        if not f:
            return
        try:
            mapping = load_probe_map(f)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Probe IDs", str(e))
            return
        for r in range(self.table.rowCount()):
            self._combo(r).setCurrentText(mapping.get(self.table.item(r, 0).text(), ""))

    def _save(self) -> None:
        try:
            mapping = self.mapping()
        except ValueError as e:
            QMessageBox.warning(self, "Probe IDs", str(e))
            return
        f, _ = QFileDialog.getSaveFileName(self, "Save probe map", "probe_map.csv", "CSV (*.csv)")
        if f:
            save_probe_map(f, mapping)

    def _accept(self) -> None:
        try:
            self.result_map = self.mapping()
        except ValueError as e:
            QMessageBox.warning(self, "Probe IDs", str(e))
            return
        self.accept()


class ProbeCalibrationBox(QGroupBox):
    """Annual chamber calibration + probe IDs, manual offsets and an optional correction CSV,
    shared by every analysis mode that reads temperatures."""

    changed = Signal()

    def __init__(self, probe_columns: Callable[[], list[str]]) -> None:
        super().__init__("Probe calibration")
        self._probe_columns = probe_columns
        self.manual: list[ProbeCalibration] = []
        self.probe_map: dict[str, str] = {}
        self._chamber_cache: dict[tuple[str, str], ChamberCalibration] = {}

        self.workbook = QLineEdit()
        self.workbook.setPlaceholderText("annual calibration workbook (.xlsx)")
        self.workbook.editingFinished.connect(self._load_chambers)
        self.chamber = QComboBox()
        self.chamber.setToolTip("Test chamber the test ran in: selects the workbook sheet.")
        self.chamber.setMinimumWidth(70)
        self.map_button = QPushButton("Probe IDs…")
        self.map_button.clicked.connect(self._edit_map)

        self.file = QLineEdit()
        self.file.setPlaceholderText("optional: CSV for data not corrected in the logger")
        self.manual_label = QLabel()
        edit = QPushButton("Manual offsets…")
        edit.clicked.connect(self._edit_manual)

        form = QFormLayout(self)
        form.addRow("Workbook:", self._file_row(self.workbook, self._pick_workbook))
        chamber_row = QHBoxLayout()
        chamber_row.addWidget(self.chamber)
        chamber_row.addWidget(self.map_button, 1)
        form.addRow("Chamber:", chamber_row)
        manual_row = QHBoxLayout()
        manual_row.addWidget(self.manual_label, 1)
        manual_row.addWidget(edit)
        form.addRow("Manual:", manual_row)
        form.addRow("Correction:", self._file_row(self.file, self._pick))
        self._refresh()

    @staticmethod
    def _file_row(edit: QLineEdit, pick: Callable[[], None]) -> QHBoxLayout:
        browse = QPushButton("…")
        browse.setFixedWidth(36)
        browse.setToolTip("Browse…")
        browse.clicked.connect(pick)
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(browse)
        return row

    def _refresh(self) -> None:
        if not self.manual:
            self.manual_label.setText("none")
        else:
            self.manual_label.setText(
                ", ".join(f"{c.probe} {c.points[0][1]:+.2f} K" for c in self.manual)
            )
        n = len(self.probe_map)
        self.map_button.setText(f"Probe IDs… ({n} assigned)" if n else "Probe IDs…")
        self.changed.emit()

    def state(self) -> dict:
        return {
            "workbook": self.workbook.text().strip(),
            "chamber": self.chamber.currentText(),
            "probe_map": dict(self.probe_map),
            "manual_offsets": [
                {
                    "probe": c.probe,
                    "offset_k": c.points[0][1],
                    "tolerance_k": c.tolerance_k,
                    "note": c.note or "",
                }
                for c in self.manual
            ],
            "correction_csv": self.file.text().strip(),
        }

    def set_state(self, state: dict) -> list[str]:
        """Restore from a project; returns notes on anything that could not be applied."""
        notes: list[str] = []
        self.workbook.setText(state.get("workbook", ""))
        self._load_chambers()
        chamber = str(state.get("chamber") or "")
        if chamber:
            if self.chamber.findText(chamber) >= 0:
                self.chamber.setCurrentText(chamber)
            else:
                notes.append(f"chamber {chamber} not found in the calibration workbook")
        self.probe_map = {str(k): str(v) for k, v in (state.get("probe_map") or {}).items()}
        self.manual = []
        for m in state.get("manual_offsets") or []:
            try:
                self.manual.append(
                    manual_offset(
                        m["probe"],
                        float(m["offset_k"]),
                        tolerance_k=float(m.get("tolerance_k") or DEFAULT_TOLERANCE_K),
                        note=m.get("note", ""),
                    )
                )
            except (KeyError, TypeError, ValueError) as e:
                notes.append(f"manual offset not applied: {e}")
        self.file.setText(state.get("correction_csv", ""))
        self._refresh()
        return notes

    def _pick(self) -> None:
        f, _ = QFileDialog.getOpenFileName(
            self, "Select probe correction CSV", "", "CSV (*.csv);;All files (*)"
        )
        if f:
            self.file.setText(f)

    def _pick_workbook(self) -> None:
        f, _ = QFileDialog.getOpenFileName(
            self, "Select calibration workbook", "", "Excel (*.xlsx);;All files (*)"
        )
        if f:
            self.workbook.setText(f)
            self._load_chambers()
            self._refresh()

    def _load_chambers(self) -> None:
        current = self.chamber.currentText()
        self.chamber.clear()
        path = self.workbook.text().strip()
        if not path or not Path(path).is_file():
            return
        try:
            ids = workbook_chambers(path)
        except (OSError, ValueError, KeyError) as e:
            QMessageBox.warning(self, "Calibration workbook", f"Cannot read {path}:\n{e}")
            return
        self.chamber.addItems(ids)
        if current in ids:
            self.chamber.setCurrentText(current)

    def chamber_calibration(self) -> ChamberCalibration | None:
        """The selected chamber's calibration. Raises ValueError if it cannot be read."""
        path = self.workbook.text().strip()
        if not path:
            return None
        if not Path(path).is_file():
            raise ValueError(f"Calibration workbook not found: {path}")
        chamber = self.chamber.currentText().strip()
        if not chamber:
            raise ValueError("Select the chamber the test ran in (calibration workbook sheet).")
        key = (str(Path(path).resolve()), chamber)
        if key not in self._chamber_cache:
            self._chamber_cache[key] = load_calibration_workbook(path, chamber)
        return self._chamber_cache[key]

    def _edit_map(self) -> None:
        try:
            chamber = self.chamber_calibration()
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Probe IDs", str(e))
            return
        columns = self._probe_columns()
        if not columns and not self.probe_map:
            QMessageBox.information(self, "Probe IDs", "Select the temperature file first.")
            return
        dialog = ProbeMapDialog(self.probe_map, columns, chamber, self)
        if dialog.exec():
            self.probe_map = dialog.result_map
            self._refresh()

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
                raise ValueError(f"Probe correction file not found: {path}")
            base = load_calibration_csv(path)
        base.chamber = self.chamber_calibration()
        base.probe_map = dict(self.probe_map)
        combined = base.with_manual(self.manual)
        return combined or None

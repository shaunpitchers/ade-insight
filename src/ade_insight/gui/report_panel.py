from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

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
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ade_insight.core.products import PRODUCTS
from ade_insight.gui.project import remember, remembered
from ade_insight.report.results import load_test_results
from ade_insight.report.spec import (
    ROOM_ROWS,
    SETTINGS_ROWS,
    CabinetDetails,
    ReportSpec,
    ReportTest,
    next_revision,
)

REMEMBERED_PEOPLE = ("prepared_by", "checked_by")


def open_path(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def _ro(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


class TestSettingsDialog(QDialog):
    """Cabinet settings (as delivered / for the test), classification overrides and the
    optional test-room preparation for one test of the report."""

    def __init__(self, test: ReportTest, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Test details — {title}")
        self.resize(640, 640)
        self.test = test

        self.settings = QTableWidget(len(SETTINGS_ROWS), 3)
        self.settings.setHorizontalHeaderLabels(["Setting", "As delivered", "For the test"])
        self.settings.verticalHeader().setVisible(False)
        self.settings.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for r, (key, label, unit) in enumerate(SETTINGS_ROWS):
            self.settings.setItem(r, 0, _ro(f"{label} ({unit})"))
            self.settings.setItem(r, 1, QTableWidgetItem(test.settings_original.get(key, "")))
            self.settings.setItem(r, 2, QTableWidgetItem(test.settings_test.get(key, "")))
        self.settings.setFixedHeight(32 + 30 * len(SETTINGS_ROWS))
        self.note = QLineEdit(test.test_settings_note)
        self.note.setPlaceholderText("optional, e.g. ASHRAE 72:2018")
        self.climate = QLineEdit(test.climate_class)
        self.climate.setPlaceholderText("from the run (e.g. CC4)")
        self.food = QLineEdit(test.food_class)
        self.food.setPlaceholderText("from the run (e.g. L1)")

        self.room_box = QGroupBox("Test room preparation (include in the report)")
        self.room_box.setCheckable(True)
        self.room_box.setChecked(bool(test.room))
        room_form = QFormLayout(self.room_box)
        self.room: dict[str, QLineEdit] = {}
        for key, label, unit, _kind in ROOM_ROWS:
            edit = QLineEdit(str(test.room.get(key, "")))
            self.room[key] = edit
            room_form.addRow(f"{label} ({unit.strip() or '–'}):", edit)

        settings_box = QGroupBox("Cabinet settings")
        sl = QVBoxLayout(settings_box)
        hint = QLabel("Leave 'For the test' blank when it matches 'As delivered'.")
        hint.setObjectName("hint")
        sl.addWidget(self.settings)
        sl.addWidget(hint)
        form = QFormLayout()
        form.addRow("Test settings note:", self.note)
        form.addRow("Climate class override:", self.climate)
        form.addRow("Food class override:", self.food)
        sl.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(settings_box)
        layout.addWidget(self.room_box)
        layout.addWidget(buttons)

    def result_test(self) -> ReportTest:
        def col(c: int) -> dict[str, str]:
            out = {}
            for r, (key, _label, _unit) in enumerate(SETTINGS_ROWS):
                item = self.settings.item(r, c)
                if item and item.text().strip():
                    out[key] = item.text().strip()
            return out

        room = (
            {k: e.text().strip() for k, e in self.room.items() if e.text().strip()}
            if self.room_box.isChecked()
            else {}
        )
        return ReportTest(
            run_dir=self.test.run_dir,
            settings_original=col(1),
            settings_test=col(2),
            test_settings_note=self.note.text().strip(),
            room=room,
            climate_class=self.climate.text().strip().upper(),
            food_class=self.food.text().strip().upper(),
        )


class ReportInputs(QWidget):
    """Report form: document details, cabinet, the tests (BS EN run folders) and changes."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.tests: list[ReportTest] = []

        self.file_reference = QLineEdit()
        self.file_reference.setPlaceholderText("e.g. ADE-7268-A")
        self.title = QLineEdit()
        self.title.setPlaceholderText("e.g. VCC R290 GMCC ISO 22041:2019 Test Report")
        self.description = QLineEdit()
        self.description.setPlaceholderText(
            "e.g. VCC R1 V1 converted to R290 with the GMCC compressor"
        )
        self.prepared_for = QLineEdit("Internal")
        self.prepared_by = QLineEdit()
        self.checked_by = QLineEdit()
        self.checked_by.setPlaceholderText("Name (Role)")
        self.revision_date = QLineEdit()
        self.revision_date.setPlaceholderText("dd/mm/yyyy (blank: today)")
        self.declaration = QComboBox()
        self.declaration.addItems(["CC4", "CC5"])
        self.declaration.setToolTip("Climate class whose energy label (EEI, class) is declared.")

        doc_box = QGroupBox("Document")
        f = QFormLayout(doc_box)
        self.new_revision = QPushButton("New revision")
        self.new_revision.setObjectName("secondary")
        self.new_revision.setToolTip(
            "Reissue: bump the revision letter (ADE-7268-A → B) and add a change-record row."
        )
        self.new_revision.clicked.connect(self.bump_revision)
        ref_row = QHBoxLayout()
        ref_row.addWidget(self.file_reference, 1)
        ref_row.addWidget(self.new_revision)
        self.file_reference.setToolTip(
            "Next free ADE number from the register (test reports are 7000s), e.g. ADE-7270-A."
        )
        f.addRow("File reference:", ref_row)
        f.addRow("Title:", self.title)
        f.addRow("Description:", self.description)
        f.addRow("Prepared for:", self.prepared_for)
        f.addRow("Prepared by:", self.prepared_by)
        f.addRow("Checked by:", self.checked_by)
        f.addRow("Revision date:", self.revision_date)
        f.addRow("Energy label at:", self.declaration)

        self.product = QComboBox()
        self.product.addItems(["", *sorted(PRODUCTS)])
        self.model = QLineEdit()
        self.serial = QLineEdit()
        self.type = QLineEdit()
        self.type.setPlaceholderText("from the tests (fridge / freezer / both)")
        self.design = QLineEdit("Self-contained")
        self.voltage = QLineEdit("230V 50Hz")
        self.refrigerant = QLineEdit()
        self.charge = QLineEdit()
        self.charge.setPlaceholderText("kg, e.g. 0.080")
        self.loading_figure = QLineEdit()
        self.loading_figure.setPlaceholderText("image: loading plan / Test Simulator positions")
        # Not on the form: the technician adds the photo to the generated report (Report tab).
        # Kept so report files that name a photo still round-trip.
        self.loading_photo = QLineEdit()

        cab_box = QGroupBox("Cabinet")
        c = QFormLayout(cab_box)
        c.addRow("Product:", self.product)
        c.addRow("Model:", self.model)
        c.addRow("Serial number:", self.serial)
        c.addRow("Type:", self.type)
        c.addRow("Design:", self.design)
        c.addRow("Voltage / frequency:", self.voltage)
        c.addRow("Refrigerant:", self.refrigerant)
        c.addRow("Charge (kg):", self.charge)
        c.addRow("Loading figure:", self._picker(self.loading_figure))

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Test", "Run folder", "Details"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setMinimumHeight(150)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit_test(r))
        add = QPushButton("Add run folder…")
        add.clicked.connect(self._pick_run)
        edit = QPushButton("Details…")
        edit.setObjectName("secondary")
        edit.clicked.connect(lambda: self.edit_test(self.table.currentRow()))
        remove = QPushButton("Remove")
        remove.setObjectName("secondary")
        remove.clicked.connect(self._remove)
        tests_box = QGroupBox("Tests (BS EN 22041 run folders)")
        tl = QVBoxLayout(tests_box)
        tl.addWidget(self.table)
        row = QHBoxLayout()
        for b in (add, edit, remove):
            row.addWidget(b)
        row.addStretch(1)
        tl.addLayout(row)

        self.changes = QTableWidget(0, 3)
        self.changes.setHorizontalHeaderLabels(["Date", "Change", "Reason"])
        self.changes.verticalHeader().setVisible(False)
        self.changes.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.changes.setMaximumHeight(110)
        add_change = QPushButton("Add change")
        add_change.setObjectName("secondary")
        add_change.clicked.connect(lambda: self.changes.insertRow(self.changes.rowCount()))
        del_change = QPushButton("Remove")
        del_change.setObjectName("secondary")
        del_change.clicked.connect(
            lambda: (
                self.changes.removeRow(self.changes.currentRow())
                if self.changes.currentRow() >= 0
                else None
            )
        )
        changes_box = QGroupBox("Change record")
        cl = QVBoxLayout(changes_box)
        cl.addWidget(self.changes)
        crow = QHBoxLayout()
        crow.addWidget(add_change)
        crow.addWidget(del_change)
        crow.addStretch(1)
        cl.addLayout(crow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.addWidget(tests_box)
        layout.addWidget(doc_box)
        layout.addWidget(cab_box)
        layout.addWidget(changes_box)
        layout.addStretch(1)
        self.product.currentTextChanged.connect(lambda _t: self.changed.emit())
        self._fill_remembered()

    def _fill_remembered(self) -> None:
        for key in REMEMBERED_PEOPLE:
            edit = getattr(self, key)
            if not edit.text().strip():
                edit.setText(remembered(f"report_{key}"))

    def remember_people(self) -> None:
        """Keep 'prepared by' / 'checked by' for the next report on this machine."""
        for key in REMEMBERED_PEOPLE:
            remember(f"report_{key}", getattr(self, key).text())

    def bump_revision(self) -> None:
        ref = self.file_reference.text().strip()
        new = next_revision(ref)
        if new == ref:
            QMessageBox.information(
                self, "New revision", "Enter a file reference ending in a revision letter first."
            )
            return
        self.file_reference.setText(new)
        self.revision_date.clear()
        r = self.changes.rowCount()
        self.changes.insertRow(r)
        self.changes.setItem(r, 0, QTableWidgetItem(dt.date.today().strftime("%d/%m/%Y")))
        self.changes.setItem(r, 1, QTableWidgetItem(f"Revision {new[-1]}"))
        self.changes.setCurrentCell(r, 2)

    @staticmethod
    def _picker(edit: QLineEdit) -> QHBoxLayout:
        b = QPushButton("…")
        b.setFixedWidth(36)

        def pick() -> None:
            f, _ = QFileDialog.getOpenFileName(
                edit, "Select image", "", "Images (*.png *.jpg *.jpeg *.bmp);;All files (*)"
            )
            if f:
                edit.setText(f)

        b.clicked.connect(pick)
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(b)
        return row

    # ---- tests
    def _pick_run(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select a BS EN 22041 run folder")
        if d:
            try:
                self.add_run(Path(d))
            except ValueError as e:
                QMessageBox.warning(self, "Add test", str(e))

    def add_run(self, run_dir: Path) -> str:
        """Add a run folder (validated); settings are copied from a test of the same mode."""
        res = load_test_results(run_dir)
        if any(Path(t.run_dir).resolve() == run_dir.resolve() for t in self.tests):
            raise ValueError(f"{run_dir.name} is already in the report.")
        test = ReportTest(str(run_dir))
        same = [
            t
            for t in self.tests
            if self._results(t) and self._results(t).cabinet_class == res.cabinet_class
        ]
        if same:
            test.settings_original = dict(same[-1].settings_original)
            test.settings_test = dict(same[-1].settings_test)
            test.test_settings_note = same[-1].test_settings_note
        self.tests.append(test)
        if not self.product.currentText() and (res.product or {}).get("name") in PRODUCTS:
            self.product.setCurrentText(res.product["name"])
        self._refresh()
        return f"{res.climate_class or '?'} {res.food_class or '?'}"

    @staticmethod
    def _results(test: ReportTest) -> Any:
        try:
            return load_test_results(test.run_dir)
        except (ValueError, OSError):
            return None

    def _remove(self) -> None:
        r = self.table.currentRow()
        if 0 <= r < len(self.tests):
            del self.tests[r]
            self._refresh()

    def edit_test(self, row: int) -> None:
        if not 0 <= row < len(self.tests):
            return
        title = self.table.item(row, 0).text()
        dialog = TestSettingsDialog(self.tests[row], title, self)
        if dialog.exec():
            self.tests[row] = dialog.result_test()
            self._refresh()

    def _refresh(self) -> None:
        self.table.setRowCount(len(self.tests))
        for r, t in enumerate(self.tests):
            res = self._results(t)
            if res is None:
                label, folder = "missing", f"{t.run_dir} (not found)"
            else:
                cc = t.climate_class or res.climate_class or "?"
                fc = t.food_class or res.food_class or "?"
                label, folder = f"{cc} {fc}", Path(t.run_dir).name
            details = "settings ✓" if t.settings_original else "settings needed"
            if t.room:
                details += ", room ✓"
            self.table.setItem(r, 0, _ro(label))
            item = _ro(folder)
            item.setToolTip(t.run_dir)
            self.table.setItem(r, 1, item)
            self.table.setItem(r, 2, _ro(details))
        self.table.resizeColumnToContents(0)
        self.changed.emit()

    # ---- spec <-> form
    def spec(self) -> ReportSpec:
        changes = []
        for r in range(self.changes.rowCount()):
            vals = [
                (self.changes.item(r, c).text().strip() if self.changes.item(r, c) else "")
                for c in range(3)
            ]
            if any(vals):
                changes.append(dict(zip(("date", "change", "reason"), vals, strict=True)))
        return ReportSpec(
            product=self.product.currentText(),
            file_reference=self.file_reference.text().strip(),
            title=self.title.text().strip(),
            description=self.description.text().strip(),
            prepared_for=self.prepared_for.text().strip(),
            prepared_by=self.prepared_by.text().strip(),
            checked_by=self.checked_by.text().strip(),
            revision_date=self.revision_date.text().strip(),
            change_record=changes,
            cabinet=CabinetDetails(
                model=self.model.text().strip(),
                serial_number=self.serial.text().strip(),
                type=self.type.text().strip(),
                design=self.design.text().strip(),
                voltage_frequency=self.voltage.text().strip(),
                refrigerant=self.refrigerant.text().strip(),
                refrigerant_charge_kg=self.charge.text().strip(),
            ),
            loading_figure=self.loading_figure.text().strip(),
            loading_photo=self.loading_photo.text().strip(),
            energy_declaration_class=self.declaration.currentText(),
            tests=[ReportTest(**vars(t)) for t in self.tests],
        )

    def set_spec(self, spec: ReportSpec) -> None:
        self.product.setCurrentText(spec.product)
        for edit, value in (
            (self.file_reference, spec.file_reference),
            (self.title, spec.title),
            (self.description, spec.description),
            (self.prepared_for, spec.prepared_for),
            (self.prepared_by, spec.prepared_by),
            (self.checked_by, spec.checked_by),
            (self.revision_date, spec.revision_date),
            (self.model, spec.cabinet.model),
            (self.serial, spec.cabinet.serial_number),
            (self.type, spec.cabinet.type),
            (self.design, spec.cabinet.design),
            (self.voltage, spec.cabinet.voltage_frequency),
            (self.refrigerant, spec.cabinet.refrigerant),
            (self.charge, spec.cabinet.refrigerant_charge_kg),
            (self.loading_figure, spec.loading_figure),
            (self.loading_photo, spec.loading_photo),
        ):
            edit.setText(value)
        self.declaration.setCurrentText(spec.energy_declaration_class or "CC4")
        self.changes.setRowCount(0)
        for rec in spec.change_record:
            r = self.changes.rowCount()
            self.changes.insertRow(r)
            for c, key in enumerate(("date", "change", "reason")):
                self.changes.setItem(r, c, QTableWidgetItem(rec.get(key, "")))
        self.tests = list(spec.tests)
        self._fill_remembered()
        self._refresh()

    def ready(self) -> bool:
        return bool(self.tests) and bool(self.product.currentText())


class ReportResults(QWidget):
    """After generating: files, what to complete, and warnings."""

    photo_requested = Signal(Path)  # image chosen for Figure 2 (loaded cabinet)

    def __init__(self) -> None:
        super().__init__()
        self.status = QLabel("Add the test runs and details, then press Generate report.")
        self.status.setObjectName("emptyHint")
        self.status.setWordWrap(True)
        self.paths: dict[str, Path] = {}
        self.open_word = QPushButton("Open Word report")
        self.open_pdf = QPushButton("Open PDF")
        self.open_folder = QPushButton("Open folder")
        self.open_folder.setObjectName("secondary")
        self.add_photo = QPushButton("Add loaded-cabinet photo…")
        self.add_photo.setToolTip(
            "Insert the photograph of the loaded cabinet (Figure 2) into the generated report "
            "and refresh the PDF."
        )
        self.add_photo.setEnabled(False)
        self.add_photo.clicked.connect(self._pick_photo)
        for key, b in (("docx", self.open_word), ("pdf", self.open_pdf), ("dir", self.open_folder)):
            b.clicked.connect(lambda _c=False, k=key: open_path(self.paths[k]))
            b.setEnabled(False)
        self.missing_title = QLabel("To complete in the report")
        self.missing_title.setObjectName("sectionTitle")
        self.missing = QListWidget()
        self.warnings_title = QLabel("Warnings")
        self.warnings_title.setObjectName("sectionTitle")
        self.warnings = QListWidget()
        self.warnings.setObjectName("warningList")
        row = QHBoxLayout()
        for b in (self.open_word, self.open_pdf, self.open_folder):
            row.addWidget(b)
        row.addSpacing(12)
        row.addWidget(self.add_photo)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.missing_title)
        layout.addWidget(self.missing, 1)
        layout.addWidget(self.warnings_title)
        layout.addWidget(self.warnings, 1)

    def show_result(
        self, docx: Path, pdf: Path | None, missing: list[str], warnings: list[str]
    ) -> None:
        self.paths = {"docx": docx, "dir": docx.parent}
        if pdf is not None:
            self.paths["pdf"] = pdf
        self.status.setText(f"Report generated: {docx.name}" + (" (+ PDF)" if pdf else ""))
        self.open_word.setEnabled(True)
        self.open_folder.setEnabled(True)
        self.open_pdf.setEnabled(pdf is not None)
        self.add_photo.setEnabled(True)
        self.missing.clear()
        for m in missing:
            QListWidgetItem(f"•  {m}", self.missing)
        self.missing_title.setText(
            f"To complete in the report ({len(missing)})" if missing else "Nothing left to fill in"
        )
        self.warnings.clear()
        for w in warnings:
            QListWidgetItem(f"⚠  {w}", self.warnings)
        self.warnings_title.setText(f"Warnings ({len(warnings)})" if warnings else "No warnings")

    def _pick_photo(self) -> None:
        f, _ = QFileDialog.getOpenFileName(
            self,
            "Photograph of the loaded cabinet",
            str(self.paths.get("dir", "")),
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff);;All files (*)",
        )
        if f:
            self.photo_requested.emit(Path(f))

    def missing_items(self) -> list[str]:
        return [
            self.missing.item(i).text().removeprefix("•  ") for i in range(self.missing.count())
        ]

    def warning_items(self) -> list[str]:
        return [
            self.warnings.item(i).text().removeprefix("⚠  ") for i in range(self.warnings.count())
        ]


def photo_job(
    docx: Path, image: Path, make_pdf: bool
) -> Callable[[Callable[[float | None, str], None]], dict]:
    """Background job: add the loaded-cabinet photo to a generated report, then refresh the PDF."""

    def job(report: Callable[[float | None, str], None]) -> dict:
        from ade_insight.report.docx_report import insert_loaded_photo
        from ade_insight.report.pdf import PdfUnavailable, docx_to_pdf

        report(0.1, "Adding the photo")
        insert_loaded_photo(docx, image)
        pdf, notes = None, []
        if make_pdf:
            report(0.4, "Exporting PDF")
            try:
                pdf, notes = docx_to_pdf(docx)
            except (PdfUnavailable, OSError, subprocess.SubprocessError) as e:
                notes = [f"PDF not refreshed: {e}"]
        report(1.0, "Done")
        return {"docx": docx, "pdf": pdf, "notes": notes}

    return job


def report_job(
    spec: ReportSpec, out_dir: Path, make_pdf: bool = True
) -> Callable[[Callable[[float | None, str], None]], dict]:
    """Background job: Word report, then PDF. Returns paths, missing fields and warnings."""

    def job(report: Callable[[float | None, str], None]) -> dict:
        from ade_insight.report.docx_report import build_report
        from ade_insight.report.pdf import PdfUnavailable, docx_to_pdf

        report(0.1, "Building the Word report")
        name = " ".join(x for x in (spec.file_reference, spec.title or "Test Report") if x)
        built = build_report(spec, out_dir / f"{name}.docx")
        warnings = list(built.warnings)
        pdf = None
        if make_pdf:
            report(0.5, "Exporting PDF")
            try:
                pdf, notes = docx_to_pdf(built.path)
                warnings += notes
            except (PdfUnavailable, OSError, subprocess.SubprocessError) as e:
                warnings.append(f"PDF not created: {e}")
        report(1.0, "Done")
        return {"docx": built.path, "pdf": pdf, "missing": built.missing, "warnings": warnings}

    return job


__all__ = ["ReportInputs", "ReportResults", "TestSettingsDialog", "photo_job", "report_job"]

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ade_insight.core.products import PRODUCTS
from ade_insight.gui.project import remember, remembered
from ade_insight.report.results import load_test_results
from ade_insight.report.spec import (
    DEFAULT_SETTINGS,
    ROOM_DEFAULTS,
    ROOM_ROWS,
    SETTINGS_ROWS,
    STANDARD_POINTS,
    CabinetDetails,
    ReportSpec,
    ReportTest,
    make_point,
    next_revision,
    parse_point,
    point_label,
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


class UnclassifiedRun(ValueError):
    """The run met no climate class: the user must say which test point it is."""

    def __init__(self, message: str, points: list[str]) -> None:
        super().__init__(message)
        self.points = points
        self.candidates = [point_label(p) for p in points]
        self.candidates_map = dict(zip(self.candidates, points, strict=True))


class TestSettingsDialog(QDialog):
    """Cabinet settings for one test point (as delivered / for the test)."""

    def __init__(self, test: ReportTest, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Cabinet settings — {title}")
        self.resize(620, 470)
        self.test = test
        self.mode = parse_point(test.point)[1] if test.point else "fridge"

        intro = QLabel(
            "<b>As delivered</b>: the controller settings the cabinet left the factory with.<br>"
            "<b>For the test</b>: anything changed for this test (leave blank when it is the "
            "same). Pre-filled with the usual values — check them against the controller."
        )
        intro.setWordWrap(True)
        intro.setObjectName("hint")
        self.settings = QTableWidget(len(SETTINGS_ROWS), 3)
        self.settings.setHorizontalHeaderLabels(["Setting", "As delivered", "For the test"])
        self.settings.verticalHeader().setVisible(False)
        self.settings.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.settings.setFixedHeight(32 + 30 * len(SETTINGS_ROWS))
        self._fill(test.settings_original, test.settings_test)
        self.note = QLineEdit(test.test_settings_note)
        self.note.setPlaceholderText("optional, printed under the Test settings heading")
        self.note.setToolTip("Printed under the 'Test settings' column heading.")
        self.food = QLineEdit(test.food_class)
        self.food.setPlaceholderText("leave blank: from the run (e.g. M1)")
        self.food.setToolTip(
            "Only to correct the food class the analysis found (rarely needed). The climate "
            "class comes from the test point."
        )
        reset = QPushButton("Reset to usual values")
        reset.setObjectName("secondary")
        reset.clicked.connect(lambda: self._fill(DEFAULT_SETTINGS[self.mode], {}))

        form = QFormLayout()
        form.addRow("Test settings note:", self.note)
        form.addRow("Food class (override):", self.food)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(reset)
        row.addStretch(1)
        row.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.settings)
        layout.addLayout(form)
        layout.addStretch(1)
        layout.addLayout(row)

    def _fill(self, original: dict[str, str], test: dict[str, str]) -> None:
        for r, (key, label, unit) in enumerate(SETTINGS_ROWS):
            self.settings.setItem(r, 0, _ro(f"{label} ({unit})"))
            self.settings.setItem(r, 1, QTableWidgetItem(original.get(key, "")))
            self.settings.setItem(r, 2, QTableWidgetItem(test.get(key, "")))

    def result_test(self) -> ReportTest:
        def col(c: int) -> dict[str, str]:
            out = {}
            for r, (key, _label, _unit) in enumerate(SETTINGS_ROWS):
                item = self.settings.item(r, c)
                if item and item.text().strip():
                    out[key] = item.text().strip()
            return out

        return replace(
            self.test,
            settings_original=col(1),
            settings_test=col(2),
            test_settings_note=self.note.text().strip(),
            food_class=self.food.text().strip().upper(),
        )


class RoomDialog(QDialog):
    """Test room preparation: one table per report, pre-filled with the usual set-up."""

    def __init__(self, room: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Test room preparation")
        self.resize(520, 520)
        intro = QLabel(
            "Where the cabinet stood in the test room, the air speed around it and the light "
            "level. All chambers share the same layout, so the distances rarely change; check "
            "the air speeds and lux reading for these tests. Printed once, under the first test."
        )
        intro.setWordWrap(True)
        intro.setObjectName("hint")
        form = QFormLayout()
        self.edits: dict[str, QLineEdit] = {}
        for key, label, unit, kind in ROOM_ROWS:
            edit = QLineEdit(str(room.get(key, "")))
            edit.setPlaceholderText(ROOM_DEFAULTS.get(key, ""))
            self.edits[key] = edit
            title = f"Air movement – {label.lower()}" if key.startswith("air_") else label
            shown = "mm" if kind == "mm" else unit.strip() or "count"
            form.addRow(f"{title} ({shown}):", edit)
        reset = QPushButton("Reset to usual values")
        reset.setObjectName("secondary")
        reset.clicked.connect(
            lambda: [e.setText(ROOM_DEFAULTS.get(k, "")) for k, e in self.edits.items()]
        )
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(reset)
        row.addStretch(1)
        row.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addStretch(1)
        layout.addLayout(row)

    def room(self) -> dict[str, str]:
        return {k: e.text().strip() for k, e in self.edits.items()}


HOW_TO = """<ol style="margin-left:-20px">
<li><b>Run the tests through BS EN 22041</b> (Analysis → BS EN 22041). Each analysis makes a
run folder under the output folder.</li>
<li><b>Choose the product</b> and <b>tick the test points</b> the report covers — usually all
four.</li>
<li><b>Add each run folder.</b> It goes to its test point automatically. Points without a run
show as “test pending”, so you can generate early and again as tests finish. <b>Save</b> the
project (top right) to come back to it.</li>
<li><b>Check the cabinet settings</b> (Details…) and the <b>test room</b> set-up (Test room…):
both are pre-filled with the usual values.</li>
<li><b>Fill in the document and cabinet details.</b> Take the next free ADE-7xxx number from the
register.</li>
<li><b>Generate report.</b> The Report tab lists anything still to complete. Add the photo of the
loaded cabinet there.</li>
<li>Have it checked. For later changes use <b>New revision</b>.</li>
</ol>"""


class ReportInputs(QWidget):
    """Report form: document details, cabinet, the tests (BS EN run folders) and changes."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.tests: list[ReportTest] = []
        self.room: dict[str, str] = dict(ROOM_DEFAULTS)
        self._results_cache: dict[str, Any] = {}

        self.file_reference = QLineEdit()
        self.file_reference.setPlaceholderText("e.g. ADE-7268-A")
        self.title = QLineEdit()
        self.title.setPlaceholderText("e.g. VCC R290 GMCC ISO 22041:2019 Test Report")
        self.description = QLineEdit()
        self.description.setPlaceholderText(
            "e.g. VCC R1 V1 converted to R290 with the GMCC compressor"
        )
        self.title.setToolTip("Cover title, also printed in every page header.")
        self.description.setToolTip(
            "Completes the introduction: 'This report outlines the temperature and energy "
            "performance of the <description> to the ISO 22041:2019 test standard.'"
        )
        self.prepared_for = QLineEdit("Internal")
        self.prepared_for.setToolTip("Who the report is for: Internal, or the customer's name.")
        self.prepared_by = QLineEdit()
        self.prepared_by.setPlaceholderText("Name (Role) — remembered on this computer")
        self.checked_by = QLineEdit()
        self.checked_by.setPlaceholderText("Name (Role) — who checks the final copy")
        self.revision_date = QLineEdit()
        self.revision_date.setPlaceholderText("dd/mm/yyyy (blank: today)")
        self.declaration = QComboBox()
        self.declaration.addItems(["CC4", "CC5"])
        self.declaration.setToolTip(
            "Climate class the energy label (EEI and class) is declared at; the full energy "
            "table is printed for that class only."
        )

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
        self.product.setToolTip("Sets the dimensions, drawers and net volume in the report.")
        self.model = QLineEdit()
        self.model.setPlaceholderText("e.g. VCC R2 V1 (data plate)")
        self.serial = QLineEdit()
        self.serial.setPlaceholderText("data plate")
        self.type = QLineEdit()
        self.type.setPlaceholderText("from the tests (fridge / freezer / both)")
        self.design = QLineEdit("Self-contained")
        self.voltage = QLineEdit("230V 50Hz")
        self.refrigerant = QLineEdit()
        self.refrigerant.setPlaceholderText("e.g. R290")
        self.charge = QLineEdit()
        self.charge.setPlaceholderText("kg, e.g. 0.080")
        self.loading_figure = QLineEdit()
        self.loading_figure.setPlaceholderText("image: loading plan / Test Simulator positions")
        self.loading_figure.setToolTip(
            "Figure 1: drawing of how the cabinet was loaded and where the Test Simulators sat."
        )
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

        # ---- How-to (open until the first run is added)
        self.howto_toggle = QToolButton()
        self.howto_toggle.setText("How to make a test report")
        self.howto_toggle.setCheckable(True)
        self.howto_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.howto = QLabel(HOW_TO)
        self.howto.setWordWrap(True)
        self.howto.setObjectName("hint")
        self.howto_toggle.toggled.connect(self._toggle_howto)
        self.howto_toggle.setChecked(True)

        # ---- Test points
        self.point_boxes: dict[str, QCheckBox] = {}
        grid = QGridLayout()
        grid.addWidget(QLabel(""), 0, 0)
        grid.addWidget(QLabel("<b>Freezer</b> (L)"), 0, 1)
        grid.addWidget(QLabel("<b>Fridge</b> (M)"), 0, 2)
        for r, (cc, cond) in enumerate((("CC4", "30 °C, 55 % RH"), ("CC5", "40 °C, 40 % RH"))):
            grid.addWidget(QLabel(f"Climate class {cc[-1]} ({cond})"), r + 1, 0)
            for c, mode in enumerate(("freezer", "fridge")):
                point = make_point(cc, mode)
                box = QCheckBox()
                box.setToolTip(f"Include {point_label(point)} in this report.")
                box.toggled.connect(lambda on, p=point: self._point_toggled(p, on))
                self.point_boxes[point] = box
                grid.addWidget(box, r + 1, c + 1, alignment=Qt.AlignCenter)
        grid.setColumnStretch(3, 1)
        points_hint = QLabel(
            "Most reports cover all four. A point without a run is printed as “test pending”."
        )
        points_hint.setObjectName("hint")
        points_hint.setWordWrap(True)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Test point", "Run folder", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setMinimumHeight(150)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit_test(r))
        add = QPushButton("Add run folder…")
        add.setToolTip(
            "Choose a BS EN 22041 run folder (made by the analysis). It goes into the test point "
            "matching its climate class and mode."
        )
        add.clicked.connect(self._pick_run)
        edit = QPushButton("Details…")
        edit.setObjectName("secondary")
        edit.setToolTip("Cabinet settings for the selected test point (double-click a row too).")
        edit.clicked.connect(lambda: self.edit_test(self.table.currentRow()))
        clear = QPushButton("Clear run")
        clear.setObjectName("secondary")
        clear.setToolTip("Take the run out of the selected test point (it becomes pending).")
        clear.clicked.connect(lambda: self.clear_run(self.table.currentRow()))
        room = QPushButton("Test room…")
        room.setObjectName("secondary")
        room.setToolTip("Test room set-up: distances to the walls, air speeds, lux.")
        room.clicked.connect(self.edit_room)
        tests_box = QGroupBox("Tests in this report")
        tl = QVBoxLayout(tests_box)
        tl.addLayout(grid)
        tl.addWidget(points_hint)
        tl.addWidget(self.table)
        row = QHBoxLayout()
        for b in (add, edit, clear, room):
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
        layout.addWidget(self.howto_toggle)
        layout.addWidget(self.howto)
        layout.addWidget(tests_box)
        layout.addWidget(doc_box)
        layout.addWidget(cab_box)
        layout.addWidget(changes_box)
        layout.addStretch(1)
        self.product.currentTextChanged.connect(lambda _t: self.changed.emit())
        for edit in self.findChildren(QLineEdit):
            edit.textChanged.connect(lambda _t: self.changed.emit())
        self.declaration.currentTextChanged.connect(lambda _t: self.changed.emit())
        self.changes.itemChanged.connect(lambda _i: self.changed.emit())
        self._fill_remembered()
        self.set_points(STANDARD_POINTS)

    def _toggle_howto(self, on: bool) -> None:
        self.howto.setVisible(on)
        self.howto_toggle.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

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

    # ---- test points
    def _results(self, test: ReportTest) -> Any:
        if test.pending:
            return None
        if test.run_dir not in self._results_cache:
            try:
                self._results_cache[test.run_dir] = load_test_results(test.run_dir)
            except (ValueError, OSError):
                self._results_cache[test.run_dir] = None
        return self._results_cache[test.run_dir]

    def _point_of(self, test: ReportTest) -> str:
        if test.point:
            return test.point
        res = self._results(test)
        if res is not None and res.climate_class and res.cabinet_class:
            return make_point(res.climate_class, res.cabinet_class)
        return ""

    def _find(self, point: str) -> ReportTest | None:
        return next((t for t in self.tests if self._point_of(t) == point), None)

    def set_points(self, points: Any) -> None:
        """Tick these standard test points (adds pending points; unticks remove pending ones)."""
        wanted = set(points)
        for point, box in self.point_boxes.items():
            box.setChecked(point in wanted)

    def _point_toggled(self, point: str, on: bool) -> None:
        existing = self._find(point)
        if on and existing is None:
            self.tests.append(ReportTest.for_point(point))
        elif not on and existing is not None:
            if not existing.pending:
                box = self.point_boxes[point]
                box.blockSignals(True)
                box.setChecked(True)
                box.blockSignals(False)
                QMessageBox.information(
                    self,
                    "Test point",
                    f"{point_label(point)} has a run ({Path(existing.run_dir).name}). "
                    "Clear the run first if this point should not be in the report.",
                )
                return
            self.tests.remove(existing)
        self._sort()
        self._refresh()

    def _sort(self) -> None:
        def key(t: ReportTest) -> tuple:
            point = self._point_of(t)
            if not point:
                return ("ZZ", 1)
            cc, mode = parse_point(point)
            return (cc, 0 if mode == "freezer" else 1)

        self.tests.sort(key=key)

    def _pick_run(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select a BS EN 22041 run folder")
        if not d:
            return
        try:
            self.add_run(Path(d))
        except UnclassifiedRun as e:
            point, ok = QInputDialog.getItem(
                self,
                "Which test point?",
                f"{e}\n\nWhich test point does this run belong to?",
                e.candidates,
                0,
                False,
            )
            if ok and point:
                try:
                    self.add_run(Path(d), point=e.candidates_map[point])
                except ValueError as e2:
                    QMessageBox.warning(self, "Add run", str(e2))
        except ValueError as e:
            QMessageBox.warning(self, "Add run", str(e))

    def add_run(self, run_dir: Path, point: str | None = None) -> str:
        """Put a run folder into its test point (from its classification, or `point`).

        Raises UnclassifiedRun when the run met no climate class and no point was given."""
        res = load_test_results(run_dir)
        if any(t.run_dir and Path(t.run_dir).resolve() == run_dir.resolve() for t in self.tests):
            raise ValueError(f"{run_dir.name} is already in the report.")
        mode = res.cabinet_class
        if mode is None:
            raise ValueError(f"{run_dir.name}: cannot tell whether it is a freezer or fridge test.")
        if point is None:
            if not res.climate_class:
                why = next(
                    (
                        w
                        for w in res.warnings
                        if "climate class" in w.lower() or "ambient means" in w.lower()
                    ),
                    "The room conditions did not meet a climate class.",
                )
                candidates = [p for p in STANDARD_POINTS if parse_point(p)[1] == mode]
                raise UnclassifiedRun(
                    f"{run_dir.name}: {why} It is reported under the test point you choose, with "
                    "a warning to check it.",
                    candidates,
                )
            point = make_point(res.climate_class, mode)
        elif parse_point(point)[1] != mode:
            raise ValueError(f"{run_dir.name} is a {mode} test; {point_label(point)} is not.")
        entry = self._find(point)
        if entry is not None and not entry.pending:
            raise ValueError(
                f"{point_label(point)} already has {Path(entry.run_dir).name}. Clear it first to "
                "replace it."
            )
        if entry is None:
            entry = ReportTest.for_point(point)
            self.tests.append(entry)
        entry.run_dir = str(run_dir)
        entry.point = point
        self._results_cache[entry.run_dir] = res
        if point in self.point_boxes:
            box = self.point_boxes[point]
            box.blockSignals(True)
            box.setChecked(True)
            box.blockSignals(False)
        if not self.product.currentText() and (res.product or {}).get("name") in PRODUCTS:
            self.product.setCurrentText(res.product["name"])
        self.howto_toggle.setChecked(False)
        self._sort()
        self._refresh()
        return point

    def clear_run(self, row: int) -> None:
        if not 0 <= row < len(self.tests):
            return
        test = self.tests[row]
        point = self._point_of(test)
        if point in self.point_boxes:
            test.point = point
            test.run_dir = ""
            test.food_class = ""
        else:  # an extra point (e.g. another climate class): drop it
            del self.tests[row]
        self._refresh()

    def edit_test(self, row: int) -> None:
        if not 0 <= row < len(self.tests):
            return
        test = self.tests[row]
        test.point = test.point or self._point_of(test)
        dialog = TestSettingsDialog(test, self.table.item(row, 0).text(), self)
        if dialog.exec():
            self.tests[row] = dialog.result_test()
            self._refresh()

    def edit_room(self) -> None:
        dialog = RoomDialog(self.room, self)
        if dialog.exec():
            self.room = dialog.room()
            self.changed.emit()

    def _refresh(self) -> None:
        self.table.setRowCount(len(self.tests))
        for r, t in enumerate(self.tests):
            point = self._point_of(t)
            label = point_label(point) if point else "?"
            tip = ""
            if t.pending:
                folder, status = "—", "pending"
                tip = "No run yet: printed as 'test pending'. Add the run when the test is done."
            else:
                res = self._results(t)
                folder = Path(t.run_dir).name
                if res is None:
                    status = "⚠ run folder not found"
                else:
                    found = f"{res.climate_class or '?'} {t.food_class or res.food_class or '?'}"
                    ok = res.climate_class and point.startswith(res.climate_class)
                    status = f"✓ {found}" if ok else f"⚠ {found}"
                    tip = (
                        f"Analysed as {found}."
                        if ok
                        else f"Analysed as {found}: reported under {label}; check the room "
                        "conditions."
                    )
                    if res.test_start:
                        status += f" · {res.test_start:%d/%m}"
            mode = parse_point(point)[1] if point else "fridge"
            usual = t.settings_original == DEFAULT_SETTINGS[mode]
            tip += (
                " Cabinet settings: the usual values — check them (Details…)."
                if usual
                else " Cabinet settings: edited."
            )
            self.table.setItem(r, 0, _ro(label))
            item = _ro(folder)
            item.setToolTip(t.run_dir or "No run yet")
            self.table.setItem(r, 1, item)
            status_item = _ro(status)
            status_item.setToolTip(tip.strip())
            self.table.setItem(r, 2, status_item)
        self.table.resizeColumnToContents(0)
        self.changed.emit()

    def runs_added(self) -> int:
        return sum(not t.pending for t in self.tests)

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
            tests=[replace(t, point=t.point or self._point_of(t)) for t in self.tests],
            room=dict(self.room),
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
        self.room = dict(spec.room or ROOM_DEFAULTS)
        self.tests = [replace(t) for t in spec.tests] or [
            ReportTest.for_point(p) for p in STANDARD_POINTS
        ]
        for t in self.tests:  # older report files: derive the point from the run
            t.point = t.point or self._point_of(t)
        for point, box in self.point_boxes.items():
            box.blockSignals(True)
            box.setChecked(self._find(point) is not None)
            box.blockSignals(False)
        self.howto_toggle.setChecked(self.runs_added() == 0)
        self._fill_remembered()
        self._sort()
        self._refresh()

    def ready(self) -> bool:
        return bool(self.tests) and bool(self.product.currentText())

    def checklist(self) -> list[Any]:
        from ade_insight.report.checklist import report_checklist

        return report_checklist(self.spec())


class ReportResults(QWidget):
    """After generating: files, what to complete, and warnings."""

    photo_requested = Signal(Path)  # image chosen for Figure 2 (loaded cabinet)

    def __init__(self) -> None:
        super().__init__()
        self.status = QLabel(
            "Work down the form on the left; this checklist follows along. You can generate at "
            "any time — missing tests are marked “pending” and can be added later."
        )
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
        self.checklist_title = QLabel("Checklist")
        self.checklist_title.setObjectName("sectionTitle")
        self.checklist = QListWidget()
        self.checklist.setWordWrap(True)
        self.checklist.setToolTip(
            "✓ done   • to do   ? check   ○ later   ⚠ look at this. Updates as you fill in the "
            "form."
        )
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
        layout.addWidget(self.checklist_title)
        layout.addWidget(self.checklist, 2)
        layout.addWidget(self.missing_title)
        layout.addWidget(self.missing, 1)
        layout.addWidget(self.warnings_title)
        layout.addWidget(self.warnings, 1)
        for w in (self.missing_title, self.missing, self.warnings_title, self.warnings):
            w.setVisible(False)  # shown once a report has been generated

    def show_checklist(self, items: list[Any]) -> None:
        self.checklist.clear()
        for item in items:
            QListWidgetItem(str(item), self.checklist)
        todo = sum(i.state in ("todo", "warn") for i in items)
        self.checklist_title.setText(
            f"Checklist — {todo} item(s) to do or look at" if todo else "Checklist — all done"
        )

    def checklist_items(self) -> list[str]:
        return [self.checklist.item(i).text() for i in range(self.checklist.count())]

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
        for w in (self.missing_title, self.missing, self.warnings_title, self.warnings):
            w.setVisible(True)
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


__all__ = [
    "ReportInputs",
    "ReportResults",
    "RoomDialog",
    "TestSettingsDialog",
    "UnclassifiedRun",
    "photo_job",
    "report_job",
]

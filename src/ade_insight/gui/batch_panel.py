from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ade_insight.core.products import PRODUCTS
from ade_insight.gui.report_panel import open_path
from ade_insight.standards.bsen22041.batch import (
    BatchPair,
    BatchResult,
    BatchScan,
    run_batch,
    scan_folder,
)

Job = Callable[[Callable[[float | None, str], None]], Any]
TIME_FMT = "%Y-%m-%d %H:%M"


def _item(text: str, *, editable: bool = False, tip: str = "") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if tip:
        item.setToolTip(tip)
    return item


class BatchInputs(QWidget):
    """Folder → proposed temperature/power pairs (tick, adjust the test start) → run."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.scan: BatchScan | None = None

        self.folder = QLineEdit()
        self.folder.setPlaceholderText("folder holding the tests' temperature CSVs and power TXTs")
        browse = QPushButton("…")
        browse.setFixedWidth(36)
        browse.setToolTip("Browse…")
        browse.clicked.connect(self._browse)
        self.btn_scan = QPushButton("Find pairs")
        self.btn_scan.setToolTip(
            "Read each log's time range and pair temperature and power logs that overlap "
            "(sub-folders included). Nothing is analysed yet."
        )
        self.product = QComboBox()
        self.product.addItem("(None)")
        self.product.addItems(sorted(PRODUCTS))
        self.product.setToolTip("Product for the energy label (EEI, class) of every run.")

        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        form_box = QGroupBox("Batch")
        form = QFormLayout(form_box)
        form.addRow("Log folder:", row)
        form.addRow("Product:", self.product)
        form.addRow("", self.btn_scan)
        hint = QLabel(
            "Logs are paired by overlapping times, not file names. The test start is 24 h "
            "after the temperature log begins (as for a single run); edit it in the table if "
            "needed. Calibration and Settings (steps 2–3) apply to every run."
        )
        hint.setWordWrap(True)
        hint.setObjectName("hint")

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Temperature log", "Power log", "Test start", "Notes"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        for col, width in ((0, 190), (1, 150), (2, 125)):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            self.table.setColumnWidth(col, width)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setMinimumHeight(180)
        self.table.itemChanged.connect(lambda _i: self.changed.emit())
        self.others = QLabel("")
        self.others.setWordWrap(True)
        self.others.setObjectName("hint")

        pairs_box = QGroupBox("Pairs found")
        pl = QVBoxLayout(pairs_box)
        pl.addWidget(self.table)
        pl.addWidget(self.others)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.addWidget(form_box)
        layout.addWidget(hint)
        layout.addWidget(pairs_box, 1)
        self.folder.textChanged.connect(lambda _t: self.changed.emit())

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder of test logs", self.folder.text())
        if d:
            self.folder.setText(d)

    def scan_job(self, tz: str) -> Job:
        folder = Path(self.folder.text().strip())
        if not folder.is_dir():
            raise ValueError("Choose the folder holding the test logs first.")

        def job(report: Callable[[float | None, str], None]) -> BatchScan:
            report(None, f"Reading log times in {folder.name}")
            return scan_folder(folder, tz=tz)

        return job

    def show_scan(self, scan: BatchScan) -> None:
        self.scan = scan
        self.table.blockSignals(True)
        self.table.setRowCount(len(scan.pairs))
        for r, pair in enumerate(scan.pairs):
            t, p = pair.temp, pair.power
            include = _item(
                t.path.name,
                tip=f"{t.path}\n{t.start:%d/%m %H:%M} – {t.end:%d/%m %H:%M}\n"
                "Untick to leave this pair out of the batch.",
            )
            include.setFlags(include.flags() | Qt.ItemIsUserCheckable)
            include.setCheckState(Qt.Checked if pair.include else Qt.Unchecked)
            self.table.setItem(r, 0, include)
            power_tip = f"{p.path}\n{p.start:%d/%m %H:%M} – {p.end:%d/%m %H:%M}"
            self.table.setItem(r, 1, _item(p.path.name, tip=power_tip))
            start_tip = "Local time the door-opening test started. Double-click to edit."
            self.table.setItem(
                r, 2, _item(f"{pair.test_start:{TIME_FMT}}", editable=True, tip=start_tip)
            )
            notes = " ".join(pair.warnings) or f"✓ {pair.overlap_h:.0f} h overlap"
            self.table.setItem(r, 3, _item(("⚠ " if pair.warnings else "") + notes, tip=notes))
        self.table.blockSignals(False)
        lines = [f"Unpaired {log.kind} log: {log.path.name}" for log in scan.unpaired]
        lines += [f"Skipped {path.name}: {why}" for path, why in scan.skipped]
        if not scan.pairs:
            lines.insert(0, "No temperature and power logs with overlapping times were found.")
        self.others.setText("\n".join(lines))
        self.changed.emit()

    def chosen_pairs(self) -> list[BatchPair]:
        """The pairs to run, with the table's ticks and test starts applied."""
        if self.scan is None:
            return []
        out = []
        for r, pair in enumerate(self.scan.pairs):
            pair.include = self.table.item(r, 0).checkState() == Qt.Checked
            text = self.table.item(r, 2).text().strip()
            try:
                start = pd.Timestamp(text)
            except ValueError as e:
                raise ValueError(f"{pair.name}: test start '{text}' is not a date/time.") from e
            tz = pair.test_start.tz
            pair.test_start = start.tz_localize(tz) if start.tz is None else start.tz_convert(tz)
            if pair.include:
                out.append(pair)
        return out

    def product_name(self) -> str | None:
        name = self.product.currentText()
        return name if name in PRODUCTS else None

    def run_job(self, out_root: Path, tz: str, run_options: dict[str, Any]) -> Job:
        pairs = self.chosen_pairs()
        if not pairs:
            raise ValueError("Find the pairs first, and tick at least one.")
        product = self.product_name()

        def job(report: Callable[[float | None, str], None]) -> BatchResult:
            return run_batch(
                pairs,
                out_root,
                tz=tz,
                product_name=product,
                run_options=run_options,
                progress=report,
            )

        return job

    def state(self) -> dict[str, Any]:
        return {"folder": self.folder.text(), "product": self.product.currentText()}

    def set_state(self, data: dict[str, Any]) -> list[str]:
        self.folder.setText(str(data.get("folder", "")))
        if data.get("product"):
            self.product.setCurrentText(str(data["product"]))
        return []


class BatchResults(QWidget):
    """One row per run, plus the way on to a report."""

    report_requested = Signal()

    COLUMNS = ("Run", "Class", "kWh/24h", "Runtime %", "EEI %", "Label", "Warnings", "Status")

    def __init__(self) -> None:
        super().__init__()
        self.result: BatchResult | None = None
        self.status = QLabel(
            "Choose the log folder, press Find pairs, check the pairs, then Run batch."
        )
        self.status.setObjectName("emptyHint")
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            len(self.COLUMNS) - 1, QHeaderView.Stretch
        )
        self.table.cellDoubleClicked.connect(self._open_run)
        self.open_folder = QPushButton("Open batch folder")
        self.open_folder.setObjectName("secondary")
        self.open_csv = QPushButton("Open summary CSV")
        self.open_csv.setObjectName("secondary")
        self.make_report = QPushButton("Make report from batch")
        self.make_report.setToolTip(
            "Start a product report with each run in its test point (CC4/CC5, freezer/fridge)."
        )
        self.open_folder.clicked.connect(lambda: open_path(self.result.batch_dir))
        self.open_csv.clicked.connect(lambda: open_path(self.result.summary_csv))
        self.make_report.clicked.connect(self.report_requested.emit)
        for b in (self.open_folder, self.open_csv, self.make_report):
            b.setEnabled(False)
        row = QHBoxLayout()
        row.addWidget(self.make_report)
        row.addWidget(self.open_folder)
        row.addWidget(self.open_csv)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.table, 1)

    def show_result(self, result: BatchResult) -> None:
        self.result = result
        rows = result.rows
        self.table.setRowCount(len(rows))

        def num(v: float | None, nd: int) -> str:
            return "" if v is None else f"{v:.{nd}f}"

        for r, row in enumerate(rows):
            cls = f"{row.climate_class or '?'} {row.food_class or '?'}" if row.ok else ""
            values = (
                row.name,
                cls,
                num(row.kwh_per_day, 3),
                num(row.runtime_percent, 1),
                num(row.eei_percent, 1),
                row.label,
                str(len(row.warnings)),
                "✓ done" if row.ok else f"✗ {row.error}",
            )
            for c, v in enumerate(values):
                tip = ""
                if c == 6 and row.warnings:
                    tip = "\n".join(row.warnings)
                elif c == 0:
                    tip = row.run_dir or row.temp_file
                self.table.setItem(r, c, _item(v, tip=tip))
        failed = sum(not r.ok for r in rows)
        self.status.setText(
            f"{len(rows) - failed} of {len(rows)} run(s) analysed into {result.batch_dir.name}"
            + (f"; {failed} failed (see Status)." if failed else ".")
            + " Double-click a run to open its folder."
        )
        for b in (self.open_folder, self.open_csv):
            b.setEnabled(True)
        self.make_report.setEnabled(any(r.ok for r in rows))

    def _open_run(self, row: int, _col: int) -> None:
        if self.result and 0 <= row < len(self.result.rows) and self.result.rows[row].run_dir:
            open_path(Path(self.result.rows[row].run_dir))

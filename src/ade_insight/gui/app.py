from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import matplotlib

# Analysis plots are rendered to files from a worker thread: keep pyplot off the Qt backend.
matplotlib.use("Agg")
import matplotlib.image as mpimg
import pandas as pd
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavigationToolbar

# Matplotlib viewer (robust)
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ade_insight.analysis.electrical import analyse_electrical
from ade_insight.analysis.temperature import analyse_temperature
from ade_insight.core.probe_calibration import format_calibration_lines
from ade_insight.core.products import PRODUCTS
from ade_insight.gui.batch_panel import BatchInputs, BatchResults
from ade_insight.gui.diagnostics_panel import SOURCE_FILES, DiagnosticsPanel
from ade_insight.gui.probe_calibration import ProbeCalibrationBox
from ade_insight.gui.project import (
    PROJECT_SUFFIX,
    add_recent_project,
    capture,
    last_dir,
    read_project,
    recent_projects,
    remember_dir,
    restore,
    set_widget_value,
    write_project,
)
from ade_insight.gui.report_panel import ReportInputs, ReportResults, photo_job, report_job
from ade_insight.gui.summary_cards import SummaryCards
from ade_insight.gui.worker import JobRunner, RunStatus

# parsing temp only for "load columns" helper
from ade_insight.io.temp_csv import parse_temp_rh_csv

# runner
from ade_insight.report.spec import ReportSpec, save_report_spec
from ade_insight.standards.bsen22041.runner import run_bsen22041


def gui_resource_path(*parts: str) -> Path:
    """
    Returns a path to GUI resources in both:
    - normal Python runs (dev / pip install)
    - PyInstaller frozen builds

    In dev installs, this file lives in: .../ade_insight/gui/app.py
    so resources are relative to Path(__file__).parent.

    In PyInstaller builds, resources are bundled under:
    sys._MEIPASS/ade_insight/gui/...
    """
    if getattr(sys, "_MEIPASS", None):
        base = Path(sys._MEIPASS) / "ade_insight" / "gui"  # type: ignore[attr-defined]
    else:
        base = Path(__file__).resolve().parent
    return base.joinpath(*parts)


def _set_item(table: QTableWidget, r: int, c: int, text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() ^ Qt.ItemIsEditable)
    table.setItem(r, c, item)
    return item


class MatplotlibImageDialog(QDialog):
    """Simple interactive viewer using matplotlib toolbar (pan/zoom/save)."""

    def __init__(self, title: str, image_path: Path) -> None:
        super().__init__()
        self.setWindowTitle(title)
        self.resize(1200, 800)

        layout = QVBoxLayout(self)

        self.fig = Figure()
        self.canvas = FigureCanvas(self.fig)
        self.toolbar = NavigationToolbar(self.canvas, self)

        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas, 1)

        ax = self.fig.add_subplot(111)
        ax.set_axis_off()

        if image_path.exists():
            img = mpimg.imread(str(image_path))
            ax.imshow(img)
            ax.set_title(title, fontsize=12)
        else:
            ax.text(0.5, 0.5, "Missing image", ha="center", va="center")

        self.fig.tight_layout()
        self.canvas.draw()


class PlotThumb(QWidget):
    def __init__(self, title: str, image_path: Path, on_open: Callable[[str, Path], None]) -> None:
        super().__init__()
        self._title = title
        self._path = image_path
        self._on_open = on_open

        self.setObjectName("plotThumb")
        self.setStyleSheet(
            """
            QWidget#plotThumb {
                background: #ffffff;
                border: 1px solid #e4e6ef;
                border-radius: 10px;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight: 900; color: #111;")
        self.title_label.setWordWrap(True)

        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setMinimumHeight(160)
        self.img_label.setStyleSheet(
            "border: 1px solid #eef1f7; border-radius: 8px; background:#fafbff;"
        )

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.open_btn = QPushButton("Open")
        self.open_btn.setObjectName("secondary")
        self.open_btn.clicked.connect(self.open)
        btn_row.addWidget(self.open_btn)

        layout.addWidget(self.title_label)
        layout.addWidget(self.img_label, 1)
        layout.addLayout(btn_row)

        self._load_thumb()

    def _load_thumb(self) -> None:
        pix = QPixmap(str(self._path))
        if pix.isNull():
            self.img_label.setText("Missing image")
            return
        thumb = pix.scaled(560, 260, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.img_label.setPixmap(thumb)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.open()

    def open(self) -> None:
        self._on_open(self._title, self._path)


class PlotBrowser(QWidget):
    """Scrollable auto-reflow thumbnail grid."""

    def __init__(self) -> None:
        super().__init__()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)

        self.inner = QWidget()
        self.grid = QGridLayout(self.inner)
        self.grid.setContentsMargins(12, 12, 12, 12)
        self.grid.setSpacing(12)
        self.scroll.setWidget(self.inner)

        self._plots: list[tuple[str, Path]] = []
        self._cards: list[PlotThumb] = []
        self._on_open: Callable[[str, Path], None] | None = None

    def clear(self) -> None:
        for w in self._cards:
            self.grid.removeWidget(w)
            w.setParent(None)
        self._cards = []
        self._plots = []

    def set_plots(
        self, plots: list[tuple[str, Path]], on_open: Callable[[str, Path], None]
    ) -> None:
        self.clear()
        self._plots = plots
        self._on_open = on_open
        self._rebuild()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rebuild()

    def _calc_cols(self) -> int:
        viewport_w = self.scroll.viewport().width()
        target = 520
        cols = max(1, viewport_w // target)
        return min(cols, 4)

    def _rebuild(self) -> None:
        for w in self._cards:
            self.grid.removeWidget(w)
            w.setParent(None)
        self._cards = []

        if not self._plots:
            lbl = QLabel("No plots available for this run.")
            lbl.setAlignment(Qt.AlignCenter)
            self.grid.addWidget(lbl, 0, 0)
            return

        cols = self._calc_cols()
        r = 0
        c = 0
        for title, path in self._plots:
            card = PlotThumb(title, path, self._on_open or (lambda *_: None))
            self._cards.append(card)
            self.grid.addWidget(card, r, c)
            c += 1
            if c >= cols:
                c = 0
                r += 1


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("ADE Insight — BS EN 22041")
        self.resize(1280, 800)

        # State
        self._last_run_dir: Path | None = None
        self._last_summary: dict[str, Any] | None = None
        self._last_qc: dict[str, Any] | None = None

        # Apply styling early (safe even if qss missing)
        self._apply_stylesheet()

        # Inputs
        self.temp_path = QLineEdit()
        self.power_path = QLineEdit()
        self.out_dir = QLineEdit("out/gui")
        self.tz = QLineEdit("Europe/London")
        self.test_start = QLineEdit("2025-10-07 14:00:00")
        self._test_start_user_set = False

        self.analysis_mode = QComboBox()
        self.analysis_mode.addItem("BS EN 22041", "bsen22041")
        self.analysis_mode.addItem("Temperature only", "temperature")
        self.analysis_mode.addItem("Electrical only", "electrical")
        self.analysis_mode.addItem("Refrigeration diagnostics", "diagnostics")
        self.analysis_mode.addItem("Batch (BS EN 22041)", "batch")
        self.analysis_mode.addItem("Product test report", "report")
        self.analysis_mode.currentIndexChanged.connect(self._on_analysis_mode_changed)

        # If user types in test start, don’t overwrite it again
        self.test_start.textEdited.connect(lambda _t: setattr(self, "_test_start_user_set", True))

        # Auto-update when file paths change (but only if user hasn't edited it)
        self.temp_path.textChanged.connect(self._maybe_autofill_test_start)
        self.temp_path.textChanged.connect(lambda _t: self.load_columns_from_temp(quiet=True))
        self.power_path.textChanged.connect(self._maybe_autofill_test_start)

        # Product selection (kept minimal to avoid crowding)
        self.product_combo = QComboBox()
        self.product_combo.addItem("(None)")
        for name in sorted(PRODUCTS.keys()):
            self.product_combo.addItem(name)

        self.product_hint = QLabel(
            "Class from mean food temp:\n"
            "freezer if < -5 °C, else fridge.\n"
            "SAEC = M·V + N; EEI = 100·AEC/SAEC."
        )
        # No word wrap (wrapped labels in a QFormLayout over-reserve height); short explicit
        # lines keep the form narrow enough for the default input-column width.
        self.product_hint.setStyleSheet("color:#555; font-size:9pt;")

        # Settings
        self.resample_seconds = QSpinBox()
        self.resample_seconds.setRange(1, 3600)
        self.resample_seconds.setValue(10)

        self.compressor_threshold = QDoubleSpinBox()
        self.compressor_threshold.setRange(0.0, 10000.0)
        self.compressor_threshold.setDecimals(1)
        self.compressor_threshold.setValue(50.0)

        self.coverage_max_missing_percent = QDoubleSpinBox()
        self.coverage_max_missing_percent.setRange(0.0, 100.0)
        self.coverage_max_missing_percent.setDecimals(2)
        self.coverage_max_missing_percent.setValue(0.50)

        self.probe_distance_m = QDoubleSpinBox()
        self.probe_distance_m.setRange(0.1, 100.0)
        self.probe_distance_m.setDecimals(2)
        self.probe_distance_m.setValue(2.50)

        # Column overrides
        self.combo_ta = QComboBox()
        self.combo_ground = QComboBox()
        self.combo_ceiling = QComboBox()
        self.combo_rh = QComboBox()

        # Temp stats selector
        self.temp_stats_window = QComboBox()
        self.temp_stats_window.addItem("Stable 24h", "stable_24h")
        self.temp_stats_window.addItem("Test last 24h", "test_last_24h")
        self.temp_stats_window.currentIndexChanged.connect(self._refresh_temp_stats_table)

        # Buttons
        btn_temp = QPushButton("…")
        btn_power = QPushButton("…")
        btn_out = QPushButton("…")
        for b in (btn_temp, btn_power, btn_out):
            b.setFixedWidth(36)
            b.setToolTip("Browse…")
        btn_load_cols = QPushButton("Load columns")
        btn_run = QPushButton("Run analysis")
        btn_run.setObjectName("primary")
        btn_run.setShortcut("Ctrl+R")
        btn_run.setToolTip("Run the selected analysis (Ctrl+R)")
        self.btn_run = btn_run
        btn_open = QPushButton("Open output folder")
        self.btn_diagnose = QPushButton("Diagnose this test")
        self.btn_diagnose.setToolTip(
            "Open refrigeration diagnostics with this test's power and temperature files, "
            "windowed to the last 24 h of the test. Add the pressure log and airflow, then Run."
        )
        self.btn_diagnose.clicked.connect(self.diagnose_this_test)

        for b in (btn_open, btn_load_cols, self.btn_diagnose):
            b.setObjectName("secondary")

        btn_temp.clicked.connect(self.pick_temp)
        btn_power.clicked.connect(self.pick_power)
        btn_out.clicked.connect(self.pick_out_dir)
        btn_load_cols.clicked.connect(self.load_columns_from_temp)
        btn_run.clicked.connect(self.run_pipeline)
        btn_open.clicked.connect(self.open_output_folder)

        # Header: brand | analysis mode | project actions
        self.logo = QLabel()
        self.logo.setFixedHeight(52)
        self.logo.setFixedWidth(64)
        self.logo.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.brand_title = QLabel("ADE Insight")
        self.brand_title.setObjectName("brandTitle")
        self.brand_subtitle = QLabel("Test results analyser for report-ready outputs (BS EN 22041)")
        self.brand_subtitle.setObjectName("brandSubtitle")

        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(0)
        brand_text.addWidget(self.brand_title, 0, Qt.AlignLeft)
        brand_text.addWidget(self.brand_subtitle, 0, Qt.AlignLeft)

        self.project_label = QLabel("Unsaved project")
        self.project_label.setObjectName("projectLabel")
        btn_new = QPushButton("New")
        btn_open_proj = QPushButton("Open…")
        btn_save_proj = QPushButton("Save…")
        self.recent_button = QToolButton()
        self.recent_button.setText("Recent")
        self.recent_button.setPopupMode(QToolButton.InstantPopup)
        self.recent_menu = QMenu(self)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.recent_button.setMenu(self.recent_menu)
        for b in (btn_new, btn_open_proj, btn_save_proj):
            b.setObjectName("secondary")
        btn_new.setToolTip("Clear all inputs")
        btn_open_proj.setToolTip("Open a saved project (.adeproj) (Ctrl+O)")
        btn_open_proj.setShortcut("Ctrl+O")
        btn_save_proj.setToolTip("Save every input of this test to a project file (Ctrl+S)")
        btn_save_proj.setShortcut("Ctrl+S")
        btn_new.clicked.connect(self.new_project)
        btn_open_proj.clicked.connect(lambda: self.open_project())
        btn_save_proj.clicked.connect(lambda: self.save_project())

        header = QHBoxLayout()
        header.setContentsMargins(4, 0, 4, 0)
        header.setSpacing(10)
        header.addWidget(self.logo)
        header.addLayout(brand_text)
        header.addStretch(1)
        mode_label = QLabel("Analysis:")
        mode_label.setObjectName("headerLabel")
        header.addWidget(mode_label)
        self.analysis_mode.setMinimumWidth(210)
        header.addWidget(self.analysis_mode)
        header.addSpacing(16)
        project_box = QVBoxLayout()
        project_box.setSpacing(2)
        project_buttons = QHBoxLayout()
        project_buttons.setSpacing(4)
        for w in (btn_new, btn_open_proj, btn_save_proj, self.recent_button):
            project_buttons.addWidget(w)
        project_box.addLayout(project_buttons)
        project_box.addWidget(self.project_label, 0, Qt.AlignRight)
        header.addLayout(project_box)
        brand_box = QFrame()
        brand_box.setObjectName("header")
        brand_box.setLayout(header)

        self._try_load_logo()

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        self.summary_text = QTextEdit()
        self.summary_text.setReadOnly(True)
        self.summary_cards = SummaryCards()
        summary_page = QWidget()
        summary_layout = QVBoxLayout(summary_page)
        summary_layout.setContentsMargins(8, 8, 8, 8)
        summary_layout.addWidget(self.summary_cards)
        full_title = QLabel("Full summary")
        full_title.setObjectName("sectionTitle")
        summary_layout.addWidget(full_title)
        summary_layout.addWidget(self.summary_text, 1)
        self.summary_page = summary_page

        # QC table
        self.qc_table = QTableWidget(0, 6)
        self.qc_table.setHorizontalHeaderLabels(
            ["Window", "Dataset", "Missing %", "Gate %", "Status", "Notes"]
        )
        self.qc_table.horizontalHeader().setStretchLastSection(True)
        self.qc_table.setAlternatingRowColors(True)

        # Temp stats table
        self.temp_stats_table = QTableWidget(0, 4)
        self.temp_stats_table.setHorizontalHeaderLabels(
            ["Probe", "Min (°C)", "Mean (°C)", "Max (°C)"]
        )
        self.temp_stats_table.horizontalHeader().setStretchLastSection(True)

        temp_stats_page = QWidget()
        temp_stats_layout = QVBoxLayout(temp_stats_page)
        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Window:"))
        selector_row.addWidget(self.temp_stats_window)
        selector_row.addStretch(1)
        temp_stats_layout.addLayout(selector_row)
        temp_stats_layout.addWidget(self.temp_stats_table)

        self.log = QTextEdit()
        self.log.setReadOnly(True)

        # Energy label tab
        energy_page = QWidget()
        energy_layout = QVBoxLayout(energy_page)
        self.energy_header = QLabel("")
        self.energy_header.setWordWrap(True)
        self.energy_header.setStyleSheet("color:#333; font-weight:600;")
        energy_layout.addWidget(self.energy_header)
        self.energy_table = QTableWidget(1, 7)
        self.energy_table.setHorizontalHeaderLabels(
            ["AEC (kWh/yr)", "Volume (L)", "M", "N", "SAEC", "EEI (%)", "Label"]
        )
        self.energy_table.horizontalHeader().setStretchLastSection(True)
        self.energy_table.setAlternatingRowColors(True)
        self.energy_table.verticalHeader().setVisible(False)
        energy_layout.addWidget(self.energy_table)
        energy_layout.addStretch(1)

        # Plot tabs
        self.plots_tabs = QTabWidget()
        self.plots_electrical = PlotBrowser()
        self.plots_food = PlotBrowser()
        self.plots_ambient = PlotBrowser()
        self.plots_tabs.addTab(self.plots_electrical, "Electrical")
        self.plots_tabs.addTab(self.plots_food, "Food temperature")
        self.plots_tabs.addTab(self.plots_ambient, "Ambient")

        self.tabs.addTab(summary_page, "Summary")
        self.tabs.addTab(self.plots_tabs, "Plots")
        self.tabs.addTab(energy_page, "Energy label")
        self.tabs.addTab(temp_stats_page, "Temp stats")
        self.tabs.addTab(self.qc_table, "QC")
        self.tabs.addTab(self.log, "Logs")

        # Refrigeration diagnostics: own input form and results tab
        self.diag_plots = PlotBrowser()
        self.diagnostics = DiagnosticsPanel(
            log=self.log_line,
            on_plots=lambda plots: self.diag_plots.set_plots(plots, self._open_plot_viewer),
        )
        self.diagnostics.results.add_tab(self.diag_plots, "Plots")
        self.probe_cal = ProbeCalibrationBox(self._probe_columns)
        self.tabs.insertTab(0, self.diagnostics.results, "Diagnostics")
        self.report_inputs = ReportInputs()
        self.report_results = ReportResults()
        self.report_results.photo_requested.connect(self.add_report_photo)
        self.tabs.insertTab(0, self.report_results, "Report")
        self.batch_inputs = BatchInputs()
        self.batch_results = BatchResults()
        self.tabs.insertTab(0, self.batch_results, "Batch")
        self.batch_inputs.btn_scan.clicked.connect(self.scan_batch)
        self.batch_results.report_requested.connect(self.report_from_batch)

        # ---- Step pages (left) ----
        file_box = QGroupBox("Test files")
        file_form = QFormLayout(file_box)
        temp_row = QHBoxLayout()
        temp_row.addWidget(self.temp_path, 1)
        temp_row.addWidget(btn_temp)
        file_form.addRow("Temp/RH CSV:", temp_row)
        power_row = QHBoxLayout()
        power_row.addWidget(self.power_path, 1)
        power_row.addWidget(btn_power)
        file_form.addRow("Power TXT:", power_row)
        out_row = QHBoxLayout()
        out_row.addWidget(self.out_dir, 1)
        out_row.addWidget(btn_out)
        file_form.addRow("Output folder:", out_row)
        self.temp_path.setPlaceholderText("drop or browse: temperature/RH CSV")
        self.power_path.setPlaceholderText("drop or browse: power analyser TXT")

        test_box = QGroupBox("Test")
        test_form = QFormLayout(test_box)
        test_form.addRow("Test start (local):", self.test_start)
        test_form.addRow("Timezone:", self.tz)
        test_form.addRow("Product:", self.product_combo)
        test_form.addRow("", self.product_hint)

        test_page = QWidget()
        test_layout = QVBoxLayout(test_page)
        test_layout.setContentsMargins(0, 0, 4, 0)
        test_layout.addWidget(file_box)
        test_layout.addWidget(test_box)
        test_layout.addStretch(1)

        diag_scroll = QScrollArea()
        diag_scroll.setWidgetResizable(True)
        diag_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        diag_scroll.setWidget(self.diagnostics.inputs)
        self.left_stack = QStackedWidget()  # Test step: standard form | diagnostics form
        self.left_stack.addWidget(self._scroll(test_page))
        self.left_stack.addWidget(diag_scroll)
        self.left_stack.addWidget(self._scroll(self.report_inputs))
        self.left_stack.addWidget(self._scroll(self.batch_inputs))

        cal_page = QWidget()
        cal_layout = QVBoxLayout(cal_page)
        cal_layout.setContentsMargins(0, 0, 4, 0)
        cal_layout.addWidget(self.probe_cal)
        cal_hint = QLabel(
            "Choose the annual calibration workbook and the chamber the test ran in, then "
            "assign probe IDs to the temperature columns. Logged data is already corrected by "
            "the logger; the calibration adds per-probe limits and warnings. Manual offsets "
            "(±0.5 K max) change the data."
        )
        cal_hint.setWordWrap(True)
        cal_hint.setObjectName("hint")
        cal_layout.addWidget(cal_hint)
        cal_layout.addStretch(1)

        settings_box = QGroupBox("Settings")
        settings_form = QFormLayout(settings_box)
        settings_form.addRow("Max missing % (gate):", self.coverage_max_missing_percent)
        settings_form.addRow("Probe distance (m):", self.probe_distance_m)
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("Advanced settings")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.advanced_toggle.setArrowType(Qt.RightArrow)
        self.advanced_box = QGroupBox("Advanced")
        adv_form = QFormLayout(self.advanced_box)
        adv_form.addRow("Resample seconds:", self.resample_seconds)
        adv_form.addRow("Compressor ON threshold (W):", self.compressor_threshold)
        adv_form.addRow(QLabel("Ambient columns (auto-detected; override if needed):"))
        adv_form.addRow("Ta (room):", self.combo_ta)
        adv_form.addRow("Ground:", self.combo_ground)
        adv_form.addRow("Ceiling:", self.combo_ceiling)
        adv_form.addRow("RH:", self.combo_rh)
        adv_form.addRow("", btn_load_cols)
        self.advanced_box.setVisible(False)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)

        settings_page = QWidget()
        settings_layout = QVBoxLayout(settings_page)
        settings_layout.setContentsMargins(0, 0, 4, 0)
        settings_layout.addWidget(settings_box)
        settings_layout.addWidget(self.advanced_toggle)
        settings_layout.addWidget(self.advanced_box)
        settings_layout.addStretch(1)

        self.step_pages = QStackedWidget()
        self.step_pages.addWidget(self.left_stack)
        self.step_pages.addWidget(self._scroll(cal_page))
        self.step_pages.addWidget(self._scroll(settings_page))

        self.steps = QListWidget()
        self.steps.setObjectName("steps")
        self.steps.setFixedWidth(150)
        for _ in range(3):
            QListWidgetItem(self.steps)
        self.steps.currentRowChanged.connect(self.step_pages.setCurrentIndex)
        self.steps.setCurrentRow(0)

        # ---- Run bar (bottom, full width) ----
        self.jobs = JobRunner(self)
        self.run_status = RunStatus()
        self.jobs.started.connect(self._on_job_started)
        self.jobs.progress.connect(self.run_status.update_progress)
        self.jobs.progress.connect(lambda _f, stage: self.log_line(f"- {stage}"))
        self.jobs.failed.connect(self._on_job_failed)
        run_bar = QFrame()
        run_bar.setObjectName("runBar")
        run_layout = QHBoxLayout(run_bar)
        run_layout.setContentsMargins(10, 6, 10, 6)
        run_layout.addWidget(btn_run)
        run_layout.addWidget(self.btn_diagnose)
        run_layout.addSpacing(12)
        run_layout.addWidget(self.run_status, 1)
        run_layout.addWidget(btn_open)

        # ---- Assemble ----
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(8, 6, 8, 6)
        root_layout.addWidget(brand_box)

        left_container = QWidget()
        left_panel = QHBoxLayout(left_container)
        left_panel.setContentsMargins(0, 0, 0, 0)
        left_panel.setSpacing(8)
        left_panel.addWidget(self.steps)
        left_panel.addWidget(self.step_pages, 1)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(left_container)
        self.main_splitter.addWidget(self.tabs)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([560, 720])
        root_layout.addWidget(self.main_splitter, 1)
        root_layout.addWidget(run_bar)

        # Step ticks follow the inputs; files can be dropped anywhere on the window.
        for edit in (
            self.temp_path,
            self.power_path,
            self.test_start,
            self.probe_cal.workbook,
            self.diagnostics.inputs.power_file,
            self.diagnostics.inputs.temp_file,
        ):
            edit.textChanged.connect(self._update_steps)
        self.probe_cal.chamber.currentTextChanged.connect(self._update_steps)
        self.probe_cal.changed.connect(self._update_steps)
        self.report_inputs.changed.connect(self._update_steps)
        self.batch_inputs.changed.connect(self._update_steps)
        self.report_inputs.changed.connect(self._refresh_report_checklist)
        self.setAcceptDrops(True)
        self._project_path: Path | None = None
        self._on_analysis_mode_changed()

    def _on_analysis_mode_changed(self) -> None:
        mode = self.analysis_mode.currentData() or "bsen22041"
        is_bsen = mode == "bsen22041"
        is_temp = mode == "temperature"
        is_electrical = mode == "electrical"
        is_diag = mode == "diagnostics"
        is_report = mode == "report"
        is_batch = mode == "batch"

        self.left_stack.setCurrentIndex(3 if is_batch else 2 if is_report else 1 if is_diag else 0)
        self.btn_diagnose.setVisible(is_bsen)
        self.btn_run.setText(
            "Generate report" if is_report else "Run batch" if is_batch else "Run analysis"
        )
        self._set_step_enabled(1, not (is_electrical or is_report))
        self._set_step_enabled(2, not (is_diag or is_report))
        self.steps.setCurrentRow(0)
        self._update_steps()
        special = {
            self.tabs.indexOf(self.diagnostics.results): is_diag,
            self.tabs.indexOf(self.report_results): is_report,
            self.tabs.indexOf(self.batch_results): is_batch,
        }
        standard = not (is_diag or is_report or is_batch)
        log_index = self.tabs.indexOf(self.log)
        for i in range(self.tabs.count()):
            self.tabs.setTabVisible(i, i == log_index or special.get(i, standard))
        if is_diag:
            self.tabs.setCurrentWidget(self.diagnostics.results)
        elif is_batch:
            self.tabs.setCurrentWidget(self.batch_results)
        elif is_report:
            self.tabs.setCurrentWidget(self.report_results)
            self._refresh_report_checklist()
        elif self.tabs.currentIndex() in special:
            self.tabs.setCurrentWidget(self.summary_page)
        if is_report or is_batch:
            left, right = self.main_splitter.sizes()
            if left < 700:  # these forms need more room than the analysis forms
                self.main_splitter.setSizes([700, max(left + right - 700, 400)])

        self.temp_path.setEnabled(is_bsen or is_temp)
        self.power_path.setEnabled(is_bsen or is_electrical)
        self.test_start.setEnabled(is_bsen)
        self.product_combo.setEnabled(is_bsen)
        self.resample_seconds.setEnabled(is_bsen or is_electrical or is_batch)
        self.compressor_threshold.setEnabled(is_bsen or is_electrical or is_batch)
        self.coverage_max_missing_percent.setEnabled(is_bsen or is_batch)
        self.probe_distance_m.setEnabled(is_bsen or is_batch)
        for combo in (self.combo_ta, self.combo_ground, self.combo_ceiling, self.combo_rh):
            combo.setEnabled(is_bsen or is_temp)

        if is_bsen:
            self.setWindowTitle("ADE Insight — BS EN 22041")
            self.brand_subtitle.setText(
                "Test results analyser for report-ready outputs (BS EN 22041)"
            )
        elif is_diag:
            self.setWindowTitle("ADE Insight — Refrigeration diagnostics")
            self.brand_subtitle.setText(
                "System diagnostics from the test's power, temperature and pressure logs"
            )
        elif is_batch:
            self.setWindowTitle("ADE Insight — Batch BS EN 22041")
            self.brand_subtitle.setText("Analyse every test in a folder of logs")
        elif is_report:
            self.setWindowTitle("ADE Insight — Product test report")
            self.brand_subtitle.setText("ISO 22041 Word/PDF report from BS EN 22041 runs")
        elif is_temp:
            self.setWindowTitle("ADE Insight — Temperature analysis")
            self.brand_subtitle.setText("Standalone temperature and humidity analysis")
        else:
            self.setWindowTitle("ADE Insight — Electrical analysis")
            self.brand_subtitle.setText("Standalone electrical and compressor cycling analysis")

    # ---------------------------
    # Layout helpers
    # ---------------------------
    @staticmethod
    def _scroll(page: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    def _toggle_advanced(self, on: bool) -> None:
        self.advanced_box.setVisible(on)
        self.advanced_toggle.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

    def _set_step_enabled(self, row: int, enabled: bool) -> None:
        item = self.steps.item(row)
        flags = item.flags()
        item.setFlags(flags | Qt.ItemIsEnabled if enabled else flags & ~Qt.ItemIsEnabled)

    def _set_summary_badge(self, warnings: int) -> None:
        i = self.tabs.indexOf(self.summary_page)
        self.tabs.setTabText(i, f"Summary  ⚠ {warnings}" if warnings else "Summary")

    def _update_steps(self, *_: object) -> None:
        """Step list: ✓ when the step's required inputs are filled in."""
        mode = self.analysis_mode.currentData() or "bsen22041"

        def ok(path: str) -> bool:
            return bool(path.strip()) and Path(path.strip()).is_file()

        if mode == "batch":
            scan = self.batch_inputs.scan
            pairs = len(scan.pairs) if scan else 0
            first = f"{pairs} pair(s) ✓" if pairs else "required"
            cal = self.probe_cal
            cal_note = (
                f"Chamber {cal.chamber.currentText()}"
                if cal.workbook.text().strip() and cal.chamber.currentText()
                else "optional"
            )
            labels = [
                ("1  Batch", first),
                ("2  Calibration", cal_note),
                ("3  Settings", "defaults"),
            ]
            for row, (title, note) in enumerate(labels):
                self.steps.item(row).setText(f"{title}\n     {note}")
            return
        if mode == "report":
            n, runs = len(self.report_inputs.tests), self.report_inputs.runs_added()
            for row, (title, note) in enumerate(
                [
                    (
                        "1  Report",
                        f"{runs} of {n} runs" if self.report_inputs.ready() else "required",
                    ),
                    ("2  Calibration", "n/a"),
                    ("3  Settings", "n/a"),
                ]
            ):
                self.steps.item(row).setText(f"{title}\n     {note}")
            return
        if mode == "diagnostics":
            d = self.diagnostics.inputs
            test_done = d.mode() != SOURCE_FILES or (
                ok(d.power_file.text()) and ok(d.temp_file.text())
            )
        else:
            need_temp = mode in {"bsen22041", "temperature"}
            need_power = mode in {"bsen22041", "electrical"}
            test_done = (not need_temp or ok(self.temp_path.text())) and (
                not need_power or ok(self.power_path.text())
            )
            if mode == "bsen22041":
                test_done = test_done and bool(self.test_start.text().strip())
        cal = self.probe_cal
        cal_set = bool(cal.workbook.text().strip() and cal.chamber.currentText())
        cal_note = (
            f"Chamber {cal.chamber.currentText()}"
            if cal_set
            else ("offsets" if cal.manual else "optional")
        )
        labels = [
            ("1  Test", "✓" if test_done else "required"),
            ("2  Calibration", cal_note),
            ("3  Settings", "defaults"),
        ]
        for row, (title, note) in enumerate(labels):
            self.steps.item(row).setText(f"{title}\n     {note}")

    # ---------------------------
    # Projects
    # ---------------------------
    def _project_widgets(self) -> dict[str, QWidget]:
        return {
            "analysis_mode": self.analysis_mode,
            "temp_file": self.temp_path,
            "power_file": self.power_path,
            "out_dir": self.out_dir,
            "test_start": self.test_start,
            "tz": self.tz,
            "product": self.product_combo,
            "resample_seconds": self.resample_seconds,
            "compressor_on_threshold_w": self.compressor_threshold,
            "coverage_max_missing_percent": self.coverage_max_missing_percent,
            "probe_distance_m": self.probe_distance_m,
            "ta_col": self.combo_ta,
            "ground_col": self.combo_ground,
            "ceiling_col": self.combo_ceiling,
            "rh_col": self.combo_rh,
        }

    def project_state(self) -> dict[str, Any]:
        return {
            "inputs": capture(self._project_widgets()),
            "calibration": self.probe_cal.state(),
            "diagnostics": self.diagnostics.inputs.state(),
            "report": self.report_inputs.spec().to_dict(),
            "batch": self.batch_inputs.state(),
        }

    def apply_project_state(self, data: dict[str, Any]) -> list[str]:
        """Load a project's values into the window; returns notes on anything not applied."""
        inputs = dict(data.get("inputs") or {})
        notes = []
        mode = inputs.pop("analysis_mode", None)
        if mode is not None and not set_widget_value(self.analysis_mode, mode):
            notes.append(f"unknown analysis mode '{mode}'")
        temp = inputs.get("temp_file")
        if temp and Path(temp).is_file():
            self._test_start_user_set = True  # keep the saved test start
            self.temp_path.setText(temp)
            self.load_columns_from_temp(quiet=True)
        skipped = restore(self._project_widgets(), inputs)
        notes += [f"input '{k}'" for k in skipped]
        notes += self.probe_cal.set_state(data.get("calibration") or {})
        notes += self.diagnostics.inputs.set_state(data.get("diagnostics") or {})
        if isinstance(data.get("batch"), dict):
            notes += self.batch_inputs.set_state(data["batch"])
        if isinstance(data.get("report"), dict):
            try:
                self.report_inputs.set_spec(ReportSpec.from_dict(data["report"]))
            except (TypeError, ValueError) as e:
                notes.append(f"report details ({e})")
        for key, value in inputs.items():
            if key.endswith("_file") and value and not Path(value).is_file():
                notes.append(f"file not found: {value}")
        self._update_steps()
        return notes

    def new_project(self) -> None:
        if (
            QMessageBox.question(self, "New project", "Clear all inputs for a new test?")
            != QMessageBox.Yes
        ):
            return
        for edit in (self.temp_path, self.power_path, self.test_start):
            edit.clear()
        self._test_start_user_set = False
        self.probe_cal.set_state({})
        self.diagnostics.inputs.set_state({"reset": True})
        self.report_inputs.set_spec(ReportSpec())
        self._project_path = None
        self.project_label.setText("Unsaved project")
        self._update_steps()

    def save_project(self, path: str | Path | None = None) -> Path | None:
        if path is None:
            start = str(self._project_path or Path(last_dir() or ".") / f"test{PROJECT_SUFFIX}")
            chosen, _ = QFileDialog.getSaveFileName(
                self, "Save project", start, f"ADE Insight project (*{PROJECT_SUFFIX})"
            )
            if not chosen:
                return None
            path = chosen
        saved = write_project(path, self.project_state())
        self._set_project(saved)
        self.run_status.label.setText(f"Project saved: {saved.name}")
        return saved

    def open_project(self, path: str | Path | None = None) -> bool:
        if path is None:
            chosen, _ = QFileDialog.getOpenFileName(
                self, "Open project", last_dir(), f"ADE Insight project (*{PROJECT_SUFFIX})"
            )
            if not chosen:
                return False
            path = chosen
        try:
            data = read_project(path)
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, "Open project", str(e))
            return False
        notes = self.apply_project_state(data)
        self._set_project(Path(path))
        if notes:
            QMessageBox.warning(self, "Open project", "Opened, but check:\n- " + "\n- ".join(notes))
        return True

    def _set_project(self, path: Path) -> None:
        self._project_path = path
        self.project_label.setText(f"Project: {path.name}")
        add_recent_project(path)
        remember_dir(path)

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        items = recent_projects()
        if not items:
            self.recent_menu.addAction("No recent projects").setEnabled(False)
        for p in items:
            self.recent_menu.addAction(Path(p).name, lambda p=p: self.open_project(p)).setToolTip(p)

    def _save_run_snapshot(self, run_dir: Path) -> None:
        """Every run folder gets the exact inputs that produced it (reopen to repeat)."""
        try:
            write_project(Path(run_dir) / f"inputs{PROJECT_SUFFIX}", self.project_state())
        except OSError as e:
            self.log_line(f"Could not save the run's project snapshot: {e}")

    # ---------------------------
    # Drag and drop
    # ---------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        placed = [
            msg
            for url in event.mimeData().urls()
            if url.isLocalFile() and (msg := self.place_file(Path(url.toLocalFile())))
        ]
        if placed:
            self.run_status.label.setText("Added: " + "; ".join(placed))
            remember_dir(Path(event.mimeData().urls()[0].toLocalFile()))
        event.acceptProposedAction()

    def place_file(self, path: Path) -> str | None:
        """Put a dropped file in the right input for the current mode. Returns what was set."""
        suffix = path.suffix.lower()
        if suffix == PROJECT_SUFFIX:
            return f"project {path.name}" if self.open_project(path) else None
        if suffix in {".xlsx", ".xlsm"}:
            self.probe_cal.workbook.setText(str(path))
            self.probe_cal._load_chambers()
            return f"calibration workbook {path.name}"
        is_diag = (self.analysis_mode.currentData() or "") == "diagnostics"
        d = self.diagnostics.inputs
        if suffix == ".txt":
            (d.power_file if is_diag else self.power_path).setText(str(path))
            return f"power log {path.name}"
        if suffix == ".csv":
            try:
                head = path.open(encoding="utf-8-sig", errors="replace").readline().lower()
            except OSError:
                return None
            if "pressure" in head:
                if not is_diag:
                    self.analysis_mode.setCurrentIndex(self.analysis_mode.findData("diagnostics"))
                d.pressure_file.setText(str(path))
                return f"pressure log {path.name}"
            (d.temp_file if is_diag else self.temp_path).setText(str(path))
            return f"temperature log {path.name}"
        return None

    def _probe_columns(self) -> list[str]:
        """Column names of the current temperature file, for the manual-offset probe list."""
        is_diag = (self.analysis_mode.currentData() or "") == "diagnostics"
        path = (
            self.diagnostics.inputs.temp_file.text() if is_diag else self.temp_path.text()
        ).strip()
        if not path or not Path(path).is_file():
            return []
        try:
            cols = pd.read_csv(path, nrows=0).columns
        except (OSError, ValueError):
            return []
        return [str(c) for c in cols if str(c).strip().lower() not in {"time", "date"}]

    def diagnose_this_test(self) -> None:
        """Switch to diagnostics with this test's files and its last-24 h window."""
        temp = self.temp_path.text().strip()
        power = self.power_path.text().strip()
        if not temp or not power:
            QMessageBox.information(
                self, "Diagnose this test", "Select the Temp/RH CSV and Power TXT first."
            )
            return
        tz = self.tz.text().strip() or "Europe/London"
        start = end = None
        try:
            t0 = pd.Timestamp(self.test_start.text().strip()).tz_localize(tz)
            start, end = t0 + pd.Timedelta(hours=24), t0 + pd.Timedelta(hours=48)
        except (ValueError, TypeError):
            self.log_line("Diagnose this test: test start not parsed; using the whole log.")
        self.diagnostics.inputs.set_test(power=power, temp=temp, start=start, end=end, tz=tz)
        self.analysis_mode.setCurrentIndex(self.analysis_mode.findData("diagnostics"))
        self.log_line(
            "Diagnostics prefilled from the BS EN test (last 24 h). Add the pressure log, "
            "refrigerant and airflow if available, then press Run."
        )

    # ---------------------------
    # Auto test-start helper methods (RESTORED as real methods)
    # ---------------------------
    def _snap_to_minute(self, t: dt.datetime) -> dt.datetime:
        return t.replace(second=0, microsecond=0)

    def _first_timestamp_in_temp_csv(self, path: str) -> dt.datetime | None:
        """
        Read the first timestamp robustly.
        Your temp CSV time is often Excel-days numeric, so reuse the project parser.
        """
        try:
            temp_df, _rep = parse_temp_rh_csv(
                Path(path),
                tz=self.tz.text().strip() or "Europe/London",
                numeric_time_is_utc=True,
                time_base="excel_days",
            )
        except (OSError, ValueError, KeyError):
            return None

        if "time" not in temp_df.columns:
            return None

        s = pd.to_datetime(temp_df["time"], errors="coerce").dropna()
        if s.empty:
            return None

        return s.iloc[0].to_pydatetime()

    def _last_timestamp_in_power_file(self, path: str) -> dt.datetime | None:
        pat = re.compile(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})")
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()[-200:]
        except OSError:
            return None

        for line in reversed(lines):
            m = pat.search(line)
            if m:
                try:
                    return dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
        return None

    def _maybe_autofill_test_start(self) -> None:
        if getattr(self, "_test_start_user_set", False):
            return

        temp_path = self.temp_path.text().strip()
        if not temp_path:
            return

        first = self._first_timestamp_in_temp_csv(temp_path)
        if first is None:
            return

        guess = self._snap_to_minute(first + dt.timedelta(hours=24))

        power_path = self.power_path.text().strip()
        if power_path:
            last_power = self._last_timestamp_in_power_file(power_path)
            if last_power and (guess + dt.timedelta(hours=48) > last_power):
                guess = self._snap_to_minute(last_power - dt.timedelta(hours=48))

        self.test_start.setText(guess.strftime("%Y-%m-%d %H:%M:%S"))

    # ---------------------------
    # Styling / logo
    # ---------------------------
    def _apply_stylesheet(self) -> None:
        qss_path = gui_resource_path("style.qss")
        if qss_path.exists():
            # QSS url() paths resolve against the CWD, so substitute the absolute assets dir.
            assets = gui_resource_path("assets").as_posix()
            qss = qss_path.read_text(encoding="utf-8").replace("@ASSETS@", assets)
            self.setStyleSheet(qss)

    def _try_load_logo(self) -> None:
        candidate = gui_resource_path("assets", "adande_logo.png")
        if candidate.exists():
            pix = QPixmap(str(candidate))
            if not pix.isNull():
                scaled = pix.scaled(
                    self.logo.width(),
                    self.logo.height(),
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )
                self.logo.setPixmap(scaled)
                return
        self.logo.setText("ADE")
        self.logo.setStyleSheet("color:#333; font-weight:900; font-size:18pt;")

    # ---------------------------
    # Helpers
    # ---------------------------
    def log_line(self, s: str) -> None:
        self.log.append(s)

    def pick_temp(self) -> None:
        fn, _ = QFileDialog.getOpenFileName(
            self, "Select temperature/RH CSV", "", "CSV files (*.csv);;All files (*)"
        )
        if fn:
            self.temp_path.setText(fn)
            self._maybe_autofill_test_start()

    def pick_power(self) -> None:
        fn, _ = QFileDialog.getOpenFileName(
            self, "Select power TXT", "", "Text files (*.txt);;All files (*)"
        )
        if fn:
            self.power_path.setText(fn)  # FIXED (was incorrectly setting temp_path)
            self._maybe_autofill_test_start()

    def pick_out_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select output directory")
        if d:
            self.out_dir.setText(d)

    def open_output_folder(self) -> None:
        if not self._last_run_dir:
            QMessageBox.information(self, "No output", "Run ADE Insight first to generate output.")
            return
        import os
        import subprocess

        p = str(self._last_run_dir)
        if sys.platform.startswith("win"):
            os.startfile(p)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", p], check=False)
        else:
            subprocess.run(["xdg-open", p], check=False)

    def _combo_set(self, combo: QComboBox, items: list[str], preferred: str | None) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("(auto)", "")
        for it in items:
            combo.addItem(it, it)
        if preferred:
            idx = combo.findData(preferred)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def load_columns_from_temp(self, *_: object, quiet: bool = False) -> None:
        """Fill the ambient column overrides from the temperature file's header row."""
        temp = self.temp_path.text().strip()
        if not temp or not Path(temp).is_file():
            if not quiet:
                QMessageBox.critical(self, "Missing input", "Select a valid Temp/RH CSV first.")
            return
        try:
            cols = [
                str(c)
                for c in pd.read_csv(temp, nrows=0, encoding="utf-8-sig").columns
                if str(c).strip().lower() not in {"time", "date"}
                and not str(c).startswith("Unnamed")
            ]
        except (OSError, ValueError) as e:
            if not quiet:
                QMessageBox.critical(self, "Error", f"Failed to load columns:\n{e}")
            self.log_line(f"ERROR loading columns: {e}")
            return

        def find_pref(keys: list[str]) -> str | None:
            for c in cols:
                name = c.strip().lower()
                if any(k in name for k in keys):
                    return c
            return None

        pref_ta = find_pref(["ta"]) or (
            "ROOM TEMP 1"
            if "ROOM TEMP 1" in cols
            else find_pref(["room temp", "ambient temp", "air temp"])
        )
        pref_g = "Ground" if "Ground" in cols else find_pref(["ground"])
        pref_c = "Ceiling" if "Ceiling" in cols else find_pref(["ceiling"])
        pref_rh = (
            "ROOM HUMIDITY 1" if "ROOM HUMIDITY 1" in cols else find_pref(["humidity", " rh", "rh"])
        )
        self._combo_set(self.combo_ta, cols, pref_ta)
        self._combo_set(self.combo_ground, cols, pref_g)
        self._combo_set(self.combo_ceiling, cols, pref_c)
        self._combo_set(self.combo_rh, cols, pref_rh)
        if not quiet:
            self.run_status.label.setText(f"Ambient columns loaded ({len(cols)} columns).")

    def _open_plot_viewer(self, title: str, path: Path) -> None:
        try:
            dlg = MatplotlibImageDialog(title, path)
            dlg.exec()
        except Exception as e:  # noqa: BLE001 - top-level UI handler reports the error
            QMessageBox.critical(self, "Plot viewer error", f"Failed to open plot:\n{e}")
            self.log_line(f"Plot viewer ERROR ({path}): {e}")

    # ---------------------------
    # QC helpers
    # ---------------------------
    def _set_row_color(self, row: int, status: str) -> None:
        if status == "PASS":
            bg = Qt.green
            fg = Qt.black
        elif status == "WARN":
            bg = Qt.yellow
            fg = Qt.black
        else:
            bg = Qt.red
            fg = Qt.white

        for c in range(self.qc_table.columnCount()):
            it = self.qc_table.item(row, c)
            if it:
                it.setBackground(bg)
                it.setForeground(fg)

    def _qc_add_row(
        self,
        window: str,
        dataset: str,
        missing_frac: float | None,
        gate_percent: float,
        status: str,
        notes: str,
    ) -> None:
        r = self.qc_table.rowCount()
        self.qc_table.insertRow(r)

        miss_str = "" if missing_frac is None else f"{missing_frac * 100:.2f}"
        _set_item(self.qc_table, r, 0, window)
        _set_item(self.qc_table, r, 1, dataset)
        _set_item(self.qc_table, r, 2, miss_str)
        _set_item(self.qc_table, r, 3, f"{gate_percent:.2f}")
        _set_item(self.qc_table, r, 4, status)
        _set_item(self.qc_table, r, 5, notes)

        self._set_row_color(r, status)

    # ---------------------------
    # Loading outputs into UI
    # ---------------------------
    def _read_json(self, p: Path) -> dict[str, Any] | None:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _load_run_outputs(
        self, run_dir: Path
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        summary_path = run_dir / "results" / "summary.json"
        summary = self._read_json(summary_path) if summary_path.exists() else None

        qc = None
        qc_candidates = (
            list(run_dir.glob("*qc.json"))
            + list(run_dir.glob("*_qc.json"))
            + list(run_dir.glob("**/*qc.json"))
        )
        qc_candidates.sort(key=lambda x: (0 if "aligned" in x.name else 1, len(str(x))))
        for c in qc_candidates:
            q = self._read_json(c)
            if isinstance(q, dict) and q:
                qc = q
                break

        return summary, qc

    def _format_summary_text(self, summary: dict[str, Any]) -> str:
        lines: list[str] = []
        analysis_type = summary.get("analysis_type") or "bsen22041"
        title = {
            "temperature": "ADE Insight — Temperature analysis",
            "electrical": "ADE Insight — Electrical analysis",
        }.get(str(analysis_type), "ADE Insight — BS EN 22041")
        lines.append(title)
        lines.append("")
        cal_lines = format_calibration_lines(summary.get("probe_calibration"))
        if cal_lines:
            lines += [*cal_lines, ""]
        if summary.get("input_file"):
            lines.append(f"Input: {summary.get('input_file', '')}")
        if summary.get("test_start"):
            lines.append(f"Test start: {summary.get('test_start', '')}")
        lines.append(f"Timezone: {summary.get('tz', '')}")
        if summary.get("resample_seconds"):
            lines.append(f"Resample: {summary.get('resample_seconds', '')} s")
        time_payload = summary.get("time") or {}
        if isinstance(time_payload, dict) and time_payload:
            lines.append(f"Start: {time_payload.get('start', '')}")
            lines.append(f"End: {time_payload.get('end', '')}")
            lines.append(f"Duration (h): {time_payload.get('duration_hours', '')}")
        if analysis_type == "temperature":
            overall = summary.get("overall") or {}
            cols = (summary.get("columns") or {}).get("selected_probes", [])
            lines.append("")
            lines.append("Temperature")
            lines.append(f"- Selected probes: {', '.join(cols) if cols else ''}")
            lines.append(f"- Min (°C): {overall.get('min', '')}")
            lines.append(f"- Mean (°C): {overall.get('mean', '')}")
            lines.append(f"- Max (°C): {overall.get('max', '')}")
            return "\n".join(lines)
        lines.append("")

        designation = summary.get("test_designation") or ""
        climate = summary.get("climate_class") or ""
        food_class = summary.get("food_class") or ""

        if designation or climate or food_class:
            lines.append("Test classification")
            if designation:
                lines.append(f"- Designation: {designation}")
            if climate:
                lines.append(f"- Climate class: {climate}")
            if food_class:
                lines.append(f"- Food class: {food_class}")
            amb = summary.get("ambient_means") or {}
            if isinstance(amb, dict):
                t = amb.get("temp_c")
                rh = amb.get("rh_percent")
                if t is not None or rh is not None:
                    lines.append(f"- Ambient means: {t:.2f} °C, {rh:.2f} %RH")
            lines.append("")

        pr = summary.get("power_results", {}) or {}
        if pr:
            heading = (
                "Electrical" if analysis_type == "electrical" else "Electrical (test_last_24h)"
            )
            lines.append(heading)
            lines.append(f"- kWh/day: {pr.get('kwh_per_day', '')}")
            if pr.get("excluded_hours"):
                lines.append(
                    f"- Defrost heater excluded from ON/OFF and runtime: "
                    f"{pr['excluded_hours'] * 60:.0f} min (included in kWh)"
                )
            lines.append(f"- Mean power ON (W): {pr.get('mean_power_on_w', '')}")
            lines.append(f"- Mean power OFF (W): {pr.get('mean_power_off_w', '')}")
            lines.append(f"- Runtime (%): {pr.get('runtime_percent', '')}")
            lines.append(f"- Mean current (A): {pr.get('mean_current_a', '')}")
            lines.append(f"- Mean current ON (A): {pr.get('mean_current_on_a', '')}")
            lines.append(f"- Mean current OFF (A): {pr.get('mean_current_off_a', '')}")
            lines.append(f"- Mean PF: {pr.get('mean_power_factor', '')}")
            lines.append(f"- Mean PF ON: {pr.get('mean_power_factor_on', '')}")
            lines.append(f"- Mean PF OFF: {pr.get('mean_power_factor_off', '')}")
            cycles = summary.get("cycle_stats") or {}
            if isinstance(cycles, dict) and cycles:
                lines.append(f"- Starts: {cycles.get('starts', '')}")
                lines.append(f"- Starts/hour: {cycles.get('starts_per_hour', '')}")
                lines.append(f"- Mean ON time (s): {cycles.get('mean_on_seconds', '')}")
                lines.append(f"- Mean OFF time (s): {cycles.get('mean_off_seconds', '')}")
            lines.append("")

        ag = summary.get("ambient_gradient", None)
        if isinstance(ag, dict) and ag:
            lines.append("Ambient gradient (test_48h)")
            lines.append(f"- Gradient (°C/m): {ag.get('gradient_c_per_m', '')}")
            lines.append(f"- Ceiling mean (°C): {ag.get('ceiling_mean_c', '')}")
            lines.append(f"- Ground mean (°C): {ag.get('ground_mean_c', '')}")
            lines.append(f"- Distance (m): {ag.get('distance_m', '')}")
            lines.append("")

        warns = summary.get("warnings", {}) or {}
        qc_warns: list[str] = []
        if isinstance(warns, dict):
            qc_warns = warns.get("qc", []) or []
        if qc_warns:
            lines.append("QC warnings:")
            for w in qc_warns:
                lines.append(f"- {w}")
            lines.append("")

        return "\n".join(lines)

    def _populate_qc_table(self, summary: dict[str, Any] | None, qc: dict[str, Any] | None) -> None:
        self.qc_table.setRowCount(0)

        if summary and summary.get("analysis_type") in {"temperature", "electrical"}:
            return

        temp_missing: dict[str, float] = {}
        power_missing: dict[str, float] = {}

        if summary and isinstance(summary.get("coverage_missing_frac"), dict):
            cov = summary["coverage_missing_frac"]
            if isinstance(cov.get("temp"), dict):
                temp_missing = {k: float(v) for k, v in cov["temp"].items()}
            if isinstance(cov.get("power"), dict):
                power_missing = {k: float(v) for k, v in cov["power"].items()}

        if qc and not temp_missing and isinstance(qc.get("temp_missing_frac"), dict):
            temp_missing = {k: float(v) for k, v in qc["temp_missing_frac"].items()}
        if qc and not power_missing and isinstance(qc.get("power_missing_frac"), dict):
            power_missing = {k: float(v) for k, v in qc["power_missing_frac"].items()}

        gate_percent = float(self.coverage_max_missing_percent.value())
        gate_frac = gate_percent / 100.0

        required_temp = {"stable_24h", "test_48h", "test_first_24h", "test_last_24h"}
        required_power = {"test_last_24h"}
        warn_power = {"test_48h", "test_first_24h"}

        windows = sorted(
            set(temp_missing.keys()) | set(power_missing.keys()) | required_temp | required_power
        )

        for w in windows:
            # TEMP
            t = temp_missing.get(w, None)
            if w in required_temp:
                if t is None:
                    self._qc_add_row(
                        w, "Temp", None, gate_percent, "FAIL", "Missing window or no data"
                    )
                elif t <= gate_frac:
                    self._qc_add_row(w, "Temp", t, gate_percent, "PASS", "")
                else:
                    self._qc_add_row(w, "Temp", t, gate_percent, "FAIL", "Over coverage gate")
            else:
                if t is not None:
                    self._qc_add_row(w, "Temp", t, gate_percent, "PASS", "Info")

            # POWER
            p = power_missing.get(w, None)
            if w in required_power:
                if p is None:
                    self._qc_add_row(
                        w, "Power", None, gate_percent, "FAIL", "Missing window or no data"
                    )
                elif p <= gate_frac:
                    self._qc_add_row(w, "Power", p, gate_percent, "PASS", "")
                else:
                    self._qc_add_row(w, "Power", p, gate_percent, "FAIL", "Over coverage gate")
            elif w in warn_power:
                if p is None:
                    self._qc_add_row(
                        w, "Power", None, gate_percent, "WARN", "No data for this window"
                    )
                elif p <= gate_frac:
                    self._qc_add_row(w, "Power", p, gate_percent, "PASS", "")
                else:
                    self._qc_add_row(w, "Power", p, gate_percent, "WARN", "Over gate (warn-only)")
            else:
                if p is not None:
                    status = "PASS" if p <= gate_frac else "WARN"
                    note = "Info" if status == "PASS" else "Over gate (info)"
                    self._qc_add_row(w, "Power", p, gate_percent, status, note)

        self.qc_table.resizeColumnsToContents()
        self.qc_table.horizontalHeader().setStretchLastSection(True)

    def _refresh_temp_stats_table(self) -> None:
        if not self._last_summary:
            self.temp_stats_table.setRowCount(0)
            return

        win = self.temp_stats_window.currentData()
        ts = self._last_summary.get("temp_summary", {})
        win_payload = ts.get(win, {})
        per_probe = win_payload.get("per_probe", {}) if isinstance(win_payload, dict) else {}

        probes = sorted(per_probe.keys(), key=lambda x: (len(x), x))
        self.temp_stats_table.setRowCount(len(probes))
        for r, probe in enumerate(probes):
            stats = per_probe.get(probe, {})
            _set_item(self.temp_stats_table, r, 0, str(probe))
            _set_item(self.temp_stats_table, r, 1, f"{float(stats.get('min', float('nan'))):.2f}")
            _set_item(self.temp_stats_table, r, 2, f"{float(stats.get('mean', float('nan'))):.2f}")
            _set_item(self.temp_stats_table, r, 3, f"{float(stats.get('max', float('nan'))):.2f}")
        self.temp_stats_table.resizeColumnsToContents()

    def _update_plot_tabs(self, plots: dict[str, str | None]) -> None:
        electrical_keys = {"power", "voltage", "current"}
        food_keys = {
            "food_stable",
            "food_last",
            "food_stable_mmm",
            "food_last_mmm",
            "probes",
        }
        ambient_keys = {"ambient"}

        def build(keys: set[str]) -> list[tuple[str, Path]]:
            out: list[tuple[str, Path]] = []
            for k in sorted(keys):
                p = plots.get(k)
                if p:
                    pp = Path(p)
                    if pp.exists():
                        out.append((k, pp))
            return out

        self.plots_electrical.set_plots(build(electrical_keys), self._open_plot_viewer)
        self.plots_food.set_plots(build(food_keys), self._open_plot_viewer)
        self.plots_ambient.set_plots(build(ambient_keys), self._open_plot_viewer)

    def _fmt3(self, v: object) -> str:
        try:
            if v is None:
                return ""
            x = float(v)
            if math.isnan(x):
                return ""
            return f"{x:.3f}"
        except (TypeError, ValueError):
            return ""

    def _refresh_energy_label_table(self) -> None:
        designation = (self._last_summary or {}).get("test_designation") or ""
        prod = (self._last_summary or {}).get("product") or {}
        pname = prod.get("name") if isinstance(prod, dict) else ""
        cab = prod.get("cabinet_class") if isinstance(prod, dict) else ""

        header_bits = []
        if designation:
            header_bits.append(f"Designation: {designation}")
        if pname:
            header_bits.append(f"Product: {pname}")
        if cab:
            header_bits.append(f"Cabinet class: {cab}")
        self.energy_header.setText(" | ".join(header_bits))
        # Clear row
        for c in range(self.energy_table.columnCount()):
            _set_item(self.energy_table, 0, c, "")

        if not self._last_summary:
            return

        prod = self._last_summary.get("product")
        if not isinstance(prod, dict) or not prod or "warning" in prod:
            return

        _set_item(self.energy_table, 0, 0, self._fmt3(prod.get("AEC")))
        _set_item(self.energy_table, 0, 1, self._fmt3(prod.get("net_volume_l")))
        _set_item(self.energy_table, 0, 2, self._fmt3(prod.get("M")))
        _set_item(self.energy_table, 0, 3, self._fmt3(prod.get("N")))
        _set_item(self.energy_table, 0, 4, self._fmt3(prod.get("SAEC")))
        _set_item(self.energy_table, 0, 5, self._fmt3(prod.get("EEI_percent")))
        _set_item(self.energy_table, 0, 6, str(prod.get("label") or ""))
        self.energy_table.resizeColumnsToContents()

    # ---------------------------
    # Run
    # ---------------------------
    def run_pipeline(self) -> None:
        temp = self.temp_path.text().strip()
        power = self.power_path.text().strip()
        out_dir = self.out_dir.text().strip()
        test_start = self.test_start.text().strip()
        tz = self.tz.text().strip()

        mode = self.analysis_mode.currentData() or "bsen22041"

        try:
            calibration = None if mode == "electrical" else self.probe_cal.calibration()
        except ValueError as e:
            QMessageBox.critical(self, "Probe calibration", str(e))
            return

        if self.jobs.is_running():
            return

        if mode == "report":
            self.generate_report()
            return
        if mode == "batch":
            self.run_batch_job(calibration)
            return

        if mode == "diagnostics":
            try:
                job = self.diagnostics.prepare_job(
                    Path(out_dir or "out/gui"), calibration=calibration
                )
            except (ValueError, OSError, KeyError) as e:
                QMessageBox.critical(self, "Diagnostics", str(e))
                return
            self._start_job("Diagnostics", job, self._on_diagnostics_done)
            return

        if mode in {"bsen22041", "temperature"} and (not temp or not Path(temp).exists()):
            QMessageBox.critical(self, "Missing input", "Please select a valid Temp/RH CSV file.")
            return
        if mode in {"bsen22041", "electrical"} and (not power or not Path(power).exists()):
            QMessageBox.critical(self, "Missing input", "Please select a valid Power TXT file.")
            return
        if not out_dir:
            QMessageBox.critical(self, "Missing output", "Please specify an output directory.")
            return
        if mode == "bsen22041" and not test_start:
            QMessageBox.critical(self, "Missing test start", "Please enter test start time.")
            return
        if not tz:
            QMessageBox.critical(
                self, "Missing timezone", "Please enter a timezone (e.g. Europe/London)."
            )
            return

        # Reset UI
        self.log.clear()
        self.summary_text.clear()
        self.summary_cards.clear()
        self.summary_cards.empty.setText("Running… progress is shown in the bar below.")
        self._set_summary_badge(0)
        self.qc_table.setRowCount(0)
        self.temp_stats_table.setRowCount(0)
        self._last_summary = None
        self._last_qc = None
        self.plots_electrical.clear()
        self.plots_food.clear()
        self.plots_ambient.clear()

        self.tabs.setCurrentWidget(self.summary_page)

        overrides = {
            "ta_col": self.combo_ta.currentData() or None,
            "ground_col": self.combo_ground.currentData() or None,
            "ceiling_col": self.combo_ceiling.currentData() or None,
            "rh_col": self.combo_rh.currentData() or None,
        }

        cal = calibration
        resample = int(self.resample_seconds.value())
        threshold = float(self.compressor_threshold.value())
        product_name = None
        sel = self.product_combo.currentText().strip()
        if sel and sel != "(None)":
            product_name = sel
        bsen_kwargs: dict[str, Any] = dict(
            temp_file=Path(temp),
            power_file=Path(power),
            test_start=test_start,
            out_dir=Path(out_dir),
            tz=tz,
            resample_seconds=resample,
            compressor_on_threshold_w=threshold,
            coverage_max_missing_percent=float(self.coverage_max_missing_percent.value()),
            probe_distance_m=float(self.probe_distance_m.value()),
            product_name=product_name,
            probe_calibration=cal,
            **overrides,
        )

        def job(report: Callable[[float | None, str], None]) -> Any:
            if mode == "temperature":
                report(None, "Temperature analysis")
                return analyse_temperature(
                    temp_file=Path(temp),
                    out_dir=Path(out_dir),
                    tz=tz,
                    time_base="excel_days",
                    ambient_temp_col=overrides["ta_col"],
                    ambient_rh_col=overrides["rh_col"],
                    probe_calibration=cal,
                )
            if mode == "electrical":
                report(None, "Electrical analysis")
                return analyse_electrical(
                    power_file=Path(power),
                    out_dir=Path(out_dir),
                    tz=tz,
                    resample_seconds=resample,
                    compressor_on_threshold_w=threshold,
                )
            return run_bsen22041(**bsen_kwargs, progress=report)

        title = {"temperature": "Temperature analysis", "electrical": "Electrical analysis"}
        self._start_job(title.get(mode, "BS EN 22041"), job, self._on_run_done)

    def _start_job(self, title: str, job: Any, on_done: Callable[[Any], None]) -> None:
        def done(result: Any) -> None:
            self.jobs.finished.disconnect(done)
            on_done(result)

        self.jobs.finished.connect(done)
        if not self.jobs.start(title, job):
            self.jobs.finished.disconnect(done)

    def _on_job_started(self, title: str) -> None:
        self.btn_run.setEnabled(False)
        self.btn_diagnose.setEnabled(False)
        self.run_status.begin(title)
        self.log_line(f"{title}: started")
        QApplication.setOverrideCursor(Qt.BusyCursor)

    def _job_ended(self, message: str) -> None:
        QApplication.restoreOverrideCursor()
        self.btn_run.setEnabled(True)
        self.btn_diagnose.setEnabled(True)
        self.run_status.end(message)

    def _on_job_failed(self, message: str, tb: str) -> None:
        self._job_ended("Run failed")
        self.log_line(f"ERROR: {message}")
        if tb:
            self.log_line(tb.rstrip())
        self.summary_text.setPlainText(f"Run failed:\n{message}")
        self.summary_cards.empty.setText("Run failed — see Logs for details.")
        self.tabs.setCurrentWidget(self.log)
        QMessageBox.critical(self, "Run failed", message)

    # ---------------------------
    # Batch
    # ---------------------------
    def scan_batch(self) -> None:
        if self.jobs.is_running():
            return
        try:
            job = self.batch_inputs.scan_job(self.tz.text().strip() or "Europe/London")
        except ValueError as e:
            QMessageBox.critical(self, "Batch", str(e))
            return
        self._start_job("Finding pairs", job, self._on_batch_scanned)

    def _on_batch_scanned(self, scan: Any) -> None:
        self.batch_inputs.show_scan(scan)
        self._job_ended(f"Found {len(scan.pairs)} pair(s)")

    def run_batch_job(self, calibration: Any) -> None:
        tz = self.tz.text().strip() or "Europe/London"
        options = {
            "resample_seconds": int(self.resample_seconds.value()),
            "compressor_on_threshold_w": float(self.compressor_threshold.value()),
            "coverage_max_missing_percent": float(self.coverage_max_missing_percent.value()),
            "probe_distance_m": float(self.probe_distance_m.value()),
            "probe_calibration": calibration,
        }
        try:
            job = self.batch_inputs.run_job(
                Path(self.out_dir.text().strip() or "out/gui"), tz, options
            )
        except ValueError as e:
            QMessageBox.critical(self, "Batch", str(e))
            return
        self._start_job("Batch", job, self._on_batch_done)

    def _on_batch_done(self, result: Any) -> None:
        self._last_run_dir = result.batch_dir
        self.batch_results.show_result(result)
        for row in result.rows:
            self.log_line(f"{row.name}: {'FAILED ' + row.error if row.error else row.run_dir}")
        self.tabs.setCurrentWidget(self.batch_results)
        failed = sum(not r.ok for r in result.rows)
        self._job_ended(
            f"Batch finished — {len(result.rows) - failed} of {len(result.rows)} run(s)"
        )

    def report_from_batch(self) -> None:
        from ade_insight.standards.bsen22041.batch import report_spec_from_batch

        result = self.batch_results.result
        if result is None:
            return
        if self.report_inputs.runs_added() and (
            QMessageBox.question(
                self,
                "Make report from batch",
                "The report form already has runs. Replace them with this batch's runs?",
            )
            != QMessageBox.Yes
        ):
            return
        spec, notes = report_spec_from_batch(result.rows, self.batch_inputs.product_name() or "")
        current = self.report_inputs.spec()  # keep the document/cabinet details typed so far
        current.tests, current.product = spec.tests, spec.product or current.product
        self.report_inputs.set_spec(current)
        self.analysis_mode.setCurrentIndex(self.analysis_mode.findData("report"))
        for n in notes:
            self.log_line(f"Report: {n}")
        if notes:
            QMessageBox.information(self, "Make report from batch", "\n\n".join(notes))

    def _refresh_report_checklist(self) -> None:
        if (self.analysis_mode.currentData() or "") != "report":
            return  # built on demand: it reads the run folders
        self.report_results.show_checklist(self.report_inputs.checklist())

    def generate_report(self) -> None:
        if not self.report_inputs.ready():
            QMessageBox.critical(
                self, "Product report", "Choose the product and add at least one run folder."
            )
            return
        spec = self.report_inputs.spec()
        self.report_inputs.remember_people()
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = Path(self.out_dir.text().strip() or "out/gui") / f"report_{stamp}"
        out.mkdir(parents=True, exist_ok=True)
        save_report_spec(out / "report.adereport", spec)
        self._start_job("Report", report_job(spec, out), self._on_report_done)

    def _on_report_done(self, out: dict[str, Any]) -> None:
        docx_path = Path(out["docx"])
        self._last_run_dir = docx_path.parent
        self.report_results.show_result(docx_path, out["pdf"], out["missing"], out["warnings"])
        for w in out["warnings"]:
            self.log_line(f"Warning: {w}")
        self.tabs.setCurrentWidget(self.report_results)
        self._job_ended(f"Report saved to {docx_path.parent.name}")

    def add_report_photo(self, image: Path) -> None:
        res = self.report_results
        if self.jobs.is_running() or "docx" not in res.paths:
            return
        job = photo_job(res.paths["docx"], image, make_pdf="pdf" in res.paths)
        self._start_job("Report photo", job, self._on_report_photo_done)

    def _on_report_photo_done(self, out: dict[str, Any]) -> None:
        res = self.report_results
        missing = [m for m in res.missing_items() if "loaded cabinet" not in m]
        warnings = [w for w in res.warning_items() if not w.startswith("PDF not refreshed")]
        res.show_result(
            out["docx"], out["pdf"] or res.paths.get("pdf"), missing, warnings + out["notes"]
        )
        self._job_ended("Photo added to the report")

    def _on_diagnostics_done(self, out: Any) -> None:
        run_dir = self.diagnostics.show_result(out)
        self._last_run_dir = run_dir
        self._save_run_snapshot(run_dir)
        self._job_ended(f"Diagnostics finished — saved to {Path(run_dir).parent.name}")
        self.run_status.label.setToolTip(str(run_dir))

    def _on_run_done(self, result: Any) -> None:
        try:
            run_dir = Path(result.run_dir)
            self._last_run_dir = run_dir

            # Load outputs from disk (robust)
            summary, qc = self._load_run_outputs(run_dir)
            self._last_summary = summary if summary else (getattr(result, "summary", None) or None)
            self._last_qc = qc

            # Plots: prefer result.plots, fallback summary["plots"]
            plots = getattr(result, "plots", None)
            if (
                not plots
                and self._last_summary
                and isinstance(self._last_summary.get("plots"), dict)
            ):
                plots = self._last_summary["plots"]
            if isinstance(plots, dict):
                self._update_plot_tabs(plots)

            # Summary
            if self._last_summary and isinstance(self._last_summary, dict):
                self.summary_text.setPlainText(self._format_summary_text(self._last_summary))
                self._set_summary_badge(self.summary_cards.show_summary(self._last_summary))
                self._refresh_energy_label_table()
            else:
                self.summary_text.setPlainText(
                    f"Run completed. Output: {run_dir}\n(No summary.json found)"
                )

            # QC
            self._populate_qc_table(
                self._last_summary if isinstance(self._last_summary, dict) else None,
                qc,
            )

            # Logs
            self.log_line(f"Output directory: {run_dir}")
            if self._last_summary and isinstance(self._last_summary.get("warnings"), dict):
                warns = self._last_summary["warnings"]
                tpw = warns.get("temp_parse", []) or []
                qcw = warns.get("qc", []) or []
                if tpw:
                    self.log_line("Temp parse warnings:")
                    for w in tpw:
                        self.log_line(f"- {w}")
                if qcw:
                    self.log_line("QC warnings:")
                    for w in qcw:
                        self.log_line(f"- {w}")

            # Temp stats (only if temp_summary exists in summary.json)
            self._refresh_temp_stats_table()

            self.tabs.setCurrentWidget(self.summary_page)
        except Exception as e:  # noqa: BLE001 - top-level UI handler reports the error
            self._on_job_failed(f"Could not display results: {e}", "")
            return
        self._save_run_snapshot(run_dir)
        self._job_ended(f"Finished — saved to {Path(run_dir).name}")
        self.run_status.label.setToolTip(str(run_dir))


def main() -> None:
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"


@pytest.fixture
def qapp():
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_job_runner_reports_progress_and_result_off_the_ui_thread(qapp):
    from ade_insight.gui.worker import JobRunner

    runner = JobRunner()
    seen: dict = {"progress": []}
    runner.progress.connect(lambda f, s: seen["progress"].append((f, s)))
    runner.finished.connect(lambda r: seen.setdefault("result", r))

    def job(report):
        report(0.5, "half")
        return threading.current_thread() is not threading.main_thread()

    assert runner.start("t", job)
    assert not runner.start("again", job)  # one job at a time
    runner.wait(10)
    assert seen["result"] is True
    assert seen["progress"] == [(0.5, "half")]
    assert not runner.is_running()


def test_job_runner_reports_failure(qapp):
    from ade_insight.gui.worker import JobRunner

    runner = JobRunner()
    failures = []
    runner.failed.connect(lambda msg, tb: failures.append((msg, tb)))

    def job(report):
        raise ValueError("bad input")

    runner.start("t", job)
    runner.wait(10)
    assert failures[0][0] == "bad input" and "ValueError" in failures[0][1]


def test_main_window_runs_temperature_analysis_in_background(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from ade_insight.gui.app import MainWindow

    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: errors.append(a))
    w = MainWindow()
    w.analysis_mode.setCurrentIndex(w.analysis_mode.findData("temperature"))
    w.temp_path.setText(str(DATA / "Tc_50Hz_L1_CC4.csv"))
    w.out_dir.setText(str(tmp_path))
    w.run_pipeline()
    assert not w.btn_run.isEnabled()  # disabled while running
    w.jobs.wait(300)
    assert errors == []
    assert w.btn_run.isEnabled()
    assert "Temperature analysis" in w.summary_text.toPlainText()
    assert w.run_status.label.text().startswith("Finished")
    assert w.run_status.bar.isHidden()
    snapshot = w._last_run_dir / "inputs.adeproj"
    assert snapshot.is_file()  # the exact inputs behind this run
    assert '"temp_file"' in snapshot.read_text(encoding="utf-8")

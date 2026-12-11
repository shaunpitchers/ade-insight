from __future__ import annotations

import time
import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QWidget

# job(report) -> result, where report(fraction | None, stage) updates the progress bar.
ProgressFn = Callable[[float | None, str], None]
Job = Callable[[ProgressFn], Any]


class _Runner(QObject):
    progress = Signal(object, str)  # fraction (float or None = busy), stage text
    finished = Signal(object)
    failed = Signal(str, str)  # message, traceback

    def __init__(self, job: Job) -> None:
        super().__init__()
        self._job = job

    @Slot()
    def run(self) -> None:
        try:
            result = self._job(lambda f, stage: self.progress.emit(f, stage))
        except Exception as e:  # noqa: BLE001 - reported to the UI thread
            self.failed.emit(str(e) or type(e).__name__, traceback.format_exc())
        else:
            self.finished.emit(result)


class JobRunner(QObject):
    """Runs one analysis at a time off the UI thread; results come back on the UI thread."""

    started = Signal(str)
    progress = Signal(object, str)
    finished = Signal(object)
    failed = Signal(str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: QThread | None = None
        self._runner: _Runner | None = None

    def is_running(self) -> bool:
        return self._thread is not None

    def start(self, title: str, job: Job) -> bool:
        if self.is_running():
            return False
        thread = QThread(self)
        runner = _Runner(job)
        runner.moveToThread(thread)
        thread.started.connect(runner.run)
        runner.progress.connect(self.progress)
        runner.finished.connect(self._on_finished)
        runner.failed.connect(self._on_failed)
        self._thread, self._runner = thread, runner
        self.started.emit(title)
        thread.start()
        return True

    def _stop_thread(self) -> None:
        thread = self._thread
        self._thread = self._runner = None
        if thread is not None:
            thread.quit()
            thread.wait()
            thread.deleteLater()

    @Slot(object)
    def _on_finished(self, result: object) -> None:
        self._stop_thread()
        self.finished.emit(result)

    @Slot(str, str)
    def _on_failed(self, message: str, tb: str) -> None:
        self._stop_thread()
        self.failed.emit(message, tb)

    def wait(self, timeout_s: float = 600.0) -> None:
        """Block (processing events) until the current job ends. For tests and scripts."""
        from PySide6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_s
        while self.is_running() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()


class RunStatus(QWidget):
    """Progress bar + stage text + elapsed time, shown in the status bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.label = QLabel("Ready")
        self.bar = QProgressBar()
        self.bar.setFixedWidth(260)
        self.bar.setTextVisible(True)
        self.bar.hide()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.bar)
        self._t0 = 0.0
        self._title = ""

    def begin(self, title: str) -> None:
        self._t0 = time.monotonic()
        self._title = title
        self.bar.setRange(0, 0)  # busy until the first fraction arrives
        self.bar.show()
        self.label.setText(f"{title}…")

    def update_progress(self, fraction: float | None, stage: str) -> None:
        if fraction is None:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(round(100 * max(0.0, min(1.0, fraction))))
        self.label.setText(f"{self._title}: {stage}…")

    def end(self, message: str) -> None:
        self.bar.hide()
        self.label.setText(f"{message} ({time.monotonic() - self._t0:.0f} s)")

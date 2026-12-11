from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import pandas as pd
import pytest

from ade_insight.standards.bsen22041.batch import (
    POWER,
    PRESSURE,
    TEMPERATURE,
    BatchRow,
    log_kind,
    pair_logs,
    read_log,
    report_spec_from_batch,
    scan_folder,
    suggest_test_start,
)

DATA = Path(__file__).parent / "data"
TZ = "Europe/London"
EXCEL_EPOCH = dt.datetime(1899, 12, 30)


def temp_csv(path: Path, start: dt.datetime, hours: float, step_min: int = 30) -> Path:
    """start is UTC (the logger writes Excel days in UTC)."""
    n = int(hours * 60 / step_min) + 1
    days = [
        (start + dt.timedelta(minutes=i * step_min) - EXCEL_EPOCH) / dt.timedelta(days=1)
        for i in range(n)
    ]
    pd.DataFrame({"Time": days, "1": 3.0, "ROOM TEMP 1": 30.0}).to_csv(path, index=False)
    return path


def power_txt(path: Path, start: dt.datetime, hours: float, step_min: int = 30) -> Path:
    """start is local (the analyser writes local time)."""
    lines = ["Date:2025/10/07", "Time:19:11:54", "", " Record_No   P_3   Unit   Time"]
    n = int(hours * 60 / step_min) + 1
    for i in range(n):
        t = start + dt.timedelta(minutes=i * step_min)
        lines.append(f"   {i + 1}   150.0   W   {t:%Y/%m/%d-%H:%M:%S}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def folder(tmp_path):
    # test A: temp 01/03 10:00 UTC (= local, GMT) for 72 h; power covers the last 48 h
    temp_csv(tmp_path / "a_temp.csv", dt.datetime(2025, 3, 1, 10), 72)
    power_txt(tmp_path / "a_power.txt", dt.datetime(2025, 3, 2, 9), 50)
    # test B (in a sub-folder, names unrelated): a week later
    sub = tmp_path / "week2"
    sub.mkdir()
    temp_csv(sub / "logger_export.csv", dt.datetime(2025, 3, 8, 12), 72)
    power_txt(sub / "ListMeas-001.txt", dt.datetime(2025, 3, 9, 12), 48)
    # a power log with no temperature log, a pressure log and a stray file
    power_txt(tmp_path / "orphan.txt", dt.datetime(2025, 4, 1, 0), 10)
    (tmp_path / "pressure.csv").write_text("#,Date,Time,Suction line pressure (BarA)\n1,2,3,4\n")
    (tmp_path / "notes.txt").write_text("just notes\n")
    return tmp_path


def test_log_kind(folder):
    assert log_kind(folder / "a_temp.csv") == TEMPERATURE
    assert log_kind(folder / "a_power.txt") == POWER
    assert log_kind(folder / "pressure.csv") == PRESSURE
    assert log_kind(folder / "notes.txt") is None


def test_scan_pairs_by_time_not_name(folder):
    scan = scan_folder(folder, tz=TZ)
    names = [(p.temp.path.name, p.power.path.name) for p in scan.pairs]
    assert names == [("a_temp.csv", "a_power.txt"), ("logger_export.csv", "ListMeas-001.txt")]
    assert [u.path.name for u in scan.unpaired] == ["orphan.txt"]
    skipped = {p.name: why for p, why in scan.skipped}
    assert skipped == {
        "notes.txt": "not a test log",
        "pressure.csv": "pressure log (used by diagnostics)",
    }
    a, b = scan.pairs
    assert a.test_start == pd.Timestamp("2025-03-02 10:00", tz=TZ)  # temp start + 24 h
    assert a.warnings == []
    assert b.test_start == pd.Timestamp("2025-03-09 12:00", tz=TZ)
    assert b.warnings == []


def test_short_power_log_moves_start_and_warns(tmp_path):
    temp = read_log(temp_csv(tmp_path / "t.csv", dt.datetime(2025, 3, 1, 10), 60))
    power = read_log(power_txt(tmp_path / "p.txt", dt.datetime(2025, 3, 2, 10), 30))
    (pair,), unpaired = pair_logs([temp, power])
    assert not unpaired
    # power ends 03/03 16:00 → start moved to 48 h before that
    assert pair.test_start == pd.Timestamp("2025-03-01 16:00", tz=TZ)
    # the power log still covers the last 24 h; only the stable period is short
    assert pair.warnings == [
        "The temperature log starts 18.0 h too late for a 24 h stable period before the test start."
    ]
    late = read_log(power_txt(tmp_path / "late.txt", dt.datetime(2025, 3, 2, 20), 20))
    (pair2,), _ = pair_logs([temp, late])
    assert any("power log starts" in w for w in pair2.warnings)


def test_greedy_pairing_is_one_to_one(tmp_path):
    t1 = read_log(temp_csv(tmp_path / "t1.csv", dt.datetime(2025, 3, 1), 72))
    t2 = read_log(temp_csv(tmp_path / "t2.csv", dt.datetime(2025, 3, 2), 72))
    p = read_log(power_txt(tmp_path / "p.txt", dt.datetime(2025, 3, 3), 48))
    pairs, unpaired = pair_logs([t1, t2, p])
    assert [(x.temp.path.name, x.power.path.name) for x in pairs] == [("t2.csv", "p.txt")]
    assert [u.path.name for u in unpaired] == ["t1.csv"]


def test_suggest_test_start_matches_single_run_rule():
    start = pd.Timestamp("2025-10-06 14:00:05", tz=TZ)
    assert suggest_test_start(start, None) == pd.Timestamp("2025-10-07 14:00", tz=TZ)
    end = pd.Timestamp("2025-10-09 13:58:00", tz=TZ)  # within the 5 min tolerance
    assert suggest_test_start(start, end) == pd.Timestamp("2025-10-07 14:00", tz=TZ)
    early = pd.Timestamp("2025-10-09 10:00:00", tz=TZ)
    assert suggest_test_start(start, early) == pd.Timestamp("2025-10-07 10:00", tz=TZ)


def test_report_spec_from_batch_places_runs():
    rows = [
        BatchRow("a", "", "", "", run_dir="/r/a", climate_class="CC4", cabinet_class="freezer"),
        BatchRow("b", "", "", "", run_dir="/r/b", climate_class="", cabinet_class="fridge"),
        BatchRow("c", "", "", "", run_dir="/r/c", climate_class="CC4", cabinet_class="freezer"),
        BatchRow("d", "", "", "", error="ValueError: bad"),
        BatchRow("e", "", "", "", run_dir="/r/e", climate_class="CC7", cabinet_class="fridge"),
    ]
    spec, notes = report_spec_from_batch(rows, "VCC")
    by_point = {t.point: t.run_dir for t in spec.tests}
    assert by_point == {
        "CC4 freezer": "/r/a",
        "CC4 fridge": "",
        "CC5 freezer": "",
        "CC5 fridge": "",
        "CC7 fridge": "/r/e",  # an extra climate class gets its own point
    }
    assert spec.product == "VCC"
    assert [n.split(":")[0] for n in notes] == ["b", "c", "d"]


@pytest.mark.slow
def test_batch_cli_on_real_logs(tmp_path):
    from typer.testing import CliRunner

    from ade_insight.cli.app import app
    from ade_insight.report.spec import load_report_spec

    logs = tmp_path / "logs"
    logs.mkdir()
    for name in ("Tc_50Hz_L1_CC4.csv", "Tec_CC4_L1_energy_ListMeas-20251003150730-002.txt"):
        shutil.copy(DATA / name, logs / name)
    result = CliRunner().invoke(
        app, ["bsen22041", "batch", str(logs), "--out", str(tmp_path / "out"), "--product", "VCC"]
    )
    assert result.exit_code == 0, result.output
    assert "test start 2025-10-07 14:00" in result.output
    assert "CC4 L1  2.674 kWh/24h" in result.output
    (batch_dir,) = (tmp_path / "out").iterdir()
    summary = pd.read_csv(batch_dir / "batch_summary.csv")
    assert summary.loc[0, "climate_class"] == "CC4" and summary.loc[0, "label"] == "C"
    spec = load_report_spec(batch_dir / "report.adereport")
    assert spec.tests[0].point == "CC4 freezer" and spec.tests[0].run_dir


def test_gui_batch_scan_and_run(folder, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    import ade_insight.standards.bsen22041.runner as runner_mod
    from ade_insight.gui.app import MainWindow

    app = QApplication.instance() or QApplication([])
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(str(a[1:])))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)

    calls = []

    class FakeResult:
        def __init__(self, run_dir):
            self.run_dir = run_dir
            self.summary = {
                "climate_class": "CC4",
                "product": {"cabinet_class": "fridge", "label": "B", "EEI_percent": 30.0},
                "power_results": {"kwh_per_day": 1.5, "runtime_percent": 40.0},
                "warnings": {"qc": ["w1"]},
                "food_class": "M1",
            }

    def fake_run(**kw):
        calls.append(kw)
        if "logger_export" in str(kw["temp_file"]):
            raise ValueError("broken log")
        run_dir = kw["out_dir"] / kw["stamp"]
        run_dir.mkdir(parents=True)
        return FakeResult(run_dir)

    monkeypatch.setattr(runner_mod, "run_bsen22041", fake_run)
    w = MainWindow()
    w.analysis_mode.setCurrentIndex(w.analysis_mode.findData("batch"))
    assert w.btn_run.text() == "Run batch"
    assert w.tabs.currentWidget() is w.batch_results
    assert w.resample_seconds.isEnabled()  # Settings apply to the batch
    w.batch_inputs.folder.setText(str(folder))
    w.scan_batch()
    w.jobs.wait(60)
    app.processEvents()
    table = w.batch_inputs.table
    assert table.rowCount() == 2 and "2 pair(s)" in w.steps.item(0).text()
    assert "orphan.txt" in w.batch_inputs.others.text()
    table.item(0, 2).setText("2025-03-02 11:30")  # edited test start
    w.out_dir.setText(str(tmp_path / "out"))
    w.run_pipeline()
    w.jobs.wait(60)
    app.processEvents()
    assert calls[0]["test_start"] == "2025-03-02 11:30:00"
    assert calls[0]["resample_seconds"] == 10
    res = w.batch_results
    assert res.table.rowCount() == 2
    assert res.table.item(0, 1).text() == "CC4 M1" and res.table.item(0, 2).text() == "1.500"
    assert res.table.item(1, 7).text() == "✗ ValueError: broken log"
    assert res.result.summary_csv.is_file()

    w.batch_results.make_report.click()
    app.processEvents()
    assert w.analysis_mode.currentData() == "report"
    filled = [t for t in w.report_inputs.tests if not t.pending]
    assert [t.point for t in filled] == ["CC4 fridge"]
    assert w.project_state()["batch"]["folder"] == str(folder)
    # unticking leaves a pair out
    w.analysis_mode.setCurrentIndex(w.analysis_mode.findData("batch"))
    table.item(1, 0).setCheckState(Qt.Unchecked)
    assert len(w.batch_inputs.chosen_pairs()) == 1
    w.close()
    app.processEvents()

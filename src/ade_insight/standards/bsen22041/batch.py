"""Batch BS EN 22041: find temperature/power log pairs in a folder and analyse each pair.

Pairing is by overlapping time range (not file names, which are not consistent): every
temperature CSV and power TXT is scanned for its first/last timestamp, then pairs are formed
one-to-one by largest overlap. The test start follows the single-run rule: 24 h after the
temperature log starts, moved earlier if the power log would not cover the 48 h test.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from ade_insight.io.power_txt import quick_power_time_bounds
from ade_insight.io.temp_csv import (
    _excel_days_to_datetime,
    _looks_like_excel_days,
    _pick_time_column,
)

STABILISATION_H = 24  # temperature log before the test starts (stable period)
TEST_H = 48  # the BS EN 22041 test window from the test start
POWER_FROM_H = 24  # the energy figures use the last 24 h of the test
TOLERANCE = pd.Timedelta(minutes=5)  # loggers stop a few seconds short of the boundary
TEMPERATURE, POWER, PRESSURE = "temperature", "power", "pressure"


@dataclass(frozen=True)
class LogFile:
    path: Path
    kind: str  # TEMPERATURE / POWER
    start: pd.Timestamp
    end: pd.Timestamp

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600.0


@dataclass
class BatchPair:
    temp: LogFile
    power: LogFile
    test_start: pd.Timestamp
    warnings: list[str] = field(default_factory=list)
    include: bool = True

    @property
    def overlap_h(self) -> float:
        return _overlap_h(self.temp, self.power)

    @property
    def name(self) -> str:
        return self.temp.path.stem


@dataclass
class BatchScan:
    folder: Path
    pairs: list[BatchPair]
    unpaired: list[LogFile]
    skipped: list[tuple[Path, str]]  # (file, why)


def log_kind(path: Path) -> str | None:
    """TEMPERATURE / POWER / PRESSURE from the file's header, or None for anything else."""
    suffix = path.suffix.lower()
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as f:
            head = [f.readline() for _ in range(60)]
    except OSError:
        return None
    if suffix == ".txt":
        return POWER if any(line.lstrip().startswith("Record_No") for line in head) else None
    if suffix == ".csv":
        first = head[0].lower() if head else ""
        if "pressure" in first:
            return PRESSURE
        if first.split(",", 1)[0].strip() in {"time", "date", "datetime", "timestamp"}:
            return TEMPERATURE
    return None


def temp_time_bounds(path: Path, *, tz: str = "Europe/London") -> tuple[pd.Timestamp, pd.Timestamp]:
    """First/last timestamp of a temperature CSV (reads only the time column)."""
    header = pd.read_csv(path, nrows=5)
    col = _pick_time_column(header)
    raw = pd.read_csv(path, usecols=[col])[col]
    if _looks_like_excel_days(raw):
        times = _excel_days_to_datetime(raw, as_utc=True).dt.tz_convert(tz)
    else:
        times = pd.to_datetime(raw, errors="coerce")
        times = times.dt.tz_localize(tz) if times.dt.tz is None else times.dt.tz_convert(tz)
    times = times.dropna()
    if times.empty:
        raise ValueError("no readable timestamps")
    return times.min(), times.max()


def read_log(path: Path, *, tz: str = "Europe/London") -> LogFile | None:
    """A temperature or power log with its time range; None for other files."""
    kind = log_kind(path)
    if kind == TEMPERATURE:
        start, end = temp_time_bounds(path, tz=tz)
    elif kind == POWER:
        start, end = quick_power_time_bounds(path, tz=tz)
    else:
        return None
    return LogFile(path, kind, start, end)


def _overlap_h(a: LogFile, b: LogFile) -> float:
    return max(0.0, (min(a.end, b.end) - max(a.start, b.start)).total_seconds() / 3600.0)


def suggest_test_start(temp_start: pd.Timestamp, power_end: pd.Timestamp | None) -> pd.Timestamp:
    """24 h after the temperature log starts; earlier if the power log ends before +48 h."""
    # round first: Excel-day times land fractions of a second before the minute
    start = (temp_start + pd.Timedelta(hours=STABILISATION_H)).round("s").floor("min")
    if power_end is not None and start + pd.Timedelta(hours=TEST_H) > power_end + TOLERANCE:
        start = (power_end - pd.Timedelta(hours=TEST_H)).floor("min")
    return start


def _pair_warnings(temp: LogFile, power: LogFile, start: pd.Timestamp) -> list[str]:
    """What the run will be short of: the temperature log must cover the 24 h stable period
    and the 48 h test; the power log the last 24 h of the test."""
    hours = pd.Timedelta(hours=1)
    stable_from = start - STABILISATION_H * hours
    test_end = start + TEST_H * hours
    power_from = start + POWER_FROM_H * hours
    out = []
    if temp.start > stable_from + TOLERANCE:
        short = (temp.start - stable_from) / hours
        out.append(
            f"The temperature log starts {short:.1f} h too late for a {STABILISATION_H} h "
            "stable period before the test start."
        )
    if temp.end < test_end - TOLERANCE:
        out.append(f"The temperature log ends {(test_end - temp.end) / hours:.1f} h early.")
    if power.start > power_from + TOLERANCE:
        out.append(
            f"The power log starts {(power.start - power_from) / hours:.1f} h after the last "
            "24 h of the test begins."
        )
    if power.end < test_end - TOLERANCE:
        out.append(f"The power log ends {(test_end - power.end) / hours:.1f} h early.")
    return out


def pair_logs(logs: list[LogFile]) -> tuple[list[BatchPair], list[LogFile]]:
    """One-to-one pairs by largest overlap (greedy); logs without an overlapping partner are
    returned unpaired."""
    temps = [x for x in logs if x.kind == TEMPERATURE]
    powers = [x for x in logs if x.kind == POWER]
    candidates = sorted(
        ((_overlap_h(t, p), i, j) for i, t in enumerate(temps) for j, p in enumerate(powers)),
        reverse=True,
    )
    used_t: set[int] = set()
    used_p: set[int] = set()
    pairs = []
    for overlap, i, j in candidates:
        if overlap <= 0 or i in used_t or j in used_p:
            continue
        used_t.add(i)
        used_p.add(j)
        t, p = temps[i], powers[j]
        start = suggest_test_start(t.start, p.end)
        pairs.append(BatchPair(t, p, start, _pair_warnings(t, p, start)))
    pairs.sort(key=lambda bp: bp.test_start)
    unpaired = [t for i, t in enumerate(temps) if i not in used_t]
    unpaired += [p for j, p in enumerate(powers) if j not in used_p]
    return pairs, unpaired


def scan_folder(
    folder: str | Path, *, tz: str = "Europe/London", recursive: bool = True
) -> BatchScan:
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder.")
    files = sorted(folder.rglob("*") if recursive else folder.iterdir())
    logs: list[LogFile] = []
    skipped: list[tuple[Path, str]] = []
    for path in files:
        if not path.is_file() or path.suffix.lower() not in {".csv", ".txt"}:
            continue
        try:
            log = read_log(path, tz=tz)
        except (OSError, ValueError, KeyError) as e:
            skipped.append((path, f"could not read its times ({e})"))
            continue
        if log is None:
            kind = log_kind(path)
            why = "pressure log (used by diagnostics)" if kind == PRESSURE else "not a test log"
            skipped.append((path, why))
            continue
        logs.append(log)
    pairs, unpaired = pair_logs(logs)
    return BatchScan(folder, pairs, unpaired, skipped)


# ---------------------------------------------------------------- running
@dataclass
class BatchRow:
    name: str
    temp_file: str
    power_file: str
    test_start: str
    run_dir: str = ""
    climate_class: str = ""
    food_class: str = ""
    cabinet_class: str = ""
    kwh_per_day: float | None = None
    runtime_percent: float | None = None
    eei_percent: float | None = None
    label: str = ""
    warnings: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class BatchResult:
    batch_dir: Path
    rows: list[BatchRow]

    @property
    def summary_csv(self) -> Path:
        return self.batch_dir / "batch_summary.csv"


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")[:60] or "run"


def _row_from_summary(row: BatchRow, summary: dict[str, Any]) -> None:
    power = summary.get("power_results") or {}
    product = summary.get("product") or {}
    row.climate_class = summary.get("climate_class") or ""
    row.food_class = summary.get("food_class") or ""
    row.cabinet_class = product.get("cabinet_class") or ""
    row.kwh_per_day = power.get("kwh_per_day")
    row.runtime_percent = power.get("runtime_percent")
    row.eei_percent = product.get("EEI_percent")
    row.label = product.get("label") or ""
    for group in (summary.get("warnings") or {}).values():
        for w in group or []:
            if str(w) not in row.warnings:  # groups overlap in the run summary
                row.warnings.append(str(w))


def run_batch(
    pairs: list[BatchPair],
    out_root: str | Path,
    *,
    tz: str = "Europe/London",
    product_name: str | None = None,
    run_options: dict[str, Any] | None = None,
    progress: Callable[[float | None, str], None] | None = None,
    stamp: str | None = None,
) -> BatchResult:
    """Analyse each included pair into <out_root>/batch_<stamp>/<nn>_<name>/. A failing run is
    recorded (error) and the batch carries on."""
    from ade_insight.standards.bsen22041.runner import run_bsen22041

    chosen = [p for p in pairs if p.include]
    stamp = stamp or dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    batch_dir = Path(out_root) / f"batch_{stamp}"
    batch_dir.mkdir(parents=True, exist_ok=True)
    rows: list[BatchRow] = []
    n = max(len(chosen), 1)
    for i, pair in enumerate(chosen):
        label = f"{i + 1}/{len(chosen)} {pair.name}"
        row = BatchRow(
            name=pair.name,
            temp_file=str(pair.temp.path),
            power_file=str(pair.power.path),
            test_start=pair.test_start.strftime("%Y-%m-%d %H:%M:%S"),
            warnings=list(pair.warnings),
        )

        def sub(fraction: float, stage: str, i: int = i, label: str = label) -> None:
            if progress is not None:
                progress((i + fraction) / n, f"{label}: {stage}")

        try:
            result = run_bsen22041(
                temp_file=pair.temp.path,
                power_file=pair.power.path,
                test_start=row.test_start,
                out_dir=batch_dir,
                tz=tz,
                stamp=f"{i + 1:02d}_{_safe(pair.name)}",
                product_name=product_name,
                progress=sub,
                **(run_options or {}),
            )
        except Exception as e:  # noqa: BLE001 - one bad pair must not stop the batch
            row.error = f"{type(e).__name__}: {e}"
        else:
            row.run_dir = str(result.run_dir)
            _row_from_summary(row, result.summary)
        rows.append(row)
    result = BatchResult(batch_dir, rows)
    write_batch_summary(result)
    if progress is not None:
        progress(1.0, "Batch finished")
    return result


SUMMARY_COLUMNS = (
    "name",
    "climate_class",
    "food_class",
    "cabinet_class",
    "kwh_per_day",
    "runtime_percent",
    "eei_percent",
    "label",
    "test_start",
    "warnings",
    "error",
    "run_dir",
    "temp_file",
    "power_file",
)


def write_batch_summary(result: BatchResult) -> None:
    with result.summary_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(SUMMARY_COLUMNS)
        for row in result.rows:
            d = asdict(row)
            d["warnings"] = " | ".join(row.warnings)
            w.writerow([d[c] if d[c] is not None else "" for c in SUMMARY_COLUMNS])
    (result.batch_dir / "batch.json").write_text(
        json.dumps({"rows": [asdict(r) for r in result.rows]}, indent=2), encoding="utf-8"
    )


def report_spec_from_batch(rows: list[BatchRow], product: str = "") -> tuple[Any, list[str]]:
    """A report with the four standard test points, each filled with the matching run.

    Returns (ReportSpec, notes): notes name runs that could not be placed (no climate class,
    failed, or a second run for the same point)."""
    from ade_insight.report.spec import STANDARD_POINTS, ReportSpec, ReportTest, make_point

    tests = [ReportTest.for_point(p) for p in STANDARD_POINTS]
    by_point = {t.point: t for t in tests}
    notes: list[str] = []
    for row in rows:
        if not row.ok:
            notes.append(f"{row.name}: the analysis failed, not added.")
            continue
        if not row.climate_class or row.cabinet_class not in ("freezer", "fridge"):
            notes.append(
                f"{row.name}: no climate class met — add it to a test point by hand "
                "(Add run folder…) if it belongs in the report."
            )
            continue
        point = make_point(row.climate_class, row.cabinet_class)
        entry = by_point.get(point)
        if entry is None:
            entry = ReportTest.for_point(point)
            by_point[point] = entry
            tests.append(entry)
        if entry.run_dir:
            notes.append(f"{row.name}: {point} already has {Path(entry.run_dir).name}, not added.")
            continue
        entry.run_dir = row.run_dir
    return ReportSpec(product=product, tests=tests), notes

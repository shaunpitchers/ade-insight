from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

# Adande limit for a usable probe (Pt100); BS EN 22041 allows ±0.8 K.
ADANDE_PROBE_LIMIT_K = 0.5
STANDARD_PROBE_LIMIT_K = 0.8

# Logger readings that mean a broken channel rather than a temperature.
_SHORT_C = -242.15
_OPEN_C = 882.18


@dataclass(frozen=True)
class ProbeRecord:
    """One probe's row of the annual calibration worksheet.

    The corrected slope/offset are already programmed into the logger, so logged data is
    corrected; the check points (reading after correction vs bath reference) give the residual
    error that remains: positive = the probe reads warm.
    """

    probe_id: str
    bath_points: tuple[tuple[float, float], ...]  # (reference °C, reading before correction)
    check_points: tuple[tuple[float, float], ...]  # (reference °C, reading after correction)
    error_before_k: float | None
    error_after_k: float | None
    status: str
    fault: str | None = None  # "open circuit" | "short circuit" | "unstable"
    second_rate: bool = False
    sheet_slope: float | None = None
    fitted_slope: float | None = None

    @property
    def slope_formula_mismatch(self) -> bool:
        if self.sheet_slope is None or self.fitted_slope is None or self.fault:
            return False
        return abs(self.sheet_slope - self.fitted_slope) > 1e-3

    def residual_error_k(self, temp_c: float) -> float | None:
        """Residual error (reading − reference) at `temp_c`, interpolated between check points
        and held at the nearest one outside them."""
        if self.fault or not self.check_points or not np.isfinite(temp_c):
            return None
        refs = np.array([p[0] for p in self.check_points])
        errs = np.array([p[1] - p[0] for p in self.check_points])
        order = np.argsort(refs)
        return float(np.interp(temp_c, refs[order], errs[order]))

    def nearest_check_c(self, temp_c: float) -> float | None:
        if not self.check_points:
            return None
        return min((p[0] for p in self.check_points), key=lambda r: abs(r - temp_c))


@dataclass
class ChamberCalibration:
    document: str  # e.g. "ADE-3044-A"
    file_name: str
    chamber: str  # "1", "2", "3"
    sheet: str
    date: dt.date | None  # calibration month (from the file name MM-YY)
    probes: dict[str, ProbeRecord] = field(default_factory=dict)

    @property
    def label(self) -> str:
        when = self.date.strftime("%m-%y") if self.date else "undated"
        return f"{self.document} ({when}), Chamber {self.chamber}"


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if np.isfinite(f) else None


def _fault(readings: list[float]) -> str | None:
    shorts = sum(abs(r - _SHORT_C) < 0.05 for r in readings)
    opens = sum(r > 500 for r in readings)
    if shorts == len(readings):
        return "short circuit"
    if opens == len(readings):
        return "open circuit"
    if shorts or opens:
        return "unstable"
    return None


def workbook_chambers(path: str | Path) -> list[str]:
    """Chamber IDs available in a calibration workbook ('Chamber 1' sheets → '1')."""
    import openpyxl

    wb = openpyxl.load_workbook(Path(path), read_only=True)
    try:
        ids = []
        for name in wb.sheetnames:
            m = re.fullmatch(r"\s*chamber\s*(\w+)\s*", name, re.IGNORECASE)
            if m:
                ids.append(m.group(1))
        return ids
    finally:
        wb.close()


def _parse_file_name(path: Path) -> tuple[str, dt.date | None]:
    stem = path.stem
    doc = re.match(r"([A-Z]+-\d+(?:-[A-Z0-9]+)?)", stem)
    date = None
    m = re.search(r"(\d{1,2})-(\d{2})\s*$", stem)
    if m and 1 <= int(m.group(1)) <= 12:
        date = dt.date(2000 + int(m.group(2)), int(m.group(1)), 1)
    return (doc.group(1) if doc else stem), date


def load_calibration_workbook(path: str | Path, chamber: str | int) -> ChamberCalibration:
    """Read one chamber's sheet of the annual five-point Pt100 calibration worksheet."""
    import openpyxl

    path = Path(path)
    chamber = str(chamber).strip()
    wb = openpyxl.load_workbook(path, data_only=True)
    sheet = next(
        (
            n
            for n in wb.sheetnames
            if re.fullmatch(rf"\s*chamber\s*{re.escape(chamber)}\s*", n, re.IGNORECASE)
        ),
        None,
    )
    if sheet is None:
        raise ValueError(
            f"Calibration workbook has no sheet for chamber {chamber} "
            f"(sheets: {', '.join(wb.sheetnames)})."
        )
    ws = wb[sheet]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]

    head_i = next(
        (
            i
            for i, r in enumerate(rows)
            if any(isinstance(v, str) and v.strip().lower() == "probe id" for v in r)
        ),
        None,
    )
    if head_i is None or head_i + 1 >= len(rows):
        raise ValueError(f"Sheet '{sheet}': no 'Probe ID' header row.")
    head = [str(v).strip().lower() if v is not None else "" for v in rows[head_i]]
    temps = rows[head_i + 1]

    def col(pattern: str) -> int | None:
        return next((i for i, h in enumerate(head) if re.search(pattern, h)), None)

    c_id = head.index("probe id")
    c_test, c_slope = col(r"^test points"), col(r"^calculated slope")
    c_check, c_before = col(r"^calibration check"), col(r"^max error before")
    c_after, c_status, c_second = col(r"^max error after"), col(r"status"), col(r"2nd rate")
    if None in (c_test, c_slope, c_check, c_before, c_after):
        raise ValueError(f"Sheet '{sheet}': unexpected layout (header: {rows[head_i]}).")

    def span(a: int, b: int) -> list[tuple[int, float]]:
        return [(i, t) for i in range(a, b) if (t := _num(temps[i])) is not None]

    bath_cols, check_cols = span(c_test, c_slope), span(c_check, c_before)
    doc, date = _parse_file_name(path)
    cal = ChamberCalibration(doc, path.name, chamber, sheet, date)

    for r in rows[head_i + 2 :]:
        pid = r[c_id] if c_id < len(r) else None
        if not isinstance(pid, str) or not pid.strip():
            continue
        pid = pid.strip()
        bath = [(t, v) for i, t in bath_cols if (v := _num(r[i])) is not None]
        check = [(t, v) for i, t in check_cols if (v := _num(r[i])) is not None]
        fitted = None
        if len(bath) >= 2 and not _fault([v for _, v in bath]):
            fitted = float(np.polyfit([t for t, _ in bath], [v for _, v in bath], 1)[0])
        fault = _fault([v for _, v in bath] + [v for _, v in check]) if bath else None
        cal.probes[pid] = ProbeRecord(
            probe_id=pid,
            bath_points=tuple(bath),
            check_points=tuple(check),
            error_before_k=_num(r[c_before]),
            error_after_k=_num(r[c_after]),
            status=str(r[c_status]).strip() if c_status is not None and r[c_status] else "",
            fault=fault,
            second_rate=bool(c_second is not None and r[c_second] not in (None, "")),
            sheet_slope=_num(r[c_slope]),
            fitted_slope=fitted,
        )
    wb.close()
    if not cal.probes:
        raise ValueError(f"Sheet '{sheet}': no probe rows found.")
    return cal


def probe_assessment(rec: ProbeRecord, column: str, mean_temp_c: float | None) -> dict[str, Any]:
    """Report entry + warnings for a probe used in a test."""
    entry: dict[str, Any] = {
        "probe": column,
        "probe_id": rec.probe_id,
        "source": "chamber",
        "status": rec.status,
        "fault": rec.fault,
        "second_rate": rec.second_rate,
        "error_after_k": rec.error_after_k,
        "check_errors_k": {f"{t:g}": round(v - t, 3) for t, v in rec.check_points},
        "test_mean_c": mean_temp_c,
        "residual_at_test_k": None,
        "nearest_check_c": None,
        "warnings": [],
    }
    w = entry["warnings"]
    name = f"{column} = {rec.probe_id}"
    if rec.fault:
        w.append(
            f"Probe {name} was faulty at calibration ({rec.fault}); its readings are not valid."
        )
        return entry
    if mean_temp_c is not None:
        entry["residual_at_test_k"] = rec.residual_error_k(mean_temp_c)
        entry["nearest_check_c"] = rec.nearest_check_c(mean_temp_c)
    err = rec.error_after_k
    if err is not None and err > STANDARD_PROBE_LIMIT_K:
        w.append(
            f"Probe {name}: max error after calibration {err:.2f} K exceeds the BS EN 22041 "
            f"±{STANDARD_PROBE_LIMIT_K:g} K probe tolerance; results from it are not valid."
        )
    elif err is not None and err > ADANDE_PROBE_LIMIT_K:
        w.append(
            f"Probe {name}: max error after calibration {err:.2f} K exceeds the Adande "
            f"±{ADANDE_PROBE_LIMIT_K:g} K limit (within the standard's ±{STANDARD_PROBE_LIMIT_K:g} K)."
        )
    elif rec.status and rec.status.lower() != "calibrated":
        w.append(f"Probe {name}: status '{rec.status}'.")
    if rec.slope_formula_mismatch:
        w.append(
            f"Probe {name}: the worksheet's calculated slope ({rec.sheet_slope:.4f}) does not "
            f"match its bath readings ({rec.fitted_slope:.4f}); check the formula and the "
            "correction programmed into the logger."
        )
    return entry


def calibration_age_warnings(cal: ChamberCalibration, test_start: dt.datetime | None) -> list[str]:
    if cal.date is None:
        return [f"Calibration workbook {cal.file_name}: no MM-YY date in the file name."]
    if test_start is None:
        return []
    d = test_start.date()
    if d < cal.date:
        return [
            (
                f"The test ({d:%Y-%m-%d}) predates calibration {cal.label}; use the calibration that "
                "was current when the test ran."
            )
        ]
    months = (d.year - cal.date.year) * 12 + d.month - cal.date.month
    if months > 12:
        return [f"Calibration {cal.label} was {months} months old at the test (annual recall)."]
    return []

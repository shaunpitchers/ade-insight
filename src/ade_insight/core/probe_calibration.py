from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ade_insight.core.calibration_workbook import (
    ADANDE_PROBE_LIMIT_K,
    ChamberCalibration,
    calibration_age_warnings,
    load_calibration_workbook,
    probe_assessment,
)

DEFAULT_TOLERANCE_K = ADANDE_PROBE_LIMIT_K


@dataclass(frozen=True)
class ProbeCalibration:
    """Correction for one probe (a column of the temperature CSV).

    From a calibration certificate: points of (reading, reference); corrected = reading +
    offset, with offset = reference − reading interpolated by reading (held constant
    outside the calibrated range; one point = constant offset).
    Manual: a constant offset, which must lie within the probe's tolerance.
    """

    probe: str
    points: tuple[tuple[float, float], ...]  # (reading_c, reference_c), sorted by reading
    tolerance_k: float | None = None
    source: str = "certificate"  # certificate | manual
    certificate: str | None = None
    date: str | None = None
    note: str | None = None

    def offset_k(self, reading: np.ndarray | float) -> np.ndarray:
        x = np.asarray([p[0] for p in self.points], dtype=float)
        off = np.asarray([p[1] - p[0] for p in self.points], dtype=float)
        if len(x) == 1:
            return np.full(np.shape(reading), off[0])
        return np.interp(reading, x, off)


@dataclass
class CalibrationSet:
    """Corrections to apply (`probes`) plus, optionally, the chamber's annual calibration and
    the map from temperature-file columns to probe IDs (Te001…), used for limits and warnings
    only: the logger has already applied the annual correction."""

    probes: dict[str, ProbeCalibration] = field(default_factory=dict)
    source_file: str | None = None
    chamber: ChamberCalibration | None = None
    probe_map: dict[str, str] = field(default_factory=dict)  # column -> probe ID

    def __bool__(self) -> bool:
        return bool(self.probes) or self.chamber is not None or bool(self.probe_map)

    def with_manual(self, manual: list[ProbeCalibration]) -> CalibrationSet:
        """Manual overrides replace any certificate correction for the same probe."""
        probes = dict(self.probes)
        for cal in manual:
            probes[cal.probe] = cal
        return replace(self, probes=probes)


def manual_offset(
    probe: str, offset_k: float, *, tolerance_k: float = DEFAULT_TOLERANCE_K, note: str = ""
) -> ProbeCalibration:
    """A manual per-probe offset. Raises ValueError if it exceeds the probe tolerance."""
    if tolerance_k <= 0:
        raise ValueError(f"Probe {probe}: tolerance must be greater than 0 K.")
    if tolerance_k > ADANDE_PROBE_LIMIT_K + 1e-9:
        raise ValueError(
            f"Probe {probe}: tolerance ±{tolerance_k:g} K is wider than the ±"
            f"{ADANDE_PROBE_LIMIT_K:g} K maximum for Pt100 probes."
        )
    if abs(offset_k) > tolerance_k + 1e-9:
        raise ValueError(
            f"Probe {probe}: offset {offset_k:+.2f} K is outside its ±{tolerance_k:g} K tolerance."
        )
    return ProbeCalibration(
        probe=str(probe),
        points=((0.0, float(offset_k)),),
        tolerance_k=float(tolerance_k),
        source="manual",
        note=note or None,
    )


_COLUMN_PATTERNS = {
    "probe": r"probe|channel|sensor|column",
    "reading": r"reading|measured|indicated|probe ?temp|uut",
    "reference": r"reference|ref|standard|true",
    "tolerance": r"toleran|accuracy|limit",
    "certificate": r"cert",
    "date": r"date",
}


def _find_column(columns: list[str], key: str) -> str | None:
    pattern = re.compile(_COLUMN_PATTERNS[key], re.IGNORECASE)
    for col in columns:
        if pattern.search(col) and not (key == "probe" and re.search("temp", col, re.IGNORECASE)):
            return col
    return None


def load_calibration_csv(path: str | Path) -> CalibrationSet:
    """Calibration table: one row per point — probe, reading °C, reference °C, and optional
    tolerance K, certificate and date. Several rows for a probe give a multi-point correction.
    """
    df = pd.read_csv(Path(path), encoding="utf-8-sig", dtype={0: str})
    df.columns = [str(c).strip() for c in df.columns]
    cols = {k: _find_column(list(df.columns), k) for k in _COLUMN_PATTERNS}
    for key in ("probe", "reading", "reference"):
        if cols[key] is None:
            raise ValueError(
                f"Calibration file needs a '{key}' column (found: {', '.join(df.columns)})."
            )
    if cols["reference"] == cols["reading"]:
        raise ValueError("Calibration file: reading and reference columns must differ.")

    probes: dict[str, ProbeCalibration] = {}
    for probe, rows in df.groupby(df[cols["probe"]].astype(str).str.strip(), sort=False):
        reading = pd.to_numeric(rows[cols["reading"]], errors="coerce")
        reference = pd.to_numeric(rows[cols["reference"]], errors="coerce")
        ok = reading.notna() & reference.notna()
        if not ok.any():
            raise ValueError(f"Calibration file: probe {probe} has no numeric points.")
        pts = sorted(zip(reading[ok].astype(float), reference[ok].astype(float), strict=True))

        def first(key: str, rows: pd.DataFrame = rows) -> Any:
            if cols[key] is None:
                return None
            vals = rows[cols[key]].dropna()
            return vals.iloc[0] if len(vals) else None

        tol = first("tolerance")
        probes[probe] = ProbeCalibration(
            probe=probe,
            points=tuple(pts),
            tolerance_k=float(tol) if tol is not None else None,
            certificate=None if first("certificate") is None else str(first("certificate")),
            date=None if first("date") is None else str(first("date")),
        )
    return CalibrationSet(probes, str(path))


@dataclass
class CalibrationReport:
    applied: list[dict[str, Any]]
    warnings: list[str]
    chamber: dict[str, Any] | None = None  # calibration document, chamber, date
    probes: list[dict[str, Any]] = field(default_factory=list)  # chamber probe assessments

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def apply_calibration(
    df: pd.DataFrame, calibration: CalibrationSet | None
) -> tuple[pd.DataFrame, CalibrationReport]:
    """Corrected copy of a temperature frame (columns named as in the CSV) and a report."""
    if not calibration:
        return df, CalibrationReport([], [])
    out = df.copy()
    applied: list[dict[str, Any]] = []
    warnings: list[str] = []
    chamber_info, assessed = _assess_chamber(df, calibration, warnings)
    for probe, cal in calibration.probes.items():
        if probe not in out.columns:
            warnings.append(
                f"Probe calibration for '{probe}': no such column in the temperature file."
            )
            continue
        values = pd.to_numeric(out[probe], errors="coerce")
        offsets = cal.offset_k(values.to_numpy(dtype=float))
        out[probe] = values + offsets
        valid = offsets[~np.isnan(values.to_numpy(dtype=float))]
        cert_offsets = [ref - rd for rd, ref in cal.points]
        max_cert = max(abs(o) for o in cert_offsets)
        if (
            cal.source == "certificate"
            and cal.tolerance_k is not None
            and max_cert > cal.tolerance_k
        ):
            warnings.append(
                f"Probe '{probe}': certificate correction up to {max_cert:.2f} K exceeds its "
                f"±{cal.tolerance_k:g} K tolerance (applied; consider replacing the probe)."
            )
        readings = [rd for rd, _ in cal.points]
        lo, hi = float(values.min()), float(values.max())
        if (
            cal.source == "certificate"
            and len(readings) > 1
            and (lo < min(readings) or hi > max(readings))
        ):
            warnings.append(
                f"Probe '{probe}': data {lo:.1f}–{hi:.1f} °C extends beyond the calibrated "
                f"range {min(readings):.1f}–{max(readings):.1f} °C (end corrections held)."
            )
        applied.append(
            {
                "probe": probe,
                "source": cal.source,
                "certificate": cal.certificate,
                "date": cal.date,
                "note": cal.note,
                "points": len(cal.points),
                "tolerance_k": cal.tolerance_k,
                "offset_min_k": float(np.min(valid)) if len(valid) else None,
                "offset_max_k": float(np.max(valid)) if len(valid) else None,
                "offset_mean_k": float(np.mean(valid)) if len(valid) else None,
            }
        )
    return out, CalibrationReport(applied, warnings, chamber_info, assessed)


def _assess_chamber(
    df: pd.DataFrame, calibration: CalibrationSet, warnings: list[str]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    cal = calibration.chamber
    if cal is None:
        if calibration.probe_map:
            warnings.append("Probe IDs were given but no calibration workbook/chamber was loaded.")
        return None, []
    start = None
    if "time" in df.columns and len(df):
        t = pd.to_datetime(df["time"], errors="coerce").dropna()
        start = t.min().floor("s").to_pydatetime() if len(t) else None
    warnings.extend(calibration_age_warnings(cal, start))
    info = {
        "document": cal.document,
        "file": cal.file_name,
        "chamber": cal.chamber,
        "date": cal.date.strftime("%m-%y") if cal.date else None,
        "label": cal.label,
        "mapped_probes": len(calibration.probe_map),
    }
    if not calibration.probe_map:
        warnings.append(
            f"Calibration {cal.label} loaded but no probe IDs assigned to the temperature "
            "columns, so no per-probe limits could be checked."
        )
        return info, []
    assessed = []
    for column, pid in calibration.probe_map.items():
        if column not in df.columns:
            warnings.append(f"Probe ID {pid}: column '{column}' is not in the temperature file.")
            continue
        rec = cal.probes.get(pid)
        if rec is None:
            warnings.append(f"Probe ID {pid} ({column}) is not in {cal.label}.")
            continue
        values = pd.to_numeric(df[column], errors="coerce")
        mean = float(values.mean()) if values.notna().any() else None
        entry = probe_assessment(rec, column, mean)
        warnings.extend(entry["warnings"])
        assessed.append(entry)
    return info, assessed


def format_calibration_lines(report: dict[str, Any] | None) -> list[str]:
    """Human-readable block for the top of a summary."""
    if not report or not (report.get("applied") or report.get("chamber") or report.get("warnings")):
        return []
    lines: list[str] = []
    chamber = report.get("chamber")
    if chamber:
        lines.append(
            f"Probe calibration: {chamber['label']} (corrections already applied in the logger; "
            "residual errors below, + = reads warm)"
        )
        for p in report.get("probes", []):
            lines.append(_format_probe(p))
    if report.get("applied"):
        lines.append("Corrections applied (all results below use corrected temperatures)")
    for a in report.get("applied", []):
        lo, hi = a.get("offset_min_k"), a.get("offset_max_k")
        if lo is None:
            offset = "no data"
        elif abs(hi - lo) < 0.005:
            offset = f"{lo:+.2f} K"
        else:
            offset = f"{lo:+.2f} to {hi:+.2f} K"
        if a["source"] == "manual":
            origin = "manual override" + (f" ({a['note']})" if a.get("note") else "")
        else:
            parts = [p for p in (a.get("certificate"), a.get("date")) if p]
            origin = f"certificate {' '.join(parts)}".strip() + f", {a['points']} point(s)"
        tol = f", tolerance ±{a['tolerance_k']:g} K" if a.get("tolerance_k") is not None else ""
        lines.append(f"- {a['probe']}: {offset} — {origin}{tol}")
    if not lines:
        lines.append("Probe calibration")
    lines += [f"- WARNING: {w}" for w in report.get("warnings", [])]
    return lines


def _format_probe(p: dict[str, Any]) -> str:
    name = f"- {p['probe']} = {p['probe_id']}: "
    if p.get("fault"):
        return name + f"FAULTY at calibration ({p['fault']})"
    parts = [p.get("status") or "no status"]
    if p.get("error_after_k") is not None:
        parts.append(f"max error after calibration {p['error_after_k']:.2f} K")
    res = p.get("residual_at_test_k")
    if res is not None:
        parts.append(
            f"≈{res:+.2f} K at test mean {p['test_mean_c']:.1f} °C "
            f"(nearest check point {p['nearest_check_c']:g} °C)"
        )
    if p.get("second_rate"):
        parts.append("2nd rate")
    return name + ", ".join(parts)


def load_probe_map(path: str | Path) -> dict[str, str]:
    """Probe map CSV: temperature-file column, probe ID (header row optional)."""
    df = pd.read_csv(Path(path), header=None, dtype=str, encoding="utf-8-sig").dropna(how="all")
    if len(df.columns) < 2:
        raise ValueError(f"Probe map {path}: needs two columns (column, probe ID).")
    first = [str(v).strip().lower() for v in df.iloc[0, :2]]
    if "probe" in first[1] or "column" in first[0] or "channel" in first[0]:
        df = df.iloc[1:]
    return {
        str(c).strip(): str(p).strip()
        for c, p in zip(df.iloc[:, 0], df.iloc[:, 1], strict=True)
        if pd.notna(c) and pd.notna(p) and str(p).strip()
    }


def save_probe_map(path: str | Path, probe_map: dict[str, str]) -> None:
    pd.DataFrame({"column": list(probe_map), "probe_id": list(probe_map.values())}).to_csv(
        Path(path), index=False
    )


def calibration_from_options(
    calibration_file: str | Path | None,
    offsets: list[str] | None,
    *,
    tolerance_k: float = DEFAULT_TOLERANCE_K,
    workbook: str | Path | None = None,
    chamber: str | None = None,
    probe_map: list[str] | None = None,
    probe_map_file: str | Path | None = None,
) -> CalibrationSet | None:
    """CLI helper. Offsets as 'PROBE=OFFSET' or 'PROBE=OFFSET:TOLERANCE' (K); probe IDs as
    'COLUMN=TeNNN' and/or a map file; the workbook needs the chamber ID."""
    base = load_calibration_csv(calibration_file) if calibration_file else CalibrationSet()
    if workbook is not None:
        if not chamber:
            raise ValueError("A calibration workbook needs the chamber ID (1, 2 or 3).")
        base.chamber = load_calibration_workbook(workbook, chamber)
    elif chamber:
        raise ValueError("A chamber ID was given without a calibration workbook.")
    mapping = load_probe_map(probe_map_file) if probe_map_file else {}
    for spec in probe_map or []:
        column, sep, pid = spec.rpartition("=")
        if not sep or not column.strip() or not pid.strip():
            raise ValueError(f"Probe ID '{spec}': use COLUMN=TeNNN.")
        mapping[column.strip()] = pid.strip()
    base.probe_map = mapping
    manual = []
    for spec in offsets or []:
        probe, sep, value = spec.rpartition("=")
        if not sep or not probe.strip():
            raise ValueError(f"Probe offset '{spec}': use PROBE=OFFSET or PROBE=OFFSET:TOLERANCE.")
        offset, _, tol = value.partition(":")
        try:
            manual.append(
                manual_offset(
                    probe.strip(), float(offset), tolerance_k=float(tol) if tol else tolerance_k
                )
            )
        except ValueError as e:
            if "tolerance" in str(e) or "outside" in str(e):
                raise
            raise ValueError(f"Probe offset '{spec}': offset/tolerance must be numbers.") from e
    return base.with_manual(manual) or None

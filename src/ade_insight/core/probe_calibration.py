from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_TOLERANCE_K = 0.5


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
    probes: dict[str, ProbeCalibration] = field(default_factory=dict)
    source_file: str | None = None

    def __bool__(self) -> bool:
        return bool(self.probes)

    def with_manual(self, manual: list[ProbeCalibration]) -> CalibrationSet:
        """Manual overrides replace any certificate correction for the same probe."""
        probes = dict(self.probes)
        for cal in manual:
            probes[cal.probe] = cal
        return CalibrationSet(probes, self.source_file)


def manual_offset(
    probe: str, offset_k: float, *, tolerance_k: float = DEFAULT_TOLERANCE_K, note: str = ""
) -> ProbeCalibration:
    """A manual per-probe offset. Raises ValueError if it exceeds the probe tolerance."""
    if tolerance_k <= 0:
        raise ValueError(f"Probe {probe}: tolerance must be greater than 0 K.")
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
    return out, CalibrationReport(applied, warnings)


def format_calibration_lines(report: dict[str, Any] | None) -> list[str]:
    """Human-readable block for the top of a summary."""
    if not report or not report.get("applied"):
        return []
    lines = ["Probe calibration applied (all results below use corrected temperatures)"]
    for a in report["applied"]:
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
    lines += [f"- WARNING: {w}" for w in report.get("warnings", [])]
    return lines


def calibration_from_options(
    calibration_file: str | Path | None,
    offsets: list[str] | None,
    *,
    tolerance_k: float = DEFAULT_TOLERANCE_K,
) -> CalibrationSet | None:
    """CLI helper. Offsets as 'PROBE=OFFSET' or 'PROBE=OFFSET:TOLERANCE' (K)."""
    base = load_calibration_csv(calibration_file) if calibration_file else CalibrationSet()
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

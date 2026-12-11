from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ade_insight.diagnostics.columns import detect_refrigeration_columns, pressure_unit_hint

ATM_BAR = 1.01325
_PSI_TO_BAR = 0.0689476

# Pressure columns in the output frame.
SUCTION = "suction_pressure_bar_abs"
LIQUID = "liquid_pressure_bar_abs"  # high side (logger calls it "liquid line")


@dataclass
class PressureLogReport:
    columns: dict[str, str]  # output column -> source column
    units: dict[str, str]  # output column -> unit assumed for the source
    time_source: str
    ignored_columns: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def to_bar_abs(values: pd.Series, unit: str | None) -> tuple[pd.Series, str, str | None]:
    """Convert to bar abs. Returns (values, unit used, warning or None).

    The pressure loggers record absolute pressure, so a unit without an explicit gauge
    marker (barg, psig) is taken as absolute.
    """
    v = pd.to_numeric(values, errors="coerce")
    conversions = {
        "bar abs": lambda x: x,
        "bar": lambda x: x,
        "kpa": lambda x: x / 100.0,
        "mpa": lambda x: x * 10.0,
        "psi abs": lambda x: x * _PSI_TO_BAR,
        "psi": lambda x: x * _PSI_TO_BAR,
        "bar g": lambda x: x + ATM_BAR,
        "psi g": lambda x: x * _PSI_TO_BAR + ATM_BAR,
    }
    if unit is None:
        return v, "bar abs", "Pressure unit not stated in the column name; assumed bar abs."
    warning = (
        f"Pressure in {unit} without g/a; assumed absolute."
        if unit in {"bar", "kpa", "mpa", "psi"}
        else None
    )
    return conversions[unit](v), unit, warning


_DATE_FORMATS = ("%d/%m/%y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S")


def _to_datetime_dayfirst(text: pd.Series) -> pd.Series:
    for fmt in _DATE_FORMATS:
        t = pd.to_datetime(text, format=fmt, errors="coerce")
        if t.notna().mean() > 0.95:
            return t
    return pd.to_datetime(text, dayfirst=True, errors="coerce", format="mixed")


def _parse_time(df: pd.DataFrame, tz: str) -> tuple[pd.Series, str]:
    cols = {str(c).strip().lower(): c for c in df.columns}
    if "date" in cols and "time" in cols:
        text = df[cols["date"]].astype(str).str.strip() + " " + df[cols["time"]].astype(str)
        t = _to_datetime_dayfirst(text)
        source = f"{cols['date']} + {cols['time']} (day first)"
        ms = next((cols[k] for k in ("milliseconds", "ms", "millis") if k in cols), None)
        if ms is not None:
            t = t + pd.to_timedelta(pd.to_numeric(df[ms], errors="coerce").fillna(0), unit="ms")
            source += f" + {ms}"
    else:
        name = next((cols[k] for k in cols if re.fullmatch(r"date ?time|timestamp|time", k)), None)
        if name is None:
            raise ValueError("No Date + Time or datetime column found in the pressure log.")
        t = _to_datetime_dayfirst(df[name].astype(str))
        source = str(name)
    if t.dt.tz is None:
        t = t.dt.tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
    else:
        t = t.dt.tz_convert(tz)
    return t, source


def parse_pressure_log(
    path: str | Path, *, tz: str = "Europe/London", time_offset_seconds: float = 0.0
) -> tuple[pd.DataFrame, PressureLogReport]:
    """Parse a logger export with suction/high-side pressures.

    Only time and pressure columns are used; logger-calculated columns (saturation
    temperatures, superheat etc.) are ignored and recalculated from the pressures.
    `time_offset_seconds` is added to the logger clock (the logger is not synced to the
    power analyser; see diagnostics.pressure.estimate_time_offset).
    """
    df = pd.read_csv(Path(path), encoding="utf-8-sig", sep=None, engine="python")
    df.columns = [str(c).strip() for c in df.columns]
    t, time_source = _parse_time(df, tz)
    if time_offset_seconds:
        t = t + pd.Timedelta(seconds=float(time_offset_seconds))
        time_source += f" {time_offset_seconds:+g} s offset"

    det = detect_refrigeration_columns(df.columns)
    roles = {SUCTION: "suction_pressure", LIQUID: "liquid_pressure"}
    out = pd.DataFrame({"time": t})
    columns: dict[str, str] = {}
    units: dict[str, str] = {}
    warnings: list[str] = []
    for name, role in roles.items():
        src = det.columns.get(role)
        if src is None:
            raise ValueError(f"No {role.replace('_', ' ')} column found in the pressure log.")
        values, unit, warning = to_bar_abs(df[src], pressure_unit_hint(src))
        out[name] = values.to_numpy()
        columns[name], units[name] = src, unit
        if warning:
            warnings.append(f"{src}: {warning}")

    before = len(out)
    out = out.dropna(subset=["time"]).sort_values("time")
    out = out.drop_duplicates(subset=["time"]).reset_index(drop=True)
    if len(out) < before:
        warnings.append(f"Dropped {before - len(out)} rows with missing or duplicate time.")

    return out, PressureLogReport(
        columns=columns,
        units=units,
        time_source=time_source,
        ignored_columns=[c for c in df.columns if c not in columns.values()],
        warnings=warnings,
    )

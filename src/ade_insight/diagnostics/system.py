from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

import pandas as pd

from ade_insight.diagnostics.channels import (
    CHANNEL_LABELS,
    channel_frame,
    map_system_channels,
)
from ade_insight.diagnostics.electrical import (
    DEFAULT_ELECTRICAL_THRESHOLDS,
    ElectricalThresholds,
    analyse_electrical_diagnostics,
)
from ade_insight.diagnostics.refrigeration import (
    DEFAULT_THRESHOLDS,
    DiagnosticFinding,
    DiagnosticThresholds,
    compute_temperature_metrics,
    diagnose_temperatures,
)

_AMBIENT_PATTERN = re.compile(r"room\s*temp|ambient", re.IGNORECASE)


@dataclass(frozen=True)
class SystemDiagnosticResult:
    """Level 1 system diagnostics: temperature channels + compressor electrical data."""

    window: dict[str, str | None]
    channels: dict[str, list[str]]  # reading -> source columns
    readings: dict[str, float | None]  # steady-running means (°C)
    reading_spread_k: dict[str, float]  # multi-probe max − min (mean over steady samples)
    metrics: dict[str, float | None]
    electrical: dict[str, Any]
    findings: list[dict[str, str]]
    warnings: list[str] = field(default_factory=list)


def detect_ambient_column(columns: list[str]) -> str | None:
    if "ROOM TEMP 1" in columns:
        return "ROOM TEMP 1"
    return next((c for c in columns if _AMBIENT_PATTERN.search(str(c))), None)


def _steady_mask(temp_time: pd.Series, state: pd.DataFrame, tolerance_s: float) -> pd.Series:
    """Compressor steady flag for each temperature sample (nearest power sample in time)."""
    unit = "ns"  # merge_asof needs identical datetime resolution on both sides
    left = pd.DataFrame({"time": temp_time.dt.as_unit(unit), "_i": range(len(temp_time))})
    right = state[["time", "steady"]].sort_values("time")
    right = right.assign(time=right["time"].dt.as_unit(unit))
    merged = pd.merge_asof(
        left.sort_values("time"),
        right,
        on="time",
        direction="nearest",
        tolerance=pd.Timedelta(seconds=tolerance_s),
    ).sort_values("_i")
    return merged["steady"].eq(True).reset_index(drop=True)


def analyse_system(
    power: pd.DataFrame,
    temps: pd.DataFrame,
    *,
    refrigerant: str | None = None,
    evaporator_airflow_m3h: float | None = None,
    condenser_airflow_m3h: float | None = None,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    ambient_column: str | None = None,
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
    electrical_thresholds: ElectricalThresholds = DEFAULT_ELECTRICAL_THRESHOLDS,
    align_tolerance_s: float = 30.0,
) -> SystemDiagnosticResult:
    """Steady-state averages over [start, end) of the test's power and temperature logs.

    Steady = compressor on and past the settle time after each start (see
    ElectricalThresholds.settle_seconds). Start events are kept in the electrical summary.
    """

    def clip(df: pd.DataFrame) -> pd.DataFrame:
        t = pd.to_datetime(df["time"])
        keep = pd.Series(True, index=df.index)
        if start is not None:
            keep &= t >= start
        if end is not None:
            keep &= t < end
        return df[keep].reset_index(drop=True)

    power = clip(power)
    temps = clip(temps)
    if power.empty:
        raise ValueError("No power samples in the selected window.")

    warnings: list[str] = []
    elec = analyse_electrical_diagnostics(power, electrical_thresholds)

    cmap = map_system_channels(temps.columns)
    warnings.extend(cmap.warnings)
    if not cmap.columns:
        warnings.append("No system temperature channels (F1–F12) found in the temperature file.")
    frame = channel_frame(temps, cmap)
    ambient_col = ambient_column or detect_ambient_column(list(temps.columns))
    if ambient_col and ambient_col in temps.columns:
        frame["ambient_temp_c"] = pd.to_numeric(temps[ambient_col], errors="coerce")
    else:
        warnings.append("No ambient (room temperature) column found.")

    steady = _steady_mask(frame["time"], elec.state, align_tolerance_s)
    if not steady.any():
        warnings.append(
            "No temperature samples coincide with steady compressor running; check that the "
            "temperature and power logs cover the same period (clock offset?)."
        )

    def steady_mean(col: str) -> float | None:
        v = pd.to_numeric(frame.loc[steady.to_numpy(), col], errors="coerce").dropna()
        return float(v.mean()) if len(v) else None

    reading_cols = [*cmap.columns, *(["ambient_temp_c"] if "ambient_temp_c" in frame else [])]
    readings = {r: steady_mean(r) for r in reading_cols}
    spread = {
        c.removesuffix("_spread_k") + "_c": v
        for c in frame.columns
        if c.endswith("_spread_k") and (v := steady_mean(c)) is not None
    }

    metrics: dict[str, float | None] = compute_temperature_metrics(
        **readings,
        evaporator_airflow_m3h=evaporator_airflow_m3h,
        condenser_airflow_m3h=condenser_airflow_m3h,
    )
    power_w = elec.summary.get("steady_power_W")
    cap = metrics.get("evaporator_air_capacity_w")
    rej = metrics.get("condenser_heat_rejection_w")
    metrics["compressor_power_w"] = power_w
    metrics["cop_estimate"] = cap / power_w if cap is not None and power_w else None
    metrics["energy_balance_pct"] = (
        (rej - (cap + power_w)) / (cap + power_w) * 100.0
        if rej is not None and cap is not None and power_w
        else None
    )

    findings: list[DiagnosticFinding] = [
        *elec.findings,
        *diagnose_temperatures(
            metrics,
            thresholds,
            refrigerant=refrigerant,
            discharge_temp_c=readings.get("discharge_temp_c"),
        ),
    ]
    if not findings:
        findings.append(
            DiagnosticFinding(
                code="no_rule_triggered",
                severity="ok",
                title="No rule-based diagnostic triggered",
                detail="Electrical and temperature metrics are within the configured limits.",
            )
        )

    t = pd.to_datetime(power["time"])
    return SystemDiagnosticResult(
        window={"start": str(t.iloc[0]), "end": str(t.iloc[-1])},
        channels={CHANNEL_LABELS.get(k, k): v for k, v in cmap.columns.items()},
        readings=readings,
        reading_spread_k=spread,
        metrics=metrics,
        electrical=elec.summary,
        findings=[asdict(f) for f in findings],
        warnings=warnings,
    )

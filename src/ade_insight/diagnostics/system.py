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
from ade_insight.diagnostics.pressure import (
    DEFAULT_PRESSURE_THRESHOLDS,
    PressureThresholds,
    align_state,
    analyse_pressure_log,
    estimate_time_offset,
)
from ade_insight.diagnostics.refrigeration import (
    ATM_PRESSURE_BAR,
    DEFAULT_THRESHOLDS,
    DiagnosticFinding,
    DiagnosticThresholds,
    MetricInfo,
    RefrigerationSample,
    compute_refrigeration_metrics,
    compute_temperature_metrics,
    diagnose_refrigeration,
    diagnose_temperatures,
)
from ade_insight.diagnostics.thermo import ThermoProvider
from ade_insight.io.pressure_log import LIQUID, SUCTION

_AMBIENT_PATTERN = re.compile(r"room\s*temp|ambient", re.IGNORECASE)


@dataclass(frozen=True)
class SystemDiagnosticResult:
    """System diagnostics: temperature channels + compressor electrical data, plus the
    pressure log when supplied (level 2: full refrigeration metrics)."""

    window: dict[str, str | None]
    channels: dict[str, list[str]]  # reading -> source columns
    readings: dict[str, float | None]  # steady-running means (°C)
    reading_spread_k: dict[str, float]  # multi-probe max − min (mean over steady samples)
    metrics: dict[str, float | None]
    electrical: dict[str, Any]
    findings: list[dict[str, str]]
    warnings: list[str] = field(default_factory=list)
    pressure: dict[str, Any] | None = None  # pressure-log summary (level 2)
    # Pressure-log samples with saturation temps, superheats and subcooling (for plots).
    timeseries: pd.DataFrame | None = field(default=None, repr=False, compare=False)
    start_events: pd.DataFrame | None = field(default=None, repr=False, compare=False)
    defrost_events: pd.DataFrame | None = field(default=None, repr=False, compare=False)
    temperatures: pd.DataFrame | None = field(default=None, repr=False, compare=False)
    compressor_state: pd.DataFrame | None = field(default=None, repr=False, compare=False)
    refrigerant: str | None = None
    thermo_source: str | None = None
    threshold_preset: str = DEFAULT_THRESHOLDS.name
    airflow_m3h: dict[str, float | None] = field(default_factory=dict)  # manual entries
    probe_calibration: dict[str, Any] | None = None  # CalibrationReport.to_dict()

    def to_dict(self) -> dict[str, Any]:
        frames = {
            "timeseries",
            "start_events",
            "defrost_events",
            "temperatures",
            "compressor_state",
        }
        return {k: v for k, v in asdict(self).items() if k not in frames}


# Definitions for the system-level metrics added on top of METRIC_INFO.
SYSTEM_METRIC_INFO: dict[str, MetricInfo] = {
    "compressor_power_w": MetricInfo(
        "Compressor power (running)",
        "W",
        "Mean power while running, excluding the settle time after each start.",
    ),
    "cop_estimate": MetricInfo(
        "COP estimate",
        "",
        "Evaporator sensible capacity ÷ running compressor power. Sensible only, so it "
        "under-reads when the coil removes moisture.",
    ),
    "energy_balance_pct": MetricInfo(
        "Energy balance",
        "%",
        "(Condenser heat rejection − (evaporator capacity + compressor power)) ÷ "
        "(capacity + power). Near 0 % when both airflows and probes are right.",
    ),
}


def evaporator_temperature(frame: pd.DataFrame) -> pd.Series | None:
    """Evaporator coil temperature for defrost checks: max of F1/F2, else F10 air-off."""
    cols = [c for c in ("evaporator_inlet_temp_c", "evaporator_outlet_temp_c") if c in frame]
    if not cols and "evaporator_air_out_c" in frame:
        cols = ["evaporator_air_out_c"]
    if not cols or "time" not in frame:
        return None
    return pd.Series(
        frame[cols].max(axis=1).to_numpy(), index=pd.to_datetime(frame["time"]), name="evap_c"
    )


def detect_ambient_column(columns: list[str]) -> str | None:
    if "ROOM TEMP 1" in columns:
        return "ROOM TEMP 1"
    return next((c for c in columns if _AMBIENT_PATTERN.search(str(c))), None)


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
    pressure: pd.DataFrame | None = None,
    thermo: ThermoProvider | None = None,
    pressure_thresholds: PressureThresholds = DEFAULT_PRESSURE_THRESHOLDS,
    pressure_offset_s: float = 0.0,
    auto_sync_pressure: bool = False,
    min_sync_matches: int = 3,
    probe_calibration: dict[str, Any] | None = None,
) -> SystemDiagnosticResult:
    """Steady-state averages over [start, end) of the test's power and temperature logs.

    Steady = compressor on and past the settle time after each start (see
    ElectricalThresholds.settle_seconds). Start events are kept in the electrical summary.
    With `pressure` (from io.pressure_log), `refrigerant` and `thermo`, the full
    refrigeration metrics are computed from steady-running mean pressures and temperatures.
    The pressure logger is synced by hand: `pressure_offset_s` is added to its clock, and
    with `auto_sync_pressure` the residual offset estimated from matching compressor starts
    (power vs pressure) is applied as well.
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

    elec = analyse_electrical_diagnostics(
        power, electrical_thresholds, evaporator_temp=evaporator_temperature(frame)
    )
    warnings.extend(elec.summary.get("warnings", []))

    steady = align_state(frame["time"], elec.state, align_tolerance_s)["steady"]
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

    findings: list[DiagnosticFinding] = list(elec.findings)
    pressure_summary: dict[str, Any] | None = None
    timeseries: pd.DataFrame | None = None
    refrigeration_findings: list[DiagnosticFinding] | None = None
    if pressure is not None:
        if not refrigerant or thermo is None:
            raise ValueError("A refrigerant and thermo provider are needed with a pressure log.")
        pressure = pressure.assign(
            time=pd.to_datetime(pressure["time"]) + pd.Timedelta(seconds=pressure_offset_s)
        )
        sync = estimate_time_offset(pressure, elec.state, th=pressure_thresholds)
        est = sync["offset_s"]
        usable = est is not None and sync["matched_starts"] >= min_sync_matches
        applied = 0.0
        if auto_sync_pressure and usable:
            applied = est
            pressure = pressure.assign(time=pressure["time"] + pd.Timedelta(seconds=est))
        elif auto_sync_pressure:
            warnings.append(
                f"Auto-sync: only {sync['matched_starts']} compressor starts matched between "
                "the pressure and power logs; no extra offset applied."
            )
        elif usable and abs(est) > align_tolerance_s:
            warnings.append(
                f"Pressure log looks {est:+.0f} s out from the power log "
                f"({sync['matched_starts']} matching compressor starts). Enable auto-sync or "
                f"set the pressure offset to {pressure_offset_s + est:+.0f} s."
            )
        pa = analyse_pressure_log(
            clip(pressure),
            refrigerant,
            thermo,
            state=elec.state,
            thresholds=thresholds,
            pressure_thresholds=pressure_thresholds,
            align_tolerance_s=align_tolerance_s,
        )
        pressure_summary = {
            **pa.summary,
            "time_sync": {
                **sync,
                "manual_offset_s": pressure_offset_s,
                "auto_offset_applied_s": applied,
                "total_offset_s": pressure_offset_s + applied,
            },
        }
        warnings.extend(pa.warnings)
        timeseries = _with_temperature_derived(pa.timeseries, frame, align_tolerance_s)
        steady_p = pa.summary["steady"]
        if steady_p[SUCTION] is None or steady_p[LIQUID] is None:
            warnings.append("No steady-running pressure samples; refrigeration metrics skipped.")
        else:
            metrics.update({k: v for k, v in steady_p.items() if k not in (SUCTION, LIQUID)})
            metrics[SUCTION], metrics[LIQUID] = steady_p[SUCTION], steady_p[LIQUID]
            missing = [
                label
                for key, label in (
                    ("suction_line_temp_c", "F11 compressor suction"),
                    ("liquid_line_temp_c", "F4 condenser outlet"),
                )
                if readings.get(key) is None
            ]
            if missing:
                warnings.append(
                    f"Superheat/subcooling need {' and '.join(missing)}; showing saturation "
                    "metrics only."
                )
            else:
                sample = RefrigerationSample(
                    refrigerant=refrigerant,
                    suction_pressure_bar_g=steady_p[SUCTION] - ATM_PRESSURE_BAR,
                    liquid_pressure_bar_g=steady_p[LIQUID] - ATM_PRESSURE_BAR,
                    evaporator_airflow_m3h=evaporator_airflow_m3h,
                    condenser_airflow_m3h=condenser_airflow_m3h,
                    **{k: v for k, v in readings.items() if k in _SAMPLE_FIELDS},
                )
                full = compute_refrigeration_metrics(sample, thermo)
                metrics.update(asdict(full))
                refrigeration_findings = [
                    f
                    for f in diagnose_refrigeration(full, thresholds, sample=sample)
                    if f.code != "no_rule_triggered"
                ]
        codes = {f.code for f in refrigeration_findings or []}
        findings.extend(f for f in pa.findings if f.code not in codes)
    findings.extend(
        refrigeration_findings
        if refrigeration_findings is not None
        else diagnose_temperatures(
            metrics,
            thresholds,
            refrigerant=refrigerant,
            discharge_temp_c=readings.get("discharge_temp_c"),
        )
    )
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
        pressure=pressure_summary,
        timeseries=timeseries,
        start_events=elec.start_events,
        defrost_events=elec.defrost_events,
        temperatures=frame,
        compressor_state=elec.state,
        refrigerant=refrigerant,
        thermo_source=getattr(thermo, "source_name", None) if thermo is not None else None,
        threshold_preset=thresholds.name,
        probe_calibration=probe_calibration,
        airflow_m3h={
            "evaporator_airflow_m3h": evaporator_airflow_m3h,
            "condenser_airflow_m3h": condenser_airflow_m3h,
        },
    )


_SAMPLE_FIELDS = set(RefrigerationSample.__dataclass_fields__) - {
    "refrigerant",
    "suction_pressure_bar_g",
    "liquid_pressure_bar_g",
    "evaporator_airflow_m3h",
    "condenser_airflow_m3h",
}


def _with_temperature_derived(
    ts: pd.DataFrame, frame: pd.DataFrame, tolerance_s: float
) -> pd.DataFrame:
    """Join the nearest temperature sample to each pressure sample; add superheats/subcooling."""
    unit = "ns"
    left = ts.assign(time=pd.to_datetime(ts["time"]).dt.as_unit(unit))
    right = frame.assign(time=pd.to_datetime(frame["time"]).dt.as_unit(unit)).sort_values("time")
    out = pd.merge_asof(
        left.sort_values("time"),
        right,
        on="time",
        direction="nearest",
        tolerance=pd.Timedelta(seconds=tolerance_s),
    )
    derived = {
        "compressor_superheat_k": ("suction_line_temp_c", "evaporating_temp_c", 1),
        "evaporator_superheat_k": ("evaporator_outlet_temp_c", "evaporating_temp_c", 1),
        "subcooling_k": ("liquid_line_temp_c", "condensing_temp_c", -1),
        "discharge_superheat_k": ("discharge_temp_c", "condensing_dew_temp_c", 1),
    }
    for name, (temp_col, sat_col, sign) in derived.items():
        if temp_col in out:
            out[name] = sign * (out[temp_col] - out[sat_col])
    return out

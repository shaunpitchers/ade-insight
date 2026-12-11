from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from ade_insight.core.energy import _compressor_state_hysteresis
from ade_insight.diagnostics.defrost import (
    DEFAULT_DEFROST_THRESHOLDS,
    DefrostThresholds,
    _segments,
    analyse_defrost,
)
from ade_insight.diagnostics.refrigeration import DiagnosticFinding


@dataclass(frozen=True)
class ElectricalThresholds:
    compressor_on_threshold_w: float = 50.0
    compressor_off_threshold_w: float | None = None  # default 0.8 x on threshold
    settle_seconds: float = 120.0  # excluded after each start from steady-state stats
    short_cycling_starts_per_hour: float = 12.0  # flagged at or above
    very_short_run_minutes: float = 2.0  # completed runs shorter than this are flagged
    nominal_voltage_v: float = 230.0
    voltage_tolerance_pct: float = 2.0
    nominal_frequency_hz: float | None = None  # None: nearest of 50 / 60 Hz
    frequency_tolerance_pct: float = 1.0
    # Out-of-band runs this short (consecutive samples) are transients: removed from the band
    # statistics and not flagged.
    supply_transient_max_samples: int = 2
    low_power_factor_below: float = 0.75
    reference_power_factor: float = 0.98
    defrost: DefrostThresholds = DEFAULT_DEFROST_THRESHOLDS


DEFAULT_ELECTRICAL_THRESHOLDS = ElectricalThresholds()


@dataclass(frozen=True)
class ElectricalDiagnostics:
    summary: dict[str, Any]
    start_events: pd.DataFrame
    state: pd.DataFrame  # time, compressor_on, steady, defrost_heater, recovery
    findings: list[DiagnosticFinding]
    defrost_events: pd.DataFrame | None = None


def running_state(
    time: pd.Series, signal: pd.Series, on_threshold: float, off_threshold: float, settle_s: float
) -> pd.DataFrame:
    """time, compressor_on (hysteresis on `signal`), start, seconds_since_start, steady.

    steady = on and at least `settle_s` after the start. A run already in progress when the
    log begins is not counted as a start and is treated as settled.
    """
    on = _compressor_state_hysteresis(signal.reset_index(drop=True), on_threshold, off_threshold)
    return state_from_mask(time, on.to_numpy(), settle_s)


def state_from_mask(time: pd.Series, on: np.ndarray, settle_s: float) -> pd.DataFrame:
    """running_state columns from a boolean compressor-on mask."""
    df = pd.DataFrame({"time": pd.to_datetime(time)}).reset_index(drop=True)
    df["compressor_on"] = np.asarray(on, dtype=bool)
    starts = df["compressor_on"] & ~df["compressor_on"].shift(fill_value=True)
    start_time = df["time"].where(starts).ffill()
    df["seconds_since_start"] = (df["time"] - start_time).dt.total_seconds()
    df.loc[~df["compressor_on"], "seconds_since_start"] = np.nan
    in_progress = df["compressor_on"] & start_time.isna()
    df["steady"] = df["compressor_on"] & ((df["seconds_since_start"] >= settle_s) | in_progress)
    df["start"] = starts
    return df


def compressor_state(power: pd.DataFrame, th: ElectricalThresholds) -> pd.DataFrame:
    """Run state from compressor power (see running_state)."""
    off = (
        th.compressor_off_threshold_w
        if th.compressor_off_threshold_w is not None
        else th.compressor_on_threshold_w * 0.8
    )
    return running_state(
        power["time"], power["power_W"], th.compressor_on_threshold_w, off, th.settle_seconds
    )


def short_runs_finding(
    starts: pd.Series, on_minutes: pd.Series, limit_minutes: float
) -> DiagnosticFinding | None:
    """Completed runs shorter than `limit_minutes` (failed start, trip or cut-out)."""
    short = on_minutes < limit_minutes
    if not short.any():
        return None
    listed = ", ".join(
        f"{pd.Timestamp(t):%d %b %H:%M:%S} ({m * 60:.0f} s)"
        for t, m in zip(starts[short].head(5), on_minutes[short].head(5), strict=True)
    )
    more = f" and {int(short.sum()) - 5} more" if short.sum() > 5 else ""
    return DiagnosticFinding(
        code="very_short_runs",
        severity="warning",
        title=f"Very short compressor runs / failed starts ({int(short.sum())})",
        detail=(
            f"Run(s) shorter than {limit_minutes:g} min: {listed}{more}. Suggests a failed "
            "start, overload/thermal trip, or pressure cut-out. Log faster around these "
            "starts to see the start current."
        ),
    )


def _start_events(power: pd.DataFrame, state: pd.DataFrame) -> pd.DataFrame:
    rows = []
    on = state["compressor_on"].to_numpy()
    heater = (
        state["defrost_heater"].to_numpy() if "defrost_heater" in state else np.zeros(len(on), bool)
    )
    recovery = state["recovery"].to_numpy() if "recovery" in state else np.zeros(len(on), bool)
    times = state["time"]
    idx_starts = np.flatnonzero(state["start"].to_numpy())
    for k, i in enumerate(idx_starts):
        # run ends at the first off sample after i
        off_after = np.flatnonzero(~on[i:])
        end_i = i + int(off_after[0]) if len(off_after) else len(on) - 1
        prev_off_start = None
        if i > 0:
            on_before = np.flatnonzero(on[:i])
            prev_off_start = int(on_before[-1]) + 1 if len(on_before) else None
        rows.append(
            {
                "start_time": times.iloc[i],
                "on_minutes": (times.iloc[end_i] - times.iloc[i]).total_seconds() / 60.0,
                "off_minutes_before": (
                    (times.iloc[i] - times.iloc[prev_off_start]).total_seconds() / 60.0
                    if prev_off_start is not None and k > 0
                    else np.nan
                ),
                "first_power_W": power["power_W"].iloc[i],
                "first_current_A": power["current_A"].iloc[i] if "current_A" in power else np.nan,
                "complete": bool(len(off_after)),
                # run cut short by a defrost starting / first run after a defrost
                "ended_by_defrost": bool(len(off_after)) and bool(heater[end_i]),
                "after_defrost": bool(recovery[i]),
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "start_time",
            "on_minutes",
            "off_minutes_before",
            "first_power_W",
            "first_current_A",
            "complete",
            "ended_by_defrost",
            "after_defrost",
        ],
    )


def power_factor_losses(pf: float, power_w: float, voltage_v: float, ref_pf: float) -> dict:
    """Effect of running at `pf` instead of `ref_pf` for the same real power."""
    current = power_w / (voltage_v * pf)
    current_ref = power_w / (voltage_v * ref_pf)
    ratio = ref_pf / pf
    return {
        "current_A": current,
        "current_at_ref_A": current_ref,
        "current_increase_pct": (ratio - 1.0) * 100.0,
        "cable_loss_increase_pct": (ratio**2 - 1.0) * 100.0,
        "apparent_power_VA": power_w / pf,
        "apparent_power_at_ref_VA": power_w / ref_pf,
        "reactive_power_var": power_w * math.tan(math.acos(min(pf, 1.0))),
        "reactive_power_at_ref_var": power_w * math.tan(math.acos(ref_pf)),
    }


def _starts_per_hour(events: pd.DataFrame, starts: int, hours: float) -> float:
    """Cycling rate from start-to-start spacing (no log-edge bias); starts/duration if < 3."""
    if starts >= 3:
        span_s = (events["start_time"].iloc[-1] - events["start_time"].iloc[0]).total_seconds()
        if span_s > 0:
            return (starts - 1) / (span_s / 3600.0)
    return starts / hours if hours > 0 else 0.0


def _band_check(
    series: pd.Series, nominal: float, tol_pct: float, transient_max_samples: int = 0
) -> dict[str, Any]:
    """Supply band statistics. Isolated excursions of at most `transient_max_samples`
    consecutive samples are dropped first and counted in `transients_removed`."""
    s = pd.to_numeric(series, errors="coerce").dropna().reset_index(drop=True)
    lo, hi = nominal * (1 - tol_pct / 100.0), nominal * (1 + tol_pct / 100.0)
    if s.empty:
        return {"nominal": nominal, "low": lo, "high": hi, "samples": 0, "transients_removed": 0}
    outside = (s < lo) | (s > hi)
    transient = np.zeros(len(s), bool)
    removed = 0
    if transient_max_samples > 0:
        for a, b in _segments(outside.to_numpy()):
            if b - a <= transient_max_samples:
                transient[a:b] = True
                removed += 1
    s, outside = s[~transient], outside[~transient]
    return {
        "transients_removed": removed,
        "nominal": nominal,
        "low": lo,
        "high": hi,
        "samples": len(s),
        "mean": float(s.mean()),
        "min": float(s.min()),
        "max": float(s.max()),
        "outside_pct": float(outside.mean() * 100.0),
    }


def _mean(series: pd.Series | None, mask: pd.Series) -> float | None:
    if series is None:
        return None
    v = pd.to_numeric(series[mask.to_numpy()], errors="coerce").dropna()
    return float(v.mean()) if len(v) else None


def analyse_electrical_diagnostics(
    power: pd.DataFrame,
    th: ElectricalThresholds = DEFAULT_ELECTRICAL_THRESHOLDS,
    *,
    evaporator_temp: pd.Series | None = None,
) -> ElectricalDiagnostics:
    """Compressor cycles, supply quality and power factor from the power log.

    Defrosts are separated first (see diagnostics.defrost): electric-defrost heater samples
    are not compressor running, and the recovery run after each defrost is left out of the
    steady-state averages. `evaporator_temp` (°C, time-indexed) confirms natural defrosts.
    """
    power = power.sort_values("time").reset_index(drop=True)
    active = compressor_state(power, th)["compressor_on"].to_numpy()
    defrost = analyse_defrost(power, active, th.defrost, evaporator_temp=evaporator_temp)
    state = state_from_mask(power["time"], active & ~defrost.heater, th.settle_seconds)
    state["steady"] &= ~defrost.recovery
    state["defrost_heater"] = defrost.heater
    state["recovery"] = defrost.recovery
    events = _start_events(power, state)

    t = state["time"]
    hours = (t.iloc[-1] - t.iloc[0]).total_seconds() / 3600.0 if len(t) > 1 else 0.0
    starts = int(state["start"].sum())
    steady = state["steady"]

    def col(name: str) -> pd.Series | None:
        return power[name] if name in power.columns else None

    freq_mean = _mean(col("frequency_Hz"), pd.Series(True, index=power.index))
    nominal_hz = th.nominal_frequency_hz or (
        (60.0 if freq_mean > 55.0 else 50.0) if freq_mean is not None else 50.0
    )
    # Typical cycle: complete runs not cut short by, or recovering from, a defrost.
    typical = events[events["complete"] & ~events["ended_by_defrost"] & ~events["after_defrost"]]
    summary: dict[str, Any] = {
        "duration_hours": hours,
        "starts": starts,
        "starts_per_hour": _starts_per_hour(events, starts, hours),
        "runtime_percent": float(state["compressor_on"].mean() * 100.0) if len(state) else 0.0,
        "mean_on_minutes": float(typical["on_minutes"].mean()) if len(typical) else None,
        "mean_off_minutes": float(typical["off_minutes_before"].mean())
        if typical["off_minutes_before"].notna().any()
        else None,
        "settle_seconds_excluded": th.settle_seconds,
        "steady_power_W": _mean(col("power_W"), steady),
        "steady_current_A": _mean(col("current_A"), steady),
        "steady_voltage_V": _mean(col("voltage_V"), steady),
        "steady_power_factor": _mean(col("power_factor"), steady),
        "off_power_W": _mean(col("power_W"), pd.Series(~active)),
        "defrost": defrost.summary,
        "max_start_current_A": float(events["first_current_A"].max()) if len(events) else None,
        "voltage": _band_check(
            col("voltage_V") if col("voltage_V") is not None else pd.Series(dtype=float),
            th.nominal_voltage_v,
            th.voltage_tolerance_pct,
            th.supply_transient_max_samples,
        ),
        "frequency": _band_check(
            col("frequency_Hz") if col("frequency_Hz") is not None else pd.Series(dtype=float),
            nominal_hz,
            th.frequency_tolerance_pct,
            th.supply_transient_max_samples,
        ),
    }

    findings: list[DiagnosticFinding] = []
    done = events[events["complete"] & ~events["ended_by_defrost"]]
    short = short_runs_finding(done["start_time"], done["on_minutes"], th.very_short_run_minutes)
    if short is not None:
        findings.append(short)
    if summary["starts_per_hour"] >= th.short_cycling_starts_per_hour:
        findings.append(
            DiagnosticFinding(
                code="short_cycling",
                severity="warning",
                title="Compressor short cycling",
                detail=(
                    f"{summary['starts_per_hour']:.1f} starts/hour (limit "
                    f"{th.short_cycling_starts_per_hour:g}); mean on-time "
                    f"{summary['mean_on_minutes'] or float('nan'):.1f} min. Check controller "
                    "differential, low-pressure cut-out cycling, oversizing or low charge."
                ),
            )
        )
    for key, name, unit in (
        ("voltage", "Supply voltage", "V"),
        ("frequency", "Supply frequency", "Hz"),
    ):
        band = summary[key]
        if band.get("samples") and band["outside_pct"] > 0:
            tol = th.voltage_tolerance_pct if key == "voltage" else th.frequency_tolerance_pct
            findings.append(
                DiagnosticFinding(
                    code=f"{key}_out_of_range",
                    severity="warning",
                    title=f"{name} outside ±{tol:g} %",
                    detail=(
                        f"{band['outside_pct']:.2f} % of samples outside "
                        f"{band['low']:.2f}–{band['high']:.2f} {unit} "
                        f"(nominal {band['nominal']:g} {unit} ±{tol:g} %); range "
                        f"{band['min']:.2f}–{band['max']:.2f} {unit}, mean {band['mean']:.2f} {unit}."
                    ),
                )
            )
    pf = summary["steady_power_factor"]
    if pf is not None and pf < th.low_power_factor_below and summary["steady_power_W"]:
        v = summary["steady_voltage_V"] or th.nominal_voltage_v
        loss = power_factor_losses(pf, summary["steady_power_W"], v, th.reference_power_factor)
        summary["power_factor_losses"] = loss
        ref = th.reference_power_factor
        findings.append(
            DiagnosticFinding(
                code="low_power_factor",
                severity="warning",
                title=f"Low power factor while running ({pf:.2f})",
                detail=(
                    f"Running PF {pf:.2f} < {th.low_power_factor_below:g}. Compared with PF {ref:g} "
                    f"at the same {summary['steady_power_W']:.0f} W: current {loss['current_A']:.2f} A "
                    f"vs {loss['current_at_ref_A']:.2f} A (+{loss['current_increase_pct']:.0f} %), "
                    f"cable/supply I²R losses +{loss['cable_loss_increase_pct']:.0f} %, apparent "
                    f"power {loss['apparent_power_VA']:.0f} VA vs "
                    f"{loss['apparent_power_at_ref_VA']:.0f} VA, reactive power "
                    f"{loss['reactive_power_var']:.0f} var vs {loss['reactive_power_at_ref_var']:.0f} var."
                ),
            )
        )
    findings.extend(defrost.findings)
    summary["warnings"] = defrost.warnings
    return ElectricalDiagnostics(
        summary,
        events,
        state[["time", "compressor_on", "steady", "defrost_heater", "recovery"]],
        findings,
        defrost.events,
    )

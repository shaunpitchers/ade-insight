from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from ade_insight.diagnostics.electrical import running_state, short_runs_finding
from ade_insight.diagnostics.refrigeration import (
    DEFAULT_THRESHOLDS,
    DiagnosticFinding,
    DiagnosticThresholds,
)
from ade_insight.diagnostics.thermo import ThermoProvider
from ade_insight.io.pressure_log import LIQUID, SUCTION

# Saturation columns added to a pressure log (blends: dew for superheat/TD, bubble for subcooling).
SATURATION_COLUMNS = {
    "evaporating_temp_c": (SUCTION, 1.0),  # dew
    "evaporating_bubble_temp_c": (SUCTION, 0.0),
    "condensing_temp_c": (LIQUID, 0.0),  # bubble
    "condensing_dew_temp_c": (LIQUID, 1.0),
}


@dataclass(frozen=True)
class PressureThresholds:
    # Compressor running when high side − suction exceeds on; stopped below off (bar).
    running_dp_on_bar: float = 1.0
    running_dp_off_bar: float = 0.5
    settle_seconds: float = 120.0
    very_short_run_minutes: float = 2.0
    # After the compressor stops, the pressures take minutes to equalise through the metering
    # device, so a pressure-difference rule over-runs. Each run is cut at the last sample
    # within this margin of its minimum suction pressure (suction rises once it stops).
    stop_suction_margin_bar: float = 0.03
    # Transducer zero check: both sensors read the same pressure once the system has
    # equalised after the compressor stops.
    equalised_after_stop_minutes: float = 10.0
    equalised_dp_below_bar: float = 0.3
    transducer_offset_warn_bar: float = 0.1


DEFAULT_PRESSURE_THRESHOLDS = PressureThresholds()


@dataclass(frozen=True)
class PressureAnalysis:
    summary: dict[str, Any]
    timeseries: pd.DataFrame  # time, pressures, saturation temps, ratio, lift, state
    findings: list[DiagnosticFinding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def add_saturation_temperatures(
    log: pd.DataFrame, refrigerant: str, thermo: ThermoProvider
) -> pd.DataFrame:
    """Add saturation temps (°C), pressure ratio and lift. Out-of-range pressures -> NaN."""
    out = log.copy()
    for name, (pcol, quality) in SATURATION_COLUMNS.items():
        values = np.full(len(out), np.nan)
        cache: dict[float, float] = {}
        for i, p in enumerate(out[pcol].to_numpy(dtype=float)):
            if not np.isfinite(p) or p <= 0:
                continue
            key = round(p, 4)
            if key not in cache:
                try:
                    cache[key] = thermo.saturation_temperature_c(
                        refrigerant=refrigerant, pressure_kpa_abs=key * 100.0, quality=quality
                    )
                except ValueError:
                    cache[key] = np.nan
            values[i] = cache[key]
        out[name] = values
    out["pressure_ratio"] = out[LIQUID] / out[SUCTION]
    out["temperature_lift_k"] = out["condensing_dew_temp_c"] - out["evaporating_temp_c"]
    return out


def transducer_offset(ts: pd.DataFrame, th: PressureThresholds) -> dict[str, Any]:
    """Suction − high-side reading while equalised (compressor long stopped)."""
    on = ts["compressor_on"].to_numpy()
    t = pd.to_datetime(ts["time"])
    last_on = t.where(pd.Series(on, index=ts.index)).ffill()
    since_stop_min = (t - last_on).dt.total_seconds() / 60.0
    dp = ts[LIQUID] - ts[SUCTION]
    mask = (
        ~ts["compressor_on"]
        & (since_stop_min >= th.equalised_after_stop_minutes)
        & (dp.abs() < th.equalised_dp_below_bar)
    )
    diff = (ts[SUCTION] - ts[LIQUID])[mask].dropna()
    if diff.empty:
        return {"samples": 0, "offset_bar": None}
    return {
        "samples": len(diff),
        "offset_bar": float(diff.median()),
        "equalised_pressure_bar_abs": float(ts.loc[mask, SUCTION].median()),
    }


def analyse_pressure_log(
    log: pd.DataFrame,
    refrigerant: str,
    thermo: ThermoProvider,
    *,
    state: pd.DataFrame | None = None,
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
    pressure_thresholds: PressureThresholds = DEFAULT_PRESSURE_THRESHOLDS,
    align_tolerance_s: float = 30.0,
) -> PressureAnalysis:
    """Saturation temperatures over time and steady-running means.

    `state` (time, compressor_on, steady), e.g. from the power log, is preferred. Without it
    the compressor is taken as running from the pressure difference (high side − suction).
    """
    th = pressure_thresholds
    warnings: list[str] = []
    ts = add_saturation_temperatures(log, refrigerant, thermo)
    for name in SATURATION_COLUMNS:
        missing = ts[name].isna() & ts[SUCTION if "evap" in name else LIQUID].notna()
        if missing.any():
            warnings.append(
                f"{name}: {int(missing.sum())} samples outside the {refrigerant} table range."
            )

    if state is None:
        run = pressure_running_state(ts, th)
        state_source = "pressure difference (runs end at minimum suction pressure)"
    else:
        run = align_state(ts["time"], state, align_tolerance_s)
        state_source = "power log"
        if not run["compressor_on"].any():
            warnings.append(
                "No pressure samples coincide with compressor running in the power log; "
                "check that both logs cover the same period (clock offset?)."
            )
    ts["compressor_on"] = run["compressor_on"].to_numpy()
    ts["steady"] = run["steady"].to_numpy()

    steady = ts[ts["steady"]]

    def mean(col: str) -> float | None:
        v = steady[col].dropna()
        return float(v.mean()) if len(v) else None

    t = pd.to_datetime(ts["time"])
    hours = (t.iloc[-1] - t.iloc[0]).total_seconds() / 3600.0 if len(t) > 1 else 0.0
    summary: dict[str, Any] = {
        "refrigerant": refrigerant,
        "thermo_source": getattr(thermo, "source_name", None),
        "start": str(t.iloc[0]) if len(t) else None,
        "end": str(t.iloc[-1]) if len(t) else None,
        "duration_hours": hours,
        "samples": len(ts),
        "running_state_source": state_source,
        "runtime_percent": float(ts["compressor_on"].mean() * 100.0) if len(ts) else 0.0,
        "steady_samples": len(steady),
        "steady": {
            c: mean(c)
            for c in (
                SUCTION,
                LIQUID,
                *SATURATION_COLUMNS,
                "pressure_ratio",
                "temperature_lift_k",
            )
        },
        "steady_min_evaporating_temp_c": float(steady["evaporating_temp_c"].min())
        if steady["evaporating_temp_c"].notna().any()
        else None,
        "steady_max_condensing_temp_c": float(steady["condensing_temp_c"].max())
        if steady["condensing_temp_c"].notna().any()
        else None,
    }
    findings: list[DiagnosticFinding] = []
    if state is None:  # with a power log, cycles are reported by the electrical analysis
        runs = _runs(t, ts["compressor_on"].to_numpy())
        summary["starts"] = int(run["start"].sum())
        summary["runs"] = runs.assign(start=runs["start"].astype(str)).to_dict("records")
        done = runs[runs["complete"].astype(bool)]
        short = short_runs_finding(done["start"], done["minutes"], th.very_short_run_minutes)
        if short is not None:
            findings.append(short)

    offset = transducer_offset(ts, th)
    summary["transducer_offset"] = offset
    off_bar = offset.get("offset_bar")
    if off_bar is not None and abs(off_bar) > th.transducer_offset_warn_bar:
        findings.append(
            DiagnosticFinding(
                code="pressure_transducer_offset",
                severity="notice",
                title="Pressure transducers disagree when equalised",
                detail=(
                    f"With the compressor stopped and pressures equalised, suction reads "
                    f"{off_bar:+.3f} bar relative to the high side (limit "
                    f"±{th.transducer_offset_warn_bar:g} bar). Check transducer zero / calibration."
                ),
            )
        )
    elif off_bar is None:
        warnings.append("No equalised (long-off) period found to check transducer zero offset.")

    ratio = summary["steady"]["pressure_ratio"]
    if ratio is not None and ratio > thresholds.high_pressure_ratio_above:
        findings.append(
            DiagnosticFinding(
                code="high_pressure_ratio",
                severity="warning",
                title="High pressure ratio",
                detail=(
                    f"Steady-running pressure ratio {ratio:.1f}:1 > "
                    f"{thresholds.high_pressure_ratio_above:g}:1: high condensing pressure, low "
                    "suction pressure, or compressor stress."
                ),
            )
        )
    return PressureAnalysis(summary, ts, findings, warnings)


def pressure_running_state(
    log: pd.DataFrame, th: PressureThresholds = DEFAULT_PRESSURE_THRESHOLDS
) -> pd.DataFrame:
    """Compressor state from the pressure difference, runs cut at minimum suction."""
    dp = log[LIQUID] - log[SUCTION]
    run = running_state(
        log["time"], dp, th.running_dp_on_bar, th.running_dp_off_bar, th.settle_seconds
    )
    return _trim_runs_at_suction_minimum(run, log[SUCTION], th.stop_suction_margin_bar)


def _start_seconds(time: pd.Series, on: np.ndarray) -> np.ndarray:
    starts = on & ~np.r_[True, on[:-1]]
    t = pd.to_datetime(time)[starts]
    return (t - pd.Timestamp("2000-01-01", tz=t.dt.tz)).dt.total_seconds().to_numpy()


def estimate_time_offset(
    pressure_log: pd.DataFrame,
    power_state: pd.DataFrame,
    *,
    max_offset_s: float = 2 * 3600.0,
    tolerance_s: float = 30.0,
    th: PressureThresholds = DEFAULT_PRESSURE_THRESHOLDS,
) -> dict[str, Any]:
    """Offset (s) to add to the pressure-log clock so its compressor starts line up with the
    power log's. Each start pair gives a candidate; the one matching most starts wins, ties
    going to the smallest shift (the clocks are synced by hand, so small offsets are likely).
    """
    p = _start_seconds(
        pressure_log["time"], pressure_running_state(pressure_log, th)["compressor_on"].to_numpy()
    )
    q = np.sort(
        _start_seconds(power_state["time"], power_state["compressor_on"].to_numpy(dtype=bool))
    )
    result: dict[str, Any] = {
        "offset_s": None,
        "matched_starts": 0,
        "pressure_starts": len(p),
        "power_starts": len(q),
    }
    if len(p) == 0 or len(q) == 0:
        return result
    candidates = (q[None, :] - p[:, None]).ravel()
    candidates = candidates[np.abs(candidates) <= max_offset_s]
    best: tuple[int, float, float] | None = None  # (matches, -|offset|, offset)
    for d in np.unique(np.round(candidates)):
        shifted = p + d
        idx = np.clip(np.searchsorted(q, shifted), 1, len(q) - 1)
        nearest = np.minimum(np.abs(q[idx] - shifted), np.abs(q[idx - 1] - shifted))
        hit = nearest <= tolerance_s
        key = (int(hit.sum()), -abs(d), float(d))
        if best is None or key[:2] > best[:2]:
            best = key
    if best is None or best[0] == 0:
        return result
    # Refine: median residual of the matched starts.
    d = best[2]
    shifted = p + d
    idx = np.clip(np.searchsorted(q, shifted), 1, len(q) - 1)
    left, right = q[idx - 1] - shifted, q[idx] - shifted
    resid = np.where(np.abs(left) < np.abs(right), left, right)
    matched = np.abs(resid) <= tolerance_s
    result.update(
        offset_s=float(d + np.median(resid[matched])),
        matched_starts=int(matched.sum()),
        match_fraction=float(matched.sum() / min(len(p), len(q))),
    )
    return result


def _runs(t: pd.Series, on: np.ndarray) -> pd.DataFrame:
    """Start time, minutes and completeness of each run (log-start run excluded)."""
    rows = []
    starts = np.flatnonzero(on & ~np.r_[True, on[:-1]])
    for i in starts:
        off = np.flatnonzero(~on[i:])
        end = i + int(off[0]) if len(off) else len(on) - 1
        rows.append(
            {
                "start": t.iloc[i],
                "minutes": (t.iloc[end] - t.iloc[i]).total_seconds() / 60.0,
                "complete": bool(len(off)),
            }
        )
    return pd.DataFrame(rows, columns=["start", "minutes", "complete"])


def _trim_runs_at_suction_minimum(
    run: pd.DataFrame, suction: pd.Series, margin_bar: float
) -> pd.DataFrame:
    run = run.copy()
    on = run["compressor_on"].to_numpy().copy()
    p = suction.to_numpy(dtype=float)
    segment = np.cumsum(np.r_[True, on[1:] != on[:-1]])
    for seg in np.unique(segment[on]):
        idx = np.flatnonzero(segment == seg)
        if idx[-1] == len(on) - 1:
            continue  # still running when the log ends
        seg_p = p[idx]
        if not np.isfinite(seg_p).any():
            continue
        near_min = np.flatnonzero(seg_p <= np.nanmin(seg_p) + margin_bar)
        on[idx[near_min[-1] + 1 :]] = False
    run["compressor_on"] = on
    run["steady"] = run["steady"].to_numpy() & on
    return run


def align_state(time: pd.Series, state: pd.DataFrame, tolerance_s: float) -> pd.DataFrame:
    """compressor_on (nearest `state` row) and steady for each `time`.

    steady requires the `state` rows on both sides (within tolerance) to be steady, so
    samples straddling a start or stop are excluded even with a small clock error.
    """
    unit = "ns"
    left = pd.DataFrame({"time": pd.to_datetime(time).dt.as_unit(unit), "_i": range(len(time))})
    left = left.sort_values("time")
    right = state[["time", "compressor_on", "steady"]].sort_values("time")
    right = right.assign(time=pd.to_datetime(right["time"]).dt.as_unit(unit))
    tol = pd.Timedelta(seconds=tolerance_s)

    def merge(direction: str) -> pd.DataFrame:
        return pd.merge_asof(
            left, right, on="time", direction=direction, tolerance=tol
        ).sort_values("_i")

    nearest, before, after = merge("nearest"), merge("backward"), merge("forward")
    return pd.DataFrame(
        {
            "compressor_on": nearest["compressor_on"].eq(True).to_numpy(),
            "steady": (before["steady"].eq(True) & after["steady"].eq(True)).to_numpy(),
        }
    )

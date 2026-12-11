from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import numpy as np
import pandas as pd

from ade_insight.diagnostics.refrigeration import DiagnosticFinding


@dataclass(frozen=True)
class DefrostThresholds:
    # Electric defrost: a resistive heater runs at unity power factor, a compressor motor
    # does not. Samples above the power threshold with PF >= resistive_pf_min (and reactive
    # power <= resistive_var_ratio_max x real power, when logged) are heater samples.
    resistive_pf_min: float = 0.97
    resistive_var_ratio_max: float = 0.2
    # PF separation needs the compressor's own running PF to sit clearly below this.
    compressor_pf_max_for_separation: float = 0.95
    heater_min_minutes: float = 2.0
    heater_gap_fill_seconds: float = 30.0  # mixed samples at a changeover stay in the event
    # Natural (off-cycle) defrost: an off period much longer than the normal off-cycle.
    natural_min_off_minutes: float = 15.0
    natural_off_ratio: float = 3.0  # x median off-cycle duration
    # The evaporator must rise above this for the ice to melt.
    melt_temp_c: float = 0.0
    recovery_window_minutes: float = 60.0  # first run starting within this after a defrost


DEFAULT_DEFROST_THRESHOLDS = DefrostThresholds()

EVENT_COLUMNS = [
    "type",  # electric | natural
    "confidence",  # confirmed | probable
    "start",
    "heater_minutes",
    "off_minutes",  # electric: drip time after the heater; natural: whole off period
    "heater_energy_Wh",
    "heater_power_W",
    "max_evaporator_temp_c",
    "hours_since_previous",
]


@dataclass
class DefrostAnalysis:
    heater: np.ndarray  # bool per power sample
    recovery: np.ndarray  # bool per power sample: first compressor run after a defrost
    events: pd.DataFrame
    summary: dict[str, Any]
    findings: list[DiagnosticFinding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _segments(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end) index pairs of True runs."""
    if not len(mask):
        return []
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(int)))
    return list(zip(edges[::2], edges[1::2], strict=True))


def _dt_seconds(t: pd.Series) -> np.ndarray:
    dt = t.diff().dt.total_seconds().to_numpy(copy=True)
    median = np.nanmedian(dt) if len(dt) > 1 else 0.0
    dt[0] = median
    return np.clip(np.nan_to_num(dt, nan=median), 0, 5 * median if median else None)


def detect_heater(
    power: pd.DataFrame, active: np.ndarray, th: DefrostThresholds
) -> tuple[np.ndarray, str | None]:
    """Heater samples among `active` (above the on threshold). Returns (mask, warning)."""
    if "power_factor" not in power:
        return np.zeros(len(power), bool), "No power factor logged: electric defrost not separated."
    pf = pd.to_numeric(power["power_factor"], errors="coerce").to_numpy()
    if not active.any() or np.isnan(pf[active]).all():
        return np.zeros(len(power), bool), "No power factor logged: electric defrost not separated."
    resistive = active & (pf >= th.resistive_pf_min)
    if "reactive_power_var" in power:
        q = pd.to_numeric(power["reactive_power_var"], errors="coerce").abs().to_numpy()
        p = pd.to_numeric(power["power_W"], errors="coerce").to_numpy()
        ok = np.isnan(q) | (q <= th.resistive_var_ratio_max * np.maximum(p, 1e-9))
        resistive &= ok

    compressor_pf = pf[active & ~resistive]
    compressor_pf = compressor_pf[~np.isnan(compressor_pf)]
    if resistive.any() and (
        len(compressor_pf) == 0 or np.median(compressor_pf) > th.compressor_pf_max_for_separation
    ):
        return np.zeros(len(power), bool), (
            "Compressor running PF is close to unity, so a defrost heater cannot be told apart "
            "electrically; electric defrost not separated."
        )

    t = pd.to_datetime(power["time"])
    secs = (t - t.iloc[0]).dt.total_seconds().to_numpy()
    heater = resistive.copy()
    # Fill short non-resistive gaps between heater samples (changeover / mixed samples).
    segs = _segments(resistive)
    for (_, e1), (s2, _) in pairwise(segs):
        if secs[s2] - secs[e1 - 1] <= th.heater_gap_fill_seconds + 1e-6:
            heater[e1:s2] = active[e1:s2] | heater[e1:s2]
    for s, e in _segments(heater):
        if secs[e - 1] - secs[s] < th.heater_min_minutes * 60.0:
            heater[s:e] = False
    return heater, None


def analyse_defrost(
    power: pd.DataFrame,
    active: np.ndarray,
    th: DefrostThresholds = DEFAULT_DEFROST_THRESHOLDS,
    *,
    evaporator_temp: pd.Series | None = None,
) -> DefrostAnalysis:
    """Find electric and natural defrosts in a power log.

    `active`: samples above the compressor on-threshold (heater or compressor).
    `evaporator_temp`: optional evaporator temperature indexed by time (°C), used to confirm
    natural defrosts and to check that each defrost reached melting temperature.
    """
    power = power.reset_index(drop=True)
    t = pd.to_datetime(power["time"])
    warnings: list[str] = []
    heater, warning = detect_heater(power, active, th)
    if warning:
        warnings.append(warning)
    compressor = active & ~heater
    dt = _dt_seconds(t)
    p = pd.to_numeric(power["power_W"], errors="coerce").fillna(0).to_numpy()

    evap = None
    if evaporator_temp is not None and evaporator_temp.notna().any():
        evap = evaporator_temp.dropna().sort_index()

    def max_evap(i0: int, i1: int) -> float | None:
        if evap is None:
            return None
        # extend 10 min past the end: the evaporator peaks as the heater stops
        window = evap.loc[t.iloc[i0] : t.iloc[min(i1, len(t) - 1)] + pd.Timedelta(minutes=10)]
        return float(window.max()) if len(window) else None

    comp_runs = _segments(compressor)
    events: list[dict[str, Any]] = []
    defrost_ends: list[int] = []  # power index where each defrost period ends

    for s, e in _segments(heater):
        next_run = next((rs for rs, _ in comp_runs if rs >= e), len(t))
        drip_end = next_run if next_run < len(t) else len(t) - 1
        events.append(
            {
                "type": "electric",
                "confidence": "confirmed",
                "start": t.iloc[s],
                "heater_minutes": float(dt[s:e].sum() / 60.0),
                "off_minutes": float((t.iloc[drip_end] - t.iloc[e - 1]).total_seconds() / 60.0),
                "heater_energy_Wh": float((p[s:e] * dt[s:e]).sum() / 3600.0),
                "heater_power_W": float(np.median(p[s:e])),
                "max_evaporator_temp_c": max_evap(s, drip_end),
            }
        )
        defrost_ends.append(drip_end)

    # Natural defrost: unusually long compressor-off periods with no heater.
    offs = []
    for (_, e1), (s2, _) in pairwise(comp_runs):
        if not heater[e1:s2].any():
            offs.append((e1, s2, (t.iloc[s2] - t.iloc[e1]).total_seconds() / 60.0))
    if offs:
        median_off = float(np.median([m for *_, m in offs]))
        limit = max(th.natural_min_off_minutes, th.natural_off_ratio * median_off)
        for e1, s2, minutes in offs:
            if minutes < limit:
                continue
            peak = max_evap(e1, s2)
            if peak is not None and peak <= th.melt_temp_c:
                continue  # a long off, but the evaporator never thawed
            events.append(
                {
                    "type": "natural",
                    "confidence": "confirmed" if peak is not None else "probable",
                    "start": t.iloc[e1],
                    "heater_minutes": 0.0,
                    "off_minutes": float(minutes),
                    "heater_energy_Wh": 0.0,
                    "heater_power_W": None,
                    "max_evaporator_temp_c": peak,
                }
            )
            defrost_ends.append(s2)

    ev = pd.DataFrame(events, columns=EVENT_COLUMNS[:-1])
    ev["hours_since_previous"] = np.nan
    if len(ev):
        order = np.argsort(ev["start"].to_numpy())
        ev = ev.iloc[order].reset_index(drop=True)
        defrost_ends = [defrost_ends[i] for i in order]
        ev["hours_since_previous"] = ev["start"].diff().dt.total_seconds() / 3600.0

    recovery = np.zeros(len(t), bool)
    for end in defrost_ends:
        run = next(((rs, re) for rs, re in comp_runs if rs >= end), None)
        if (
            run
            and (t.iloc[run[0]] - t.iloc[end]).total_seconds() <= th.recovery_window_minutes * 60
        ):
            recovery[run[0] : run[1]] = True

    total_wh = float((p * dt).sum() / 3600.0)
    heater_wh = float(ev["heater_energy_Wh"].sum()) if len(ev) else 0.0
    electric = ev[ev["type"] == "electric"]
    natural = ev[ev["type"] == "natural"]
    summary: dict[str, Any] = {
        "electric_defrosts": len(electric),
        "natural_defrosts": len(natural),
        "natural_probable": int((natural["confidence"] == "probable").sum()),
        "mean_interval_hours": float(ev["hours_since_previous"].mean())
        if ev["hours_since_previous"].notna().any()
        else None,
        "mean_heater_minutes": float(electric["heater_minutes"].mean()) if len(electric) else None,
        "heater_power_W": float(electric["heater_power_W"].median()) if len(electric) else None,
        "heater_energy_Wh": heater_wh,
        "heater_energy_percent": heater_wh / total_wh * 100.0 if total_wh > 0 else None,
        "recovery_runs_excluded": len(defrost_ends),
    }

    findings: list[DiagnosticFinding] = []
    if evap is not None and len(ev):
        cold = ev[
            ev["max_evaporator_temp_c"].notna() & (ev["max_evaporator_temp_c"] <= th.melt_temp_c)
        ]
        if len(cold):
            listed = ", ".join(
                f"{row.start:%d %b %H:%M} ({row.max_evaporator_temp_c:.1f} °C)"
                for row in cold.head(5).itertuples()
            )
            findings.append(
                DiagnosticFinding(
                    code="incomplete_defrost",
                    severity="notice",
                    title=f"Defrost did not reach {th.melt_temp_c:g} °C ({len(cold)})",
                    detail=(
                        f"The evaporator stayed at or below {th.melt_temp_c:g} °C during: {listed}. "
                        "Ice cannot clear; check heater, termination probe position and "
                        "defrost duration."
                    ),
                )
            )
    return DefrostAnalysis(heater, recovery, ev, summary, findings, warnings)


def defrost_heater_mask(
    power: pd.DataFrame,
    on_threshold_w: float,
    th: DefrostThresholds | None = None,
) -> np.ndarray:
    """Electric defrost heater samples in a power frame (all False if not separable).

    Uses a plain on-threshold for `active`, as the BS EN energy results do.
    """
    if len(power) == 0 or "power_W" not in power:
        return np.zeros(len(power), bool)
    p = pd.to_numeric(power["power_W"], errors="coerce").to_numpy()
    active = np.nan_to_num(p, nan=0.0) >= on_threshold_w
    heater, _ = detect_heater(power.reset_index(drop=True), active, th or DefrostThresholds())
    return heater

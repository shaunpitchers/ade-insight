from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ade_insight.core.probe_calibration import CalibrationSet, apply_calibration
from ade_insight.diagnostics.electrical import (
    DEFAULT_ELECTRICAL_THRESHOLDS,
    ElectricalThresholds,
)
from ade_insight.diagnostics.refrigeration import (
    DEFAULT_THRESHOLDS,
    DiagnosticThresholds,
    RefrigerationDiagnosticResult,
    RefrigerationSample,
    analyse_refrigeration_sample,
)
from ade_insight.diagnostics.schematic import (
    DEFAULT_SCHEMATIC_SVG,
    annotate_svg_schematic,
    schematic_status_from_findings,
    schematic_values_from_diagnostic,
    schematic_values_from_system,
)
from ade_insight.diagnostics.system import SystemDiagnosticResult
from ade_insight.diagnostics.thermo import ThermoProvider


@dataclass(frozen=True)
class DiagnosticRunOutput:
    result: RefrigerationDiagnosticResult
    summary_path: Path
    schematic_path: Path | None


def run_refrigeration_diagnostic(
    sample: RefrigerationSample,
    thermo: ThermoProvider,
    *,
    out_dir: Path,
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
    schematic_svg: Path | None = DEFAULT_SCHEMATIC_SVG,
) -> DiagnosticRunOutput:
    """Analyse one set of readings and write summary.json (+ annotated schematic) to out_dir."""
    result = analyse_refrigeration_sample(sample, thermo, thresholds)

    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(result.__dict__, indent=2), encoding="utf-8")

    schematic_path = None
    if schematic_svg is not None:
        schematic_path = annotate_svg_schematic(
            svg_path=schematic_svg,
            out_path=out_dir / "schematic.svg",
            values_by_id=schematic_values_from_diagnostic(result),
            status_by_id=schematic_status_from_findings(result.findings),
        )
    return DiagnosticRunOutput(result, summary_path, schematic_path)


@dataclass(frozen=True)
class SystemRunOutput:
    result: SystemDiagnosticResult
    summary_path: Path
    schematic_path: Path | None
    plots: dict[str, Path] = field(default_factory=dict)  # title -> PNG


def run_system_diagnostic(
    *,
    power_path: Path,
    temp_path: Path,
    out_dir: Path,
    pressure_path: Path | None = None,
    refrigerant: str | None = None,
    thermo: ThermoProvider | None = None,
    evaporator_airflow_m3h: float | None = None,
    condenser_airflow_m3h: float | None = None,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
    electrical_thresholds: ElectricalThresholds = DEFAULT_ELECTRICAL_THRESHOLDS,
    pressure_offset_s: float = 0.0,
    auto_sync_pressure: bool = False,
    tz: str = "Europe/London",
    schematic_svg: Path | None = DEFAULT_SCHEMATIC_SVG,
    probe_calibration: CalibrationSet | None = None,
) -> SystemRunOutput:
    """Diagnose a test from its log files; write summary, CSVs, plots and the schematic."""
    from ade_insight.diagnostics.plots import (
        plot_electrical_diagnostics,
        plot_pressure_diagnostics,
        plot_system_temperatures,
    )
    from ade_insight.diagnostics.system import analyse_system
    from ade_insight.io.power_txt import parse_power_txt_si
    from ade_insight.io.pressure_log import parse_pressure_log
    from ade_insight.io.temp_csv import parse_temp_rh_csv

    power = parse_power_txt_si(power_path, tz=tz)
    temps, _ = parse_temp_rh_csv(temp_path, tz=tz)
    temps, cal_report = apply_calibration(temps, probe_calibration)
    pressure = parse_pressure_log(pressure_path, tz=tz)[0] if pressure_path else None
    if pressure is not None and thermo is None:
        raise ValueError("A thermo provider is needed with a pressure log.")
    result = analyse_system(
        power,
        temps,
        refrigerant=refrigerant,
        evaporator_airflow_m3h=evaporator_airflow_m3h,
        condenser_airflow_m3h=condenser_airflow_m3h,
        start=start,
        end=end,
        thresholds=thresholds,
        electrical_thresholds=electrical_thresholds,
        pressure=pressure,
        thermo=thermo,
        pressure_offset_s=pressure_offset_s,
        auto_sync_pressure=auto_sync_pressure,
        probe_calibration=cal_report.to_dict(),
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(result.to_dict(), indent=2, default=str), "utf-8")
    if result.start_events is not None:
        result.start_events.to_csv(out_dir / "compressor_starts.csv", index=False)
    if result.defrost_events is not None and len(result.defrost_events):
        result.defrost_events.to_csv(out_dir / "defrosts.csv", index=False)
    if result.timeseries is not None:
        result.timeseries.to_csv(out_dir / "pressure_timeseries.csv", index=False)

    plots: dict[str, Path] = {}
    window = power
    if start is not None:
        window = window[pd.to_datetime(window["time"]) >= start]
    if end is not None:
        window = window[pd.to_datetime(window["time"]) < end]
    state = result.compressor_state
    if state is not None and not window.empty:
        th = electrical_thresholds
        band = (
            th.nominal_voltage_v * (1 - th.voltage_tolerance_pct / 100.0),
            th.nominal_voltage_v * (1 + th.voltage_tolerance_pct / 100.0),
        )
        plots["Compressor electrical"] = plot_electrical_diagnostics(
            window.reset_index(drop=True),
            state,
            out_dir / "electrical.png",
            title="Compressor electrical",
            voltage_band=band,
        )
    if result.temperatures is not None and len(result.temperatures.columns) > 1:
        plots["System temperatures"] = plot_system_temperatures(
            result.temperatures,
            state,
            out_dir / "temperatures.png",
            title="System temperatures (F-channels)",
            labels={},
        )
    if result.timeseries is not None and not result.timeseries.empty:
        plots["Pressures & saturation"] = plot_pressure_diagnostics(
            result.timeseries,
            out_dir / "pressures.png",
            title=f"Pressures and saturation temperatures ({refrigerant})",
        )

    schematic_path = None
    if schematic_svg is not None:
        schematic_path = annotate_svg_schematic(
            svg_path=schematic_svg,
            out_path=out_dir / "schematic.svg",
            values_by_id=schematic_values_from_system(result),
            status_by_id=schematic_status_from_findings(result.findings),
        )
    return SystemRunOutput(result, summary_path, schematic_path, plots)

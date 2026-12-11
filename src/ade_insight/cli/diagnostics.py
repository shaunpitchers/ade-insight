from __future__ import annotations

import json
from pathlib import Path

import typer

from ade_insight.diagnostics.refrigeration import RefrigerationSample, analyse_refrigeration_sample
from ade_insight.diagnostics.schematic import (
    annotate_svg_schematic,
    schematic_values_from_diagnostic,
)
from ade_insight.diagnostics.thermo import get_thermo_provider

app = typer.Typer(help="Refrigeration diagnostic tools")


@app.command("refrigeration")
def refrigeration(
    refrigerant: str = typer.Option(
        ..., "--refrigerant", help="e.g. R290, R600a, R404A, R452A (built-in) or any REFPROP fluid"
    ),
    suction_pressure_bar_g: float = typer.Option(..., "--suction-pressure-bar-g"),
    liquid_pressure_bar_g: float = typer.Option(..., "--liquid-pressure-bar-g"),
    suction_line_temp_c: float = typer.Option(..., "--suction-line-temp-c"),
    liquid_line_temp_c: float = typer.Option(..., "--liquid-line-temp-c"),
    product_space_temp_c: float | None = typer.Option(None, "--product-space-temp-c"),
    ambient_temp_c: float | None = typer.Option(None, "--ambient-temp-c"),
    evaporator_air_in_c: float | None = typer.Option(None, "--evaporator-air-in-c"),
    evaporator_air_out_c: float | None = typer.Option(None, "--evaporator-air-out-c"),
    condenser_air_in_c: float | None = typer.Option(None, "--condenser-air-in-c"),
    condenser_air_out_c: float | None = typer.Option(None, "--condenser-air-out-c"),
    discharge_temp_c: float | None = typer.Option(None, "--discharge-temp-c"),
    evaporator_airflow_m3h: float | None = typer.Option(None, "--evaporator-airflow-m3h"),
    condenser_airflow_m3h: float | None = typer.Option(None, "--condenser-airflow-m3h"),
    refprop_root: str | None = typer.Option(
        None, "--refprop-root", help="REFPROP folder; built-in tables are used if unavailable"
    ),
    out_json: Path = typer.Option(Path("out/diagnostics/refrigeration_summary.json"), "--out-json"),
    schematic_svg: Path | None = typer.Option(None, "--schematic-svg"),
    schematic_out: Path | None = typer.Option(None, "--schematic-out"),
) -> None:
    sample = RefrigerationSample(
        refrigerant=refrigerant,
        suction_pressure_bar_g=suction_pressure_bar_g,
        liquid_pressure_bar_g=liquid_pressure_bar_g,
        suction_line_temp_c=suction_line_temp_c,
        liquid_line_temp_c=liquid_line_temp_c,
        product_space_temp_c=product_space_temp_c,
        ambient_temp_c=ambient_temp_c,
        evaporator_air_in_c=evaporator_air_in_c,
        evaporator_air_out_c=evaporator_air_out_c,
        condenser_air_in_c=condenser_air_in_c,
        condenser_air_out_c=condenser_air_out_c,
        discharge_temp_c=discharge_temp_c,
        evaporator_airflow_m3h=evaporator_airflow_m3h,
        condenser_airflow_m3h=condenser_airflow_m3h,
    )
    thermo = get_thermo_provider(refprop_root)
    result = analyse_refrigeration_sample(sample, thermo)
    typer.echo(f"Thermo source: {result.thermo_source}")

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result.__dict__, indent=2), encoding="utf-8")
    typer.echo(f"Summary: {out_json}")

    first = result.findings[0] if result.findings else {}
    typer.echo(f"Finding: {first.get('severity', '').upper()} {first.get('title', '')}")

    if schematic_svg:
        schematic_target = schematic_out or out_json.with_suffix(".svg")
        values = schematic_values_from_diagnostic(result)
        annotate_svg_schematic(
            svg_path=schematic_svg,
            out_path=schematic_target,
            values_by_id=values,
        )
        typer.echo(f"Annotated schematic: {schematic_target}")


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def _echo_findings(findings: list[dict], warnings: list[str]) -> None:
    for f in findings:
        typer.echo(f"[{f['severity']}] {f['title']}: {f['detail']}")
    for w in warnings:
        typer.echo(f"Warning: {w}")


@app.command("pressure-log")
def pressure_log(
    path: Path = typer.Argument(..., exists=True, help="Pressure logger CSV export"),
    refrigerant: str = typer.Option(..., "--refrigerant"),
    preset: str = typer.Option("Default", "--preset", help="Threshold preset: Default, Freezer"),
    refprop_root: str | None = typer.Option(None, "--refprop-root"),
    out_dir: Path = typer.Option(Path("out/diagnostics/pressure"), "--out-dir"),
) -> None:
    """Pressure log on its own: saturation temps, cycles (from pressure difference),
    transducer zero check, and a time plot."""
    from dataclasses import asdict

    from ade_insight.diagnostics.plots import plot_pressure_diagnostics
    from ade_insight.diagnostics.pressure import analyse_pressure_log
    from ade_insight.io.pressure_log import parse_pressure_log

    log, report = parse_pressure_log(path)
    thermo = get_thermo_provider(refprop_root)
    typer.echo(f"Thermo source: {getattr(thermo, 'source_name', type(thermo).__name__)}")
    from ade_insight.diagnostics.refrigeration import THRESHOLD_PRESETS

    if preset not in THRESHOLD_PRESETS:
        raise typer.BadParameter(f"--preset must be one of {', '.join(THRESHOLD_PRESETS)}")
    a = analyse_pressure_log(log, refrigerant, thermo, thresholds=THRESHOLD_PRESETS[preset])
    findings = [asdict(f) for f in a.findings]
    _write_json(
        out_dir / "summary.json",
        {
            "parse": asdict(report),
            "summary": a.summary,
            "findings": findings,
            "warnings": a.warnings,
        },
    )
    a.timeseries.to_csv(out_dir / "timeseries.csv", index=False)
    plot = plot_pressure_diagnostics(
        a.timeseries, out_dir / "pressure_timeseries.png", title=f"{path.name} ({refrigerant})"
    )
    steady = a.summary["steady"]
    if steady["evaporating_temp_c"] is not None:
        typer.echo(
            f"Steady running: evaporating {steady['evaporating_temp_c']:.1f} °C, condensing "
            f"{steady['condensing_temp_c']:.1f} °C, ratio {steady['pressure_ratio']:.2f}:1"
        )
    _echo_findings(findings, report.warnings + a.warnings)
    typer.echo(f"Wrote {out_dir / 'summary.json'} and {plot}")


@app.command("system")
def system(
    power_txt: Path = typer.Option(..., "--power", exists=True, help="Power analyser TXT"),
    temp_csv: Path = typer.Option(..., "--temps", exists=True, help="Temperature CSV (F1-F12)"),
    pressure_csv: Path | None = typer.Option(None, "--pressure", exists=True),
    pressure_offset_s: float = typer.Option(
        0.0, "--pressure-offset-s", help="Seconds added to the pressure logger clock"
    ),
    auto_sync: bool = typer.Option(
        False, "--auto-sync", help="Also apply the offset estimated from compressor starts"
    ),
    preset: str = typer.Option("Default", "--preset", help="Threshold preset: Default, Freezer"),
    refrigerant: str | None = typer.Option(None, "--refrigerant"),
    probe_calibration: Path | None = typer.Option(
        None, "--probe-calibration", exists=True, help="Calibration CSV: probe, reading, reference"
    ),
    calibration_workbook: Path | None = typer.Option(
        None, "--calibration-workbook", exists=True, help="Annual calibration workbook (.xlsx)"
    ),
    chamber: str | None = typer.Option(
        None, "--chamber", help="Test chamber ID (1, 2, 3): selects the workbook sheet"
    ),
    probe_id: list[str] | None = typer.Option(
        None, "--probe-id", help="Probe ID for a column: COLUMN=TeNNN. Repeatable."
    ),
    probe_map: Path | None = typer.Option(
        None, "--probe-map", exists=True, help="CSV of column, probe ID"
    ),
    probe_offset: list[str] | None = typer.Option(
        None, "--probe-offset", help="Manual offset PROBE=K or PROBE=K:TOLERANCE. Repeatable."
    ),
    evaporator_airflow_m3h: float | None = typer.Option(None, "--evaporator-airflow-m3h"),
    condenser_airflow_m3h: float | None = typer.Option(None, "--condenser-airflow-m3h"),
    nominal_voltage_v: float = typer.Option(230.0, "--nominal-voltage"),
    refprop_root: str | None = typer.Option(None, "--refprop-root"),
    out_dir: Path = typer.Option(Path("out/diagnostics/system"), "--out-dir"),
) -> None:
    """Full-system diagnostics from the test's power + temperature logs (+ pressure log)."""
    from ade_insight.diagnostics.electrical import ElectricalThresholds
    from ade_insight.diagnostics.plots import plot_pressure_diagnostics
    from ade_insight.diagnostics.refrigeration import THRESHOLD_PRESETS
    from ade_insight.diagnostics.system import analyse_system
    from ade_insight.io.power_txt import parse_power_txt_si
    from ade_insight.io.pressure_log import parse_pressure_log
    from ade_insight.io.temp_csv import parse_temp_rh_csv

    if preset not in THRESHOLD_PRESETS:
        raise typer.BadParameter(f"--preset must be one of {', '.join(THRESHOLD_PRESETS)}")
    if pressure_csv is not None and not refrigerant:
        raise typer.BadParameter("--refrigerant is required with --pressure")
    from ade_insight.core.probe_calibration import (
        apply_calibration,
        calibration_from_options,
        format_calibration_lines,
    )

    try:
        calibration = calibration_from_options(
            probe_calibration,
            probe_offset,
            workbook=calibration_workbook,
            chamber=chamber,
            probe_map=probe_id,
            probe_map_file=probe_map,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e
    temps, _ = parse_temp_rh_csv(temp_csv)
    temps, cal_report = apply_calibration(temps, calibration)
    for line in format_calibration_lines(cal_report.to_dict()):
        typer.echo(line)
    pressure = parse_pressure_log(pressure_csv)[0] if pressure_csv is not None else None
    thermo = get_thermo_provider(refprop_root) if pressure is not None else None
    result = analyse_system(
        parse_power_txt_si(power_txt),
        temps,
        refrigerant=refrigerant,
        evaporator_airflow_m3h=evaporator_airflow_m3h,
        condenser_airflow_m3h=condenser_airflow_m3h,
        pressure=pressure,
        thermo=thermo,
        electrical_thresholds=ElectricalThresholds(nominal_voltage_v=nominal_voltage_v),
        thresholds=THRESHOLD_PRESETS[preset],
        pressure_offset_s=pressure_offset_s,
        auto_sync_pressure=auto_sync,
        probe_calibration=cal_report.to_dict(),
    )
    if result.pressure is not None:
        sync = result.pressure["time_sync"]
        typer.echo(
            f"Pressure clock offset: {sync['total_offset_s']:+.0f} s "
            f"({sync['matched_starts']}/{sync['pressure_starts']} starts matched)"
        )
    _write_json(out_dir / "summary.json", result.to_dict())
    if result.timeseries is not None:
        result.timeseries.to_csv(out_dir / "timeseries.csv", index=False)
        plot_pressure_diagnostics(
            result.timeseries, out_dir / "pressure_timeseries.png", title=f"{refrigerant}"
        )
    _echo_findings(result.findings, result.warnings)
    typer.echo(f"Wrote {out_dir / 'summary.json'}")

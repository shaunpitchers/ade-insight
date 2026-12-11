from __future__ import annotations

from pathlib import Path

import typer

from ade_insight.analysis.temperature import analyse_temperature
from ade_insight.core.probe_calibration import (
    calibration_from_options,
    format_calibration_lines,
)

app = typer.Typer(help="Standalone temperature/RH analysis tools")


@app.command("analyse")
def analyse(
    temp_file: Path = typer.Argument(..., exists=True, readable=True),
    out_dir: Path = typer.Option(Path("out/temperature"), "--out-dir"),
    tz: str = typer.Option("Europe/London", "--tz"),
    time_base: str = typer.Option("auto", "--time-base", help="auto, excel_days, or datetime"),
    numeric_time_is_utc: bool = typer.Option(
        True,
        "--numeric-time-is-utc/--numeric-time-is-local",
        help="How to interpret numeric Excel-day timestamps.",
    ),
    probe_col: list[str] | None = typer.Option(
        None,
        "--probe-col",
        help="Probe column to include. Repeat for multiple columns. Defaults to detected food probes.",
    ),
    ambient_temp_col: str | None = typer.Option(None, "--ambient-temp-col"),
    ambient_rh_col: str | None = typer.Option(None, "--ambient-rh-col"),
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
        None,
        "--probe-offset",
        help="Manual offset PROBE=K or PROBE=K:TOLERANCE (default ±0.5 K). Repeatable.",
    ),
) -> None:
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
    result = analyse_temperature(
        temp_file=temp_file,
        out_dir=out_dir,
        tz=tz,
        numeric_time_is_utc=numeric_time_is_utc,
        time_base=time_base,
        probe_columns=probe_col,
        ambient_temp_col=ambient_temp_col,
        ambient_rh_col=ambient_rh_col,
        probe_calibration=calibration,
    )

    for line in format_calibration_lines(result.summary.get("probe_calibration")):
        typer.echo(line)
    typer.echo(f"Output: {result.run_dir}")
    typer.echo(f"Summary: {result.summary_path}")
    typer.echo(f"Stats: {result.stats_path}")
    overall = result.summary.get("overall", {})
    typer.echo(
        "Overall selected probes: "
        f"min={overall.get('min')}, mean={overall.get('mean')}, max={overall.get('max')}"
    )

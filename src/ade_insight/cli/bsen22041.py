from __future__ import annotations

from pathlib import Path

import typer

from ade_insight.core.probe_calibration import (
    CalibrationSet,
    calibration_from_options,
    format_calibration_lines,
)
from ade_insight.standards.bsen22041.runner import run_bsen22041

app = typer.Typer(help="BS EN 22041 tools")


def _calibration(
    path: Path | None, offsets: list[str] | None, **kwargs: object
) -> CalibrationSet | None:
    try:
        return calibration_from_options(path, offsets, **kwargs)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e


def _echo_calibration(summary: dict) -> None:
    for line in format_calibration_lines(summary.get("probe_calibration")):
        typer.echo(line)


@app.command("align")
def align(
    temp_file: Path = typer.Argument(..., exists=True, readable=True),
    power_file: Path = typer.Argument(..., exists=True, readable=True),
    test_start: str = typer.Option(
        ..., "--test-start", help="Door-opening start time (local clock)"
    ),
    product_name: str | None = typer.Option(None, "--product"),
    out_dir: Path = typer.Option(Path("out/inspect")),
    tz: str = typer.Option("Europe/London"),
    resample_seconds: int = typer.Option(10),
    prefix: str = typer.Option("aligned"),
    compressor_on_threshold_w: float = typer.Option(50.0, "--compressor-on-threshold-w"),
    coverage_max_missing_percent: float = typer.Option(0.5, "--coverage-max-missing-percent"),
    ta_col: str | None = typer.Option(None, "--ta-col"),
    ground_col: str | None = typer.Option(None, "--ground-col"),
    ceiling_col: str | None = typer.Option(None, "--ceiling-col"),
    rh_col: str | None = typer.Option(None, "--rh-col"),
    probe_distance_m: float = typer.Option(2.5, "--probe-distance-m"),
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
):
    calibration = _calibration(
        probe_calibration,
        probe_offset,
        workbook=calibration_workbook,
        chamber=chamber,
        probe_map=probe_id,
        probe_map_file=probe_map,
    )
    result = run_bsen22041(
        temp_file=temp_file,
        power_file=power_file,
        test_start=test_start,
        out_dir=out_dir,
        product_name=product_name,
        tz=tz,
        resample_seconds=resample_seconds,
        prefix=prefix,
        compressor_on_threshold_w=compressor_on_threshold_w,
        coverage_max_missing_percent=coverage_max_missing_percent,
        ta_col=ta_col,
        ground_col=ground_col,
        ceiling_col=ceiling_col,
        rh_col=rh_col,
        probe_distance_m=probe_distance_m,
        probe_calibration=calibration,
    )

    _echo_calibration(result.summary)
    typer.echo(f"Output: {result.run_dir}")
    typer.echo(f"QC: {result.qc_path}")
    typer.echo(f"Summary: {result.summary_path}")

    pr = result.summary["power_results"]
    typer.echo(
        f"Power (test_last_24h): kWh/day={pr['kwh_per_day']:.3f}, "
        f"Mean ON={pr['mean_power_on_w']:.1f} W, Mean OFF={pr['mean_power_off_w']:.1f} W, "
        f"Runtime={pr['runtime_percent']:.1f}%"
    )
    typer.echo(
        f"Current (A): mean={pr['mean_current_a']:.3f}, "
        f"ON={pr['mean_current_on_a']:.3f}, OFF={pr['mean_current_off_a']:.3f}"
    )
    typer.echo(
        f"Power factor: mean={pr['mean_power_factor']:.3f}, "
        f"ON={pr['mean_power_factor_on']:.3f}, OFF={pr['mean_power_factor_off']:.3f}"
    )

    if result.warnings:
        typer.echo("Warnings:")
        for w in result.warnings:
            typer.echo(f"- {w}")

    if not result.passed_coverage_gate:
        typer.echo("FAILED coverage gate:")
        for f in result.failed_reasons:
            typer.echo(f"- {f}")
        raise typer.Exit(code=1)


@app.command("report")
def report(
    spec_file: Path = typer.Argument(
        ..., exists=True, readable=True, help="Report definition (.adereport) or project (.adeproj)"
    ),
    out: Path | None = typer.Option(None, "--out", help="Word file (default: next to the spec)"),
    pdf: bool = typer.Option(True, "--pdf/--no-pdf", help="Also export a PDF"),
    template: Path | None = typer.Option(None, "--template", exists=True, help="Word template"),
):
    """ISO 22041 product test report (Word, and PDF) from BS EN 22041 run folders."""
    from ade_insight.report.docx_report import build_report
    from ade_insight.report.pdf import PdfUnavailable, docx_to_pdf
    from ade_insight.report.spec import load_report_spec

    try:
        spec = load_report_spec(spec_file)
        name = spec.file_reference or spec_file.stem
        target = out or spec_file.with_name(f"{name} {spec.title or 'Test Report'}.docx")
        built = build_report(spec, target, template=template)
    except (ValueError, OSError) as e:
        raise typer.BadParameter(str(e)) from e
    typer.echo(f"Word report: {built.path}")
    if pdf:
        try:
            pdf_path, notes = docx_to_pdf(built.path)
            typer.echo(f"PDF: {pdf_path}")
            for n in notes:
                typer.echo(f"Note: {n}")
        except PdfUnavailable as e:
            typer.echo(f"PDF not created: {e}")
    for w in built.warnings:
        typer.echo(f"Warning: {w}")
    if built.missing:
        typer.echo("To complete in the report:")
        for m in built.missing:
            typer.echo(f"- {m}")


@app.command("report-photo")
def report_photo(
    report_docx: Path = typer.Argument(..., exists=True, help="Generated Word report"),
    photo: Path = typer.Argument(..., exists=True, help="Photograph of the loaded cabinet"),
    pdf: bool = typer.Option(True, "--pdf/--no-pdf", help="Refresh the PDF too"),
):
    """Add the loaded-cabinet photograph (Figure 2) to a generated report."""
    from ade_insight.report.docx_report import insert_loaded_photo
    from ade_insight.report.pdf import PdfUnavailable, docx_to_pdf

    try:
        insert_loaded_photo(report_docx, photo)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e
    typer.echo(f"Photo added: {report_docx}")
    if pdf:
        try:
            typer.echo(f"PDF: {docx_to_pdf(report_docx)[0]}")
        except PdfUnavailable as e:
            typer.echo(f"PDF not refreshed: {e}")


@app.command("batch")
def batch(
    folder: Path = typer.Argument(..., exists=True, file_okay=False, help="Folder of test logs"),
    out: Path = typer.Option(Path("out/batch"), "--out", help="Where the batch folder is made"),
    product: str | None = typer.Option(None, "--product", help="Product for EEI/label (e.g. VCC)"),
    tz: str = typer.Option("Europe/London", "--tz"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Only show the pairs that would run"),
    report: bool = typer.Option(
        True, "--report/--no-report", help="Also write report.adereport with the runs placed"
    ),
):
    """Find temperature/power log pairs in a folder (by time overlap) and analyse each pair."""
    from ade_insight.report.spec import save_report_spec
    from ade_insight.standards.bsen22041.batch import (
        report_spec_from_batch,
        run_batch,
        scan_folder,
    )

    try:
        scan = scan_folder(folder, tz=tz)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e
    if not scan.pairs:
        typer.echo("No temperature/power log pairs with overlapping times were found.")
    for i, p in enumerate(scan.pairs, start=1):
        typer.echo(
            f"{i}. {p.temp.path.name}  +  {p.power.path.name}  "
            f"(test start {p.test_start:%Y-%m-%d %H:%M}, {p.overlap_h:.0f} h overlap)"
        )
        for w in p.warnings:
            typer.echo(f"     ! {w}")
    for log in scan.unpaired:
        typer.echo(f"Unpaired {log.kind} log: {log.path.name} ({log.start:%Y-%m-%d %H:%M})")
    for path, why in scan.skipped:
        typer.echo(f"Skipped {path.name}: {why}")
    if dry_run or not scan.pairs:
        return

    def progress(fraction: float | None, stage: str) -> None:
        if stage.endswith("Reading temperature file") or stage == "Batch finished":
            typer.echo(f"[{(fraction or 0) * 100:3.0f}%] {stage}")

    result = run_batch(scan.pairs, out, tz=tz, product_name=product, progress=progress)
    typer.echo(f"\nBatch folder: {result.batch_dir}")
    for row in result.rows:
        if row.error:
            typer.echo(f"  FAILED {row.name}: {row.error}")
            continue
        kwh = f"{row.kwh_per_day:.3f} kWh/24h" if row.kwh_per_day is not None else ""
        cls = f"{row.climate_class or '?'} {row.food_class or '?'}"
        typer.echo(f"  {row.name}: {cls}  {kwh}  ({len(row.warnings)} warning(s))")
    typer.echo(f"Summary: {result.summary_csv}")
    if report:
        spec, notes = report_spec_from_batch(result.rows, product or "")
        path = save_report_spec(result.batch_dir / "report.adereport", spec)
        typer.echo(f"Report project: {path} (open it in the GUI or run 'bsen22041 report')")
        for n in notes:
            typer.echo(f"  Note: {n}")

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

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
)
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

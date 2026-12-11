from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

# Keep the default SVG namespace on write (otherwise ElementTree emits ns0: prefixes).
ET.register_namespace("", "http://www.w3.org/2000/svg")
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

DEFAULT_SCHEMATIC_SVG = Path(__file__).resolve().parent / "data" / "schematic_single_stage.svg"

STATUS_COLOURS = {
    "ok": "#1f7a3f",
    "notice": "#b7791f",
    "warning": "#b83232",
    "fault": "#8a1c1c",
}

# Calculated metrics -> element ids (the metrics column).
DEFAULT_METRIC_ELEMENT_IDS = {
    "evaporating_temp_c": "evaporating_temp_label",
    "condensing_temp_c": "condensing_temp_label",
    "superheat_k": "superheat_label",
    "subcooling_k": "subcooling_label",
    "discharge_superheat_k": "discharge_superheat_label",
    "pressure_ratio": "pressure_ratio_label",
    "temperature_lift_k": "temperature_lift_label",
    "condenser_split_k": "condenser_split_label",
    "condenser_air_delta_k": "condenser_air_delta_label",
    "condenser_air_recirculation_k": "condenser_air_recirculation_label",
    "evaporator_td_k": "evaporator_td_label",
    "evaporator_air_delta_k": "evaporator_air_delta_label",
    "evaporator_air_capacity_w": "evaporator_air_capacity_label",
    "condenser_heat_rejection_w": "condenser_heat_rejection_label",
    "evaporator_superheat_k": "evaporator_superheat_label",
    "filter_drier_delta_k": "filter_drier_delta_label",
    "cop_estimate": "cop_estimate_label",
    "energy_balance_pct": "energy_balance_label",
}

# Measured readings -> element ids (callouts on the lines and either side of the coils).
DEFAULT_SAMPLE_ELEMENT_IDS = {
    "refrigerant": "refrigerant_label",
    "suction_pressure_bar_g": "suction_pressure_input_label",
    "suction_line_temp_c": "suction_line_temp_input_label",
    "liquid_pressure_bar_g": "liquid_pressure_input_label",
    "liquid_line_temp_c": "liquid_line_temp_input_label",
    "discharge_temp_c": "discharge_temp_input_label",
    "evaporator_air_in_c": "evaporator_air_on_label",
    "evaporator_air_out_c": "evaporator_air_off_label",
    "condenser_air_in_c": "condenser_air_on_label",
    "condenser_air_out_c": "condenser_air_off_label",
    "evaporator_airflow_m3h": "evaporator_airflow_label",
    "condenser_airflow_m3h": "condenser_airflow_label",
    "evaporator_inlet_temp_c": "evaporator_inlet_temp_input_label",
    "evaporator_outlet_temp_c": "evaporator_outlet_temp_input_label",
    "filter_drier_temp_c": "filter_drier_temp_input_label",
    "compressor_shell_temp_c": "compressor_shell_temp_input_label",
}

# Compressor electrical running averages (system diagnostics summary keys) -> element ids.
ELECTRICAL_ELEMENT_IDS = {
    "steady_power_W": ("compressor_power_label", "{:.0f} W"),
    "steady_current_A": ("compressor_current_label", "{:.2f} A"),
    "steady_voltage_V": ("compressor_voltage_label", "{:.1f} V"),
    "steady_power_factor": ("compressor_power_factor_label", "{:.2f}"),
    "starts_per_hour": ("compressor_starts_per_hour_label", "{:.1f}"),
    "runtime_percent": ("compressor_runtime_label", "{:.0f} %"),
}

# Which schematic components each finding implicates (coloured by finding severity).
FINDING_COMPONENT_IDS = {
    "possible_low_charge": ("evaporator", "suction_line"),
    "possible_overcharge": ("condenser", "liquid_line"),
    "possible_liquid_line_restriction": ("liquid_line", "expansion_valve"),
    "low_evaporator_air_delta": ("evaporator",),
    "high_condenser_air_delta": ("condenser",),
    "high_pressure_ratio": ("compressor",),
    "high_discharge_temperature": ("compressor", "discharge_line"),
    "filter_drier_restriction": ("liquid_line",),
    "evaporator_outlet_colder_than_inlet": ("evaporator",),
    "short_cycling": ("compressor",),
    "very_short_runs": ("compressor",),
    "low_power_factor": ("compressor",),
    "voltage_out_of_range": ("compressor",),
    "frequency_out_of_range": ("compressor",),
}
_SEVERITY_RANK = {"ok": 0, "notice": 1, "warning": 2, "fault": 3}


def schematic_status_from_findings(findings: list[dict[str, str]]) -> dict[str, str]:
    """Map findings to component element ids; the most severe finding per component wins."""
    status: dict[str, str] = {}
    for finding in findings:
        severity = finding.get("severity", "")
        for element_id in FINDING_COMPONENT_IDS.get(finding.get("code", ""), ()):
            current = status.get(element_id)
            if current is None or _SEVERITY_RANK.get(severity, 0) > _SEVERITY_RANK.get(current, 0):
                status[element_id] = severity
    return status


def _tag_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _find_by_id(root: ET.Element, element_id: str) -> ET.Element | None:
    for element in root.iter():
        if element.attrib.get("id") == element_id:
            return element
    return None


def _first_text_element(element: ET.Element) -> ET.Element | None:
    if _tag_name(element) in {"text", "tspan"}:
        return element
    for child in element.iter():
        if _tag_name(child) in {"text", "tspan"}:
            return child
    return None


def _set_text_or_data_value(element: ET.Element, value: object) -> None:
    text_element = _first_text_element(element)
    if text_element is None:
        element.set("data-value", str(value))
        return
    text_element.text = str(value)


def _style_dict(style: str | None) -> dict[str, str]:
    if not style:
        return {}
    out: dict[str, str] = {}
    for part in style.split(";"):
        if not part.strip() or ":" not in part:
            continue
        key, value = part.split(":", 1)
        out[key.strip()] = value.strip()
    return out


def _style_string(values: dict[str, str]) -> str:
    return ";".join(f"{key}:{value}" for key, value in values.items())


def _apply_status(element: ET.Element, status: str) -> None:
    element.set("data-status", status)
    colour = STATUS_COLOURS.get(status)
    if not colour:
        return
    style = _style_dict(element.attrib.get("style"))
    tag = _tag_name(element)
    if tag in {"line", "path", "polyline", "polygon"}:
        style["stroke"] = colour
    else:
        style["fill"] = colour
    element.set("style", _style_string(style))


def format_schematic_value(metric: str, value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        return value
    number = float(value)
    if metric.endswith("_bar_abs"):
        return f"{number:.2f} bar abs"
    if metric.endswith("_bar_g"):
        return f"{number:.2f} bar g"
    if metric.endswith("_c"):
        return f"{number:.1f} °C"
    if metric.endswith("_k"):
        return f"{number:.1f} K"
    if metric.endswith("_m3h"):
        return f"{number:.0f} m³/h"
    if metric.endswith("_w"):
        return f"{number:.0f} W"
    if metric == "pressure_ratio":
        return f"{number:.2f}:1"
    if metric.endswith("_pct"):
        return f"{number:+.0f} %"
    return f"{number:.2f}"


def schematic_values_from_diagnostic(
    diagnostic: Any,
    *,
    element_ids: dict[str, str] | None = None,
) -> dict[str, str]:
    ids = element_ids or DEFAULT_METRIC_ELEMENT_IDS
    metrics = (
        diagnostic.metrics if hasattr(diagnostic, "metrics") else diagnostic.get("metrics", {})
    )
    sample = diagnostic.sample if hasattr(diagnostic, "sample") else diagnostic.get("sample", {})
    values: dict[str, str] = {}
    for key, element_id in DEFAULT_SAMPLE_ELEMENT_IDS.items():
        if key in sample:
            values[element_id] = format_schematic_value(key, sample[key])
    for metric, element_id in ids.items():
        if metric in metrics:
            values[element_id] = format_schematic_value(metric, metrics[metric])
    findings = (
        diagnostic.findings if hasattr(diagnostic, "findings") else diagnostic.get("findings", [])
    )
    if findings:
        first = findings[0]
        title = first.get("title", "") if isinstance(first, dict) else getattr(first, "title", "")
        severity = (
            first.get("severity", "") if isinstance(first, dict) else getattr(first, "severity", "")
        )
        text = f"{severity.upper()}: {title}" if severity else title
        if len(findings) > 1:
            text += f"  (+{len(findings) - 1} more)"
        values["diagnostic_summary_label"] = text
    return values


def annotate_svg_schematic(
    *,
    svg_path: Path,
    out_path: Path,
    values_by_id: dict[str, object],
    status_by_id: dict[str, str] | None = None,
) -> Path:
    """Annotate an SVG by element id.

    Text-like elements receive text content. Non-text elements receive data-value.
    Status values are written as data-status and simple fill/stroke colouring.
    """
    tree = ET.parse(svg_path)
    root = tree.getroot()

    for element_id, value in values_by_id.items():
        element = _find_by_id(root, element_id)
        if element is None:
            continue
        _set_text_or_data_value(element, value)

    for element_id, status in (status_by_id or {}).items():
        element = _find_by_id(root, element_id)
        if element is None:
            continue
        _apply_status(element, status)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    return out_path


def schematic_values_from_system(result: Any) -> dict[str, str]:
    """Schematic values for a SystemDiagnosticResult (test-file diagnostics)."""
    sample: dict[str, Any] = {
        "refrigerant": result.refrigerant or "—",
        **result.readings,
        **result.airflow_m3h,
    }
    values = schematic_values_from_diagnostic(
        {"metrics": result.metrics, "sample": sample, "findings": result.findings}
    )
    for key, element_id in (
        ("suction_pressure_bar_abs", "suction_pressure_input_label"),
        ("liquid_pressure_bar_abs", "liquid_pressure_input_label"),
    ):
        if result.metrics.get(key) is not None:
            values[element_id] = format_schematic_value(key, result.metrics[key])
    for key, (element_id, fmt) in ELECTRICAL_ELEMENT_IDS.items():
        v = result.electrical.get(key)
        values[element_id] = fmt.format(v) if v is not None else "—"
    return values

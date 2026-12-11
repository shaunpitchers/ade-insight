from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

REPORT_SUFFIX = ".adereport"
REPORT_FORMAT = 1

# Cabinet settings rows of the template: (key, label, unit)
SETTINGS_ROWS: tuple[tuple[str, str, str], ...] = (
    ("set_point_c", "Temperature set point", "°C"),
    ("defrost_type", "Defrost Type", "N/A"),
    ("defrost_interval_h", "Defrost interval", "Hours"),
    ("defrost_max_min", "Defrost maximum time", "Minutes"),
    ("defrost_termination_c", "Defrost termination", "°C"),
    ("hysteresis_c", "Hysteresis/Differential", "°C"),
)

# Test room preparation rows: (key, label, unit, kind) — kind "mm" also prints inches.
ROOM_ROWS: tuple[tuple[str, str, str, str], ...] = (
    ("supply_wall_mm", "Distance from supply technical wall", "mm | in", "mm"),
    ("front_wall_mm", "Distance from front wall", "mm | in", "mm"),
    ("return_wall_mm", "Distance from return technical wall", "mm | in", "mm"),
    ("ceiling_mm", "Distance from ceiling", "mm | in", "mm"),
    ("rear_wall_mm", "Distance from rear wall or vertical partition", "mm | in", "mm"),
    ("air_top_ms", "Top", "m/s", ""),
    ("air_centre_ms", "Centre", "m/s", ""),
    ("air_bottom_ms", "Bottom", "m/s", ""),
    ("power_supply", "Power supply", "V/Hz", ""),
    ("cabinets_in_room", "Number of cabinets in the test room", " ", ""),
    ("lux", "Lux Reading", "lux", ""),
)


@dataclass
class CabinetDetails:
    manufacturer: str = "Adande"
    model: str = ""
    serial_number: str = ""
    type: str = ""  # blank: derived from the tests (fridge / freezer / both)
    design: str = "Self-contained"
    voltage_frequency: str = "230V 50Hz"
    refrigerant: str = ""
    refrigerant_charge_kg: str = ""


@dataclass
class ReportTest:
    run_dir: str  # a BS EN 22041 run folder (contains results/summary.json)
    settings_original: dict[str, str] = field(default_factory=dict)
    settings_test: dict[str, str] = field(default_factory=dict)
    test_settings_note: str = ""  # e.g. "ASHRAE 72:2018" under the Test settings heading
    room: dict[str, str] = field(default_factory=dict)  # test room preparation (optional)
    # Overrides when the run's own classification is not what the report should state
    # (e.g. ambient just outside the climate-class tolerance): "CC4", "L1", ...
    climate_class: str = ""
    food_class: str = ""


@dataclass
class ReportSpec:
    product: str = ""  # key into PRODUCTS (VCC, VCS, ...)
    file_reference: str = ""  # e.g. ADE-7268-A
    title: str = ""  # e.g. "VCC R290 GMCC ISO 22041:2019 Test Report"
    description: str = ""  # intro: "... performance of the <description> to the ISO ..."
    prepared_for: str = "Internal"
    prepared_by: str = ""
    checked_by: str = ""
    revision_date: str = ""  # blank: today
    change_record: list[dict[str, str]] = field(default_factory=list)  # date, change, reason
    cabinet: CabinetDetails = field(default_factory=CabinetDetails)
    loading_figure: str = ""  # image: loading plan and Test Simulator positions
    loading_photo: str = ""  # image: photograph of the loaded cabinet
    energy_declaration_class: str = "CC4"  # full EEI table for this climate class
    tests: list[ReportTest] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReportSpec:
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        cab = data.get("cabinet") or {}
        cab_known = {f.name for f in fields(CabinetDetails)}
        values["cabinet"] = CabinetDetails(**{k: v for k, v in cab.items() if k in cab_known})
        test_known = {f.name for f in fields(ReportTest)}
        values["tests"] = [
            ReportTest(**{k: v for k, v in t.items() if k in test_known})
            for t in data.get("tests") or []
        ]
        return cls(**values)


def save_report_spec(path: str | Path, spec: ReportSpec) -> Path:
    path = Path(path)
    if path.suffix.lower() != REPORT_SUFFIX:
        path = path.with_suffix(REPORT_SUFFIX)
    payload = {
        "ade_insight_report": REPORT_FORMAT,
        "saved": dt.datetime.now().isoformat(timespec="seconds"),
        **spec.to_dict(),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_report_spec(path: str | Path) -> ReportSpec:
    """From a .adereport file, or the report section of a .adeproj project."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "ade_insight_report" in data:
        return ReportSpec.from_dict(data)
    if isinstance(data, dict) and isinstance(data.get("report"), dict):
        return ReportSpec.from_dict(data["report"])
    raise ValueError(f"{path} is not an ADE Insight report (or a project with a report).")


def next_revision(file_reference: str) -> str:
    """ADE-7268-A -> ADE-7268-B; unchanged if there is no trailing revision letter."""
    m = re.fullmatch(r"(.*-)([A-Y])", file_reference.strip())
    return f"{m.group(1)}{chr(ord(m.group(2)) + 1)}" if m else file_reference

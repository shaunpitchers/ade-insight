"""Pre-flight checklist for a report: what is done, what is still needed, and what to check.

Written for someone filling in a report for the first time: every item says what to do next.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ade_insight.core.products import PRODUCTS
from ade_insight.report.results import load_test_results
from ade_insight.report.spec import (
    DEFAULT_SETTINGS,
    FILE_REF_RE,
    ROOM_DEFAULTS,
    ReportSpec,
    parse_point,
    point_label,
)

DONE, TODO, CHECK, LATER, WARN = "done", "todo", "check", "later", "warn"
ICONS = {DONE: "✓", TODO: "•", CHECK: "?", LATER: "○", WARN: "⚠"}


@dataclass(frozen=True)
class CheckItem:
    state: str  # DONE / TODO / CHECK / LATER / WARN
    text: str

    def __str__(self) -> str:
        return f"{ICONS[self.state]}  {self.text}"


def _test_items(spec: ReportSpec) -> list[CheckItem]:
    items: list[CheckItem] = []
    if not spec.tests:
        return [
            CheckItem(
                TODO,
                "Tick the test points this report covers (most reports have all four: "
                "CC4 and CC5, freezer and fridge).",
            )
        ]
    declared = False
    for t in spec.tests:
        point = t.point
        if t.pending:
            label = point_label(point) if point else "Test point"
            items.append(
                CheckItem(
                    LATER,
                    f"{label}: no run yet. It shows as 'test pending'; add the run folder when "
                    "the test is done and generate again.",
                )
            )
            continue
        try:
            res = load_test_results(t.run_dir)
        except (ValueError, OSError) as e:
            items.append(CheckItem(WARN, f"{Path(t.run_dir).name}: {e}"))
            continue
        cc = parse_point(point)[0] if point else (t.climate_class or res.climate_class)
        label = point_label(point) if point else f"{cc or '?'} {res.cabinet_class or ''}"
        found = (
            f"{res.climate_class} {res.food_class or '?'}"
            if res.climate_class
            else f"{res.food_class or '?'} with no climate class met"
        )
        if cc and spec.energy_declaration_class == cc:
            declared = True
        if res.climate_class and res.climate_class == cc:
            items.append(CheckItem(DONE, f"{label}: {Path(t.run_dir).name} ({found})."))
        else:
            items.append(
                CheckItem(
                    WARN,
                    f"{label}: {Path(t.run_dir).name} was analysed as {found}. It is reported "
                    "under this test point; check the room conditions (see the run's warnings).",
                )
            )
        if not res.food_class:
            items.append(
                CheckItem(
                    WARN,
                    f"{label}: the packs did not meet a food class (M0/M1/M2 or L1). Check the "
                    "run before reporting it.",
                )
            )
    if not declared:
        items.append(
            CheckItem(
                CHECK,
                f"No run at {spec.energy_declaration_class} yet, so the energy label (EEI and "
                "class) is not shown. 'Energy label at' chooses the climate class it is declared "
                "at.",
            )
        )
    return items


def report_checklist(spec: ReportSpec) -> list[CheckItem]:
    items: list[CheckItem] = []
    product = PRODUCTS.get(spec.product)
    if product is None:
        items.append(CheckItem(TODO, "Choose the product (VCC, VCS, VCR, VLS)."))
    elif not (product.internal_width_mm and product.drawers):
        items.append(
            CheckItem(WARN, f"{spec.product}: drawer dimensions are not in the product data yet.")
        )
    items += _test_items(spec)

    if not spec.file_reference:
        items.append(
            CheckItem(
                TODO,
                "File reference: take the next free ADE number from the register (test reports "
                "are in the 7000s) and add the revision letter, e.g. ADE-7270-A.",
            )
        )
    elif not FILE_REF_RE.fullmatch(spec.file_reference):
        items.append(
            CheckItem(WARN, f"File reference '{spec.file_reference}' is not like ADE-7270-A.")
        )
    else:
        items.append(CheckItem(DONE, f"File reference {spec.file_reference}."))
    for value, text in (
        (spec.title, "Title, e.g. 'VCC R290 GMCC ISO 22041:2019 Test Report'."),
        (spec.description, "Description: what was tested, e.g. 'VCC R1 V1 converted to R290'."),
        (spec.prepared_by, "Prepared by: your name and role."),
        (spec.checked_by, "Checked by: who checks the final copy (name and role)."),
    ):
        if not value:
            items.append(CheckItem(TODO, text))
    cab = spec.cabinet
    absent = [
        name
        for name, value in (
            ("model", cab.model),
            ("serial number", cab.serial_number),
            ("refrigerant", cab.refrigerant),
            ("refrigerant charge", cab.refrigerant_charge_kg),
        )
        if not value
    ]
    if absent:
        items.append(
            CheckItem(TODO, f"Cabinet: {', '.join(absent)} (from the cabinet's data plate).")
        )

    usual = [
        t
        for t in spec.tests
        if t.point and t.settings_original == DEFAULT_SETTINGS[parse_point(t.point)[1]]
    ]
    if usual:
        items.append(
            CheckItem(
                CHECK,
                f"Cabinet settings use the usual values for {len(usual)} test point(s). Check them "
                "against the controller (Details…).",
            )
        )
    if not spec.room or spec.room == ROOM_DEFAULTS:
        items.append(
            CheckItem(
                CHECK,
                "Test room set-up uses the usual values (same in every chamber). Check the air "
                "speeds and lux reading (Test room…).",
            )
        )
    if spec.loading_figure and Path(spec.loading_figure).is_file():
        items.append(CheckItem(DONE, "Figure 1 (loading plan) added."))
    else:
        items.append(
            CheckItem(TODO, "Figure 1: choose the loading plan image (Cabinet → Loading figure).")
        )
    items.append(
        CheckItem(
            LATER,
            "Figure 2 (photo of the loaded cabinet): add it after generating, on the Report tab.",
        )
    )
    order = {WARN: 0, TODO: 1, CHECK: 2, LATER: 3, DONE: 4}
    return sorted(items, key=lambda i: order[i.state])

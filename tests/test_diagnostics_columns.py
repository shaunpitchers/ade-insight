from __future__ import annotations

import pandas as pd
import pytest

from ade_insight.diagnostics.columns import (
    detect_refrigeration_columns,
    normalise_column_name,
    pressure_unit_hint,
)


@pytest.mark.parametrize(
    ("name", "role"),
    [
        ("Liq Line Pressure", "liquid_pressure"),
        ("liquid_line_pressure (barg)", "liquid_pressure"),
        ("LiqLinePress", "liquid_pressure"),
        ("Liq P", "liquid_pressure"),
        ("Suction line pressure [bar g]", "suction_pressure"),
        ("suc press", "suction_pressure"),
        ("Suct. P", "suction_pressure"),
        ("Liq line temp", "liquid_line_temp"),
        ("Liquid Line Temperature (°C)", "liquid_line_temp"),
        ("suction line temperature", "suction_line_temp"),
        ("Suction_T", "suction_line_temp"),
        ("SucLineTmp", "suction_line_temp"),
        ("Discharge temp", "discharge_temp"),
        ("Disch T (C)", "discharge_temp"),
    ],
)
def test_detects_naming_variants(name, role):
    det = detect_refrigeration_columns(["time", name])
    assert det.columns[role] == name
    assert sum(name in c for c in det.candidates.values()) == 1  # matched exactly one role


@pytest.mark.parametrize(
    "name",
    [
        "Suction sat temp",  # derived saturation temperature
        "Liquid subcooling",
        "Suction superheat",
        "suction comp",  # no quantity word
        "ROOM TEMP 1",  # no side
        "Evap pressure",  # not a line measurement role
        "Liquid line pressure temp",  # ambiguous: both pressure and temperature
        "time",
    ],
)
def test_ignores_derived_and_ambiguous_columns(name):
    det = detect_refrigeration_columns([name])
    assert all(v is None for v in det.columns.values()), det.columns


def test_full_log_and_unit_hints():
    df = pd.DataFrame(
        columns=[
            "Time",
            "Suction Line Pressure (barg)",
            "Liq Line Pressure (bar g)",
            "Suction Line Temperature",
            "Liq Line Temp",
            "Liq Temp 2",
            "Suction sat temp",
            "ROOM TEMP 1",
        ]
    )
    det = detect_refrigeration_columns(df.columns)

    assert det.columns == {
        "suction_pressure": "Suction Line Pressure (barg)",
        "liquid_pressure": "Liq Line Pressure (bar g)",
        "suction_line_temp": "Suction Line Temperature",
        "liquid_line_temp": "Liq Line Temp",  # preferred over 'Liq Temp 2' (says "line")
        "discharge_temp": None,
    }
    assert det.pressure_units == {"suction_pressure": "bar g", "liquid_pressure": "bar g"}
    assert det.missing_required == []
    assert any("also matched 'Liq Temp 2'" in w for w in det.warnings)


def test_reports_missing_required_roles():
    # Columns from the recorded BS EN temperature log: no pressure channels.
    det = detect_refrigeration_columns(["Time", "F1", "suction comp", "comp head", "ROOM TEMP 1"])
    assert set(det.missing_required) == {
        "suction_pressure",
        "liquid_pressure",
        "suction_line_temp",
        "liquid_line_temp",
    }
    assert "No column found for suction pressure." in det.warnings


@pytest.mark.parametrize(
    ("name", "unit"),
    [
        ("Suction P (barg)", "bar g"),
        ("Suction P bara", "bar abs"),
        ("Suction P psig", "psi g"),
        ("Suction P kPa", "kpa"),
        ("Suction P", None),
    ],
)
def test_pressure_unit_hint(name, unit):
    assert pressure_unit_hint(name) == unit


def test_normalise_column_name():
    assert normalise_column_name("LiqLinePress (barg)") == "liq line press barg"
    assert normalise_column_name("Liquid Line Temperature (°C)") == "liquid line temperature c"

from __future__ import annotations

import json
import random

import pytest
from typer.testing import CliRunner

from ade_insight.cli.app import app as cli_app
from ade_insight.diagnostics import thermo
from ade_insight.diagnostics.refrigeration import RefrigerationSample, analyse_refrigeration_sample
from ade_insight.diagnostics.thermo_tables import (
    TableThermoProvider,
    available_refrigerants,
    normalise_refrigerant_name,
)

ATM_KPA = 101.325


@pytest.fixture(scope="module")
def tables() -> TableThermoProvider:
    return TableThermoProvider()


@pytest.fixture
def no_refprop(monkeypatch):
    """Force the REFPROP path to be unavailable, also on machines that have it."""

    def _unavailable(*_a, **_k):
        raise thermo.RefpropUnavailableError("forced for test")

    monkeypatch.setattr(thermo, "RefpropThermoProvider", _unavailable)


def test_available_refrigerants():
    assert available_refrigerants() == ["R290", "R404A", "R452A", "R600A"]


# Normal boiling points (bubble, dew) in degC at 1 atm. Pure fluids have no glide.
# Literature: R290 -42.1, R600a -11.7, R404A -46.2/-45.5, R452A -47.0/-43.2 (maker's data;
# CoolProp's R452A dew line is ~0.3 K warmer).
@pytest.mark.parametrize(
    ("name", "bubble", "dew"),
    [
        ("R290", -42.11, -42.11),
        ("R600a", -11.75, -11.75),
        ("R404A", -46.22, -45.47),
        ("R452A", -46.94, -42.89),
    ],
)
def test_normal_boiling_points(tables, name, bubble, dew):
    tb = tables.saturation_temperature_c(refrigerant=name, pressure_kpa_abs=ATM_KPA, quality=0.0)
    td = tables.saturation_temperature_c(refrigerant=name, pressure_kpa_abs=ATM_KPA, quality=1.0)
    assert tb == pytest.approx(bubble, abs=0.02)
    assert td == pytest.approx(dew, abs=0.02)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("r-404a", "R404A"), ("R404A.MIX", "R404A"), ("propane", "R290"), ("R600a", "R600A")],
)
def test_normalise_refrigerant_name(raw, expected):
    assert normalise_refrigerant_name(raw) == expected


def test_out_of_range_and_unknown_refrigerant(tables):
    with pytest.raises(ValueError, match="outside the built-in table range"):
        tables.saturation_temperature_c(refrigerant="R290", pressure_kpa_abs=1.0, quality=1.0)
    with pytest.raises(ValueError, match="available: R290"):
        tables.saturation_temperature_c(refrigerant="R134a", pressure_kpa_abs=300.0, quality=1.0)
    with pytest.raises(ValueError, match="saturated liquid"):
        tables.saturation_temperature_c(refrigerant="R290", pressure_kpa_abs=300.0, quality=0.5)


def test_tables_match_coolprop_between_rows(tables):
    cp = pytest.importorskip("CoolProp.CoolProp")
    fluids = {"R290": "R290", "R600A": "R600a", "R404A": "R404A.mix", "R452A": "R452A.mix"}
    rng = random.Random(22041)
    for name, fluid in fluids.items():
        for _ in range(25):
            t_true = rng.uniform(-45.0, 55.0)
            q = rng.choice([0.0, 1.0])
            p_kpa = cp.PropsSI("P", "T", t_true + 273.15, "Q", q, fluid) / 1000.0
            t = tables.saturation_temperature_c(refrigerant=name, pressure_kpa_abs=p_kpa, quality=q)
            assert t == pytest.approx(t_true, abs=0.01), (name, q, t_true)


def test_get_thermo_provider_falls_back_to_tables(no_refprop):
    provider = thermo.get_thermo_provider()
    assert isinstance(provider, TableThermoProvider)
    assert provider.source_name.startswith("Built-in tables (CoolProp")


def test_analysis_with_builtin_tables_r290(tables):
    # R290 at 2.0 bar g suction (-14.05 degC dew) and 13.0 bar g liquid (41.00 degC bubble).
    sample = RefrigerationSample(
        refrigerant="R290",
        suction_pressure_bar_g=2.0,
        liquid_pressure_bar_g=13.0,
        suction_line_temp_c=-10.0,
        liquid_line_temp_c=36.0,
    )
    r = analyse_refrigeration_sample(sample, tables)
    assert r.metrics["evaporating_temp_c"] == pytest.approx(-14.05, abs=0.01)
    assert r.metrics["condensing_temp_c"] == pytest.approx(41.00, abs=0.01)
    assert r.metrics["superheat_k"] == pytest.approx(-10.0 - r.metrics["evaporating_temp_c"])
    assert r.thermo_source == tables.source_name


def test_cli_refrigeration_runs_without_refprop(no_refprop, tmp_path):
    out = tmp_path / "summary.json"
    result = CliRunner().invoke(
        cli_app,
        [
            "diagnostics",
            "refrigeration",
            "--refrigerant",
            "R452A",
            "--suction-pressure-bar-g",
            "2.5",
            "--liquid-pressure-bar-g",
            "18.0",
            "--suction-line-temp-c",
            "-5",
            "--liquid-line-temp-c",
            "38",
            "--out-json",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Thermo source: Built-in tables" in result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["thermo_source"].startswith("Built-in tables")
    assert -25.0 < data["metrics"]["evaporating_temp_c"] < 0.0
    assert 30.0 < data["metrics"]["condensing_temp_c"] < 50.0

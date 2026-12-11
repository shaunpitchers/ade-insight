"""Generate the built-in refrigerant saturation tables used by TableThermoProvider.

Dev-only: requires CoolProp (MIT licence), which is NOT a runtime dependency.

    pip install CoolProp
    python scripts/gen_refrigerant_tables.py

Writes one JSON file per refrigerant to src/ade_insight/diagnostics/data/ containing
saturation temperature (degC) against bubble (Q=0) and dew (Q=1) pressure (kPa abs).
Rows are generated on a 0.5 K temperature grid from -70 degC to Tcrit - 5 K. CoolProp's
mixture solver occasionally fails at isolated points near the critical region; those
points are skipped, so each saturation line carries its own temperature array.
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import CoolProp
import CoolProp.CoolProp as CP

OUT_DIR = Path(__file__).resolve().parents[1] / "src" / "ade_insight" / "diagnostics" / "data"

# Table name -> CoolProp fluid string. Blends use CoolProp predefined mixtures so that
# bubble and dew lines differ (glide); CoolProp's pseudo-pure R404A would hide the glide.
REFRIGERANTS = {
    "R290": "R290",
    "R600A": "R600a",
    "R404A": "R404A.mix",
    "R452A": "R452A.mix",
}

T_MIN_C = -70.0
T_STEP_K = 0.5
T_CRIT_MARGIN_K = 5.0


def _sat_pressure_kpa(fluid: str, t_c: float, q: float) -> float | None:
    try:
        p = CP.PropsSI("P", "T", t_c + 273.15, "Q", q, fluid) / 1000.0
    except ValueError:
        return None
    return p if math.isfinite(p) and p > 0 else None


def build_table(name: str, fluid: str) -> dict:
    t_crit_c = CP.PropsSI("Tcrit", fluid) - 273.15
    lines: dict[str, dict[str, list[float]]] = {}
    for line, q in (("bubble", 0.0), ("dew", 1.0)):
        t_c: list[float] = []
        p_kpa: list[float] = []
        t = T_MIN_C
        while t <= t_crit_c - T_CRIT_MARGIN_K:
            p = _sat_pressure_kpa(fluid, t, q)
            if p is not None:
                t_c.append(round(t, 2))
                p_kpa.append(round(p, 4))
            t = round(t + T_STEP_K, 6)
        if any(b <= a for a, b in itertools.pairwise(p_kpa)):
            raise RuntimeError(f"{name} {line}: saturation pressure is not strictly increasing")
        if max(b - a for a, b in itertools.pairwise(t_c)) > 2.0:
            raise RuntimeError(f"{name} {line}: gap of more than 2 K in generated table")
        lines[line] = {"t_c": t_c, "p_kpa_abs": p_kpa}

    return {
        "refrigerant": name,
        "source": f"CoolProp {CoolProp.__version__} ({fluid})",
        "t_crit_c": round(t_crit_c, 3),
        **lines,
    }


def max_midpoint_error_k(table: dict, fluid: str) -> float:
    """Worst interpolation error at midpoints between table rows, vs CoolProp."""
    from ade_insight.diagnostics.thermo_tables import interpolate_saturation_temp_c

    worst = 0.0
    for line, q in (("bubble", 0.0), ("dew", 1.0)):
        ts, ps = table[line]["t_c"], table[line]["p_kpa_abs"]
        for a, b in itertools.pairwise(ps):
            p_mid = math.sqrt(a * b)
            try:
                exact = CP.PropsSI("T", "P", p_mid * 1000.0, "Q", q, fluid) - 273.15
            except ValueError:
                continue
            approx = interpolate_saturation_temp_c(ts, ps, p_mid)
            worst = max(worst, abs(approx - exact))
    return worst


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, fluid in REFRIGERANTS.items():
        table = build_table(name, fluid)
        path = OUT_DIR / f"{name}.json"
        path.write_text(json.dumps(table, separators=(",", ":")) + "\n", encoding="utf-8")
        err = max_midpoint_error_k(table, fluid)
        print(
            f"{name:6s} {len(table['dew']['t_c']):4d} rows  "
            f"{table['dew']['t_c'][0]:.1f}..{table['dew']['t_c'][-1]:.1f} degC  "
            f"max interp error {err * 1000:.1f} mK  -> {path.name}"
        )


if __name__ == "__main__":
    main()

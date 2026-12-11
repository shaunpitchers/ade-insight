from __future__ import annotations

import json
import math
from collections.abc import Sequence
from functools import cache
from pathlib import Path

import numpy as np

DATA_DIR = Path(__file__).resolve().parent / "data"

# Accept common spellings; REFPROP-style ".MIX" suffixes and dashes are stripped.
_ALIASES = {"PROPANE": "R290", "ISOBUTANE": "R600A", "ISOBUTAN": "R600A"}


def normalise_refrigerant_name(name: str) -> str:
    key = name.strip().upper().replace("-", "").replace(" ", "")
    key = key.removesuffix(".MIX").removesuffix(".FLD")
    return _ALIASES.get(key, key)


def interpolate_saturation_temp_c(
    t_c: Sequence[float], p_kpa_abs: Sequence[float], pressure_kpa_abs: float
) -> float:
    """Saturation temperature by linear interpolation of T against ln(P)."""
    return float(np.interp(math.log(pressure_kpa_abs), np.log(p_kpa_abs), t_c))


@cache
def _load_table(name: str) -> dict:
    path = DATA_DIR / f"{name}.json"
    if not path.is_file():
        raise ValueError(
            f"Refrigerant '{name}' is not in the built-in tables "
            f"(available: {', '.join(available_refrigerants())})."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def available_refrigerants() -> list[str]:
    return sorted(p.stem for p in DATA_DIR.glob("*.json"))


class TableThermoProvider:
    """ThermoProvider backed by packaged saturation tables (no REFPROP needed).

    Tables are generated from CoolProp by scripts/gen_refrigerant_tables.py. Quality 0 uses
    the bubble line and quality 1 the dew line, so zeotropic blends keep their glide.
    """

    def __init__(self) -> None:
        source = ", ".join(
            sorted({_load_table(n)["source"].split(" (")[0] for n in self.refrigerants})
        )
        self.source_name = f"Built-in tables ({source})"

    @property
    def refrigerants(self) -> list[str]:
        return available_refrigerants()

    def saturation_temperature_c(
        self,
        *,
        refrigerant: str,
        pressure_kpa_abs: float,
        quality: float,
    ) -> float:
        if quality not in (0.0, 1.0):
            raise ValueError("Built-in tables support saturated liquid (0) or vapour (1) only.")
        table = _load_table(normalise_refrigerant_name(refrigerant))
        line = table["bubble"] if quality == 0.0 else table["dew"]
        ps = line["p_kpa_abs"]
        if not (ps[0] <= pressure_kpa_abs <= ps[-1]):
            raise ValueError(
                f"{table['refrigerant']} pressure {pressure_kpa_abs / 100.0:.2f} bar abs is outside "
                f"the built-in table range {ps[0] / 100.0:.2f}..{ps[-1] / 100.0:.2f} bar abs."
            )
        return interpolate_saturation_temp_c(line["t_c"], ps, pressure_kpa_abs)

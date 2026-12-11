from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import pandas as pd

# Adande temperature-channel nomenclature: F-number -> reading name (RefrigerationSample field).
F_CHANNELS: dict[int, str] = {
    1: "evaporator_inlet_temp_c",
    2: "evaporator_outlet_temp_c",
    3: "discharge_temp_c",
    4: "liquid_line_temp_c",  # condenser outlet
    5: "filter_drier_temp_c",
    7: "condenser_air_in_c",
    8: "condenser_air_out_c",
    9: "evaporator_air_in_c",
    10: "evaporator_air_out_c",
    11: "suction_line_temp_c",  # compressor suction line
    12: "compressor_shell_temp_c",  # compressor casing
}
CHANNEL_LABELS: dict[str, str] = {
    "evaporator_inlet_temp_c": "F1 evaporator inlet",
    "evaporator_outlet_temp_c": "F2 evaporator outlet",
    "discharge_temp_c": "F3 compressor discharge",
    "liquid_line_temp_c": "F4 condenser outlet",
    "filter_drier_temp_c": "F5 filter drier",
    "condenser_air_in_c": "F7 condenser air-on",
    "condenser_air_out_c": "F8 condenser air-off",
    "evaporator_air_in_c": "F9 evaporator air-on",
    "evaporator_air_out_c": "F10 evaporator air-off",
    "suction_line_temp_c": "F11 compressor suction",
    "compressor_shell_temp_c": "F12 compressor casing",
}
# Channels that may have several probes (F9a, F9b, ...) averaged across the coil face.
MULTI_PROBE_CHANNELS = {9, 10}

# "F9", "f 9", "F09", "F9a", "F9 b". A suffix must be a letter, so F10 is never F1 + "0".
_F_PATTERN = re.compile(r"^\s*f\s*0*(\d{1,2})\s*([a-z])?\s*$", re.IGNORECASE)
# Legacy names used before F11/F12 were assigned.
_ALIASES: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"^\s*suction\s*comp(ressor)?\s*$", re.IGNORECASE), 11),
    (re.compile(r"^\s*comp(ressor)?\s*(head|shell|casing|body)\s*$", re.IGNORECASE), 12),
]


def f_number(column: str) -> int | None:
    m = _F_PATTERN.match(str(column))
    if m:
        return int(m.group(1))
    for pattern, number in _ALIASES:
        if pattern.match(str(column)):
            return number
    return None


@dataclass
class ChannelMap:
    columns: dict[str, list[str]]  # reading name -> source columns (several = averaged)
    unmapped_f_columns: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def map_system_channels(columns: Iterable[str]) -> ChannelMap:
    found: dict[str, list[str]] = {}
    unmapped: list[str] = []
    for col in columns:
        number = f_number(col)
        if number is None:
            continue
        reading = F_CHANNELS.get(number)
        if reading is None:
            unmapped.append(str(col))
            continue
        found.setdefault(reading, []).append(str(col))

    warnings: list[str] = []
    for reading, cols in found.items():
        number = next(n for n, r in F_CHANNELS.items() if r == reading)
        if len(cols) > 1 and number not in MULTI_PROBE_CHANNELS:
            warnings.append(
                f"{CHANNEL_LABELS[reading]}: {len(cols)} columns ({', '.join(cols)}) averaged; "
                "only F9/F10 are expected to have several probes."
            )
    return ChannelMap(found, unmapped, warnings)


def channel_frame(df: pd.DataFrame, cmap: ChannelMap, *, time_col: str = "time") -> pd.DataFrame:
    """One column per reading (multi-probe channels averaged), plus *_spread_k for those."""
    out = pd.DataFrame({time_col: df[time_col]}) if time_col in df.columns else pd.DataFrame()
    for reading, cols in cmap.columns.items():
        values = df[cols].apply(pd.to_numeric, errors="coerce")
        out[reading] = values.mean(axis=1)
        if len(cols) > 1:
            out[f"{reading.removesuffix('_c')}_spread_k"] = values.max(axis=1) - values.min(axis=1)
    return out

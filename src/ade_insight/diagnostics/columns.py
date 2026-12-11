from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

# Roles a refrigeration log column can fill. Order matters for reporting only.
ROLES = (
    "suction_pressure",
    "liquid_pressure",
    "suction_line_temp",
    "liquid_line_temp",
    "discharge_temp",
)
REQUIRED_ROLES = ROLES[:4]

_SIDE = {
    "suction": re.compile(r"\bsuc(?:t(?:ion)?)?\b"),
    "liquid": re.compile(r"\bliq(?:uid)?\b"),
    "discharge": re.compile(r"\bdis(?:ch(?:arge)?)?\b"),
}
_PRESSURE = re.compile(r"\bp(?:r|res|ress|ressure)?\b|\b(?:bar|barg|bara|psi|psig|psia|kpa|mpa)\b")
_TEMPERATURE = re.compile(r"\bt(?:mp|emp|emperature)?\b|\b(?:degc|deg c|c)\b")
# Derived/calculated channels that mention a side but are not raw measurements.
_EXCLUDE = re.compile(
    r"\b(?:sat|saturat\w*|superheat|sh|subcool\w*|sc|set ?point|sp|evap\w*|cond\w*)\b"
)

_ROLE_SPEC = {
    "suction_pressure": ("suction", _PRESSURE),
    "liquid_pressure": ("liquid", _PRESSURE),
    "suction_line_temp": ("suction", _TEMPERATURE),
    "liquid_line_temp": ("liquid", _TEMPERATURE),
    "discharge_temp": ("discharge", _TEMPERATURE),
}


def normalise_column_name(name: str) -> str:
    """'LiqLinePress (barg)' -> 'liq line press barg'; '°C' -> 'c'."""
    s = re.sub(r"(?i)\b([km]pa)\b", lambda m: m.group(1).lower(), str(name))  # keep kPa/MPa whole
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)  # split camelCase
    s = s.lower().replace("°", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def pressure_unit_hint(name: str) -> str | None:
    s = normalise_column_name(name)
    if re.search(r"\bbarg\b|\bbar g\b", s):
        return "bar g"
    if re.search(r"\bbara\b|\bbar a\b|\bbar abs\b", s):
        return "bar abs"
    if re.search(r"\bpsig\b|\bpsi g\b", s):
        return "psi g"
    if re.search(r"\bpsia\b|\bpsi a\b", s):
        return "psi abs"
    for unit in ("kpa", "mpa", "psi", "bar"):
        if re.search(rf"\b{unit}\b", s):
            return unit
    return None


@dataclass
class ColumnDetection:
    columns: dict[str, str | None]
    candidates: dict[str, list[str]]
    pressure_units: dict[str, str | None] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def missing_required(self) -> list[str]:
        return [r for r in REQUIRED_ROLES if self.columns.get(r) is None]


def _matches(role: str, normalised: str) -> bool:
    side, quantity = _ROLE_SPEC[role]
    if not _SIDE[side].search(normalised) or not quantity.search(normalised):
        return False
    if _EXCLUDE.search(normalised):
        return False
    # A pressure column must not also look like a temperature column, and vice versa.
    other = _TEMPERATURE if quantity is _PRESSURE else _PRESSURE
    return not other.search(normalised)


def detect_refrigeration_columns(columns: Iterable[str]) -> ColumnDetection:
    """Assign log columns to refrigeration roles by name, tolerant of naming variations."""
    names = [str(c) for c in columns]
    normalised = {n: normalise_column_name(n) for n in names}

    candidates = {role: [n for n in names if _matches(role, normalised[n])] for role in ROLES}
    chosen: dict[str, str | None] = {}
    warnings: list[str] = []
    for role in ROLES:
        options = candidates[role]
        if not options:
            chosen[role] = None
            if role in REQUIRED_ROLES:
                warnings.append(f"No column found for {role.replace('_', ' ')}.")
            continue
        # Prefer names that say "line" (e.g. 'Liq line temp' over 'Liq temp 2').
        preferred = [n for n in options if re.search(r"\bline\b", normalised[n])]
        pick = (preferred or options)[0]
        chosen[role] = pick
        if len(options) > 1:
            others = ", ".join(repr(o) for o in options if o != pick)
            warnings.append(f"{role.replace('_', ' ')}: using {pick!r}; also matched {others}.")

    units = {
        role: pressure_unit_hint(chosen[role]) if chosen[role] else None
        for role in ("suction_pressure", "liquid_pressure")
    }
    return ColumnDetection(chosen, candidates, units, warnings)

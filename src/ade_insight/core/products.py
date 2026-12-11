from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ProductSpec:
    """Product data. width/depth/height are the overall EXTERNAL dimensions at installation;
    the internal_* fields are the drawer (storage) dimensions, None where not yet known."""

    name: str
    width_mm: int
    depth_mm: int
    height_mm: int
    net_volume_l: float  # litres
    internal_width_mm: int | None = None
    internal_depth_mm: int | None = None
    internal_height_mm: int | None = None
    drawers: int | None = None


# Your products
PRODUCTS: dict[str, ProductSpec] = {
    # VCS / VCR (/ VCM) share the drawer and are covered by one test (ADE-7267-A).
    "VCS": ProductSpec(
        "VCS",
        width_mm=1100,
        depth_mm=700,
        height_mm=397,
        net_volume_l=86.0,
        internal_width_mm=690,
        internal_depth_mm=549,
        internal_height_mm=222,
        drawers=1,
    ),
    "VCR": ProductSpec(
        "VCR",
        width_mm=880,
        depth_mm=885,
        height_mm=397,
        net_volume_l=86.0,
        internal_width_mm=690,
        internal_depth_mm=549,
        internal_height_mm=222,
        drawers=1,
    ),
    "VCC": ProductSpec(
        "VCC",
        width_mm=450,
        depth_mm=800,
        height_mm=890,
        net_volume_l=69.0,
        internal_width_mm=330,
        internal_depth_mm=585,
        internal_height_mm=380,
        drawers=1,
    ),
    "VLS": ProductSpec(  # ADE-7269-A
        "VLS",
        width_mm=1100,
        depth_mm=700,
        height_mm=349,
        net_volume_l=65.0,
        internal_width_mm=690,
        internal_depth_mm=549,
        internal_height_mm=169,
        drawers=1,
    ),
}


# Target ranges you specified (auditable)
FRIDGE_RANGE_C = (-1.0, 5.0)
FREEZER_RANGE_C = (-18.0, -15.0)

# Classification threshold you chose (simple + robust)
FREEZER_CLASSIFY_THRESHOLD_C = -5.0


def classify_cabinet_by_food_mean(food_mean_c: float | None) -> str | None:
    """
    Simple robust classification:
      - freezer if mean food temp < -5°C
      - fridge otherwise
    """
    if food_mean_c is None:
        return None
    try:
        v = float(food_mean_c)
    except (TypeError, ValueError):
        return None
    if math.isnan(v):
        return None
    return "freezer" if v < FREEZER_CLASSIFY_THRESHOLD_C else "fridge"


def saec_constants(cabinet_class: str) -> tuple[float, float]:
    """
    SAEC = M*volume + N
    """
    if cabinet_class == "freezer":
        return 5.840, 2380.0
    return 2.555, 1790.0


def compute_energy_label(eei_percent: float) -> str:
    """
    Bands (per your spec):
      A+  : < 15%
      A   : >=15 and <25
      B   : >=25 and <35
      C   : >=35 and <50
      D   : >=50
    """
    if eei_percent < 15.0:
        return "A+"
    if eei_percent < 25.0:
        return "A"
    if eei_percent < 35.0:
        return "B"
    if eei_percent < 50.0:
        return "C"
    return "D"


def _range_for_class(cabinet_class: str) -> tuple[float, float]:
    return FREEZER_RANGE_C if cabinet_class == "freezer" else FRIDGE_RANGE_C


def check_food_temps_against_target(
    *,
    cabinet_class: str,
    overall_min_c: float | None,
    overall_mean_c: float | None,
    overall_max_c: float | None,
    per_probe_min_c: dict[str, float] | None = None,
    per_probe_max_c: dict[str, float] | None = None,
) -> list[str]:
    """
    Produce warnings if food temps are outside the defined target range.

    Fridge: overall min/mean/max must lie within [-1, +5]°C.
    Freezer: every pack's coldest point must be <= -18°C and its warmest point <= -15°C
    (colder is always fine). Uses per-pack minima/maxima when given, else overall min/max.
    """
    warnings: list[str] = []
    lo, hi = _range_for_class(cabinet_class)

    if cabinet_class == "freezer":
        return _check_freezer_packs(
            overall_min_c=overall_min_c,
            overall_max_c=overall_max_c,
            per_probe_min_c=per_probe_min_c,
            per_probe_max_c=per_probe_max_c,
            must_reach_c=lo,
            never_above_c=hi,
        )

    def _bad(v: float | None) -> bool:
        return v is None or (isinstance(v, float) and math.isnan(v))

    if _bad(overall_min_c) or _bad(overall_mean_c) or _bad(overall_max_c):
        return ["Food temperature stats unavailable (cannot check target range)."]

    mn = float(overall_min_c)
    me = float(overall_mean_c)
    mx = float(overall_max_c)
    tol = PROBE_TOL_K  # don't flag what the probes cannot resolve

    if me < lo or me > hi:
        warnings.append(
            f"Mean food temperature {me:.2f}°C is outside the target range [{lo:.1f}, {hi:.1f}]°C for {cabinet_class}."
        )
    if mn < lo - tol or mx > hi + tol:
        warnings.append(
            f"Food temperature range [{mn:.2f}, {mx:.2f}]°C exceeds the target range "
            f"[{lo:.1f}, {hi:.1f}]°C ± {tol:g} K probe tolerance for {cabinet_class}."
        )

    return warnings


def _check_freezer_packs(
    *,
    overall_min_c: float | None,
    overall_max_c: float | None,
    per_probe_min_c: dict[str, float] | None,
    per_probe_max_c: dict[str, float] | None,
    must_reach_c: float,
    never_above_c: float,
) -> list[str]:
    def _ok(v: float | None) -> bool:
        return v is not None and not math.isnan(float(v))

    mins = {k: float(v) for k, v in (per_probe_min_c or {}).items() if _ok(v)}
    maxs = {k: float(v) for k, v in (per_probe_max_c or {}).items() if _ok(v)}
    if not mins and _ok(overall_min_c):
        mins = {"overall": float(overall_min_c)}
    if not maxs and _ok(overall_max_c):
        maxs = {"overall": float(overall_max_c)}
    if not mins or not maxs:
        return ["Food temperature stats unavailable (cannot check target range)."]

    warnings: list[str] = []
    too_warm_min = {k: v for k, v in mins.items() if v > must_reach_c}
    if too_warm_min:
        packs = ", ".join(f"{k} ({v:.2f}°C)" for k, v in too_warm_min.items())
        warnings.append(
            f"Freezer packs not reaching {must_reach_c:.1f}°C or colder (coldest point): {packs}."
        )
    too_warm_max = {k: v for k, v in maxs.items() if v > never_above_c}
    if too_warm_max:
        packs = ", ".join(f"{k} ({v:.2f}°C)" for k, v in too_warm_max.items())
        warnings.append(
            f"Freezer packs warmer than {never_above_c:.1f}°C (warmest point): {packs}."
        )
    return warnings


# -------------------------------
# Tolerances (ISO 22041) and probe allowance
# -------------------------------
# Adande's Pt100 limit (see core.calibration_workbook.ADANDE_PROBE_LIMIT_K); the standard allows
# 0.8 K. Added to every temperature limit so a reading is only failed when it is outside the
# limit by more than the probe could be in error.
PROBE_TOL_K = 0.5
CLIMATE_T_TOL_K = 1.0  # room temperature, ± K about the class nominal
CLIMATE_RH_TOL = 3.0  # relative humidity, ± %RH about the class nominal

# Kept for older callers: the food-class allowance is the probe tolerance.
CLASS_TOL_C = PROBE_TOL_K


# -------------------------------
# Food / pack product classes
# -------------------------------
@dataclass(frozen=True)
class FoodClass:
    """M classes: every pack's warmest reading <= max_c and coldest >= min_c."""

    name: str
    max_c: float
    min_c: float = -1.0


# Tightest first: a test is given the tightest class it meets.
M_CLASSES: tuple[FoodClass, ...] = (
    FoodClass("M0", 4.0),
    FoodClass("M1", 5.0),
    FoodClass("M2", 6.0),
)
M1_MIN_C = -1.0
M1_MAX_C = 5.0

# L1 class: FREEZER-style constraints
# - At no point should the maximum pack temp be warmer than -15°C -> max_of_max <= -15
# - The warmest pack's minimum should be <= -18°C -> max_of_min <= -18
L1_MAX_OF_MAX_C = -15.0
L1_MAX_OF_MIN_C = -18.0


def classify_food_class(
    *,
    overall_min_c: float | None,
    overall_mean_c: float | None,
    overall_max_c: float | None,
    per_probe_max_c: list[float] | None,
    per_probe_min_c: list[float] | None = None,
) -> tuple[str | None, list[str]]:
    """
    Returns (food_class, warnings).

    - M0 / M1 / M2: warmest pack reading <= +4 / +5 / +6 °C and coldest >= -1 °C; the tightest
      class met is returned.
    - L1: max_of_max <= -15 and max_of_min <= -18 (colder is always fine).
    All limits allow the probe tolerance (PROBE_TOL_K); a note is added when it was needed.
    """
    warnings: list[str] = []
    tol = PROBE_TOL_K

    def _bad(v: float | None) -> bool:
        return v is None or (isinstance(v, float) and math.isnan(v))

    if _bad(overall_min_c) or _bad(overall_mean_c) or _bad(overall_max_c):
        return None, ["Food temperature stats unavailable (cannot classify M/L class)."]

    mn = float(overall_min_c)
    mx = float(overall_max_c)
    if per_probe_max_c:
        mx = max(mx, *(float(v) for v in per_probe_max_c))
    max_of_max = mx

    for cls in M_CLASSES:
        if mn >= cls.min_c - tol and mx <= cls.max_c + tol:
            if mx > cls.max_c:
                warnings.append(
                    f"{cls.name}: warmest pack {mx:.2f}°C is above +{cls.max_c:g}°C but within "
                    f"the ±{tol:g} K probe tolerance."
                )
            if mn < cls.min_c:
                warnings.append(
                    f"{cls.name}: coldest pack {mn:.2f}°C is below {cls.min_c:g}°C but within "
                    f"the ±{tol:g} K probe tolerance."
                )
            return cls.name, warnings

    # max_of_min needs per-probe minima ideally; else overall min is a weak proxy
    if per_probe_min_c:
        max_of_min = max(float(v) for v in per_probe_min_c)
    else:
        max_of_min = mn
        warnings.append(
            "L1: per-probe minima not provided; using overall min as proxy for max_of_min."
        )
    if max_of_max <= L1_MAX_OF_MAX_C + tol and max_of_min <= L1_MAX_OF_MIN_C + tol:
        if max_of_max > L1_MAX_OF_MAX_C or max_of_min > L1_MAX_OF_MIN_C:
            warnings.append(f"L1 met using the ±{tol:g} K probe tolerance.")
        return "L1", warnings

    m_limits = ", ".join(f"{c.name} ≤ {c.max_c:+g}°C" for c in M_CLASSES)
    warnings.append(
        f"Food class not met (packs {mn:.2f} to {mx:.2f}°C). M classes: {m_limits}, all ≥ -1°C; "
        f"L1: warmest ≤ {L1_MAX_OF_MAX_C:g}°C and every pack reaching ≤ {L1_MAX_OF_MIN_C:g}°C; "
        f"each ± {tol:g} K probe tolerance."
    )
    return None, warnings


# -------------------------------
# Climate classes
# -------------------------------
@dataclass(frozen=True)
class ClimateClass:
    name: str
    temp_c: float
    rh_percent: float

    @property
    def label(self) -> str:
        return f"{self.temp_c:g}°C, {self.rh_percent:g}% relative humidity"


CLIMATE_CLASSES: dict[str, ClimateClass] = {
    c.name: c
    for c in (
        ClimateClass("CC0", 20.0, 50.0),
        ClimateClass("CC3", 25.0, 60.0),
        ClimateClass("CC4", 30.0, 55.0),
        ClimateClass("CC5", 40.0, 40.0),
        ClimateClass("CC7", 35.0, 75.0),
    )
}
CC4_T_C, CC4_RH = 30.0, 55.0
CC5_T_C, CC5_RH = 40.0, 40.0


def classify_climate_class(
    *,
    ambient_mean_c: float | None,
    rh_mean_percent: float | None,
) -> tuple[str | None, list[str]]:
    """
    Returns (climate_class, warnings), class one of CLIMATE_CLASSES or None.

    Uses the mean room temperature (Ta) and RH: within ±CLIMATE_T_TOL_K plus the probe tolerance
    and ±CLIMATE_RH_TOL of a class's nominal. When nothing matches, the warning names the nearest
    class and by how much each value is out.
    """
    if ambient_mean_c is None or rh_mean_percent is None:
        return None, ["Ambient mean temp/RH unavailable (cannot classify the climate class)."]

    t = float(ambient_mean_c)
    rh = float(rh_mean_percent)
    t_tol = CLIMATE_T_TOL_K + PROBE_TOL_K

    for cls in CLIMATE_CLASSES.values():
        dt_k = t - cls.temp_c
        if abs(dt_k) <= t_tol and abs(rh - cls.rh_percent) <= CLIMATE_RH_TOL:
            if abs(dt_k) > CLIMATE_T_TOL_K:
                return cls.name, [
                    (
                        f"{cls.name}: room temperature {t:.2f}°C is {abs(dt_k):.2f} K "
                        f"{'above' if dt_k > 0 else 'below'} {cls.temp_c:g}°C; accepted within the "
                        f"±{CLIMATE_T_TOL_K:g} K tolerance plus ±{PROBE_TOL_K:g} K probe tolerance."
                    )
                ]
            return cls.name, []

    nearest = min(
        CLIMATE_CLASSES.values(),
        key=lambda c: abs(t - c.temp_c) / t_tol + abs(rh - c.rh_percent) / CLIMATE_RH_TOL,
    )
    out = []
    dt_k = t - nearest.temp_c
    if abs(dt_k) > t_tol:
        out.append(
            f"room temperature {t:.2f}°C is {abs(dt_k):.2f} K {'above' if dt_k > 0 else 'below'} "
            f"{nearest.temp_c:g}°C (limit ±{t_tol:g} K incl. probe tolerance)"
        )
    d_rh = rh - nearest.rh_percent
    if abs(d_rh) > CLIMATE_RH_TOL:
        out.append(
            f"RH {rh:.1f}% is {abs(d_rh):.1f}% {'above' if d_rh > 0 else 'below'} "
            f"{nearest.rh_percent:g}% (limit ±{CLIMATE_RH_TOL:g}%)"
        )
    return None, [
        f"No climate class met. Nearest is {nearest.name} ({nearest.label}): "
        + "; ".join(out)
        + "."
    ]

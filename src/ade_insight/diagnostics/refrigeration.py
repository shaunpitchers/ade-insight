from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ade_insight.diagnostics.thermo import ThermoProvider
from ade_insight.diagnostics.thermo_tables import normalise_refrigerant_name

ATM_PRESSURE_BAR = 1.01325

# Compressor design maximum discharge temperature by refrigerant (degC). The diagnostic
# limit is this minus DiagnosticThresholds.discharge_safety_margin_k.
DEFAULT_DESIGN_MAX_DISCHARGE_C = 100.0
DESIGN_MAX_DISCHARGE_C: dict[str, float] = {
    "R290": 100.0,
    "R404A": 100.0,
    "R452A": 100.0,
    "R600A": 95.0,
}


def design_max_discharge_c(refrigerant: str) -> float:
    return DESIGN_MAX_DISCHARGE_C.get(
        normalise_refrigerant_name(refrigerant), DEFAULT_DESIGN_MAX_DISCHARGE_C
    )


@dataclass(frozen=True)
class RefrigerationSample:
    """One set of readings. Adande channel numbers in brackets.

    Pressure points: suction at the compressor access port; high side just before the
    condenser (stored as liquid_pressure_bar_g for compatibility).
    """

    refrigerant: str
    suction_pressure_bar_g: float
    liquid_pressure_bar_g: float  # high side, measured just before the condenser
    suction_line_temp_c: float  # compressor suction line (F11)
    liquid_line_temp_c: float  # condenser outlet (F4)
    product_space_temp_c: float | None = None
    ambient_temp_c: float | None = None
    evaporator_air_in_c: float | None = None  # air-on: air entering the evaporator coil
    evaporator_air_out_c: float | None = None  # air-off: air leaving the evaporator coil
    condenser_air_in_c: float | None = None  # air-on: air entering the condenser coil
    condenser_air_out_c: float | None = None  # air-off: air leaving the condenser coil
    discharge_temp_c: float | None = None
    evaporator_airflow_m3h: float | None = None  # volumetric air flow through the coil
    condenser_airflow_m3h: float | None = None
    evaporator_inlet_temp_c: float | None = None  # F1
    evaporator_outlet_temp_c: float | None = None  # F2
    filter_drier_temp_c: float | None = None  # F5
    compressor_shell_temp_c: float | None = None  # F12 (compressor casing)


@dataclass(frozen=True)
class RefrigerationMetrics:
    suction_pressure_bar_abs: float
    liquid_pressure_bar_abs: float
    evaporating_temp_c: float
    evaporating_bubble_temp_c: float
    condensing_temp_c: float
    condensing_dew_temp_c: float
    evaporator_glide_k: float
    condenser_glide_k: float
    superheat_k: float
    subcooling_k: float
    pressure_ratio: float
    temperature_lift_k: float
    discharge_superheat_k: float | None
    evaporator_air_delta_k: float | None
    condenser_air_delta_k: float | None
    evaporator_td_k: float | None
    evaporator_approach_k: float | None
    condenser_split_k: float | None
    condenser_air_recirculation_k: float | None
    evaporator_air_capacity_w: float | None
    condenser_heat_rejection_w: float | None
    evaporator_superheat_k: float | None
    evaporator_refrigerant_delta_k: float | None
    suction_line_gain_k: float | None
    filter_drier_delta_k: float | None


@dataclass(frozen=True)
class MetricInfo:
    label: str
    unit: str
    definition: str


# Human-readable definitions for every metric (GUI labels/tooltips, reports).
# Blends: superheat uses the dew point and subcooling the bubble point at the measured
# pressure; TD, split, lift and discharge superheat are referenced to the dew point.
METRIC_INFO: dict[str, MetricInfo] = {
    "suction_pressure_bar_abs": MetricInfo(
        "Suction pressure", "bar abs", "Measured suction pressure + atmospheric."
    ),
    "liquid_pressure_bar_abs": MetricInfo(
        "High-side pressure",
        "bar abs",
        "Measured pressure just before the condenser + atmospheric.",
    ),
    "evaporating_temp_c": MetricInfo(
        "Evaporating temperature (dew)",
        "°C",
        "Dew-point saturation temperature at suction pressure.",
    ),
    "evaporating_bubble_temp_c": MetricInfo(
        "Evaporating temperature (bubble)",
        "°C",
        "Bubble-point saturation temperature at suction pressure.",
    ),
    "condensing_temp_c": MetricInfo(
        "Condensing temperature (bubble)",
        "°C",
        "Bubble-point saturation temperature at high-side pressure.",
    ),
    "condensing_dew_temp_c": MetricInfo(
        "Condensing temperature (dew)",
        "°C",
        "Dew-point saturation temperature at high-side pressure.",
    ),
    "evaporator_glide_k": MetricInfo(
        "Glide at suction pressure", "K", "Evaporating dew − bubble. Zero for pure refrigerants."
    ),
    "condenser_glide_k": MetricInfo(
        "Glide at high-side pressure", "K", "Condensing dew − bubble. Zero for pure refrigerants."
    ),
    "superheat_k": MetricInfo(
        "Compressor suction superheat",
        "K",
        "Compressor suction line (F11) − evaporating temperature (dew). Total superheat "
        "reaching the compressor.",
    ),
    "subcooling_k": MetricInfo(
        "Subcooling", "K", "Condensing temperature (bubble) − condenser outlet (F4)."
    ),
    "pressure_ratio": MetricInfo(
        "Pressure ratio", "", "High-side pressure ÷ suction pressure (both absolute)."
    ),
    "temperature_lift_k": MetricInfo(
        "Temperature lift", "K", "Condensing (dew) − evaporating (dew) temperature."
    ),
    "discharge_superheat_k": MetricInfo(
        "Discharge superheat",
        "K",
        "Compressor discharge (F3) − condensing temperature (dew). Low suggests liquid "
        "floodback; high suggests the compressor is running hot.",
    ),
    "evaporator_air_delta_k": MetricInfo(
        "Evaporator air ΔT",
        "K",
        "Evaporator air-on (entering coil) − air-off (leaving coil). The temperature drop of "
        "the air passing through the evaporator.",
    ),
    "condenser_air_delta_k": MetricInfo(
        "Condenser air ΔT",
        "K",
        "Condenser air-off (leaving coil) − air-on (entering coil). The temperature rise of "
        "the air passing through the condenser.",
    ),
    "evaporator_td_k": MetricInfo(
        "Evaporator TD",
        "K",
        "Evaporator air-on − evaporating temperature (dew). Usually a design value; drives "
        "dehumidification and frosting.",
    ),
    "evaporator_approach_k": MetricInfo(
        "Evaporator air-off approach",
        "K",
        "Evaporator air-off − evaporating temperature (dew).",
    ),
    "condenser_split_k": MetricInfo(
        "Condenser split",
        "K",
        "Condensing temperature (dew) − condenser air-on. Compare with the design split to "
        "judge condenser performance at this ambient.",
    ),
    "condenser_air_recirculation_k": MetricInfo(
        "Condenser air recirculation",
        "K",
        "Condenser air-on − ambient. Above a few K suggests hot discharge air is being drawn "
        "back into the condenser intake.",
    ),
    "evaporator_air_capacity_w": MetricInfo(
        "Evaporator capacity (air side, sensible)",
        "W",
        "ρ·V̇·cp·(air-on − air-off) from evaporator airflow, with air density at air-on "
        "temperature. Sensible only: latent (moisture) load is not included, so true capacity "
        "is higher when the coil is dehumidifying.",
    ),
    "condenser_heat_rejection_w": MetricInfo(
        "Condenser heat rejection (air side)",
        "W",
        "ρ·V̇·cp·(air-off − air-on) from condenser airflow, with air density at air-on temperature.",
    ),
    "evaporator_superheat_k": MetricInfo(
        "Evaporator superheat",
        "K",
        "Evaporator outlet (F2) − evaporating temperature (dew). Superheat leaving the "
        "evaporator (expansion device setting); suction-line pressure drop is neglected.",
    ),
    "evaporator_refrigerant_delta_k": MetricInfo(
        "Evaporator refrigerant ΔT (F2 − F1)",
        "K",
        "Evaporator outlet − inlet temperature. Without pressures this estimates evaporator "
        "superheat (good for pure refrigerants; glide distorts it for blends).",
    ),
    "suction_line_gain_k": MetricInfo(
        "Suction line gain (F11 − F2)",
        "K",
        "Temperature rise from evaporator outlet to compressor suction, including any "
        "suction-line heat exchanger (SLHX).",
    ),
    "filter_drier_delta_k": MetricInfo(
        "Filter drier ΔT (F4 − F5)",
        "K",
        "Temperature drop across the filter drier. F5 should be close to F4; a larger drop "
        "indicates a restriction (flashing) in the drier.",
    ),
}

# Metrics that need only temperatures (+ airflow); available without pressure readings.
TEMPERATURE_METRIC_KEYS = (
    "evaporator_air_delta_k",
    "condenser_air_delta_k",
    "condenser_air_recirculation_k",
    "evaporator_air_capacity_w",
    "condenser_heat_rejection_w",
    "evaporator_refrigerant_delta_k",
    "suction_line_gain_k",
    "filter_drier_delta_k",
)

AIR_CP_J_PER_KG_K = 1006.0
AIR_GAS_CONSTANT_J_PER_KG_K = 287.05
ATM_PRESSURE_PA = ATM_PRESSURE_BAR * 1e5


def air_side_duty_w(
    airflow_m3h: float | None, air_on_c: float | None, air_off_c: float | None
) -> float | None:
    """Sensible air-side heat flow |ρ·V̇·cp·ΔT| in W; density from the air-on temperature."""
    if airflow_m3h is None or air_on_c is None or air_off_c is None:
        return None
    density = ATM_PRESSURE_PA / (AIR_GAS_CONSTANT_J_PER_KG_K * (float(air_on_c) + 273.15))
    mass_flow = density * float(airflow_m3h) / 3600.0
    return mass_flow * AIR_CP_J_PER_KG_K * abs(float(air_on_c) - float(air_off_c))


@dataclass(frozen=True)
class DiagnosticThresholds:
    """Rule thresholds. Presets per system type (capillary, TXV, EEV...) can be added."""

    name: str = "Default"
    low_charge_superheat_above_k: float = 14.0
    low_charge_subcooling_below_k: float = 3.0
    overcharge_superheat_below_k: float = 3.0
    overcharge_subcooling_above_k: float = 12.0
    restriction_superheat_above_k: float = 14.0
    restriction_subcooling_above_k: float = 8.0
    low_evaporator_air_delta_below_k: float = 2.0
    high_condenser_air_delta_above_k: float = 18.0
    high_pressure_ratio_above: float = 8.0
    discharge_safety_margin_k: float = 20.0
    filter_drier_delta_above_k: float = 2.0
    evaporator_outlet_colder_than_inlet_k: float = 3.0


DEFAULT_THRESHOLDS = DiagnosticThresholds()
# Freezers run low evaporating temperatures, so a higher pressure ratio is normal
# (e.g. R600a at −26 °C / 35 °C is about 8.7:1; about 12.5:1 is common at extreme
# conditions). 14:1 is the agreed starting limit.
FREEZER_THRESHOLDS = DiagnosticThresholds(name="Freezer", high_pressure_ratio_above=14.0)
THRESHOLD_PRESETS: dict[str, DiagnosticThresholds] = {
    t.name: t for t in (DEFAULT_THRESHOLDS, FREEZER_THRESHOLDS)
}


@dataclass(frozen=True)
class DiagnosticFinding:
    code: str
    severity: str
    title: str
    detail: str


@dataclass(frozen=True)
class RefrigerationDiagnosticResult:
    sample: dict[str, Any]
    metrics: dict[str, Any]
    findings: list[dict[str, str]]
    thermo_source: str | None = None
    threshold_preset: str = DEFAULT_THRESHOLDS.name


def gauge_bar_to_abs_bar(value_bar_g: float, *, atmospheric_bar: float = ATM_PRESSURE_BAR) -> float:
    return float(value_bar_g) + float(atmospheric_bar)


def _diff(a: float | None, b: float | None) -> float | None:
    """a − b, or None if either is missing."""
    if a is None or b is None:
        return None
    return float(a) - float(b)


def compute_temperature_metrics(
    *,
    ambient_temp_c: float | None = None,
    evaporator_air_in_c: float | None = None,
    evaporator_air_out_c: float | None = None,
    condenser_air_in_c: float | None = None,
    condenser_air_out_c: float | None = None,
    evaporator_airflow_m3h: float | None = None,
    condenser_airflow_m3h: float | None = None,
    evaporator_inlet_temp_c: float | None = None,
    evaporator_outlet_temp_c: float | None = None,
    suction_line_temp_c: float | None = None,
    liquid_line_temp_c: float | None = None,
    filter_drier_temp_c: float | None = None,
    **_ignored: Any,
) -> dict[str, float | None]:
    """Metrics that need no pressure readings (keys: TEMPERATURE_METRIC_KEYS)."""
    return {
        "evaporator_air_delta_k": _diff(evaporator_air_in_c, evaporator_air_out_c),
        "condenser_air_delta_k": _diff(condenser_air_out_c, condenser_air_in_c),
        "condenser_air_recirculation_k": _diff(condenser_air_in_c, ambient_temp_c),
        "evaporator_air_capacity_w": air_side_duty_w(
            evaporator_airflow_m3h, evaporator_air_in_c, evaporator_air_out_c
        ),
        "condenser_heat_rejection_w": air_side_duty_w(
            condenser_airflow_m3h, condenser_air_in_c, condenser_air_out_c
        ),
        "evaporator_refrigerant_delta_k": _diff(evaporator_outlet_temp_c, evaporator_inlet_temp_c),
        "suction_line_gain_k": _diff(suction_line_temp_c, evaporator_outlet_temp_c),
        "filter_drier_delta_k": _diff(liquid_line_temp_c, filter_drier_temp_c),
    }


def compute_refrigeration_metrics(
    sample: RefrigerationSample,
    thermo: ThermoProvider,
) -> RefrigerationMetrics:
    suction_abs_bar = gauge_bar_to_abs_bar(sample.suction_pressure_bar_g)
    liquid_abs_bar = gauge_bar_to_abs_bar(sample.liquid_pressure_bar_g)
    if suction_abs_bar <= 0 or liquid_abs_bar <= 0:
        raise ValueError("Absolute pressures must be greater than zero.")

    def tsat(pressure_bar_abs: float, quality: float) -> float:
        return thermo.saturation_temperature_c(
            refrigerant=sample.refrigerant,
            pressure_kpa_abs=pressure_bar_abs * 100.0,
            quality=quality,
        )

    evap_dew = tsat(suction_abs_bar, 1.0)
    evap_bubble = tsat(suction_abs_bar, 0.0)
    cond_bubble = tsat(liquid_abs_bar, 0.0)
    cond_dew = tsat(liquid_abs_bar, 1.0)
    temps = compute_temperature_metrics(**asdict(sample))

    return RefrigerationMetrics(
        suction_pressure_bar_abs=suction_abs_bar,
        liquid_pressure_bar_abs=liquid_abs_bar,
        evaporating_temp_c=evap_dew,
        evaporating_bubble_temp_c=evap_bubble,
        condensing_temp_c=cond_bubble,
        condensing_dew_temp_c=cond_dew,
        evaporator_glide_k=evap_dew - evap_bubble,
        condenser_glide_k=cond_dew - cond_bubble,
        superheat_k=float(sample.suction_line_temp_c) - evap_dew,
        subcooling_k=cond_bubble - float(sample.liquid_line_temp_c),
        pressure_ratio=liquid_abs_bar / suction_abs_bar,
        temperature_lift_k=cond_dew - evap_dew,
        discharge_superheat_k=_diff(sample.discharge_temp_c, cond_dew),
        evaporator_td_k=_diff(sample.evaporator_air_in_c, evap_dew),
        evaporator_approach_k=_diff(sample.evaporator_air_out_c, evap_dew),
        condenser_split_k=_diff(cond_dew, sample.condenser_air_in_c),
        evaporator_superheat_k=_diff(sample.evaporator_outlet_temp_c, evap_dew),
        **temps,
    )


def diagnose_temperatures(
    metrics: dict[str, Any],
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
    *,
    refrigerant: str | None = None,
    discharge_temp_c: float | None = None,
) -> list[DiagnosticFinding]:
    """Rules that need only temperatures (+ airflow). `metrics` holds TEMPERATURE_METRIC_KEYS."""
    t = thresholds
    findings: list[DiagnosticFinding] = []

    evap_dt = metrics.get("evaporator_air_delta_k")
    if evap_dt is not None and evap_dt < t.low_evaporator_air_delta_below_k:
        findings.append(
            DiagnosticFinding(
                code="low_evaporator_air_delta",
                severity="notice",
                title="Low evaporator air ΔT (air-on − air-off)",
                detail=(
                    f"Air leaving the evaporator is only {evap_dt:.1f} K colder than the air "
                    f"entering it (limit {t.low_evaporator_air_delta_below_k:g} K): the coil is "
                    "removing little heat. Check for an iced or blocked coil, fan speed, low "
                    "load, or refrigerant starvation."
                ),
            )
        )
    cond_dt = metrics.get("condenser_air_delta_k")
    if cond_dt is not None and cond_dt > t.high_condenser_air_delta_above_k:
        findings.append(
            DiagnosticFinding(
                code="high_condenser_air_delta",
                severity="warning",
                title="High condenser air ΔT (air-off − air-on)",
                detail=(
                    f"Air leaving the condenser is {cond_dt:.1f} K warmer than the air entering "
                    f"it (limit {t.high_condenser_air_delta_above_k:g} K): too little airflow for "
                    "the heat rejected. Check for a dirty coil, failed or slow fan, or blocked "
                    "intake."
                ),
            )
        )
    if discharge_temp_c is not None:
        design_max = design_max_discharge_c(refrigerant or "")
        limit = design_max - t.discharge_safety_margin_k
        discharge = float(discharge_temp_c)
        name = normalise_refrigerant_name(refrigerant) if refrigerant else "default"
        if discharge > limit:
            findings.append(
                DiagnosticFinding(
                    code="high_discharge_temperature",
                    severity="warning",
                    title="High discharge temperature",
                    detail=(
                        f"Discharge {discharge:.1f} °C > {limit:g} °C safe limit "
                        f"({name} design max {design_max:g} °C − "
                        f"{t.discharge_safety_margin_k:g} K safety margin): "
                        "risk of oil breakdown and compressor overheating. Check suction "
                        "superheat, condenser performance and pressure ratio."
                    ),
                )
            )
    drier_dt = metrics.get("filter_drier_delta_k")
    if drier_dt is not None and drier_dt > t.filter_drier_delta_above_k:
        findings.append(
            DiagnosticFinding(
                code="filter_drier_restriction",
                severity="warning",
                title="Possible filter drier blockage (F4 − F5)",
                detail=(
                    f"Filter drier outlet is {drier_dt:.1f} K colder than the condenser outlet "
                    f"(limit {t.filter_drier_delta_above_k:g} K): refrigerant is flashing across "
                    "a restriction. Check / replace the filter drier."
                ),
            )
        )
    evap_ref_dt = metrics.get("evaporator_refrigerant_delta_k")
    if evap_ref_dt is not None and evap_ref_dt < -t.evaporator_outlet_colder_than_inlet_k:
        findings.append(
            DiagnosticFinding(
                code="evaporator_outlet_colder_than_inlet",
                severity="notice",
                title="Evaporator outlet colder than inlet (F2 < F1)",
                detail=(
                    f"Evaporator outlet (F2) is {-evap_ref_dt:.1f} K colder than the inlet (F1), "
                    f"more than the {t.evaporator_outlet_colder_than_inlet_k:g} K expected from "
                    "evaporator pressure drop. Check probe positions and channel labels."
                ),
            )
        )
    return findings


def diagnose_refrigeration(
    metrics: RefrigerationMetrics,
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
    *,
    sample: RefrigerationSample | None = None,
) -> list[DiagnosticFinding]:
    t = thresholds
    sh = metrics.superheat_k
    sc = metrics.subcooling_k
    findings: list[DiagnosticFinding] = []

    if sh > t.low_charge_superheat_above_k and sc < t.low_charge_subcooling_below_k:
        findings.append(
            DiagnosticFinding(
                code="possible_low_charge",
                severity="warning",
                title="Possible low refrigerant charge",
                detail=(
                    f"Superheat {sh:.1f} K > {t.low_charge_superheat_above_k:g} K with subcooling "
                    f"{sc:.1f} K < {t.low_charge_subcooling_below_k:g} K: consistent with low "
                    "charge or evaporator starvation."
                ),
            )
        )
    if sh < t.overcharge_superheat_below_k and sc > t.overcharge_subcooling_above_k:
        findings.append(
            DiagnosticFinding(
                code="possible_overcharge",
                severity="warning",
                title="Possible overcharge",
                detail=(
                    f"Superheat {sh:.1f} K < {t.overcharge_superheat_below_k:g} K with subcooling "
                    f"{sc:.1f} K > {t.overcharge_subcooling_above_k:g} K: consistent with "
                    "overcharge or excess liquid backing up in the condenser."
                ),
            )
        )
    if sh > t.restriction_superheat_above_k and sc > t.restriction_subcooling_above_k:
        findings.append(
            DiagnosticFinding(
                code="possible_liquid_line_restriction",
                severity="warning",
                title="Possible liquid-line restriction",
                detail=(
                    f"Superheat {sh:.1f} K > {t.restriction_superheat_above_k:g} K with subcooling "
                    f"{sc:.1f} K > {t.restriction_subcooling_above_k:g} K: can indicate a "
                    "restriction, blocked drier, or metering device fault."
                ),
            )
        )
    findings.extend(
        diagnose_temperatures(
            asdict(metrics),
            t,
            refrigerant=sample.refrigerant if sample is not None else None,
            discharge_temp_c=sample.discharge_temp_c if sample is not None else None,
        )
    )
    if metrics.pressure_ratio > t.high_pressure_ratio_above:
        findings.append(
            DiagnosticFinding(
                code="high_pressure_ratio",
                severity="warning",
                title="High pressure ratio",
                detail=(
                    f"Pressure ratio {metrics.pressure_ratio:.1f}:1 > "
                    f"{t.high_pressure_ratio_above:g}:1: high condensing pressure, low suction "
                    "pressure, or compressor stress."
                ),
            )
        )
    if not findings:
        findings.append(
            DiagnosticFinding(
                code="no_rule_triggered",
                severity="ok",
                title="No rule-based diagnostic triggered",
                detail="Calculated metrics did not cross the configured diagnostic thresholds.",
            )
        )

    return findings


def analyse_refrigeration_sample(
    sample: RefrigerationSample,
    thermo: ThermoProvider,
    thresholds: DiagnosticThresholds = DEFAULT_THRESHOLDS,
) -> RefrigerationDiagnosticResult:
    metrics = compute_refrigeration_metrics(sample, thermo)
    findings = diagnose_refrigeration(metrics, thresholds, sample=sample)
    return RefrigerationDiagnosticResult(
        sample=asdict(sample),
        metrics=asdict(metrics),
        findings=[asdict(finding) for finding in findings],
        thermo_source=getattr(thermo, "source_name", None),
        threshold_preset=thresholds.name,
    )

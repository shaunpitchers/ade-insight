from __future__ import annotations

import datetime as dt
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ade_insight.core.products import CLIMATE_CLASSES, classify_cabinet_by_food_mean

CLIMATE_NOMINALS: dict[str, tuple[float, float]] = {
    name: (c.temp_c, c.rh_percent) for name, c in CLIMATE_CLASSES.items()
}


def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _position_key(name: str) -> tuple[int, str]:
    m = re.search(r"\d+", name)
    return (int(m.group()) if m else 10_000, name)


@dataclass
class TestResults:
    """What the report needs from one BS EN 22041 run folder."""

    run_dir: Path
    climate_class: str | None
    food_class: str | None
    cabinet_class: str | None  # freezer | fridge
    test_start: dt.datetime | None
    per_probe: dict[str, dict[str, float]]  # test_last_24h: position -> min/mean/max
    ambient_temp_c: float | None
    gradient: dict[str, Any]
    power: dict[str, Any]
    product: dict[str, Any]
    plots: dict[str, Path | None]
    calibration: dict[str, Any] | None
    warnings: list[str] = field(default_factory=list)
    pending: bool = False  # planned test point without a run yet
    original_climate: str | None = None  # the analysis' class, before any override

    @classmethod
    def placeholder(cls, climate_class: str, mode: str) -> TestResults:
        return cls(
            run_dir=Path(),
            climate_class=climate_class,
            food_class=None,
            cabinet_class=mode,
            test_start=None,
            per_probe={},
            ambient_temp_c=None,
            gradient={},
            power={},
            product={},
            plots={},
            calibration=None,
            pending=True,
        )

    @property
    def point(self) -> str:
        return f"{self.climate_class or '?'} {self.cabinet_class or 'fridge'}"

    @property
    def mode_title(self) -> str:
        mode = "Freezer Mode" if self.cabinet_class == "freezer" else "Chiller Mode"
        if self.pending:
            return f"{mode} – test pending"
        return f"{mode} – {self.food_class or '?'}"

    @property
    def covered_label(self) -> str:
        """Entry in the 'Tests covered' table."""
        if self.pending:
            return f"{'L' if self.cabinet_class == 'freezer' else 'M'} (pending)"
        return self.food_class or "?"

    @property
    def operating_temperature(self) -> str:
        return "Freezer" if self.cabinet_class == "freezer" else "Fridge"

    def pack_extremes(self) -> dict[str, float | None]:
        """Warmest pack = highest maximum; coldest pack = lowest minimum (last 24 h)."""
        packs = {k: v for k, v in self.per_probe.items() if _f(v.get("max")) is not None}
        if not packs:
            return dict.fromkeys(("warmest_max", "warmest_min", "coldest_min", "average"))
        warmest = max(packs.values(), key=lambda v: v["max"])
        coldest = min(packs.values(), key=lambda v: v["min"])
        means = [v["mean"] for v in packs.values() if _f(v.get("mean")) is not None]
        return {
            "warmest_max": warmest["max"],
            "warmest_min": warmest["min"],
            "coldest_min": coldest["min"],
            "average": sum(means) / len(means) if means else None,
        }

    def positions(self) -> list[tuple[str, dict[str, float]]]:
        return sorted(self.per_probe.items(), key=lambda kv: _position_key(kv[0]))


def _plot(run_dir: Path, value: Any) -> Path | None:
    if not value:
        return None
    p = Path(value)
    if p.is_file():
        return p
    local = run_dir / "results" / p.name  # folder moved since the run
    return local if local.is_file() else None


def load_test_results(run_dir: str | Path) -> TestResults:
    run_dir = Path(run_dir)
    summary_path = run_dir / "results" / "summary.json"
    if not summary_path.is_file():
        raise ValueError(f"{run_dir} is not a BS EN 22041 run folder (no results/summary.json).")
    s = json.loads(summary_path.read_text(encoding="utf-8"))
    if s.get("analysis_type") not in (None, "bsen22041"):
        raise ValueError(f"{run_dir} is a {s['analysis_type']} run, not BS EN 22041.")
    product = s.get("product") or {}
    start = None
    if s.get("test_start"):
        try:
            start = dt.datetime.fromisoformat(str(s["test_start"]))
        except ValueError:
            start = None
    per_probe = ((s.get("temp_summary") or {}).get("test_last_24h") or {}).get("per_probe") or {}
    warnings: list[str] = []
    for group in (s.get("warnings") or {}).values():
        warnings += [str(w) for w in group or []]
    plots = {k: _plot(run_dir, v) for k, v in (s.get("plots") or {}).items()}
    cabinet_class = product.get("cabinet_class")
    if not cabinet_class:  # run analysed without a product: classify from the pack mean
        means = [_f(v.get("mean")) for v in per_probe.values() if isinstance(v, dict)]
        means = [m for m in means if m is not None]
        cabinet_class = classify_cabinet_by_food_mean(sum(means) / len(means)) if means else None
    return TestResults(
        run_dir=run_dir,
        climate_class=s.get("climate_class"),
        food_class=s.get("food_class"),
        cabinet_class=cabinet_class,
        test_start=start,
        per_probe={str(k): v for k, v in per_probe.items()},
        ambient_temp_c=_f((s.get("ambient_means") or {}).get("temp_c")),
        gradient=s.get("ambient_gradient") or {},
        power=s.get("power_results") or {},
        product=product,
        plots=plots,
        calibration=s.get("probe_calibration"),
        warnings=warnings,
    )


def order_tests(tests: list[TestResults]) -> list[TestResults]:
    """Template order: climate class, then freezer (L) before chiller (M)."""

    def key(t: TestResults) -> tuple:
        return (
            t.climate_class or "ZZ",
            0 if t.cabinet_class == "freezer" else 1,
            t.food_class or "",
            t.test_start.timestamp() if t.test_start else 0.0,
        )

    return sorted(tests, key=key)

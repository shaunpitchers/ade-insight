from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)


def _num(v: Any, fmt: str, unit: str = "") -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(f):
        return "—"
    return f"{f:{fmt}}{unit}"


class Tile(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("tile")
        self.title = QLabel()
        self.title.setObjectName("tileTitle")
        self.value = QLabel()
        self.value.setObjectName("tileValue")
        self.note = QLabel()
        self.note.setObjectName("tileNote")
        self.note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        layout.addWidget(self.note)

    def set(self, title: str, value: str, note: str = "", tone: str = "") -> None:
        self.title.setText(title)
        self.value.setText(value)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)


def summary_tiles(summary: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """(title, value, note, tone) for the key figures of a run summary."""
    kind = summary.get("analysis_type") or "bsen22041"
    if kind == "temperature":
        o = summary.get("overall") or {}
        probes = (summary.get("columns") or {}).get("selected_probes") or []
        return [
            ("Mean", _num(o.get("mean"), ".2f", " °C"), f"{len(probes)} probe(s)", ""),
            ("Minimum", _num(o.get("min"), ".2f", " °C"), "", ""),
            ("Maximum", _num(o.get("max"), ".2f", " °C"), "", ""),
        ]
    pr = summary.get("power_results") or {}
    tiles = [
        ("Energy", _num(pr.get("kwh_per_day"), ".3f", " kWh/day"), "", ""),
        (
            "Runtime",
            _num(pr.get("runtime_percent"), ".1f", " %"),
            (
                f"ON {_num(pr.get('mean_power_on_w'), '.0f', ' W')}, "
                f"PF {_num(pr.get('mean_power_factor_on'), '.2f')}"
            ),
            "",
        ),
    ]
    if kind == "electrical":
        return tiles
    product = summary.get("product") or {}
    if product.get("label"):
        tiles.insert(
            0,
            (
                "Energy label",
                str(product["label"]),
                (
                    f"EEI {_num(product.get('EEI_percent'), '.1f', ' %')}, "
                    f"AEC {_num(product.get('AEC'), '.0f', ' kWh/yr')}"
                ),
                "good",
            ),
        )
    designation = summary.get("test_designation") or "—"
    climate = summary.get("climate_class")
    tiles.append(
        (
            "Classification",
            str(designation),
            f"food {summary.get('food_class') or '—'}, climate {climate or 'not met'}",
            "" if climate else "warn",
        )
    )
    return tiles


def summary_warnings(summary: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for w in (summary.get("probe_calibration") or {}).get("warnings") or []:
        out.append(f"Probe calibration: {w}")
    warns = summary.get("warnings")
    if isinstance(warns, dict):
        for group, items in warns.items():
            label = {"temp_parse": "Temperature file", "qc": "Coverage", "classification": ""}
            prefix = label.get(group, group)
            out += [f"{prefix}: {w}" if prefix else str(w) for w in items or []]
    elif isinstance(warns, list):
        out += [str(w) for w in warns]
    return out


class SummaryCards(QWidget):
    """Key figures as tiles plus the run's warnings, above the full text summary."""

    def __init__(self) -> None:
        super().__init__()
        self.tiles = [Tile() for _ in range(4)]
        grid = QGridLayout()
        grid.setSpacing(8)
        for i, t in enumerate(self.tiles):
            grid.addWidget(t, 0, i)
        self.warnings_title = QLabel()
        self.warnings_title.setObjectName("sectionTitle")
        self.warnings = QListWidget()
        self.warnings.setObjectName("warningList")
        self.warnings.setWordWrap(True)
        self.warnings.setMaximumHeight(150)
        self.empty = QLabel("Choose the test files and press Run. Results appear here.")
        self.empty.setObjectName("emptyHint")
        self.empty.setAlignment(Qt.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.empty)
        layout.addLayout(grid)
        layout.addWidget(self.warnings_title)
        layout.addWidget(self.warnings)
        self.clear()

    def clear(self) -> None:
        self.empty.show()
        for t in self.tiles:
            t.hide()
        self.warnings_title.hide()
        self.warnings.hide()

    def show_summary(self, summary: dict[str, Any]) -> int:
        """Fill from a run summary; returns the number of warnings."""
        self.empty.hide()
        tiles = summary_tiles(summary)
        for t, spec in zip(self.tiles, tiles, strict=False):
            t.set(*spec)
            t.show()
        for t in self.tiles[len(tiles) :]:
            t.hide()
        warnings = summary_warnings(summary)
        self.warnings.clear()
        for w in warnings:
            QListWidgetItem(f"⚠  {w}", self.warnings)
        self.warnings_title.setText(f"Warnings ({len(warnings)})" if warnings else "No warnings")
        self.warnings_title.show()
        self.warnings.setVisible(bool(warnings))
        return len(warnings)

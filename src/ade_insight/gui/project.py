from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QSpinBox,
    QWidget,
)

PROJECT_SUFFIX = ".adeproj"
PROJECT_FORMAT = 1
_MAX_RECENT = 8


def widget_value(w: QWidget) -> Any:
    if isinstance(w, QLineEdit):
        return w.text()
    if isinstance(w, QComboBox):
        return w.currentText()
    if isinstance(w, QDoubleSpinBox | QSpinBox):
        return w.value()
    if isinstance(w, QAbstractButton) and w.isCheckable():
        return w.isChecked()
    raise TypeError(f"Unsupported widget for project state: {type(w).__name__}")


def set_widget_value(w: QWidget, value: Any) -> bool:
    """Set a widget from a saved value. Returns False if the value does not fit the widget
    (e.g. a combo item that no longer exists)."""
    if value is None:
        return True
    if isinstance(w, QLineEdit):
        w.setText(str(value))
    elif isinstance(w, QComboBox):
        i = w.findText(str(value))
        if i >= 0:
            w.setCurrentIndex(i)
        elif w.isEditable():
            w.setCurrentText(str(value))
        else:
            return False
    elif isinstance(w, QDoubleSpinBox):
        w.setValue(float(value))
    elif isinstance(w, QSpinBox | QAbstractSpinBox):
        w.setValue(int(value))
    elif isinstance(w, QAbstractButton):
        w.setChecked(bool(value))
    return True


def capture(widgets: dict[str, QWidget]) -> dict[str, Any]:
    return {key: widget_value(w) for key, w in widgets.items()}


def restore(widgets: dict[str, QWidget], values: dict[str, Any]) -> list[str]:
    """Apply saved values; returns the keys that could not be applied."""
    skipped = []
    for key, value in values.items():
        w = widgets.get(key)
        if w is None or not set_widget_value(w, value):
            skipped.append(key)
    return skipped


def write_project(path: str | Path, state: dict[str, Any]) -> Path:
    path = Path(path)
    if path.suffix.lower() != PROJECT_SUFFIX:
        path = path.with_suffix(PROJECT_SUFFIX)
    from ade_insight import __version__

    payload = {
        "ade_insight_project": PROJECT_FORMAT,
        "app_version": __version__,
        "saved": dt.datetime.now().isoformat(timespec="seconds"),
        **state,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def read_project(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "ade_insight_project" not in data:
        raise ValueError(f"{path} is not an ADE Insight project file.")
    if int(data["ade_insight_project"]) > PROJECT_FORMAT:
        raise ValueError(f"{path} was saved by a newer ADE Insight; please update.")
    return data


def _settings() -> QSettings:
    return QSettings(QSettings.IniFormat, QSettings.UserScope, "Adande", "ADE Insight")


def recent_projects() -> list[str]:
    value = _settings().value("recent_projects", [])
    items = [value] if isinstance(value, str) else list(value or [])
    return [p for p in items if Path(p).is_file()]


def add_recent_project(path: str | Path) -> None:
    p = str(Path(path).resolve())
    items = [x for x in recent_projects() if x != p]
    _settings().setValue("recent_projects", [p, *items][:_MAX_RECENT])


def last_dir() -> str:
    return str(_settings().value("last_dir", "") or "")


def remember_dir(path: str | Path) -> None:
    p = Path(path)
    _settings().setValue("last_dir", str(p if p.is_dir() else p.parent))


def remembered(key: str) -> str:
    """A value kept between sessions on this machine (e.g. report 'prepared by')."""
    return str(_settings().value(f"remember/{key}", "") or "")


def remember(key: str, value: str) -> None:
    if value.strip():
        _settings().setValue(f"remember/{key}", value.strip())

# Changelog

All notable changes to **ADE Insight** will be documented in this file.

The format follows:

* **Keep a Changelog**
* **Semantic Versioning**

https://semver.org/

---

## [Unreleased]

### Added

*

### Changed

*

### Fixed

*

---

## [0.3.0] - 2026-12-11

### Added

* Standalone temperature and electrical analysis layer with `adeinsight temperature analyse`
  and `adeinsight electrical analyse` CLI commands
* Multi-mode GUI workflow (BS EN 22041, temperature-only, electrical-only)
* Refrigeration diagnostics core with injectable `ThermoProvider` (REFPROP optional)
* Diagnostic schematic annotation (SVG) and `adeinsight diagnostics` CLI group
* Windows installer and executable icon configuration
* Test suite for the BS EN 22041 pipeline: parsers, alignment, energy, product classification
  and golden-value regression runs on recorded L1/M1 datasets (`-m "not slow"` to skip)
* Documentation for multi-function workflows, release workflow and contributing guide

### Changed

* Build system, PyInstaller spec and installer scripts made robust to relative paths and venv installs
* Codebase passes `ruff check` and `ruff format`; Typer CLI modules exempt from B008

### Fixed

* GUI resource paths when installed into a virtual environment
* Broad `except Exception` handlers narrowed to the expected error types so unexpected
  failures in the BS EN 22041 runner and parsers are no longer silently swallowed

---

## [0.2.0] - Initial Development

### Added

* Initial project structure
* CLI interface using Typer
* GUI application using PySide6
* Data processing for BS EN 22041 test results
* Plot generation using Matplotlib
* PyInstaller packaging
* WiX MSI installer
* Git-based release workflow

---

# Change Categories

Use the following sections when documenting changes.

### Added

New features.

### Changed

Changes in existing functionality.

### Deprecated

Features that will be removed in future versions.

### Removed

Features removed in this release.

### Fixed

Bug fixes.

### Security

Security improvements or fixes.

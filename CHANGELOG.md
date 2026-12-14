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

## [0.4.1] - 2026-12-14

### Added

* `build.cmd`: one-step Windows build (app folder, zip, MSI and setup EXE with `.sha256`
  checksums in `artifacts\`), with prerequisite checks and clear errors
* Console `adeinsight.exe` (CLI) installed alongside the GUI and added to the system PATH

### Changed

* Installer version taken from `pyproject.toml` (was fixed at 0.2.0); release files named
  `ADE-Insight_vX.Y.Z_*` as in the release workflow
* PyInstaller bundles only the Qt and matplotlib parts the app uses (smaller, faster build)
* Build uses its own venv with the `gui` extra only (no dev tools such as CoolProp)
* `pywin32` added to the `gui` extra on Windows so PDF export through Word works

### Fixed

* MSI build: invalid shortcut icon attribute, 64-bit components (ICE80) and a separate
  `cab1.cab` the MSI depended on
* Build scripts ran PyInstaller twice, ignored failed steps and only worked from the repo root
* PDF export no longer flashes console windows in the installed app
* Build never uses a conda/Anaconda Python (the exe failed with "DLL load failed while
  importing _ctypes"); MSI ICE38/43/57 errors on the Start Menu shortcut
* Reinstalling a build of the same version replaces the installed copy instead of installing
  beside it (left stale files behind)

---

## [0.4.0] - 2026-12-11

### Added

* ISO 22041 product test report (Word, and PDF via Word or LibreOffice) built from BS EN runs:
  standard test points (CC4/CC5 freezer and fridge, 2 or 4 per report, pending points as
  placeholders), template defaults for cabinet settings and test room, loaded-cabinet photo step,
  current Adande logo, remembered prepared/checked-by names, revision bump and a guided checklist
* Batch BS EN 22041 analysis of a folder of logs (`adeinsight bsen22041 batch`, GUI batch mode):
  temperature and power logs paired by overlapping time, summary CSV, and a report started with
  each run in its test point
* Climate classes CC0, CC3, CC4, CC5 and CC7 with room ±1 °C and RH ±3 % tolerance; food classes
  M0, M1 and M2 (minimum above −1 °C), all with probe tolerance
* VCS, VCR and VLS product dimensions
* Refrigeration system diagnostics (levels 1 and 2) in the CLI and GUI: built-in refrigerant
  saturation tables, condenser split and other metrics, high discharge temperature flag, airflow
  and air-side duty, pressure log time sync and freezer preset, redesigned schematic
* Electric and natural defrost detection; defrost heater excluded from BS EN runtime and ON/OFF
  figures (still counted in kWh)
* Per-probe calibration and manual offsets, annual chamber calibration workbook and probe IDs
* GUI: background analysis with a progress bar, workflow layout with summary cards, and
  project files

### Changed

* BS EN coverage QC checks power only over the last 24 h (the energy window) and allows logs to
  stop up to 5 minutes short of a window boundary
* `ade_insight.__version__` now matches the package version (was still 0.2.0)

### Fixed

* Windows aligned when the test start is off the resample grid
* Freezer target check applied per pack
* Isolated supply dips ignored; freezer pressure-ratio limit 14:1
* GUI arrows rendering as rectangles and an oversized window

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

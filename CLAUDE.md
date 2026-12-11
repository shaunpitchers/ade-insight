# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

ADE Insight is a proprietary (Adande) refrigeration test-and-diagnostic analysis tool: a Python
Typer CLI + PySide6 GUI that ingests temperature/RH CSV and power-analyser TXT logs and produces
BS EN 22041 datasets, statistics, and report-ready plots.

## Commands

- Install for development: `pip install -e ".[dev,gui]"`
- Lint: `ruff check .` — Format: `ruff format .` (line-length 100, configured in `pyproject.toml`)
- Test: `pytest` — single test: `pytest -k <name>`
- CLI: `adeinsight <group> <command>` (groups: `bsen22041`, `temperature`, `electrical`, `diagnostics`)
- GUI: `adeinsight-gui`
- Windows release binaries: `scripts/build_windows.ps1` (PowerShell; PyInstaller + WiX MSI)

## Layout & architecture

- **src-layout**: all code lives under `src/ade_insight/`. Tests resolve it via `pythonpath = ["src"]`
  in `pyproject.toml`, so `pytest` works without a `PYTHONPATH`, but running modules directly needs
  the editable install.
- **CLI**: Typer app in `cli/app.py` composes one sub-app per group (`cli/<group>.py`) via
  `add_typer`. Add new commands to the matching group module.
- **REFPROP is optional and injected, never imported directly.** Thermodynamic lookups go through the
  `ThermoProvider` protocol in `diagnostics/thermo.py`. `RefpropThermoProvider` requires the
  `ctREFPROP` package plus the `RPPREFIX` or `REFPROP_PATH` env var and is absent on most machines.
  Core/diagnostics logic depends on the protocol and takes a provider argument; tests pass a fake
  (`FakeThermoProvider`). Do not import REFPROP in analysis code.
- **Outputs** are timestamped and gitignored: CLI → `out/inspect/<timestamp>/`, GUI → `out/gui/<timestamp>/`.
- Modules start with `from __future__ import annotations`.

## Conventions

- Branch from `main` using `feat/`, `fix/`, `chore/`, `docs/`, `test/`, or `build/` prefixes.
- Commits: `type: short description` (e.g. `feat: add energy summary table`); release commits are
  `Release vX.Y.Z`. See `docs/release-workflow.md` for the tagged-release process.

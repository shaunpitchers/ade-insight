---
name: checks
description: Run the ADE Insight quality gate — ruff lint then pytest. Use before committing or opening a PR, or when asked to verify changes pass lint and tests.
---

Run the repository's fast quality gate and report results.

1. Lint: `ruff check .`
2. Format check (non-mutating): `ruff format --check .`
3. Tests: `pytest`

Notes:
- Run all three even if an earlier step fails, then summarise every failure together.
- Refrigeration diagnostics tests use a fake `ThermoProvider`; they must pass without REFPROP
  installed. If a test errors trying to load REFPROP, that's a bug in the code under test, not a
  missing-dependency excuse.
- If `ruff format --check` reports files, offer to run `ruff format .` (this is also done
  automatically on edit by the format hook).

This is additive to the bundled `/verify`, which runs the actual app; use `/checks` for the
lint+test gate specifically.

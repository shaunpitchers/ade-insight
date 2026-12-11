---
name: release
description: Prepare a tagged ADE Insight release following docs/release-workflow.md (version bump, changelog, commit, tag). User-triggered only.
disable-model-invocation: true
---

Prepare release **$ARGUMENTS** (a semver like `0.3.0`). Follow `docs/release-workflow.md`. Adande
uses proprietary internal releases — Windows binaries (PyInstaller EXE + WiX MSI) are built
separately on Windows via `scripts/build_windows.ps1`; this skill covers the git/version steps only.

Before doing anything, confirm the target version with the user if `$ARGUMENTS` is empty or ambiguous.

Steps:
1. Verify the working tree is clean (`git status`) and you're on `main` and up to date. Stop and ask
   if it isn't.
2. Run the quality gate (`/checks` — `ruff check .` and `pytest`). Do not proceed on failures.
3. Bump `version = "X.Y.Z"` in `pyproject.toml`. Also update the version badge in `README.md`.
4. Add a `## [X.Y.Z] - <today>` section to `CHANGELOG.md` summarising changes since the last tag
   (`git log <last-tag>..HEAD --oneline`), grouped Added / Fixed / Changed.
5. Show the user the diff and the proposed changelog. **Get explicit approval before committing.**
6. Commit: `git add pyproject.toml README.md CHANGELOG.md && git commit -m "Release vX.Y.Z"`.
7. Tag and push only after approval: `git tag vX.Y.Z && git push && git push origin vX.Y.Z`.
8. Remind the user to build Windows artifacts from the tag (`git checkout vX.Y.Z`,
   `scripts/build_windows.ps1`) and publish internally with `.sha256` checksums.

Never tag or push without the user's confirmation.

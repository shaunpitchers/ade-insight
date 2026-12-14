# Installation (ADE Insight)

This guide covers: - Using ADE Insight on **Linux** (pip + venv) -
Installing ADE Insight on **Windows** (recommended: MSI/Setup EXE) -
Building Windows binaries (developer workflow)

------------------------------------------------------------------------

## Linux (pip + venv) --- Recommended for Linux users

### Prerequisites

-   Python 3.10+
-   `python3 -m venv` available

### Install using the provided script

From the repo root:

``` bash
chmod +x scripts/install_linux.sh
./scripts/install_linux.sh
```

This will: - create a venv under `~/.local/ade-insight/venv` - install
ADE Insight - create launchers in `~/.local/bin`: - `adeinsight` -
`adeinsight-gui`

If `~/.local/bin` is not on your PATH, add this to your shell profile:

``` bash
export PATH="$HOME/.local/bin:$PATH"
```

### Verify

``` bash
adeinsight --help
```

------------------------------------------------------------------------

## Windows (end users) --- Recommended install method

### Install from released artifacts

Run `ADE-Insight_vX.Y.Z_setup.exe` (installs the Microsoft VC++ runtime if needed, then ADE
Insight), or `ADE-Insight_vX.Y.Z_setup.msi` on machines that already have the runtime.

The installer adds:

-   **ADE Insight** to the Start Menu (the GUI, `ade-insight.exe`)
-   the CLI, `adeinsight.exe`, on the system PATH --- open a **new** terminal and run
    `adeinsight --help`

No install rights? Unzip `ADE-Insight_vX.Y.Z_windows_x64.zip` anywhere and run
`ade-insight\ade-insight.exe`.

### Verify

``` powershell
adeinsight version
```

------------------------------------------------------------------------

## Windows (developers) --- Build EXE/MSI locally

### Prerequisites (once)

1.  **Python 3.10+** from <https://www.python.org/downloads/> --- tick *Add python.exe to
    PATH*.
2.  **WiX Toolset v3.14** (`wix314.exe`) from
    <https://github.com/wixtoolset/wix3/releases> --- only for the MSI/setup EXE. It needs
    **.NET Framework 3.5** (*Windows Features* → *.NET Framework 3.5*).

### Build

Double-click **`build.cmd`** in the repo root (or run it from a prompt). It:

1.  checks Python and WiX,
2.  creates/updates a build venv (`.venv-build`) with ADE Insight and PyInstaller,
3.  builds `dist\ade-insight\` --- `ade-insight.exe` (GUI) and `adeinsight.exe` (CLI) --- and
    checks the CLI reports the right version,
4.  builds the MSI and setup EXE (version from `pyproject.toml`),
5.  puts the release files, each with a `.sha256`, in `artifacts\`:

```
ADE-Insight_vX.Y.Z_setup.exe
ADE-Insight_vX.Y.Z_setup.msi
ADE-Insight_vX.Y.Z_windows_x64.zip
```

For a release, build from the tag (`git checkout vX.Y.Z`); the script warns if you aren't on it.

Options (from a prompt):

| Command                  | Does                                                      |
| ------------------------ | --------------------------------------------------------- |
| `build.cmd -SkipMsi`     | app folder + zip only (no WiX needed)                     |
| `build.cmd -Fresh`       | recreate the build venv first (after a Python upgrade)    |
| `build.cmd -NoValidate`  | skip MSI ICE validation (if it fails on a locked-down PC) |

The steps can also be run on their own: `scripts\build_exe.ps1` (app folder) and
`build\installer\wix3\build_msi.ps1` (installers from an existing app folder).

------------------------------------------------------------------------

## Notes

### Where outputs go

-   PyInstaller output: `dist\ade-insight\`
-   Installer build files: `dist-installer\`
-   Release files: `artifacts\`

### Integrity checks (SHA256)

Artifacts produced by the Windows build script include `.sha256` files.

To verify on Windows:

``` powershell
Get-FileHash .\path\to\file -Algorithm SHA256
```

Compare the hash with the published `.sha256` file.

------------------------------------------------------------------------

## Uninstall

### Linux

Remove the install directory and launchers:

``` bash
rm -rf ~/.local/ade-insight
rm -f ~/.local/bin/adeinsight ~/.local/bin/adeinsight-gui
```

### Windows

Uninstall via **Add or Remove Programs**.

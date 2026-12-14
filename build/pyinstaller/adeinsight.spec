# PyInstaller spec: one folder, dist/ade-insight/, holding
#   ade-insight.exe  GUI (windowed)
#   adeinsight.exe   CLI (console)
# sharing one _internal/ folder. Build with scripts\build_windows.ps1 (or build.cmd).
import os
import sys

from PyInstaller.utils.hooks import collect_data_files

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
SRC = os.path.join(ROOT, "src")
PKG = os.path.join(SRC, "ade_insight")
ICON = os.path.join(PKG, "gui", "assets", "adande_logo.ico")

# Package data the code finds next to its modules (Path(__file__).parent / ...).
datas = [
    (os.path.join(PKG, "gui", "style.qss"), "ade_insight/gui"),
    (os.path.join(PKG, "gui", "assets"), "ade_insight/gui/assets"),
    (os.path.join(PKG, "diagnostics", "data"), "ade_insight/diagnostics/data"),
    (os.path.join(PKG, "report", "templates"), "ade_insight/report/templates"),
    # run by LibreOffice's own Python for PDF export, so it must exist as a .py file
    (os.path.join(PKG, "report", "_lo_export.py"), "ade_insight/report"),
    *collect_data_files("docx"),  # python-docx default document parts
]

# Word PDF export (pywin32) is imported lazily, so name it.
win_imports = ["win32com.client", "pythoncom", "pywintypes"] if sys.platform == "win32" else []

# python-docx finds its templates as docx/parts/../templates: keep its modules as real files so
# docx/parts/ exists (POSIX won't resolve ".." through a missing folder).
module_collection_mode = {"docx": "py"}

# Never used at runtime; keeps the build small and the warnings readable.
common_excludes = ["tkinter", "_tkinter", "pytest", "IPython", "CoolProp", "ctREFPROP"]

gui = Analysis(
    [os.path.join(SPECPATH, "run_gui.py")],
    pathex=[SRC],
    module_collection_mode=module_collection_mode,
    datas=datas,
    hiddenimports=["matplotlib.backends.backend_qtagg", *win_imports],
    excludes=[*common_excludes, "PyQt5", "PyQt6", "PySide2"],
)
cli = Analysis(
    [os.path.join(SPECPATH, "run_cli.py")],
    pathex=[SRC],
    module_collection_mode=module_collection_mode,
    datas=datas,
    hiddenimports=win_imports,
    excludes=[*common_excludes, "PySide6", "PyQt5", "PyQt6", "PySide2"],
)

gui_exe = EXE(
    PYZ(gui.pure),
    gui.scripts,
    [],
    exclude_binaries=True,
    name="ade-insight",
    console=False,
    icon=ICON,
)
cli_exe = EXE(
    PYZ(cli.pure),
    cli.scripts,
    [],
    exclude_binaries=True,
    name="adeinsight",
    console=True,
    icon=ICON,
)

coll = COLLECT(
    gui_exe,
    gui.binaries,
    gui.datas,
    cli_exe,
    cli.binaries,
    cli.datas,
    name="ade-insight",
)

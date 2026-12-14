from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# A windowed (PyInstaller) app would otherwise flash a console for each console subprocess.
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


class PdfUnavailable(RuntimeError):
    """No converter (Microsoft Word on Windows, or LibreOffice) is available."""


def _soffice() -> str | None:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    if sys.platform.startswith("win"):
        for base in (Path("C:/Program Files"), Path("C:/Program Files (x86)")):
            exe = base / "LibreOffice" / "program" / "soffice.exe"
            if exe.is_file():
                return str(exe)
    return None


def _uno_python(soffice: str) -> str | None:
    """A Python that can import LibreOffice's `uno` (bundled on Windows/macOS, system on Linux)."""
    program = Path(soffice).resolve().parent
    for cand in (program / "python.exe", program / "python"):
        if cand.is_file():
            return str(cand)
    for name in ("python3", "python"):
        exe = shutil.which(name)
        if (
            exe
            and subprocess.run(
                [exe, "-c", "import uno"], capture_output=True, check=False, **_NO_WINDOW
            ).returncode
            == 0
        ):
            return exe
    return None


def _word_update_and_export(docx: Path, pdf: Path) -> bool:
    try:
        import win32com.client  # type: ignore[import-not-found]
    except ImportError:
        return False
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        doc = word.Documents.Open(str(docx.resolve()))
        try:
            for toc in doc.TablesOfContents:
                toc.Update()
            doc.Save()  # the .docx keeps the updated contents page too
            doc.SaveAs2(str(pdf.resolve()), FileFormat=17)  # wdFormatPDF
        finally:
            doc.Close(False)
    finally:
        word.Quit()
    return pdf.is_file()


def docx_to_pdf(
    docx: str | Path, pdf: str | Path | None = None, *, timeout_s: int = 240
) -> tuple[Path, list[str]]:
    """Convert with Word (Windows, via pywin32) or LibreOffice, updating the table of contents.
    Returns (pdf, notes). Raises PdfUnavailable when no converter is available."""
    docx = Path(docx)
    pdf = Path(pdf) if pdf else docx.with_suffix(".pdf")
    if sys.platform.startswith("win") and _word_update_and_export(docx, pdf):
        return pdf, []
    soffice = _soffice()
    if soffice is None:
        raise PdfUnavailable(
            "PDF needs Microsoft Word (with pywin32) or LibreOffice; the Word report was saved."
        )
    pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        # A private profile avoids clashing with a LibreOffice window the user has open.
        profile = Path(tmp, "profile").as_uri()
        py = _uno_python(soffice)
        if py is not None:
            script = Path(__file__).with_name("_lo_export.py")
            result = subprocess.run(
                [py, str(script), soffice, str(docx.resolve()), str(pdf.resolve()), profile],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
                **_NO_WINDOW,
            )
            if result.returncode == 0 and pdf.is_file():
                return pdf, []
        result = subprocess.run(
            [
                soffice,
                f"-env:UserInstallation={profile}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                tmp,
                str(docx),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            **_NO_WINDOW,
        )
        produced = Path(tmp, docx.with_suffix(".pdf").name)
        if result.returncode != 0 or not produced.is_file():
            raise PdfUnavailable(
                f"LibreOffice could not convert the report: {result.stderr.strip()}"
            )
        shutil.move(str(produced), pdf)
    return pdf, [
        (
            "The PDF's table of contents may be out of date (LibreOffice's Python bridge was not "
            "found); open the Word report and update the table, then export again."
        )
    ]

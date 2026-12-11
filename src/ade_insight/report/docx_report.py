"""ISO 22041 product test report, built on Adande's Word template.

The template's cover page, About/contact page, header/footer, styles and appendix are kept. The
body from "Introduction" up to the appendix is regenerated from the runs, using deep copies of
the template's own headings, paragraphs and tables so the formatting matches it exactly.
"""

from __future__ import annotations

import copy
import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.shared import Mm
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from ade_insight.core.products import PRODUCTS
from ade_insight.report.results import (
    CLIMATE_NOMINALS,
    TestResults,
    _f,
    load_test_results,
    order_tests,
)
from ade_insight.report.spec import (
    DEFAULT_SETTINGS,
    DEFAULT_TEST_NOTE,
    FILE_REF_RE,
    ROOM_DEFAULTS,
    ROOM_ROWS,
    SETTINGS_ROWS,
    ReportSpec,
    ReportTest,
    parse_point,
)

DEFAULT_TEMPLATE = Path(__file__).parent / "templates" / "iso22041_report.docx"
FIGURE_WIDTH = Mm(150)
# Bookmark on the loaded-cabinet photo's paragraph, so the technician's photo can be added after
# the report is generated (insert_loaded_photo).
PHOTO_BOOKMARK = "ADE_LOADED_CABINET_PHOTO"
PHOTO_CAPTION = "Photograph of the loaded cabinet."


@dataclass
class ReportBuild:
    path: Path
    missing: list[str] = field(default_factory=list)  # fields left blank for completion
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- formatting


def c_f(v: Any, nd: int = 2) -> str:
    x = _f(v)
    return "" if x is None else f"{x:.{nd}f} | {x * 1.8 + 32:.{nd}f}"


def mm_in(v: Any) -> str:
    x = _f(v)
    return "" if x is None else f"{x:g} | {x / 25.4:.2f}"


def num(v: Any, nd: int = 2) -> str:
    x = _f(v)
    return "" if x is None else f"{x:.{nd}f}"


# ---------------------------------------------------------------- docx helpers
def _wt(el: Any) -> str:
    return "".join(t.text or "" for t in el.iter(qn("w:t")))


_TEXT_TAGS = (qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr"))


def _is_field_run(r: Any) -> bool:
    """Runs holding field structure (begin/separate/end markers or codes) must be kept, or the
    field is left unterminated and Word/LibreOffice hide the rest of the document."""
    el = r._r if hasattr(r, "_r") else r
    return el.find(qn("w:fldChar")) is not None or el.find(qn("w:instrText")) is not None


def set_run_text(r: Any, text: str) -> None:
    """Set a run's visible text without touching field markers or formatting."""
    el = r._r
    for child in list(el):
        if child.tag in _TEXT_TAGS:
            el.remove(child)
    if text:
        t = el.makeelement(qn("w:t"), {})
        t.text = text
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        el.append(t)


def _clear_run(r: Any) -> None:
    if _is_field_run(r):
        return
    set_run_text(r, "")


def set_paragraph_text(p: Paragraph, text: str) -> None:
    """Replace a paragraph's text, keeping the formatting of its first text run."""
    runs = [r for r in p.runs if not _is_field_run(r)]
    if not runs:
        p.add_run(text)
        return
    target = next((r for r in runs if r.text.strip()), runs[0])
    for r in runs:
        if r is not target:
            _clear_run(r)
    set_run_text(target, text)


def set_cell(cell: Any, text: str) -> None:
    """Cell text; '\n' starts a new paragraph (cloned from the first, as in the template)."""
    paras = cell.paragraphs
    first = paras[0]
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    lines = text.split("\n")
    set_paragraph_text(first, lines[0])
    prev = first._p
    for line in lines[1:]:
        el = copy.deepcopy(first._p)
        prev.addnext(el)
        set_paragraph_text(Paragraph(el, first._parent), line)
        prev = el


def strip_fields(p_el: Any) -> None:
    """Remove fields (code and cached result) from a paragraph, e.g. SEQ caption numbers."""
    for simple in p_el.findall(qn("w:fldSimple")):
        p_el.remove(simple)
    depth = 0
    for r in list(p_el.findall(qn("w:r"))):
        fc = r.find(qn("w:fldChar"))
        kind = fc.get(qn("w:fldCharType")) if fc is not None else None
        if kind == "begin":
            depth += 1
        if depth:
            p_el.remove(r)
        if kind == "end":
            depth -= 1


def mark_toc_dirty(doc: DocxDocument) -> None:
    """Ask Word to rebuild the table of contents when the report is opened."""
    body = doc.element.body
    for instr in body.iter(qn("w:instrText")):
        if (instr.text or "").strip().startswith("TOC"):
            r = instr.getparent()
            prev = r.getprevious()
            while prev is not None:
                fc = prev.find(qn("w:fldChar"))
                if fc is not None and fc.get(qn("w:fldCharType")) == "begin":
                    fc.set(qn("w:dirty"), "true")
                    break
                prev = prev.getprevious()
            break


def set_labelled(p: Paragraph, label: str, value: str) -> bool:
    """'Label:  <tab> value' cover lines: replace the value, keep label runs, tabs and fields."""
    runs = p.runs
    acc = ""
    label_key = re.sub(r"\s+", "", label)
    end = None
    for i, r in enumerate(runs):
        acc += r.text
        if label_key in re.sub(r"\s+", "", acc):
            end = i
            break
    if end is None:
        return False
    head = runs[end].text
    cut = head.rfind(":")
    if cut >= 0 and head[cut + 1 :].strip():  # value in the label's own run
        set_run_text(runs[end], head[: cut + 1] + "  ")
    rest = runs[end + 1 :]
    value_run = next((r for r in rest if r.text.strip() and not _is_field_run(r)), None)
    if value_run is None:
        value_run = p.add_run()
        rest = [*rest, value_run]
    seen = False
    for r in rest:
        if r is value_run:
            set_run_text(r, value)
            seen = True
        elif seen or r.text.strip():
            _clear_run(r)
    return True


def replace_in_runs(paragraphs: list[Paragraph], old: str, new: str) -> None:
    if not old:
        return
    for p in paragraphs:
        for r in p.runs:
            if old in r.text and not _is_field_run(r):
                set_run_text(r, r.text.replace(old, new))


def ensure_rows(table: Table, n: int, proto_row: int = -1) -> None:
    """Make the table have exactly n rows, cloning `proto_row` to add."""
    rows = table._tbl.findall(qn("w:tr"))
    proto = rows[proto_row]
    while len(rows) < n:
        new = copy.deepcopy(proto)
        rows[-1].addnext(new)
        rows = table._tbl.findall(qn("w:tr"))
    for tr in rows[n:]:
        table._tbl.remove(tr)


def ensure_cols(table: Table, n: int) -> None:
    grid = table._tbl.tblGrid
    cols = grid.findall(qn("w:gridCol"))
    while len(cols) < n:
        cols[-1].addnext(copy.deepcopy(cols[-1]))
        cols = grid.findall(qn("w:gridCol"))
    for gc in cols[n:]:
        grid.remove(gc)
    for tr in table._tbl.findall(qn("w:tr")):
        tcs = tr.findall(qn("w:tc"))
        while len(tcs) < n:
            tcs[-1].addnext(copy.deepcopy(tcs[-1]))
            tcs = tr.findall(qn("w:tc"))
        for tc in tcs[n:]:
            tr.remove(tc)


_BORDER_SIDES = ("top", "left", "bottom", "right", "insideH", "insideV")


def _sub(parent: Any, tag: str) -> Any:
    el = parent.find(qn(tag))
    if el is None:
        el = parent.makeelement(qn(tag), {})
        parent.append(el)
    return el


def normalise_table(tbl: Any) -> None:
    """Full single-line grid kept on one page.

    The template's tables mix a horizontal-lines style with per-cell borders (some 'nil'), so
    header cells lose their left/top edge, and short tables split across pages. Here every edge
    is drawn by the table itself, rows don't split, rows stay with the next row (keeps the table
    together and with its caption), the header row repeats, and justified cell text is left
    aligned.
    """
    tbl_pr = tbl.find(qn("w:tblPr"))
    ind = tbl_pr.find(qn("w:tblInd"))
    if ind is not None and int(ind.get(qn("w:w"), "0") or 0) < 0:
        ind.set(qn("w:w"), "0")
    old = tbl_pr.find(qn("w:tblBorders"))
    if old is not None:
        tbl_pr.remove(old)
    borders = tbl_pr.makeelement(qn("w:tblBorders"), {})
    for side in _BORDER_SIDES:
        borders.append(
            borders.makeelement(
                qn(f"w:{side}"),
                {qn("w:val"): "single", qn("w:sz"): "4", qn("w:space"): "0", qn("w:color"): "auto"},
            )
        )
    # schema order: borders come after tblW/jc/tblCellSpacing/tblInd, before shd/layout/margins
    later = [qn(f"w:{t}") for t in ("shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption")]
    anchor = next((c for c in tbl_pr if c.tag in later), None)
    if anchor is not None:
        anchor.addprevious(borders)
    else:
        tbl_pr.append(borders)
    for tc_borders in list(tbl.iter(qn("w:tcBorders"))):
        tc_borders.getparent().remove(tc_borders)
    rows = tbl.findall(qn("w:tr"))
    for i, tr in enumerate(rows):
        tr_pr = tr.find(qn("w:trPr"))
        if tr_pr is None:
            tr_pr = tr.makeelement(qn("w:trPr"), {})
            tr.insert(0 if tr.find(qn("w:tblPrEx")) is None else 1, tr_pr)
        _sub(tr_pr, "w:cantSplit")
        if i == 0:
            _sub(tr_pr, "w:tblHeader")
        for p in tr.iter(qn("w:p")):
            ppr = p.find(qn("w:pPr"))
            if ppr is None:
                ppr = p.makeelement(qn("w:pPr"), {})
                p.insert(0, ppr)
            jc = ppr.find(qn("w:jc"))
            if jc is not None and jc.get(qn("w:val")) in ("both", "distribute"):
                jc.set(qn("w:val"), "left")
            if i < len(rows) - 1 and ppr.find(qn("w:keepNext")) is None:
                ppr.insert(
                    1 if ppr.find(qn("w:pStyle")) is not None else 0,
                    ppr.makeelement(qn("w:keepNext"), {}),
                )


def keep_with_next(p: Paragraph) -> None:
    p.paragraph_format.keep_with_next = True


# ---------------------------------------------------------------- template parts
class _Template:
    """Prototype elements captured from the template body before it is cleared."""

    def __init__(self, doc: DocxDocument) -> None:
        self.doc = doc
        body = doc.element.body
        children = list(body.iterchildren())

        def style_of(el: Any) -> str:
            ps = el.find(qn("w:pPr") + "/" + qn("w:pStyle"))
            return ps.get(qn("w:val")) if ps is not None else ""

        def para(pred: Callable[[Any], bool], what: str) -> Any:
            for el in children:
                if el.tag == qn("w:p") and pred(el):
                    return el
            raise ValueError(f"Report template: cannot find {what}.")

        def heading(level: int) -> Callable[[Any], bool]:
            return lambda el: style_of(el).replace(" ", "").lower() == f"heading{level}"

        self.intro_h1 = para(
            lambda el: heading(1)(el) and _wt(el).strip() == "Introduction", "Introduction"
        )
        self.appendix = para(
            lambda el: heading(1)(el) and _wt(el).strip().lower().startswith("appendix"),
            "the Appendix heading",
        )
        start = children.index(self.intro_h1)
        stop = children.index(self.appendix)
        self.body_range = children[start:stop]

        def in_body(pred: Callable[[Any], bool], what: str) -> Any:
            for el in self.body_range:
                if el.tag == qn("w:p") and pred(el):
                    return copy.deepcopy(el)
            raise ValueError(f"Report template: cannot find {what}.")

        self.h1 = copy.deepcopy(self.intro_h1)
        self.h2 = in_body(heading(2), "a Heading 2")
        self.h3 = in_body(heading(3), "a Heading 3")
        self.text = in_body(lambda el: _wt(el).startswith("Details of the sections"), "body text")
        self.intro = in_body(lambda el: _wt(el).startswith("This report outlines"), "intro")
        self.caption = in_body(
            lambda el: style_of(el).lower() == "caption" and _wt(el).startswith("Table"),
            "a table caption",
        )
        self.table_title = in_body(
            lambda el: style_of(el).lower() != "caption" and re.match(r"Table \d+\.", _wt(el)),
            "a table title",
        )
        self.figure = in_body(
            lambda el: el.find(".//" + qn("w:drawing")) is not None and not _wt(el).strip(),
            "a figure paragraph",
        )
        self.figure_caption = in_body(
            lambda el: _wt(el).startswith("Figure 1."), "a figure caption"
        )

        tables = [el for el in self.body_range if el.tag == qn("w:tbl")]

        def cells(tbl: Any) -> list[list[str]]:
            return [
                [_wt(tc).strip() for tc in tr.findall(qn("w:tc"))] for tr in tbl.findall(qn("w:tr"))
            ]

        def table(pred: Callable[[list[list[str]]], bool], what: str, prefer: str = "") -> Any:
            found = [t for t in tables if pred(cells(t))]
            if prefer:
                found.sort(key=lambda t: prefer not in " ".join(cells(t)[0]))
            if not found:
                raise ValueError(f"Report template: cannot find the {what} table.")
            return copy.deepcopy(found[0])

        def row1(prefix: str) -> Callable[[list[list[str]]], bool]:
            return lambda c: len(c) > 1 and c[1] and c[1][0].startswith(prefix)

        self.t_covered = table(lambda c: any("Climate Class" in x for x in c[0]), "tests covered")
        self.t_spec = table(
            lambda c: c[0] and c[0][0].startswith("Manufacturer"), "cabinet specification"
        )
        self.t_inside = table(row1("Operating Temperature"), "tests inside the test room")
        self.t_apparatus = table(lambda c: c[0] and c[0][0].startswith("Apparatus"), "apparatus")
        self.t_ambient = table(row1("Dry bulb temperature"), "ambient conditions")
        self.t_room = table(row1("Cabinet selection"), "preparation of test cabinet")
        self.t_settings = table(
            lambda c: c[0] and c[0][0].startswith("Setting"), "cabinet settings"
        )
        self.t_temp = table(row1("Maximum value of Warmest"), "temperature test")
        self.t_positions = table(row1("Position"), "per-position", prefer="Test Simulator")
        self.t_gradient = table(row1("TA Average"), "dry bulb gradient")
        self.t_energy = table(
            lambda c: c[0] and c[0][0].startswith("Daily Total Energy") and len(c) > 2, "energy"
        )
        self.t_outside = table(row1("Drawer depth"), "linear dimensions")


class _Writer:
    def __init__(self, tpl: _Template) -> None:
        self.tpl = tpl
        self.doc = tpl.doc
        self.anchor = tpl.appendix
        self.figure_no = 0
        self.table_no = 0

    def _emit(self, el: Any) -> Any:
        self.anchor.addprevious(el)
        return el

    def para(self, proto: Any, text: str) -> Paragraph:
        el = copy.deepcopy(proto)
        strip_fields(el)  # captions carry SEQ numbers; we write literal ones
        p = Paragraph(self._emit(el), self.doc._body)
        set_paragraph_text(p, text)
        return p

    def h1(self, text: str) -> None:
        self.para(self.tpl.h1, text)

    def h2(self, text: str) -> None:
        self.para(self.tpl.h2, text)

    def h3(self, text: str) -> None:
        self.para(self.tpl.h3, text)

    def text(self, text: str) -> None:
        self.para(self.tpl.text, text)

    def table(self, proto: Any) -> Table:
        el = copy.deepcopy(proto)
        normalise_table(el)
        return Table(self._emit(el), self.doc._body)

    def caption(self, proto: Any, text: str) -> Paragraph:
        """Table caption/title: stays on the page of the table below it."""
        p = self.para(proto, text)
        keep_with_next(p)
        return p

    def next_table(self) -> int:
        self.table_no += 1
        return self.table_no

    def figure(
        self,
        image: Path | str | None,
        caption: str,
        missing: list[str],
        bookmark: str | None = None,
    ) -> None:
        self.figure_no += 1
        el = copy.deepcopy(self.tpl.figure)
        for r in el.findall(qn("w:r")):
            el.remove(r)
        p = Paragraph(self._emit(el), self.doc._body)
        if bookmark:
            _bookmark(p, bookmark, 9000 + self.figure_no)
        if image and Path(image).is_file():
            p.add_run().add_picture(str(image), width=FIGURE_WIDTH)
        else:
            p.add_run(f"[Insert figure {self.figure_no}: {caption}]")
            missing.append(f"Figure {self.figure_no}: {caption}")
        cap_el = copy.deepcopy(self.tpl.figure_caption)
        strip_fields(cap_el)
        cap = Paragraph(self._emit(cap_el), self.doc._body)
        runs = cap.runs
        set_run_text(runs[0], f"Figure {self.figure_no}.")
        for r in runs[2:]:
            _clear_run(r)
        if len(runs) > 1:
            set_run_text(runs[1], f" {caption}")
        else:
            cap.add_run(f" {caption}")


# ---------------------------------------------------------------- report body
def _test_dates(tests: list[TestResults]) -> str:
    days = sorted({t.test_start.date() for t in tests if t.test_start})
    if not days:
        return ""
    if len(days) == 1:
        return f"{days[0]:%d/%m/%Y}"
    return f"{days[0]:%d/%m/%Y} – {days[-1]:%d/%m/%Y}"


def _cabinet_type(tests: list[TestResults]) -> str:  # planned tests count too
    kinds = {t.cabinet_class for t in tests}
    if {"freezer", "fridge"} <= kinds:
        return "Refrigerator and freezer –\ntested in both fridge & freezer mode"
    return "Freezer" if kinds == {"freezer"} else "Refrigerator"


def _fill_cover(
    doc: DocxDocument,
    spec: ReportSpec,
    tests: list[TestResults],
    done: list[TestResults],
    missing: list[str],
) -> None:
    paras = doc.paragraphs
    old_title = next((p.text.strip() for p in paras if p.text.strip()), "")
    old_ref = ""
    for p in paras:
        if p.text.strip().startswith("File reference number"):
            old_ref = p.text.split(":", 1)[-1].strip()
            break
    title = spec.title or f"{spec.product} ISO 22041:2019 Test Report"
    # The template's TITLE / AUTHOR / KEYWORDS fields (cover, header, footer) read these.
    props = doc.core_properties
    props.title = title
    props.keywords = spec.file_reference
    props.author = spec.prepared_by
    props.last_modified_by = "ADE Insight"
    revised = dt.datetime.now(dt.UTC)
    if spec.revision_date:
        try:
            revised = dt.datetime.strptime(spec.revision_date, "%d/%m/%Y").replace(tzinfo=dt.UTC)
        except ValueError:
            pass
    props.modified = revised  # "Date of latest revision" is a SAVEDATE field
    for p in paras:
        if p.text.strip() == old_title:
            set_paragraph_text(p, title)
            break
    today = dt.date.today().strftime("%d/%m/%Y")
    values = {
        "This document has been prepared for:": spec.prepared_for,
        "This document has been prepared by:": spec.prepared_by,
        "Checked as a final copy by:": spec.checked_by,
        "Date of test:": _test_dates(done),
        "Date of latest revision:": spec.revision_date or today,
        "File reference number:": spec.file_reference,
    }
    name_rpr = None  # "Checked by" takes the "Prepared by" name style (its own is a FILLIN prompt)
    for label, value in values.items():
        if not value:
            missing.append(f"Cover: {label.rstrip(':')}")
        for p in paras:
            if re.sub(r"\s+", "", p.text).startswith(re.sub(r"\s+", "", label)):
                use = name_rpr if label.startswith("Checked") else None
                got = align_cover_line(p, label, value, use)
                if label.endswith("prepared by:"):
                    name_rpr = got
                break
    for section in doc.sections:
        for part in (
            section.header,
            section.footer,
            section.first_page_header,
            section.first_page_footer,
        ):
            replace_in_runs(part.paragraphs, old_ref, spec.file_reference)
            replace_in_runs(part.paragraphs, old_title, title)

    # Change record
    for t in doc.tables:
        cells = [c.text.strip() for c in t.rows[0].cells]
        if cells[:1] == ["Date"] and "Change" in cells:
            normalise_table(t._tbl)
            if spec.change_record:
                ensure_rows(t, 1 + len(spec.change_record))
                for row, rec in zip(t.rows[1:], spec.change_record, strict=True):
                    tcs = row._tr.findall(qn("w:tc"))
                    texts = [rec.get("date", ""), rec.get("change", ""), rec.get("reason", "")]
                    for tc, text in zip(tcs, texts, strict=False):
                        set_cell(_Cell(tc, t), text)
            break


COVER_TAB_TWIPS = 4680  # 3.25 in, past the longest label: every value starts here


def align_cover_line(
    p: Paragraph, label: str, value: str, value_rpr: Any | None = None
) -> Any | None:
    """Rewrite a cover line as 'label <tab> value' on one tab stop.

    The template lines it with spaces, centre tabs and fields (AUTHOR, FILLIN, SAVEDATE,
    KEYWORDS), so values start in different places. The label and value keep the template's
    formatting; the value is written as text (the generator sets it).
    """
    text_runs = [r for r in p.runs if not _is_field_run(r) and r.text.strip()]
    if not text_runs:
        set_labelled(p, label, value)
        return None
    label_rpr = text_runs[0]._r.find(qn("w:rPr"))
    if value_rpr is None and len(text_runs) > 1:
        value_rpr = text_runs[-1]._r.find(qn("w:rPr"))
    value_rpr = copy.deepcopy(value_rpr) if value_rpr is not None else None
    for child in list(p._p):
        if child.tag != qn("w:pPr"):
            p._p.remove(child)
    ppr = p._p.get_or_add_pPr()
    for old in ppr.findall(qn("w:tabs")) + ppr.findall(qn("w:ind")):
        ppr.remove(old)
    tabs = ppr.makeelement(qn("w:tabs"), {})
    tabs.append(
        tabs.makeelement(qn("w:tab"), {qn("w:val"): "left", qn("w:pos"): str(COVER_TAB_TWIPS)})
    )
    ind = ppr.makeelement(
        qn("w:ind"), {qn("w:left"): str(COVER_TAB_TWIPS), qn("w:hanging"): str(COVER_TAB_TWIPS)}
    )
    # schema order inside pPr: ... tabs ... spacing, ind ...; place both before jc/rPr if present
    anchor = next((c for c in ppr if c.tag in (qn("w:spacing"), qn("w:jc"), qn("w:rPr"))), None)
    if anchor is not None:
        anchor.addprevious(tabs)
    else:
        ppr.append(tabs)
    spacing = ppr.find(qn("w:spacing"))
    (spacing.addnext if spacing is not None else tabs.addnext)(ind)
    for text, rpr in ((label, label_rpr), ("\t", label_rpr), (value, value_rpr)):
        run = p.add_run()
        if rpr is not None:
            run._r.insert(0, copy.deepcopy(rpr))
        if text == "\t":
            run._r.append(run._r.makeelement(qn("w:tab"), {}))
        else:
            set_run_text(run, text)
    return value_rpr


def _spec_table(w: _Writer, spec: ReportSpec, tests: list[TestResults], missing: list[str]) -> None:
    product = PRODUCTS.get(spec.product)
    cab = spec.cabinet
    dims = ""
    if product:
        mm = (product.width_mm, product.depth_mm, product.height_mm)
        dims = (
            " x ".join(f"{v:g}" for v in mm)
            + " mm / "
            + " x ".join(f"{v / 25.4:.2f}" for v in mm)
            + " in\n(W x D x H)"
        )
    values = {
        "Manufacturer": cab.manufacturer,
        "Model": cab.model,
        "Serial number": cab.serial_number,
        "Type": cab.type or _cabinet_type(tests),
        "Design": cab.design,
        "Voltage and Frequency": cab.voltage_frequency,
        "External dimensions": dims,
        "Number of drawers": str(product.drawers) if product and product.drawers else "",
        "Refrigerant fluid": cab.refrigerant,
        "Refrigerant Charge": f"{cab.refrigerant_charge_kg} kg"
        if cab.refrigerant_charge_kg
        else "",
    }
    t = w.table(w.tpl.t_spec)
    # The template carries two empty, borderless columns: drop them and give their width to the
    # value column so long values (type, dimensions) wrap inside the table.
    grid = t._tbl.tblGrid.findall(qn("w:gridCol"))
    total = sum(int(g.get(qn("w:w"), "0") or 0) for g in grid)
    ensure_cols(t, 2)
    first = int(t._tbl.tblGrid.findall(qn("w:gridCol"))[0].get(qn("w:w"), "0") or 0)
    if total > first:
        t._tbl.tblGrid.findall(qn("w:gridCol"))[1].set(qn("w:w"), str(total - first))
        for tr in t._tbl.findall(qn("w:tr")):
            tcs = tr.findall(qn("w:tc"))
            tc_w = tcs[1].find(qn("w:tcPr") + "/" + qn("w:tcW")) if len(tcs) > 1 else None
            if tc_w is not None:
                tc_w.set(qn("w:w"), str(total - first))
                tc_w.set(qn("w:type"), "dxa")
    for row in t.rows:
        key = row.cells[0].text.strip()
        if key in values:
            set_cell(row.cells[1], values[key])
            if not values[key]:
                missing.append(f"Cabinet specification: {key}")


def _covered_table(w: _Writer, tests: list[TestResults]) -> None:
    per_class = _covered_classes(tests)
    classes = list(per_class)
    n_rows = max((len(v) for v in per_class.values()), default=0)
    t = w.table(w.tpl.t_covered)
    ensure_cols(t, max(len(classes), 1))
    ensure_rows(t, 1 + n_rows)
    for j, c in enumerate(classes):
        set_cell(t.cell(0, j), f"Climate Class {c.removeprefix('CC')}")
        for i in range(n_rows):
            foods = per_class[c]
            set_cell(t.cell(1 + i, j), foods[i] if i < len(foods) else "")


def _covered_classes(tests: list[TestResults]) -> dict[str, list[str]]:
    classes = sorted({t.climate_class for t in tests if t.climate_class})
    return {c: [t.covered_label for t in tests if t.climate_class == c] for c in classes}


PENDING_TEXT = (
    "This test has not been completed yet. Its results will be added in a later revision of "
    "this report."
)


def _write_test(
    w: _Writer,
    spec: ReportSpec,
    entry: Any,
    res: TestResults,
    *,
    first_in_class: bool,
    first_overall: bool,
    missing: list[str],
    warnings: list[str],
) -> None:
    label = (
        f"{res.climate_class} {res.cabinet_class} (pending)"
        if res.pending
        else f"{res.climate_class} {res.food_class}"
    )
    w.h2(res.mode_title)
    w.h3("Test methods")
    w.text("Details of the sections within the standard to which the test complies.")
    w.h3("Tests inside the test room")
    t = w.table(w.tpl.t_inside)
    set_cell(t.cell(1, 2), res.operating_temperature)
    w.table(w.tpl.t_apparatus)

    nominal = CLIMATE_NOMINALS.get(res.climate_class or "")
    if first_in_class and nominal:
        w.h3("Ambient Conditions")
        w.text(f"Climate Class {res.climate_class.removeprefix('CC')}")
        t = w.table(w.tpl.t_ambient)
        set_cell(t.cell(1, 1), f"{nominal[0]:g} | {nominal[0] * 1.8 + 32:g}")
        set_cell(t.cell(2, 1), f"{nominal[1]:g}")

    if first_overall:  # one test room table per report (same room set-up for every test)
        room = spec.room or next((t.room for t in spec.tests if t.room), None) or ROOM_DEFAULTS
        w.h3("Preparation of test cabinet")
        t = w.table(w.tpl.t_room)
        by_label = {lbl: (key, kind) for key, lbl, _unit, kind in ROOM_ROWS}
        for row in t.rows:
            hit = by_label.get(row.cells[0].text.strip())
            if hit:
                key, kind = hit
                value = str(room.get(key, ""))
                set_cell(row.cells[2], mm_in(value) if kind == "mm" and value != "" else value)
                if value == "":
                    missing.append(f"Test room preparation: {row.cells[0].text.strip()}")

    w.h3("Cabinet settings for the tests")
    t = w.table(w.tpl.t_settings)
    mode = res.cabinet_class if res.cabinet_class in DEFAULT_SETTINGS else "fridge"
    settings, note = entry.settings_original, entry.test_settings_note
    if not settings:
        settings, note = DEFAULT_SETTINGS[mode], note or DEFAULT_TEST_NOTE[mode]
        warnings.append(f"{label}: cabinet settings not entered; the template values were used.")
    if note:
        set_cell(t.cell(0, 3), f"Test settings. {note}")
    else:
        set_cell(t.cell(0, 3), "Test settings.")
    by_label = {lbl: key for key, lbl, _unit in SETTINGS_ROWS}
    for row in t.rows[1:]:
        key = by_label.get(row.cells[0].text.strip())
        if key is None:
            continue
        original = str(settings.get(key, ""))
        test = str(entry.settings_test.get(key, "") or original)
        set_cell(row.cells[2], original)
        set_cell(row.cells[3], test)
        if not original:
            missing.append(f"{label}: cabinet setting — {row.cells[0].text.strip()}")

    if first_overall:
        w.h3("Cabinet loading")
        w.figure(
            spec.loading_figure,
            "Cabinet loading and positions of Test Simulators for the test.",
            missing,
        )
        w.figure(spec.loading_photo, PHOTO_CAPTION, missing, bookmark=PHOTO_BOOKMARK)

    if res.pending:
        w.h3("Test results")
        w.text(PENDING_TEXT)
        missing.append(f"{label}: test not run yet — add its run folder and regenerate.")
        return

    w.h3("Stable conditions")
    w.text(
        "As prescribed in section 7.4 of the test standard, the cabinet operated under stable "
        f"conditions prior to the initiation on the final tests (Figure {w.figure_no + 1})."
    )
    w.figure(
        res.plots.get("food_stable"),
        "Temperature of all Test Simulators during the stable period.",
        missing,
    )

    w.h3("Temperature test")
    w.text(
        "The table below summarises the test simulator temperatures during the 24h test with "
        "drawer opening schedule as per section 5.3.3.6.2.3."
    )
    ext = res.pack_extremes()
    t = w.table(w.tpl.t_temp)
    for i, key in enumerate(("warmest_max", "warmest_min", "coldest_min", "average"), start=1):
        set_cell(t.cell(i, 2), c_f(ext[key]))

    w.h3("Temperature curves of Test Simulators")
    w.figure(
        res.plots.get("food_last_mmm"),
        "Warmest, coldest and average temperature of the test simulators in the cabinet.",
        missing,
    )
    w.figure(
        res.plots.get("food_last"),
        "Temperature of all Test Simulators in the cabinet for the 2nd 24h of the drawer "
        "opening schedule.",
        missing,
    )

    w.h3("Average, minimum and maximum Test Simulators temperatures")
    w.caption(
        w.tpl.table_title,
        f"Table {w.next_table()}. Average, minimum and maximum Test Simulators temperatures "
        "in the cabinet.",
    )
    positions = res.positions()
    t = w.table(w.tpl.t_positions)
    ensure_rows(t, 1 + len(positions))
    for i, (name, stats) in enumerate(positions, start=1):
        set_cell(t.cell(i, 0), f"Position {name}" if name.isdigit() else name)
        set_cell(t.cell(i, 1), num(stats.get("mean")))
        set_cell(t.cell(i, 2), num(stats.get("min")))
        set_cell(t.cell(i, 3), num(stats.get("max")))

    w.h3("Ambient conditions")
    cond = f" ({nominal[0]:g}°C, {nominal[1]:g}% relative humidity)" if nominal else ""
    w.figure(res.plots.get("ambient"), f"Ambient conditions during the test{cond}.", missing)
    w.caption(
        w.tpl.caption, f"Table {w.next_table()}. Dry Bulb Vertical Gradient – section 5.3.2.3.3"
    )
    g = res.gradient
    t = w.table(w.tpl.t_gradient)
    set_cell(t.cell(1, 1), c_f(res.ambient_temp_c))
    set_cell(t.cell(2, 1), c_f(g.get("ceiling_mean_c")))
    set_cell(t.cell(3, 1), c_f(g.get("ground_mean_c")))
    dist = _f(g.get("distance_m"))
    set_cell(t.cell(4, 1), "" if dist is None else f"{dist * 1000:g}")
    set_cell(t.cell(5, 1), num(g.get("gradient_c_per_m")))

    w.h3("Total energy consumption")
    w.text("The total energy consumption of the cabinet was measured during the performance test.")
    pr, prod = res.power, res.product
    t = w.table(w.tpl.t_energy)
    rows = [
        num(pr.get("kwh_per_day"), 3),
        num(pr.get("runtime_percent")),
        num(prod.get("AEC"), 1),
        f"{_f(prod.get('net_volume_l')):g}" if _f(prod.get("net_volume_l")) else "",
        f"{_f(prod.get('M')):g}" if _f(prod.get("M")) else "",
        f"{_f(prod.get('N')):g}" if _f(prod.get("N")) else "",
        num(prod.get("SAEC")),
        num(prod.get("EEI_percent")),
        str(prod.get("label") or ""),
    ]
    full = res.climate_class == spec.energy_declaration_class and prod.get("label")
    ensure_rows(t, len(rows) if full else 2)
    for i, value in enumerate(rows[: len(t.rows)]):
        set_cell(t.cell(i, 1), value)


def _outside(w: _Writer, spec: ReportSpec, missing: list[str]) -> None:
    product = PRODUCTS.get(spec.product)
    w.h1("Tests outside the test room")
    w.h3("Linear dimensions, areas and volumes")
    t = w.table(w.tpl.t_outside)
    values = {}
    if product:
        values = {
            "Drawer depth": mm_in(product.internal_depth_mm),
            "Drawer width": mm_in(product.internal_width_mm),
            "Drawer height": mm_in(product.internal_height_mm),
            "Net volume": f"{product.net_volume_l:.1f}",
            "Depth": mm_in(product.depth_mm),
            "Width": mm_in(product.width_mm),
            "Height": mm_in(product.height_mm),
        }
    for row in t.rows[1:]:
        key = row.cells[0].text.strip()
        if key in values or key.startswith(("Drawer", "Net volume", "Depth", "Width", "Height")):
            value = values.get(key, "")
            set_cell(row.cells[2], value)
            if not value:
                missing.append(f"Product {spec.product or '?'}: {key}")


def _bookmark(p: Paragraph, name: str, bm_id: int) -> None:
    start = p._p.makeelement(qn("w:bookmarkStart"), {qn("w:id"): str(bm_id), qn("w:name"): name})
    end = p._p.makeelement(qn("w:bookmarkEnd"), {qn("w:id"): str(bm_id)})
    ppr = p._p.find(qn("w:pPr"))
    if ppr is not None:
        ppr.addnext(start)
    else:
        p._p.insert(0, start)
    p._p.append(end)


def insert_loaded_photo(docx: str | Path, image: str | Path, out: str | Path | None = None) -> Path:
    """Put the technician's photo of the loaded cabinet into a generated report, replacing the
    placeholder. Saves over the report unless `out` is given."""
    docx, image = Path(docx), Path(image)
    if not image.is_file():
        raise ValueError(f"Photo not found: {image}")
    doc = Document(str(docx))
    target = None
    for start in doc.element.body.iter(qn("w:bookmarkStart")):
        if start.get(qn("w:name")) == PHOTO_BOOKMARK:
            target = start.getparent()
            break
    if target is None or target.tag != qn("w:p"):
        raise ValueError(
            "This report has no loaded-cabinet photo placeholder (made by an older version, or "
            "the photo was already added)."
        )
    p = Paragraph(target, doc._body)
    for r in list(p._p.findall(qn("w:r"))):
        p._p.remove(r)
    end = p._p.find(qn("w:bookmarkEnd"))
    run = p.add_run()
    try:
        run.add_picture(str(image), width=FIGURE_WIDTH)
    except Exception as e:  # python-docx raises various image errors
        raise ValueError(f"Could not read the photo {image.name}: {e}") from e
    if end is not None:  # keep the bookmark around the picture so it can be replaced again
        p._p.remove(end)
        p._p.append(end)
    target_path = Path(out) if out else docx
    doc.save(str(target_path))
    return target_path


def _resolve_test(entry: ReportTest) -> TestResults:
    """Results for a test point: the run's, with the point/overrides applied, or a placeholder."""
    point = entry.point
    if entry.pending:
        if not point:
            raise ValueError("A test has neither a run folder nor a test point.")
        cc, mode = parse_point(point)
        return TestResults.placeholder(entry.climate_class or cc, mode)
    res = load_test_results(entry.run_dir)
    res.original_climate = res.climate_class
    if point:
        cc, mode = parse_point(point)
        res.climate_class = cc
        res.cabinet_class = res.cabinet_class or mode
    if entry.climate_class:
        res.climate_class = entry.climate_class
    if entry.food_class:
        res.food_class = entry.food_class
    return res


def build_report(
    spec: ReportSpec, out_path: str | Path, *, template: str | Path | None = None
) -> ReportBuild:
    if not spec.tests:
        raise ValueError("The report has no tests: add at least one BS EN 22041 run folder.")
    if spec.product and spec.product not in PRODUCTS:
        raise ValueError(f"Unknown product '{spec.product}' (known: {', '.join(PRODUCTS)}).")
    pairs = [(t, _resolve_test(t)) for t in spec.tests]
    ordered = order_tests([r for _, r in pairs])
    entries = {id(r): e for e, r in pairs}
    done = [r for r in ordered if not r.pending]
    missing: list[str] = []
    warnings: list[str] = []
    if spec.file_reference and not FILE_REF_RE.fullmatch(spec.file_reference):
        warnings.append(
            f"File reference '{spec.file_reference}' is not in the form ADE-7nnn-A "
            "(test reports are numbered in the 7000s, with a revision letter)."
        )
    for e, r in pairs:
        if r.pending:
            continue
        name = r.run_dir.name
        if not r.climate_class:
            warnings.append(
                f"Run {name}: climate class not met/unknown — section titled '?'. Put the run "
                "in a test point to say where it belongs."
            )
        elif r.original_climate != r.climate_class:
            warnings.append(
                f"Run {name}: the analysis found "
                f"{r.original_climate or 'no climate class (room conditions out of tolerance)'}; "
                f"it is reported under {r.climate_class} as chosen. Check this is intended."
            )
        run_product = (r.product or {}).get("name")
        if spec.product and run_product and run_product != spec.product:
            warnings.append(f"Run {name} was analysed as {run_product}, report is {spec.product}.")
        warnings += [f"Run {name}: {w}" for w in (r.calibration or {}).get("warnings") or []]
    seen: dict[str, str] = {}
    for r in ordered:
        key = r.point
        label = "pending" if r.pending else r.run_dir.name
        if key in seen:
            warnings.append(f"Test point {key} appears twice: {seen[key]} and {label}.")
        seen[key] = label
    if not done:
        warnings.append("No test runs yet: the report is an outline with every test pending.")

    doc = Document(str(template or DEFAULT_TEMPLATE))
    tpl = _Template(doc)
    mark_toc_dirty(doc)
    _fill_cover(doc, spec, ordered, done, missing)
    for el in tpl.body_range:
        el.getparent().remove(el)

    w = _Writer(tpl)
    w.h1("Introduction")
    intro = Paragraph(w._emit(copy.deepcopy(tpl.intro)), doc._body)
    description = spec.description or spec.product
    runs = intro.runs
    if len(runs) >= 3 and runs[0].text.startswith("This report"):
        set_run_text(runs[2], description)  # the template's product-description run
    else:
        set_paragraph_text(
            intro,
            f"This report outlines the temperature and energy performance of the {description} "
            "to the ISO 22041:2019 test standard.",
        )
    if not spec.description:
        missing.append("Introduction: product description")
    w.caption(tpl.caption, f"Table {w.next_table()}. Tests covered.")
    _covered_table(w, ordered)

    w.h1("Summary")
    w.h2("Cabinet Specification")
    _spec_table(w, spec, ordered, missing)

    classes: list[str | None] = []
    for r in ordered:
        if r.climate_class not in classes:
            classes.append(r.climate_class)
    first_overall = True
    for cc in classes:
        in_class = [r for r in ordered if r.climate_class == cc]
        w.h1(f"Climate Class {cc.removeprefix('CC') if cc else '?'} Test Results")
        for i, r in enumerate(in_class):
            _write_test(
                w,
                spec,
                entries[id(r)],
                r,
                first_in_class=i == 0,
                first_overall=first_overall,
                missing=missing,
                warnings=warnings,
            )
            first_overall = False
    _outside(w, spec, missing)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return ReportBuild(out_path, missing, warnings)

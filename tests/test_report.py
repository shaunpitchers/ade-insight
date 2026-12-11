from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pytest

docx = pytest.importorskip("docx")

from ade_insight.report.docx_report import PENDING_TEXT, build_report
from ade_insight.report.results import load_test_results
from ade_insight.report.spec import (
    STANDARD_POINTS,
    CabinetDetails,
    ReportSpec,
    ReportTest,
    load_report_spec,
    save_report_spec,
)

DATA = Path(__file__).parent / "data"
SETTINGS = {
    "set_point_c": "-20",
    "defrost_type": "Automatic",
    "defrost_interval_h": "5",
    "defrost_max_min": "25",
    "defrost_termination_c": "12",
    "hysteresis_c": "2",
}


def _png(path: Path) -> str:
    fig, ax = plt.subplots(figsize=(2, 1))
    ax.plot([0, 1], [0, 1])
    fig.savefig(path)
    plt.close(fig)
    return str(path)


def fake_run(root: Path, name: str, *, climate: str, food: str, freezer: bool) -> Path:
    run = root / name
    res = run / "results"
    res.mkdir(parents=True)
    base = -20.0 if freezer else 3.0
    per_probe = {
        str(i): {"min": base - 1 + i * 0.1, "mean": base + i * 0.1, "max": base + 1 + i * 0.1}
        for i in range(1, 9)
    }
    plots = {
        k: _png(res / f"{k}.png") for k in ("food_stable", "food_last", "food_last_mmm", "ambient")
    }
    summary = {
        "test_start": "2026-06-07T14:00:00+01:00",
        "climate_class": climate,
        "food_class": food,
        "test_designation": f"{climate} {food}",
        "temp_summary": {"test_last_24h": {"overall": {}, "per_probe": per_probe}},
        "ambient_means": {"temp_c": 29.62, "rh_percent": 55.0},
        "ambient_gradient": {
            "ceiling_mean_c": 30.05,
            "ground_mean_c": 29.17,
            "distance_m": 2.5,
            "gradient_c_per_m": 0.35,
        },
        "power_results": {"kwh_per_day": 2.57, "runtime_percent": 56.83},
        "product": {
            "name": "VCC",
            "cabinet_class": "freezer" if freezer else "fridge",
            "net_volume_l": 69.0,
            "M": 5.84,
            "N": 2380.0,
            "SAEC": 2782.96,
            "AEC": 936.6,
            "EEI_percent": 33.66,
            "label": "B",
        },
        "warnings": {"qc": [], "temp_parse": [], "classification": []},
        "plots": plots,
    }
    (res / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return run


@pytest.fixture
def runs(tmp_path):
    return {
        "cc4_l1": fake_run(tmp_path, "r1", climate="CC4", food="L1", freezer=True),
        "cc4_m1": fake_run(tmp_path, "r2", climate="CC4", food="M1", freezer=False),
        "cc5_l1": fake_run(tmp_path, "r3", climate="CC5", food="L1", freezer=True),
    }


def make_spec(runs: dict[str, Path], **kw) -> ReportSpec:
    return ReportSpec(
        product="VCC",
        file_reference="ADE-0001-A",
        title="VCC Test ISO 22041:2019 Test Report",
        description="VCC R1 V1 test unit",
        prepared_by="Shaun Pitchers (Technical & Commercial Project Engineer)",
        checked_by="Lisa Huggins (Engineering & Compliance Manager)",
        revision_date="11/12/2026",
        cabinet=CabinetDetails(
            model="VCC R2 V1",
            serial_number="912548305",
            refrigerant="R290",
            refrigerant_charge_kg="0.080",
        ),
        tests=[
            # deliberately out of order: the report orders by climate class then L before M
            ReportTest(str(runs["cc5_l1"]), settings_original=SETTINGS),
            ReportTest(str(runs["cc4_m1"]), settings_original={**SETTINGS, "set_point_c": "3"}),
            ReportTest(
                str(runs["cc4_l1"]),
                settings_original=SETTINGS,
                room={"supply_wall_mm": "2395", "lux": "862"},
            ),
        ],
        **kw,
    )


def _texts(path: Path) -> list[str]:
    d = docx.Document(str(path))
    return [p.text for p in d.paragraphs]


def _tables(path: Path) -> list[list[list[str]]]:
    d = docx.Document(str(path))
    return [[[c.text for c in r.cells] for r in t.rows] for t in d.tables]


def test_report_structure_and_values(runs, tmp_path):
    built = build_report(make_spec(runs), tmp_path / "out" / "report.docx")
    texts = _texts(built.path)
    order = [t for t in texts if t.endswith("Test Results") or "Mode –" in t]
    assert order == [
        "Climate Class 4 Test Results",
        "Freezer Mode – L1",
        "Chiller Mode – M1",
        "Climate Class 5 Test Results",
        "Freezer Mode – L1",
    ]
    assert "VCC Test ISO 22041:2019 Test Report" in texts
    joined = "\n".join(texts)
    assert "File reference number:\tADE-0001-A" in joined
    assert "11/12/2026" in joined
    assert "Figure 3. Temperature of all Test Simulators during the stable period." in joined
    assert "(Figure 3)." in joined
    assert "Table 1. Tests covered." in joined
    assert "Tests covered.1" not in joined  # template SEQ fields removed from captions

    tables = _tables(built.path)
    covered = next(t for t in tables if t[0][0].startswith("Climate Class"))
    assert covered == [["Climate Class 4", "Climate Class 5"], ["L1", "L1"], ["M1", ""]]
    spec_t = next(t for t in tables if t[0][0].startswith("Manufacturer"))
    rows = {r[0].strip(): r[1] for r in spec_t}
    assert rows["Serial number"] == "912548305"
    assert (
        rows["External dimensions"] == "450 x 800 x 890 mm / 17.72 x 31.50 x 35.04 in\n(W x D x H)"
    )
    assert rows["Type"].startswith("Refrigerator and freezer")
    temp = next(t for t in tables if t[1][0].startswith("Maximum value of Warmest"))
    # warmest pack = position 8 (max -18.2), coldest = position 1 (min -20.9)
    assert [r[2] for r in temp[1:]] == [
        "-18.20 | -0.76",
        "-20.20 | -4.36",
        "-20.90 | -5.62",
        "-19.55 | -3.19",
    ]
    positions = next(t for t in tables if t[1][0] == "Position 1")
    assert len(positions) == 9 and positions[8][1:] == ["-19.20", "-20.20", "-18.20"]
    energy = [t for t in tables if t[0][0].startswith("Daily Total Energy")]
    assert [len(t) for t in energy] == [9, 9, 2]  # full EEI table only for CC4
    assert energy[0][8][1] == "B"
    outside = next(t for t in tables if t[1][0].strip() == "Drawer depth")
    assert outside[1][2] == "585 | 23.03" and outside[8][2] == "890 | 35.04"
    room = [t for t in tables if t[1][0].startswith("Cabinet selection")]
    assert len(room) == 1 and room[0][2][2] == "2395 | 94.29"

    props = docx.Document(str(built.path)).core_properties
    assert props.title == "VCC Test ISO 22041:2019 Test Report"
    assert props.keywords == "ADE-0001-A"
    assert any("loaded cabinet" in m for m in built.missing)  # no loading photo supplied


def _pictures(path: Path) -> int:
    return len(docx.Document(str(path)).inline_shapes)


def test_loaded_photo_added_after_generation(runs, tmp_path):
    from ade_insight.report.docx_report import insert_loaded_photo

    built = build_report(make_spec(runs), tmp_path / "r.docx")
    texts = _texts(built.path)
    assert "[Insert figure 2: Photograph of the loaded cabinet.]" in texts
    before = _pictures(built.path)
    insert_loaded_photo(built.path, _png(tmp_path / "photo.png"))
    texts = _texts(built.path)
    assert not any("Insert figure 2" in t for t in texts)
    assert "Figure 2. Photograph of the loaded cabinet." in texts
    assert _pictures(built.path) == before + 1
    insert_loaded_photo(built.path, _png(tmp_path / "photo2.png"))  # replace, not add
    assert _pictures(built.path) == before + 1
    with pytest.raises(ValueError, match="not found"):
        insert_loaded_photo(built.path, tmp_path / "nope.png")


def test_report_fields_stay_balanced(runs, tmp_path):
    built = build_report(make_spec(runs), tmp_path / "r.docx")
    with zipfile.ZipFile(built.path) as z:
        for name in z.namelist():
            if name.startswith("word/") and name.endswith(".xml"):
                xml = z.read(name).decode("utf-8")
                assert xml.count('w:fldCharType="begin"') == xml.count('w:fldCharType="end"'), name


def test_report_overrides_and_warnings(runs, tmp_path):
    spec = make_spec(runs)
    spec.tests[1].climate_class = "CC5"
    spec.tests[1].food_class = "M2"
    built = build_report(spec, tmp_path / "r.docx")
    texts = _texts(built.path)
    assert "Chiller Mode – M2" in texts
    dup = make_spec(runs)
    dup.tests.append(ReportTest(str(runs["cc4_l1"])))
    assert any(
        "Test point CC4 freezer appears twice" in w
        for w in build_report(dup, tmp_path / "d.docx").warnings
    )
    with pytest.raises(ValueError, match="no tests"):
        build_report(ReportSpec(product="VCC"), tmp_path / "x.docx")
    with pytest.raises(ValueError, match="not a BS EN 22041 run folder"):
        build_report(
            ReportSpec(product="VCC", tests=[ReportTest(str(tmp_path))]), tmp_path / "y.docx"
        )


def test_report_spec_round_trip_and_project(runs, tmp_path):
    spec = make_spec(runs)
    path = save_report_spec(tmp_path / "vcc", spec)
    assert path.suffix == ".adereport"
    again = load_report_spec(path)
    assert again == spec
    proj = tmp_path / "p.adeproj"
    proj.write_text(json.dumps({"ade_insight_project": 1, "report": spec.to_dict()}), "utf-8")
    assert load_report_spec(proj).tests[2].room["lux"] == "862"


def test_results_handle_moved_run_folder(runs, tmp_path):
    moved = tmp_path / "moved"
    shutil.move(str(runs["cc4_l1"]), moved)
    res = load_test_results(moved)
    assert res.plots["ambient"] == moved / "results" / "ambient.png"


def test_cli_report(runs, tmp_path):
    from typer.testing import CliRunner

    from ade_insight.cli.app import app

    spec_path = save_report_spec(tmp_path / "vcc.adereport", make_spec(runs))
    result = CliRunner().invoke(
        app, ["bsen22041", "report", str(spec_path), "--no-pdf", "--out", str(tmp_path / "o.docx")]
    )
    assert result.exit_code == 0, result.output
    assert "Word report:" in result.output and "To complete in the report:" in result.output
    assert (tmp_path / "o.docx").is_file()
    result = CliRunner().invoke(
        app,
        [
            "bsen22041",
            "report-photo",
            str(tmp_path / "o.docx"),
            _png(tmp_path / "p.png"),
            "--no-pdf",
        ],
    )
    assert result.exit_code == 0, result.output
    assert not any("Insert figure 2" in t for t in _texts(tmp_path / "o.docx"))


@pytest.mark.slow
def test_report_pdf_from_real_run(tmp_path):
    from ade_insight.report.pdf import PdfUnavailable, docx_to_pdf
    from ade_insight.standards.bsen22041.runner import run_bsen22041

    r = run_bsen22041(
        temp_file=DATA / "Tc_50Hz_L1_CC4.csv",
        power_file=DATA / "Tec_CC4_L1_energy_ListMeas-20251003150730-002.txt",
        test_start="2025-10-07 14:00:00",
        out_dir=tmp_path,
        product_name="VCC",
    )
    spec = ReportSpec(
        product="VCC", file_reference="ADE-0002-A", tests=[ReportTest(str(r.run_dir))]
    )
    built = build_report(spec, tmp_path / "real.docx")
    assert "Climate Class 4 Test Results" in _texts(built.path)
    try:
        pdf, _notes = docx_to_pdf(built.path)
    except PdfUnavailable:
        pytest.skip("no Word/LibreOffice")
    assert pdf.stat().st_size > 50_000


def test_gui_generates_report(runs, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    import ade_insight.report.pdf as pdf_mod
    from ade_insight.gui.app import MainWindow
    from ade_insight.gui.report_panel import TestSettingsDialog

    app = QApplication.instance() or QApplication([])
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(str(a[1:])))

    def no_pdf(*_a, **_k):
        raise pdf_mod.PdfUnavailable("no converter in tests")

    monkeypatch.setattr(pdf_mod, "docx_to_pdf", no_pdf)
    w = MainWindow()
    w.analysis_mode.setCurrentIndex(w.analysis_mode.findData("report"))
    assert w.btn_run.text() == "Generate report"
    assert w.tabs.currentWidget() is w.report_results
    inputs = w.report_inputs
    assert [t.point for t in inputs.tests] == list(STANDARD_POINTS)  # all four, pending
    assert all(t.pending for t in inputs.tests)
    assert inputs.add_run(runs["cc4_l1"]) == "CC4 freezer"
    assert inputs.product.currentText() == "VCC"  # taken from the run
    with pytest.raises(ValueError, match="already in the report"):
        inputs.add_run(runs["cc4_l1"])
    dialog = TestSettingsDialog(inputs.tests[0], "CC4 L1")
    assert dialog.settings.item(0, 1).text() == "-20"  # template values pre-filled
    dialog.settings.item(0, 2).setText("-21")
    inputs.tests[0] = dialog.result_test()
    assert inputs.tests[0].settings_test == {"set_point_c": "-21"}
    assert inputs.tests[0].run_dir == str(runs["cc4_l1"])  # dialog keeps the run and point
    inputs.add_run(runs["cc5_l1"])
    inputs.point_boxes["CC5 fridge"].setChecked(False)  # a three-test report
    assert [t.point for t in inputs.tests] == ["CC4 freezer", "CC4 fridge", "CC5 freezer"]
    inputs.file_reference.setText("ADE-7003-A")
    assert "2 of 3 runs" in w.steps.item(0).text()
    checklist = "\n".join(w.report_results.checklist_items())
    assert "Climate class 4 – fridge (M): no run yet" in checklist
    assert "✓  File reference ADE-7003-A." in checklist
    w.out_dir.setText(str(tmp_path / "out"))

    state = w.project_state()
    assert state["report"]["room"]["lux"] == "862"
    assert state["report"]["tests"][1]["run_dir"] == ""

    w.run_pipeline()
    w.jobs.wait(120)
    app.processEvents()
    res = w.report_results
    assert res.paths["docx"].is_file() and res.paths["docx"].name.startswith("ADE-7003-A")
    texts = _texts(res.paths["docx"])
    assert "Chiller Mode – test pending" in texts and PENDING_TEXT in texts
    assert (res.paths["dir"] / "report.adereport").is_file()
    assert not res.open_pdf.isEnabled()
    assert any(
        "PDF not created" in res.warnings.item(i).text() for i in range(res.warnings.count())
    )

    assert any("loaded cabinet" in m for m in res.missing_items())
    assert res.add_photo.isEnabled()
    res.photo_requested.emit(Path(_png(tmp_path / "photo.png")))
    w.jobs.wait(120)
    app.processEvents()
    assert not any("loaded cabinet" in m for m in res.missing_items())
    assert not any("Insert figure 2" in t for t in _texts(res.paths["docx"]))

    w.report_inputs.set_spec(ReportSpec())
    w.apply_project_state(state)
    assert w.report_inputs.file_reference.text() == "ADE-7003-A"
    assert [t.pending for t in w.report_inputs.tests] == [False, True, False]
    assert not w.report_inputs.point_boxes["CC5 fridge"].isChecked()
    w.close()
    app.processEvents()


def test_file_reference_and_revision():
    from ade_insight.report.spec import next_revision

    assert next_revision("ADE-7268-A") == "ADE-7268-B"
    assert next_revision("ADE-7268") == "ADE-7268"


def test_file_reference_warning(runs, tmp_path):
    spec = make_spec(runs)
    assert any("ADE-7nnn-A" in w for w in build_report(spec, tmp_path / "a.docx").warnings)
    spec.file_reference = "ADE-7270-A"
    assert not any("ADE-7nnn-A" in w for w in build_report(spec, tmp_path / "b.docx").warnings)


def test_template_uses_current_logo():
    from PIL import Image

    from ade_insight.report.docx_report import DEFAULT_TEMPLATE

    asset = Path(__file__).parents[1] / "src/ade_insight/gui/assets/adande_logo.png"
    with zipfile.ZipFile(DEFAULT_TEMPLATE) as z:
        import io

        logo = Image.open(io.BytesIO(z.read("word/media/image1.png"))).convert("RGBA")
    current = Image.open(asset).convert("RGBA")
    assert logo.width == logo.height == max(current.size)  # padded square, not stretched

    def flat(im):  # what is visible: composite on white
        bg = Image.new("RGBA", im.size, "white")
        return Image.alpha_composite(bg, im).convert("RGB")

    x, y = (logo.width - current.width) // 2, (logo.height - current.height) // 2
    inner = logo.crop((x, y, x + current.width, y + current.height))
    assert flat(inner).tobytes() == flat(current).tobytes()


def test_products_have_internal_dimensions():
    from ade_insight.core.products import PRODUCTS

    for p in PRODUCTS.values():
        assert p.internal_width_mm and p.internal_depth_mm and p.internal_height_mm, p.name
        assert p.drawers == 1
    assert PRODUCTS["VLS"].internal_height_mm == 169
    assert PRODUCTS["VCS"].internal_height_mm == PRODUCTS["VCR"].internal_height_mm == 222


def test_gui_remembers_people_and_bumps_revision(tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from ade_insight.gui.report_panel import ReportInputs

    QApplication.instance() or QApplication([])
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    a = ReportInputs()
    assert a.prepared_by.text() == ""
    a.prepared_by.setText("Shaun Pitchers (Technical & Commercial Project Engineer)")
    a.checked_by.setText("A. Checker (Engineering Manager)")
    a.remember_people()
    b = ReportInputs()
    assert b.prepared_by.text().startswith("Shaun Pitchers")
    b.set_spec(ReportSpec())  # new project keeps the remembered names
    assert b.checked_by.text() == "A. Checker (Engineering Manager)"
    b.file_reference.setText("ADE-7270-A")
    b.bump_revision()
    assert b.file_reference.text() == "ADE-7270-B"
    assert b.spec().change_record[-1]["change"] == "Revision B"


def test_report_with_pending_points(runs, tmp_path):
    spec = make_spec(runs)
    spec.tests = [ReportTest.for_point(p) for p in STANDARD_POINTS]
    spec.tests[0].run_dir = str(runs["cc4_l1"])
    built = build_report(spec, tmp_path / "p.docx")
    texts = _texts(built.path)
    order = [t for t in texts if t.endswith("Test Results") or "Mode –" in t]
    assert order == [
        "Climate Class 4 Test Results",
        "Freezer Mode – L1",
        "Chiller Mode – test pending",
        "Climate Class 5 Test Results",
        "Freezer Mode – test pending",
        "Chiller Mode – test pending",
    ]
    assert texts.count(PENDING_TEXT) == 3
    tables = _tables(built.path)
    covered = next(t for t in tables if t[0][0].startswith("Climate Class"))
    assert covered == [
        ["Climate Class 4", "Climate Class 5"],
        ["L1", "L (pending)"],
        ["M (pending)", "M (pending)"],
    ]
    assert sum("test not run yet" in m for m in built.missing) == 3
    # settings tables are printed for pending points too, from the template values
    settings = [t for t in tables if t[0][0] == "Setting"]
    assert len(settings) == 4 and settings[1][1][2] == "3"
    assert all(t[0][3] == "Test settings." for t in settings)  # no other standard named
    spec_t = next(t for t in tables if t[0][0].startswith("Manufacturer"))
    assert {r[0].strip(): r[1] for r in spec_t}["Type"].startswith("Refrigerator and freezer")


def test_point_overrides_run_classification(runs, tmp_path):
    spec = make_spec(runs)
    spec.tests = [ReportTest.for_point("CC5 fridge", str(runs["cc4_m1"]))]
    built = build_report(spec, tmp_path / "o.docx")
    assert "Climate Class 5 Test Results" in _texts(built.path)
    assert any("reported under CC5 as chosen" in w for w in built.warnings)


def test_tables_are_full_grids_kept_together(runs, tmp_path):
    from docx.oxml.ns import qn

    built = build_report(make_spec(runs), tmp_path / "g.docx")
    doc = docx.Document(str(built.path))
    grids = 0
    for t in doc.tables:
        borders = t._tbl.find(qn("w:tblPr") + "/" + qn("w:tblBorders"))
        if borders is None:
            continue  # appendix/about tables the generator does not touch
        grids += 1
        sides = {c.tag.split("}")[1]: c.get(qn("w:val")) for c in borders}
        expected = ("top", "left", "bottom", "right", "insideH", "insideV")
        assert sides == dict.fromkeys(expected, "single")
        assert not list(t._tbl.iter(qn("w:tcBorders")))
        rows = t._tbl.findall(qn("w:tr"))
        assert all(r.find(qn("w:trPr") + "/" + qn("w:cantSplit")) is not None for r in rows)
    assert grids >= 20
    spec_t = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "Manufacturer")
    assert len(spec_t._tbl.tblGrid.findall(qn("w:gridCol"))) == 2


def test_cover_values_share_one_tab_stop(runs, tmp_path):
    from docx.oxml.ns import qn

    from ade_insight.report.docx_report import COVER_TAB_TWIPS

    built = build_report(make_spec(runs), tmp_path / "c.docx")
    doc = docx.Document(str(built.path))
    labels = ("This document has been prepared", "Checked as a final", "Date of", "File reference")
    lines = [p for p in doc.paragraphs[:20] if p.text.strip().startswith(labels)]
    assert len(lines) == 6
    for p in lines:
        stops = [t.get(qn("w:pos")) for t in p._p.iter(qn("w:tab")) if t.get(qn("w:pos"))]
        assert stops == [str(COVER_TAB_TWIPS)], p.text
        assert p.text.count("\t") == 1
    checked = "Checked as a final copy by:\tLisa Huggins (Engineering & Compliance Manager)"
    assert lines[2].text == checked


def test_spec_room_and_points_round_trip(tmp_path):
    from ade_insight.report.spec import ROOM_DEFAULTS

    spec = ReportSpec(product="VLS", tests=[ReportTest.for_point("CC4 freezer")])
    spec.room["lux"] = "900"
    again = load_report_spec(save_report_spec(tmp_path / "r", spec))
    assert again == spec and again.tests[0].pending
    legacy = ReportSpec.from_dict({"tests": [{"run_dir": "x", "room": {"lux": "700"}}]})
    assert legacy.room == {"lux": "700"}
    assert ReportSpec.from_dict({}).room == ROOM_DEFAULTS


def test_checklist_guides_a_new_report(runs):
    from ade_insight.report.checklist import DONE, TODO, report_checklist

    blank = report_checklist(ReportSpec(tests=[ReportTest.for_point(p) for p in STANDARD_POINTS]))
    texts = [i.text for i in blank]
    assert any(t.startswith("Choose the product") for t in texts)
    assert any("next free ADE number" in t for t in texts)
    assert sum("no run yet" in t for t in texts) == 4
    assert blank[0].state == TODO  # problems and to-dos first
    full = report_checklist(make_spec(runs))
    assert not any("Choose the product" in i.text for i in full)
    assert any(i.state == DONE and "(CC4 L1)" in i.text for i in full)


def test_gui_points_and_unclassified_run(runs, tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    from ade_insight.gui.report_panel import ReportInputs, RoomDialog, UnclassifiedRun

    QApplication.instance() or QApplication([])
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    told = []
    monkey = pytest.MonkeyPatch()
    monkey.setattr(QMessageBox, "information", lambda *a, **k: told.append(a))
    odd = fake_run(tmp_path, "odd", climate=None, food="M1", freezer=False)
    inputs = ReportInputs()
    with pytest.raises(UnclassifiedRun) as e:
        inputs.add_run(odd)
    assert e.value.points == ["CC4 fridge", "CC5 fridge"]  # same mode only
    assert inputs.add_run(odd, point="CC4 fridge") == "CC4 fridge"
    with pytest.raises(ValueError, match="already has"):
        inputs.add_run(runs["cc4_m1"])
    with pytest.raises(ValueError, match="is a fridge test"):
        inputs.add_run(runs["cc4_m1"], point="CC5 freezer")
    inputs.clear_run(1)
    assert inputs.tests[1].pending and inputs.add_run(runs["cc4_m1"]) == "CC4 fridge"
    inputs.point_boxes["CC4 fridge"].setChecked(False)  # has a run: refused, with a message
    assert inputs.point_boxes["CC4 fridge"].isChecked() and told
    dialog = RoomDialog(inputs.room)
    dialog.edits["lux"].setText("900")
    inputs.room = dialog.room()
    assert inputs.spec().room["lux"] == "900"
    monkey.undo()

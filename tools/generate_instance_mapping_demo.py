"""Synthetic exact-input physical/slot instance-mapping trial."""
import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from tools.generate_fixtures import make_workbook
from tools.generate_template_demo import _header, _text


def make_instance_workbook(path, layout="candidate", *, mutate=None):
    char, kind, requirement, result, tooling = ("C", "E", "F", "G", "J") if layout == "candidate" else ("B", "D", "E", "F", "I")
    def edit(book, sheet):
        sheet["B3"], sheet["B5"] = "SYN-DWG-482", "SYN-SN-614"
        sheet[f"{char}18"], sheet[f"{kind}18"], sheet[f"{requirement}18"] = "281A", "Diameter", "Ø7.000 ±0.010"
        for row, key, family, req in ((22, "281B", "Diameter", "Ø7.000 ±0.010"),
                                      (23, "282A", "Distance", "2.000"),
                                      (24, "282B", "Distance", "2.000"),
                                      (25, "283", "Distance", "1.000 ±0.010"),
                                      (26, "284", "Note", "Preserve the synthetic note")):
            for col, value in ((char, key), (kind, family), (requirement, req)):
                sheet[f"{col}{row}"] = value
            for col in (result, tooling):
                index = sheet[f"{col}{row}"].column
                sheet.merge_cells(start_row=row, start_column=index, end_row=row, end_column=index + 2)
        if mutate:
            mutate(book, sheet)
    return make_workbook(path, layout=layout, mutate=edit)


def _machine(canvas, top, dim, program_line, element, name, family, nominal, actual, upper, lower):
    _text(canvas, top, ((68, dim), (93, program_line), (116, name)))
    for right, value in ((340, nominal), (391, upper), (448, actual), (498, f"{Decimal(actual) - Decimal(nominal):+f}")):
        canvas.drawRightString(right, 842 - top, value)
    _text(canvas, top + 9.3, ((93, element), (116, family)))
    canvas.drawRightString(392, 842 - top - 9.3, lower)


def make_instance_report(path, *, left_actual="7.0021", text_actual="2.0060", extra_machine=False,
                         extra_payload=False, named_instances=False, units="mm", colliding_text=False):
    canvas = Canvas(str(path), pagesize=(595, 842), invariant=True)
    canvas.setTitle("Synthetic repeated-instance mapping report")
    canvas.setAuthor("Synthetic fixture generator")
    top = _header(canvas, 1, serial="SYN-SN-614", units=units)
    _machine(canvas, top, "12", "240", "31", "SYN_BORE", "Diameter", "10.000", "10.0042", "+0.010", "-0.000")
    _machine(canvas, top + 44, "281", "940", "82", "281B" if named_instances else "SYN_RIGHT", "Diameter", "7.000", "7.0062", "+0.010", "-0.010")
    _machine(canvas, top + 88, "281", "110", "81", "281A" if named_instances else "SYN_LEFT", "Diameter", "7.000", left_actual, "+0.010", "-0.010")
    if extra_machine:
        _machine(canvas, top + 132, "281", "50", "83", "SYN_OTHER", "Diameter", "7.000", "7.0099", "+0.010", "-0.010")
    _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 1 of 2 -")))
    canvas.showPage()
    top = _header(canvas, 2, serial="SYN-SN-614", units=units)
    _machine(canvas, top, "283", "310", "37", "SYN_LENGTH", "Distance", "1.000", "1.0020", "+0.010", "-0.010")
    _text(canvas, 225, ((43, "#BUB_282"),))
    for index, token in enumerate((text_actual, "2.0040", *(("2.0090",) if extra_payload else ()))):
        _text(canvas, 241 + index * 14, ((43, token),))
    if colliding_text:
        _text(canvas, 315, ((43, "#BUB_281"),))
        _text(canvas, 331, ((43, "7.0030"),))
    _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 2 of 2 -")))
    canvas.showPage()
    canvas.save()
    return Path(path)


def synthetic_mapping_record(source, report, *, ordered_machine=False, explicit_text=False):
    from am_cmm.parser import parse_cmm
    machine = dict(parent="281", source_kind="machine", policy="explicit", suffix_semantics="physical-locations",
                   targets=["281A", "281B"], reference="SYN-LOCATIONS-v1",
                   bindings=[dict(target="281A", element_no="81", element_name="SYN_LEFT", characteristic="Diameter"),
                             dict(target="281B", element_no="82", element_name="SYN_RIGHT", characteristic="Diameter")])
    if ordered_machine:
        machine.update(policy="report-order", suffix_semantics="result-slots", reference="SYN-ORDERED-SLOTS-v1")
        machine.pop("bindings")
    text = dict(parent="282", source_kind="balloon-text", policy="report-order", suffix_semantics="result-slots",
                targets=["282A", "282B"], reference="SYN-TEXT-SLOTS-v1")
    if explicit_text:
        payloads = [a for a in parse_cmm(report).annotations if a.balloon_label == "#BUB_282" and a.text != a.balloon_label]
        text.update(policy="explicit", suffix_semantics="physical-locations", reference="SYN-EXACT-REPORT-POSITIONS-v1",
                    bindings=[dict(target=target, pdf_page=a.page, visual_line=a.visual_lines[0])
                              for target, a in zip(("282A", "282B"), reversed(payloads), strict=True)])
    return dict(workbook_sha256=sha256(Path(source).read_bytes()).hexdigest(), report_sha256=sha256(Path(report).read_bytes()).hexdigest(),
                reference="SYNTHETIC TEST ONLY instance mapping demonstration", purpose="test-only", instance_mappings=[machine, text])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = make_instance_report(args.output_dir / "report.pdf")
    for layout in ("candidate", "v512"):
        source = make_instance_workbook(args.output_dir / f"instance-{layout}.xlsx", layout)
        (args.output_dir / f"mapping-{layout}.json").write_text(json.dumps(synthetic_mapping_record(source, report), indent=2))


if __name__ == "__main__":
    main()

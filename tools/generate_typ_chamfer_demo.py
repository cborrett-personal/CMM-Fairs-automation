"""Generate invented scalar-qualifier and complete-chamfer transfer inputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from openpyxl.styles import Font
from reportlab.pdfgen.canvas import Canvas

from tools.generate_fixtures import make_workbook
from tools.generate_instance_mapping_demo import _machine
from tools.generate_template_demo import _header, _text


SCALARS = (
    ("301A", "Diameter", "6.700", "6.7142", "+0.030", "-0.000"),
    ("301B", "Diameter", "6.700", "6.7098", "+0.030", "-0.000"),
    ("301C", "Diameter", "6.700", "6.7226", "+0.030", "-0.000"),
    ("301D", "Diameter", "6.700", "6.7003", "+0.030", "-0.000"),
    ("302A", "Diameter", "19.240", "19.2670", "+0.060", "-0.060"),
    ("302B", "Diameter", "19.240", "19.2280", "+0.060", "-0.060"),
    ("303A", "Radius", "2.800", "2.7916", "+0.200", "-0.200"),
    ("303B", "Radius", "2.800", "2.8053", "+0.200", "-0.200"),
)


def make_typ_chamfer_workbook(path, layout="candidate", *, mutate=None):
    char, kind, requirement, result, tooling = ("C", "E", "F", "G", "J") if layout == "candidate" else ("B", "D", "E", "F", "I")
    def edit(book, sheet):
        sheet["B3"], sheet["B5"] = "SYN-DWG-482", "SYN-SN-614"
        rows = [(key, "Radii" if family == "Radius" else family,
                 "ø6.700 +0.030 / -0.000 TYP" if key.startswith("301") else
                 "¡19.240 ±0.060 TYP" if key.startswith("302") else "R2.800 TYP")
                for key, family, *_ in SCALARS]
        rows += [("304A", "Chamfer", "1.5 x 60° TYP"), ("304B", "Chamfer", "1.5 x 60° TYP")]
        for row, (key, family, req) in enumerate(rows, 22):
            sheet[f"{char}{row}"], sheet[f"{kind}{row}"], sheet[f"{requirement}{row}"] = key, family, req
            if key.startswith("302"):
                sheet[f"{requirement}{row}"].font = Font(name="IMS", size=10)
            for col in (result, tooling):
                index = sheet[f"{col}{row}"].column
                sheet.merge_cells(start_row=row, start_column=index, end_row=row, end_column=index+2)
        if mutate:
            mutate(book, sheet)
    return make_workbook(path, layout=layout, mutate=edit)


def make_typ_chamfer_report(path, *, first_actual="6.7142", chamfer_first="1.47 X 60°",
                            extra_chamfer=False, units="mm"):
    canvas = Canvas(str(path), pagesize=(595,842), invariant=True)
    canvas.setTitle("Synthetic TYP and chamfer report")
    canvas.setAuthor("Synthetic fixture generator")
    top = _header(canvas, 1, serial="SYN-SN-614", units=units)
    records = [("12", "240", "31", "SYN_BORE", "Diameter", "10.000", "10.0042", "+0.010", "-0.000"),
               ("13", "250", "32", "SYN_REPEAT_A", "Diameter", "5.000", "5.0040", "+0.010", "-0.010"),
               ("13", "260", "33", "SYN_REPEAT_B", "Diameter", "5.000", "5.0060", "+0.010", "-0.010")]
    for index, (key, family, nominal, actual, upper, lower) in enumerate(SCALARS):
        records.append((key[:-1], str(1010+index*10), str(600+index), "SYN_SIZE_"+key,
                        family, nominal, first_actual if index == 0 else actual, upper, lower))
    for index, record in enumerate(records[:-1]):
        _machine(canvas, top+index*42, *record)
    _text(canvas,805,((43,"GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"),(480,"- Page 1 of 2 -")))
    canvas.showPage()
    top = _header(canvas,2,serial="SYN-SN-614",units=units)
    _machine(canvas,top,*records[-1])
    canvas.setFont("Helvetica",6.5)
    _text(canvas,225,((43,"#BUB_304"),))
    for index, token in enumerate((chamfer_first,"1.53 X 60°", *(("1.49 X 60°",) if extra_chamfer else ()))):
        _text(canvas,241+index*14,((43,token),))
    _text(canvas,805,((43,"GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"),(480,"- Page 2 of 2 -")))
    canvas.showPage()
    canvas.save()
    return Path(path)


def typ_chamfer_record(workbook, report):
    from am_cmm.parser import parse_cmm
    parsed = parse_cmm(report)
    rules = []
    for parent in ("301","302","303"):
        keys = [key for key,*_ in SCALARS if key.startswith(parent)]
        bindings = [dict(target=key,element_no=str(600+index),element_name="SYN_SIZE_"+key,characteristic=family)
                    for index,(key,family,*_) in enumerate(SCALARS) if key in keys]
        rules.append(dict(parent=parent,source_kind="machine",policy="explicit",suffix_semantics="physical-locations",
                          targets=keys,reference="SYN-EXPLICIT-SIZE-LOCATIONS-v1",bindings=bindings))
    payloads = [a for a in parsed.annotations if a.balloon_label == "#BUB_304" and a.text != a.balloon_label]
    rules.append(dict(parent="304",source_kind="balloon-text",policy="explicit",suffix_semantics="physical-locations",
                      targets=["304A","304B"],reference="SYN-EXACT-CHAMFER-LOCATIONS-v1",
                      bindings=[dict(target=key,pdf_page=a.page,visual_line=a.visual_lines[0])
                                for key,a in zip(("304A","304B"),payloads)]))
    return dict(workbook_sha256=sha256(Path(workbook).read_bytes()).hexdigest(),
                report_sha256=sha256(Path(report).read_bytes()).hexdigest(),
                purpose="test-only",reference="Synthetic exact-input qualifier/chamfer demonstration",instance_mappings=rules)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--actual",default="6.7142")
    parser.add_argument("--chamfer",default="1.47 X 60°")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True,exist_ok=True)
    report=make_typ_chamfer_report(args.output_dir/"report.pdf",first_actual=args.actual,chamfer_first=args.chamfer)
    for layout in ("candidate","v512"):
        workbook=make_typ_chamfer_workbook(args.output_dir/f"qualifier-{layout}.xlsx",layout)
        (args.output_dir/f"decision-{layout}.json").write_text(json.dumps(typ_chamfer_record(workbook,report),indent=2)+"\n")


if __name__ == "__main__":
    main()

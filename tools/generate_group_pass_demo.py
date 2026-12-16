"""Generate invented balloon-group verdicts and engineer-review placeholders."""
import argparse
from pathlib import Path

from openpyxl.styles import Alignment, Border, Font, Side
from reportlab.pdfgen.canvas import Canvas

from tools.generate_fixtures import FORMULA, make_workbook
from tools.generate_instance_mapping_demo import _machine
from tools.generate_template_demo import _header, _text


def make_group_pass_workbook(path, layout="candidate", *, mutate=None):
    char,kind,requirement,result,tool,nc,comments = (("C","E","F","G","J","M","N")
        if layout=="candidate" else ("B","D","E","F","I","L","M"))
    def edit(book,sheet):
        sheet["B3"],sheet["B5"]="SYN-DWG-482","SYN-SN-614"
        c=sheet[f"{comments}16"].column
        sheet[f"{comments}16"]="12. Additional / Comments"
        sheet.merge_cells(start_row=16,start_column=c,end_row=16,end_column=c+3)
        entries=[("401A","Thread","M8 x 1.25 THRU"),("401B","Thread","M8 x 1.25 THRU"),
            ("401C","Thread","M8 x 1.25 THRU"),("402A","Thread","M10 x 1.5 THRU"),
            ("402B","Thread","M10 x 1.5 THRU"),("403A","Chamfer","1.5 x 60° TYP"),
            ("403B","Chamfer","1.5 x 60° TYP"),("404A","Thread","M6 x 1 THRU"),
            ("404B","Thread","M6 x 1 THRU")]
        for row,(key,family,req) in enumerate(entries,22):
            sheet[f"{char}{row}"],sheet[f"{kind}{row}"],sheet[f"{requirement}{row}"]=key,family,req
            for col,width in ((result,3),(tool,3),(comments,4)):
                index=sheet[f"{col}{row}"].column
                sheet.merge_cells(start_row=row,start_column=index,end_row=row,end_column=index+width-1)
            for col in (result,tool,nc,comments):
                cell=sheet[f"{col}{row}"]
                cell.font=Font(name="Arial",size=10,bold=row==22)
                cell.alignment=Alignment(horizontal="center",wrap_text=True)
                cell.border=Border(left=Side(style="thin"),right=Side(style="thin"),top=Side(style="thin"),bottom=Side(style="thin"))
        sheet[f"{nc}23"],sheet[f"{comments}23"]="N/A","Retained engineer note"
        sheet[f"{tool}24"],sheet[f"{nc}24"],sheet[f"{comments}24"]="Thread gauge",FORMULA,0
        sheet[f"{nc}26"],sheet[f"{comments}26"]="N/A","N/A"
        if mutate:mutate(book,sheet)
    return make_workbook(path,layout=layout,mutate=edit)


def make_group_pass_report(path, *, first_payload="PASS", duplicate_pass=False,
                            duplicate_label=False, collide_machine=False, units="mm"):
    canvas=Canvas(str(path),pagesize=(595,842),invariant=True)
    canvas.setTitle("Synthetic balloon-group verdict report")
    canvas.setAuthor("Synthetic fixture generator")
    top=_header(canvas,1,serial="SYN-SN-614",units=units)
    machine=[("12","240","31","SYN_BORE","Diameter","10.000","10.0042","+0.010","-0.000"),
        ("13","250","32","SYN_REPEAT_A","Diameter","5.000","5.0040","+0.010","-0.010"),
        ("13","260","33","SYN_REPEAT_B","Diameter","5.000","5.0060","+0.010","-0.010")]
    if collide_machine:machine.append(("401","270","34","SYN_COLLISION","Diameter","5.000","5.0020","+0.010","-0.010"))
    for index,record in enumerate(machine):_machine(canvas,top+index*42,*record)
    _text(canvas,420,((43,"#BUB_401"),))
    _text(canvas,434,((43,first_payload),))
    if duplicate_pass:_text(canvas,448,((43,"PASS"),))
    if duplicate_label:
        _text(canvas,475,((43,"#BUB_401"),));_text(canvas,489,((43,"PASS"),))
    _text(canvas,805,((43,"GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"),(480,"- Page 1 of 2 -")))
    canvas.showPage()
    top=_header(canvas,2,serial="SYN-SN-614",units=units)
    _machine(canvas,top,"999","310","37","SYN_ORPHAN","Distance","2.000","2.0010","+0.010","-0.010")
    canvas.setFont("Helvetica",6.5)
    for y,parent,payload in ((225,"402","PASS"),(280,"403","1.45 X 60°"),(335,"404","UNABLE")):
        _text(canvas,y,((43,"#BUB_"+parent),));_text(canvas,y+14,((43,payload),))
    _text(canvas,805,((43,"GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"),(480,"- Page 2 of 2 -")))
    canvas.showPage();canvas.save()
    return Path(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    args=parser.parse_args();args.output_dir.mkdir(parents=True,exist_ok=True)
    make_group_pass_report(args.output_dir/"report.pdf")
    for layout in ("candidate","v512"):
        make_group_pass_workbook(args.output_dir/f"group-pass-{layout}.xlsx",layout)


if __name__=="__main__":main()

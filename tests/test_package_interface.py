"""Exercise the normal desktop helper and CLI against new local drafts."""

from contextlib import closing
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import Mock

from openpyxl import load_workbook
import pytest

from am_cmm import desktop
from am_cmm.packet_models import TransferOptions
from tools.generate_fixtures import make_pdf, make_workbook
from tools.generate_group_pass_demo import make_group_pass_report, make_group_pass_workbook


ROOT = Path(__file__).resolve().parents[1]


def _cli(form, reports, output, *flags):
    command = [sys.executable, "-m", "am_cmm", "transfer", "--form3", str(form), "--output", str(output)]
    for report in reports:
        command.extend(("--report", str(report)))
    return subprocess.run([*command, *flags], capture_output=True, text=True, cwd=ROOT)


def _saved(path, *cells):
    with closing(load_workbook(path)) as book:
        return tuple(book["AS9102 Form 3"][cell].value for cell in cells)


def test_desktop_ordinary_job_needs_only_input_files(tmp_path):
    form = make_workbook(tmp_path / "job.xlsx")
    report = make_pdf(tmp_path / "inspection.pdf")

    outcome = desktop.transfer_with_options(form, (report,))

    assert not outcome.blocked
    assert outcome.output_path == tmp_path / "job-CMM-draft.xlsx"
    assert _saved(outcome.output_path, "G17", "J17") == ("10.0042", "CMM")
    assert _saved(form, "G17", "J17") == (None, None)


@pytest.mark.parametrize("orphaned_evidence", [False, True], ids=["new", "orphaned-evidence"])
def test_desktop_transcribed_raster_uses_next_test_only_draft_name(tmp_path, monkeypatch, orphaned_evidence):
    from am_cmm import image_report
    from test_image_workflow import _form, _options, _raster

    monkeypatch.setattr(image_report, "_vision", lambda paths: {})
    form = _form(tmp_path / "job.xlsx")
    report, evidence = _raster(tmp_path)
    options = _options(evidence=[evidence])
    assert options.test_only is False

    base = tmp_path / "job-TEST_ONLY-CMM-draft.xlsx"
    if orphaned_evidence:
        sidecar = tmp_path / "job-TEST_ONLY-CMM-draft-sources"
        sidecar.mkdir()
        prior_evidence = sidecar / "prior-crop.png"
        prior_evidence.write_bytes(b"existing evidence")
        with pytest.raises(FileExistsError):
            desktop.transfer_with_options(form, (report,), base, options=options)

    first = desktop.transfer_with_options(form, (report,), options=options)
    original = first.output_path.read_bytes()
    second = desktop.transfer_with_options(form, (report,), options=options)

    assert first.test_only and second.test_only
    assert second.output_path.is_file()
    assert first.output_path.read_bytes() == original
    if orphaned_evidence:
        assert first.output_path == tmp_path / "job-TEST_ONLY-CMM-draft-2.xlsx"
        assert second.output_path == tmp_path / "job-TEST_ONLY-CMM-draft-3.xlsx"
        assert not base.exists()
        assert list(sidecar.iterdir()) == [prior_evidence]
        assert prior_evidence.read_bytes() == b"existing evidence"
    else:
        assert first.output_path == base
        assert second.output_path == tmp_path / "job-TEST_ONLY-CMM-draft-2.xlsx"


def test_cli_deduplicates_report_content_at_different_paths(tmp_path):
    form = make_workbook(tmp_path / "job.xlsx")
    report = make_pdf(tmp_path / "inspection.pdf")
    duplicate = tmp_path / "duplicate.pdf"
    shutil.copyfile(report, duplicate)
    output = tmp_path / "draft.xlsx"

    result = _cli(form, (report, duplicate), output)

    assert result.returncode == 0, result.stderr
    assert "6 source items" in result.stdout
    assert _saved(output, "G17", "G18", "J17") == ("10.0042", "5.0040\n5.0060", "CMM")


def test_cli_partitions_articles_and_requires_selection(tmp_path):
    def clear_serial(_workbook, sheet):
        sheet["B5"] = None

    form = make_workbook(tmp_path / "job.xlsx", mutate=clear_serial)
    first = make_pdf(tmp_path / "reading-a.pdf", header_overrides={"serial": "Serial No.: 701"})
    second = make_pdf(
        tmp_path / "reading-b.pdf", header_overrides={"serial": "Serial No.: 702"},
        record_overrides={0: {"actual": "10.0071", "deviation": "0.0071"}},
    )
    unselected = tmp_path / "unselected.xlsx"
    ambiguous = _cli(form, (first, second), unselected)
    assert ambiguous.returncode == 2
    assert "ARTICLE_SELECTION_REQUIRED" in ambiguous.stdout
    assert _saved(unselected, "G17", "J17") == (None, None)

    for article, actual in (("701", "10.0042"), ("702", "10.0071")):
        selected = tmp_path / f"article-{article}.xlsx"
        result = _cli(form, (first, second), selected, "--article", article)
        assert result.returncode == 0, result.stderr
        assert "other article" in result.stdout.lower()
        assert _saved(selected, "G17", "J17") == (actual, "CMM")


def test_cli_pair_confirmation_and_test_only_are_recorded(tmp_path):
    def clear_drawing(_workbook, sheet):
        sheet["B3"] = None

    form = make_workbook(tmp_path / "job.xlsx", mutate=clear_drawing)
    report = make_pdf(tmp_path / "inspection.pdf")
    baseline = tmp_path / "unconfirmed.xlsx"
    assert _cli(form, (report,), baseline).returncode == 2
    assert _saved(baseline, "G17") == (None,)

    confirmed = tmp_path / "confirmed.xlsx"
    result = _cli(form, (report,), confirmed, "--confirm-pairing", "--test-only",
                  "--decision-reference", "SYN-PAIR-001")
    assert result.returncode == 0, result.stderr
    assert "SYN-PAIR-001" in result.stdout and "TEST ONLY" in result.stdout
    assert _saved(confirmed, "G17", "J17") == ("10.0042", "CMM")
    inherited = desktop.transfer_with_options(confirmed, (report,), options=TransferOptions(pairing_confirmed=True))
    assert inherited.test_only
    assert inherited.output_path.name == "confirmed-TEST_ONLY-CMM-draft.xlsx"


def test_cli_mm_option_does_not_override_printed_units(tmp_path):
    form = make_workbook(tmp_path / "job.xlsx")
    report = make_pdf(tmp_path / "imperial.pdf", header_overrides={"units": "inch"})
    output = tmp_path / "draft.xlsx"

    result = _cli(form, (report,), output, "--units-mm")

    assert result.returncode == 2
    assert "UNIT_CONFLICT" in result.stdout
    assert _saved(output, "G17", "J17") == (None, None)


def test_cli_explicit_units_and_reporting_conventions_change_saved_cells(tmp_path):
    def use_slots(_workbook, sheet):
        sheet["B6"] = None
        sheet["C18"], sheet["C22"] = "13A", "13B"
        sheet["E22"], sheet["F22"] = sheet["E18"].value, sheet["F18"].value

    form = make_workbook(tmp_path / "job.xlsx", mutate=use_slots)
    report = make_pdf(tmp_path / "inspection.pdf", record_overrides={
        0: {"nominal": "-10.000", "actual": "-10.0042", "deviation": "-0.0042", "upper": "+0.000", "lower": "-0.010"},
    })
    unchanged = tmp_path / "raw.xlsx"
    result = _cli(form, (report,), unchanged, "--units-mm")
    assert result.returncode == 0, result.stderr
    assert _saved(unchanged, "G17", "G18", "G22") == ("-10.0042", None, None)

    converted = tmp_path / "chosen-conventions.xlsx"
    result = _cli(form, (report,), converted, "--units-mm", "--scalar-magnitude", "--reporting-slots")
    assert result.returncode == 0, result.stderr
    assert _saved(converted, "G17", "G18", "G22") == ("10.0042", "5.0040", "5.0060")


def test_desktop_reports_source_based_method_and_preserves_nonconformance_and_comments(tmp_path):
    form = make_group_pass_workbook(tmp_path / "job.xlsx")
    report = make_group_pass_report(tmp_path / "inspection.pdf", first_payload="PASS X3")

    outcome = desktop.transfer_with_options(form, (report,))

    assert not outcome.blocked
    assert _saved(outcome.output_path, "G22", "J22", "M22", "N22") == ("CONFORMS", "Thread Gauge", None, None)


def test_package_partial_target_is_visible_via_both_interfaces(tmp_path):
    def add_compound_requirement(_workbook, sheet):
        sheet["E17"] = "Diameter/Depth"

    form = make_workbook(tmp_path / "job.xlsx", mutate=add_compound_requirement)
    report = make_pdf(tmp_path / "inspection.pdf")
    outcome = desktop.transfer_with_options(form, (report,))
    result = _cli(form, (report,), tmp_path / "cli.xlsx")

    assert result.returncode == 0, result.stderr
    assert _saved(outcome.output_path, "G17") == ("10.0042",)
    for summary in (desktop._format_outcome(outcome), result.stdout):
        assert "1 partial target" in summary
        assert "INCOMPLETE" in summary


@pytest.mark.parametrize("contents", ['{"pairing_confirmed": "false"}', '{"selected_article":'])
def test_bad_options_file_fails_before_saving(tmp_path, contents):
    form = make_workbook(tmp_path / "job.xlsx")
    report = make_pdf(tmp_path / "inspection.pdf")
    profile = tmp_path / "options.json"
    profile.write_text(contents, encoding="utf-8")
    output = tmp_path / "draft.xlsx"

    with pytest.raises(ValueError, match="options.json"):
        desktop.transfer_with_options(form, (report,), output, options_path=profile)
    result = _cli(form, (report,), output, "--options", str(profile))
    assert result.returncode == 2
    assert "options.json" in result.stderr and "Traceback" not in result.stderr
    assert not output.exists()


def test_explicit_article_and_reference_override_profile_fields(tmp_path):
    form = make_workbook(tmp_path / "job.xlsx")
    report = make_pdf(tmp_path / "inspection.pdf")
    profile = tmp_path / "options.json"
    profile.write_text('{"selected_article": "unavailable", "reference": "FILE-REF", "test_only": true}',
                       encoding="utf-8")
    with pytest.raises(ValueError, match="options or options_path"):
        desktop.transfer_with_options(form, (report,), options=TransferOptions(), options_path=profile)

    output = tmp_path / "explicit.xlsx"
    result = _cli(form, (report,), output, "--options", str(profile), "--article", "SYN-001",
                  "--decision-reference", "CLI-REF")
    assert result.returncode == 0, result.stderr
    assert "TEST ONLY" in result.stdout and "CLI-REF" in result.stdout and "FILE-REF" not in result.stdout
    assert _saved(output, "G17", "J17") == ("10.0042", "CMM")


def test_legacy_cli_retains_strict_ambiguity_and_rejects_package_controls(tmp_path):
    form = make_workbook(tmp_path / "job.xlsx")
    report = make_pdf(tmp_path / "inspection.pdf")
    output = tmp_path / "legacy.xlsx"

    result = _cli(form, (report,), output, "--legacy-strict")
    assert result.returncode == 0, result.stderr
    assert _saved(output, "G17", "G18") == ("10.0042", None)

    rejected = tmp_path / "rejected.xlsx"
    assert _cli(form, (report, report), rejected, "--legacy-strict").returncode == 2
    assert _cli(form, (report,), rejected, "--legacy-strict", "--confirm-pairing").returncode == 2
    assert not rejected.exists()


@pytest.mark.parametrize("mode", ["approved", "review", "error"])
@pytest.mark.parametrize("changed_row", [1, 2], ids=["workbook", "reports"])
def test_two_picker_desktop_runs_without_questions_and_invalidates_open(monkeypatch, tmp_path, changed_row, mode):
    """Use the real worker/controller/writer; fake only native Tk and OS opening."""
    import time
    from collections import deque

    class Variable:
        def __init__(self, value=""):
            self.value=value;self.callbacks=[]
        def get(self):return self.value
        def set(self,value):
            self.value=value
            for callback in self.callbacks:callback()
        def trace_add(self,_mode,callback):self.callbacks.append(callback)

    def missing(_,sheet):sheet["B3"]=None;sheet["B6"]=None
    form=make_workbook(tmp_path/"job.xlsx",mutate=missing)
    report=make_pdf(tmp_path/"report.pdf")
    tk=Mock();buttons=[];pending=deque()
    def make_button(_parent,*,text,command,**kwargs):
        widget=Mock();buttons.append((text,command,widget));return widget
    tk.StringVar.side_effect=lambda **kw:Variable(kw.get("value",""))
    tk.ttk.Button.side_effect=make_button
    tk.Tk.return_value.after.side_effect=lambda _delay,callback:pending.append(callback)
    monkeypatch.setitem(sys.modules,"tkinter",tk)
    monkeypatch.setenv("AM_CMM_DECISION_STORE",str(tmp_path/"rules"))
    if mode=="approved":
        from hashlib import sha256
        from am_cmm.guided import register_local_rule
        options=TransferOptions(pairing_confirmed=True,dimensional_units="mm",test_only=True,
            reference="SYN-DESKTOP-AUTO",workbook_sha256=sha256(form.read_bytes()).hexdigest(),
            report_sha256s=(sha256(report.read_bytes()).hexdigest(),))
        register_local_rule(form,(report,),options,label="Checked synthetic job",store_dir=tmp_path/"rules")
    if mode=="error":report.unlink()
    def ask(*_):pytest.fail("Automatic desktop must not display a question")
    tk.Toplevel.side_effect=ask
    monkeypatch.setattr(desktop,"_ask_question",ask,raising=False)
    opened=[];monkeypatch.setattr(desktop,"open_file",lambda path:opened.append(path))

    def picker(row,selection):
        tk.filedialog.askopenfilename.return_value=selection
        tk.filedialog.askopenfilenames.return_value=selection
        next(command for label,command,widget in buttons if label=="Choose…" and widget.grid.call_args.kwargs["row"]==row)()
    def button(label):return next((command,widget) for text,command,widget in buttons if text==label)
    def interact():
        assert len([label for label,_,_ in buttons if label=="Choose…"])==2
        picker(1,str(form));picker(2,(str(report),))
        start,transfer_widget=button("Transfer results");open_draft,open_widget=button("Open draft")
        start();deadline=time.monotonic()+10
        while not(transfer_widget.configure.call_args and transfer_widget.configure.call_args.kwargs.get("state")=="normal"):
            assert time.monotonic()<deadline,"Desktop worker did not publish a result"
            if pending:pending.popleft()()
            time.sleep(.001)
        if mode=="error":
            assert list(tmp_path.glob("*draft*"))==[]
            assert "No draft published" in tk.Text.return_value.insert.call_args.args[1]
            return
        open_draft()
        assert len(opened)==1
        assert _saved(opened[0],"G17","J17") == (("10.0042","CMM") if mode=="approved" else (None,None))
        if mode=="review":
            assert "Zero measurement writes" in tk.Text.return_value.insert.call_args.args[1]
        assert _saved(form,"G17","J17")== (None,None)
        if changed_row==1:
            replacement=make_workbook(tmp_path/"next.xlsx")
            picker(1,str(replacement))
        else:
            replacement=make_pdf(tmp_path/"next.pdf")
            picker(2,(str(replacement),))
        assert open_widget.configure.call_args.kwargs["state"]=="disabled"
        open_draft();assert len(opened)==1
    tk.Tk.return_value.mainloop.side_effect=interact
    desktop.run()

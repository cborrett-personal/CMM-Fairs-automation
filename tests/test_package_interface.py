"""Exercise the normal desktop helper and CLI against new local drafts."""

from contextlib import closing
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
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


@pytest.mark.parametrize("changed_row", [1, 2, 3], ids=["workbook", "reports", "options-file"])
def test_desktop_input_change_invalidates_previous_draft(monkeypatch, tmp_path, changed_row):
    """Drive the picker and transfer callbacks without a Tk display."""
    class Variable:
        def __init__(self, value):
            self.value = value
            self.callbacks = []

        def get(self):
            return self.value

        def set(self, value):
            self.value = value
            for callback in self.callbacks:
                callback()

        def trace_add(self, _mode, callback):
            self.callbacks.append(callback)

    buttons = []
    entries = []
    tk = Mock()

    def make_button(_parent, *, text, command, **_kwargs):
        widget = Mock()
        buttons.append((text, command, widget))
        return widget

    def make_entry(_parent, *, textvariable, **_kwargs):
        widget = Mock()
        entries.append((textvariable, widget))
        return widget

    def picker(row, selection):
        tk.filedialog.askopenfilename.return_value = selection
        tk.filedialog.askopenfilenames.return_value = selection
        _, command, _ = next(
            item for item in buttons if item[0] == "Choose…" and item[2].grid.call_args.kwargs["row"] == row
        )
        command()

    def button(label):
        return next((command, widget) for text, command, widget in buttons if text == label)

    def entry(row):
        return next(variable for variable, widget in entries if widget.grid.call_args.kwargs["row"] == row)

    tk.StringVar.side_effect = lambda: Variable("")
    tk.BooleanVar.side_effect = lambda: Variable(False)
    tk.ttk.Button.side_effect = make_button
    tk.ttk.Entry.side_effect = make_entry
    root = tk.Tk.return_value
    root.after.side_effect = lambda _delay, callback: callback()
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setattr(desktop, "Thread", lambda *, target, args, daemon: SimpleNamespace(start=lambda: target(*args)))
    transfer = Mock(return_value=SimpleNamespace(output_path=tmp_path / "previous-draft.xlsx"))
    monkeypatch.setattr(desktop, "transfer_with_options", transfer)
    monkeypatch.setattr(desktop, "_format_outcome", Mock(return_value="Draft saved."))
    open_file = Mock()
    monkeypatch.setattr(desktop, "open_file", open_file)

    original_profile = tmp_path / "profile.json"
    original_profile.write_text('{"pairing_confirmed": true, "reporting_slots": true}', encoding="utf-8")
    replacement_profile = tmp_path / "replacement.json"
    replacement_profile.write_text("{}", encoding="utf-8")

    def interact():
        picker(1, str(tmp_path / "job.xlsx"))
        picker(2, (str(tmp_path / "report.pdf"),))
        picker(3, str(original_profile))
        entry(4).set("701")
        start_transfer, _ = button("Transfer results")
        start_transfer()
        original_options = transfer.call_args.kwargs["options"]
        assert original_options.pairing_confirmed and original_options.reporting_slots
        open_command, open_widget = button("Open draft")
        open_widget.configure.assert_called_with(state="normal")
        open_command()
        open_file.assert_called_once_with(tmp_path / "previous-draft.xlsx")
        open_file.reset_mock()

        replacements = {
            1: str(tmp_path / "next-job.xlsx"),
            2: (str(tmp_path / "next-report.pdf"),),
            3: str(replacement_profile),
        }
        picker(changed_row, replacements[changed_row])
        assert entry(3).get() == (str(replacement_profile) if changed_row == 3 else "")
        if changed_row in (1, 2):
            assert entry(4).get() == ""
        open_widget.configure.assert_called_with(state="disabled")
        open_command()
        open_file.assert_not_called()
        start_transfer()
        current_options = transfer.call_args.kwargs["options"]
        assert not current_options.pairing_confirmed and not current_options.reporting_slots

    root.mainloop.side_effect = interact
    desktop.run()

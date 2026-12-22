"""Small native window over the same transfer service used by the CLI/tests."""

from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
import os
import subprocess
import sys
from threading import Thread

from .packet_models import TransferOptions, load_transfer_options
from .service import transfer


def _new_output(source, *, test_only=False):
    source = Path(source)
    suffix = "-TEST_ONLY-CMM-draft" if test_only else "-CMM-draft"
    candidate = source.with_name(source.stem + suffix + ".xlsx")
    count = 2
    while os.path.lexists(candidate) or os.path.lexists(candidate.with_name(f"{candidate.stem}-sources")):
        candidate = source.with_name(source.stem + suffix + f"-{count}.xlsx")
        count += 1
    return candidate


def transfer_with_record(form_path, pdf_path, output_path=None, *, decision_path=None):
    """One decision-loading boundary shared by desktop and headless workflows."""
    from .quality import load_quality_decision

    decision = load_quality_decision(Path(decision_path)) if decision_path else None
    test_only = bool(decision and decision.purpose == "test-only")
    if output_path is None and not test_only:
        from .workbook import read_form3
        test_only = read_form3(Path(form_path)).test_only
    output = Path(output_path) if output_path is not None else _new_output(
        form_path, test_only=test_only
    )
    return transfer(form_path, pdf_path, output, quality_decision=decision)


def _options_with_overrides(path=None, *, fallback_reference="", **overrides):
    if path is None:
        options = TransferOptions()
    else:
        try:
            options = load_transfer_options(Path(path))
        except (OSError, ValueError) as error:
            raise ValueError(f"Could not load transfer options {path}: {error}") from error
    changes = {name: value for name, value in overrides.items() if value is not None}
    options = replace(options, **changes)
    if fallback_reference and not options.reference and any(
        changes.get(name) for name in ("pairing_confirmed", "dimensional_units", "reporting_slots", "scalar_magnitude")
    ):
        options = replace(options, reference=fallback_reference)
    return options


def transfer_with_options(form_path, report_paths, output_path=None, *, options=None, options_path=None):
    """Prepare one article's package draft using explicit decisions when needed."""
    from .service import transfer_package

    if options is not None and options_path is not None:
        raise ValueError("Provide either options or options_path")
    if options is None:
        options = _options_with_overrides(options_path)
    if not isinstance(options, TransferOptions):
        raise ValueError("Expected TransferOptions")
    form_path = Path(form_path)
    if output_path is None:
        from .workbook import read_form3

        test_only = options.draft_test_only or read_form3(form_path, reporting_groups=True).test_only
        output = _new_output(form_path, test_only=test_only)
    else:
        output = Path(output_path)
    return transfer_package(form_path, report_paths, output, options=options)


def open_file(path):
    """Use the OS file association without passing paths through a shell."""
    path = str(Path(path).resolve())
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def _format_package_outcome(outcome):
    counts = outcome.coverage
    validation = outcome.validation_review_count
    status = counts.get("status", "INCOMPLETE")
    if validation or any(counts[key] for key in ("partial_targets", "unresolved_targets", "source_absent_targets")):
        status = "INCOMPLETE"
    if outcome.output_path is None:
        lead = "No draft saved."
    elif outcome.blocked:
        lead = "Review-only draft. Zero measurement writes."
    else:
        lead = "Draft saved."
    if outcome.test_only:
        lead = "TEST ONLY — Quality confirmation pending. " + lead
    lines = [
        lead,
        f"Transfer coverage {status}.",
        f"{counts['target_rows']} target rows across {counts['result_cells']} Result cells. "
        f"{counts['transferred_targets']} transferred, {counts['partial_targets']} partial targets, "
        f"{counts['existing_targets']} existing, {counts['unresolved_targets']} held, "
        f"{counts['source_absent_targets']} source absent.",
        f"{counts['source_items']} source items. {counts['selected_readings']} selected readings "
        f"from {counts['unique_selected_sources']} unique sources.",
        f"{counts['grouped_unassigned_sources']} associated but unassigned sources, "
        f"{counts['orphan_sources']} orphans, {counts['marker_sources']} report markers.",
        f"{validation} written targets need review. {outcome.out_of_tolerance} out of tolerance.",
    ]
    if counts.get("list_targets"):
        lines.append(f"Ordered lists written to {counts['list_targets']} Result cells.")
    if counts["other_article_sources"]:
        lines.append(f"{counts['other_article_sources']} sources belong to other articles.")
    lines.extend(outcome.messages)
    if outcome.output_path is not None:
        lines.extend(("", f"Saved to {outcome.output_path}", "A&M review and sign-off required. See CMM Review."))
    return "\n".join(lines)


def _format_outcome(outcome):
    coverage = getattr(outcome, "coverage", {})
    if "result_cells" in coverage:
        return _format_package_outcome(outcome)
    lead = "Review-only draft: zero measurement writes." if outcome.blocked else "Draft ready."
    if not outcome.blocked and coverage:
        lead = f"Draft ready — transfer coverage {coverage['status']}."
    if getattr(outcome, 'test_only', False):
        lead = "TEST ONLY — " + lead + " Quality confirmation pending; not for production or sign-off."
    return "\n".join((
        lead, *outcome.messages, "", f"Saved: {outcome.output_path}",
        "A&M review and sign-off required. See CMM Review.",
    ))


def run():
    # Deferred import keeps the CLI usable on headless Python installations.
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("CMM to FAIR — draft transfer")
    root.minsize(840, 610)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    frame = ttk.Frame(root, padding=18)
    frame.grid(sticky="nsew")
    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(8, weight=1)
    ttk.Label(frame, text="Transfer CMM results to a draft Form 3", font=("TkDefaultFont", 14, "bold")).grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 14))
    workbook, report_display, profile = tk.StringVar(), tk.StringVar(), tk.StringVar()
    article, reference = tk.StringVar(), tk.StringVar()
    pairing, units, slots, magnitude, test_only = (tk.BooleanVar() for _ in range(5))
    events = Queue()
    state = {"busy": False, "output": None, "reports": ()}
    controls = []

    def reset_input_decisions():
        profile.set("")
        article.set("")
        reference.set("")
        for decision in (pairing, units, slots, magnitude, test_only):
            decision.set(False)

    def select_file(variable, suffix, title):
        path = filedialog.askopenfilename(
            parent=root, title=title, filetypes=[(suffix.upper() + " files", "*." + suffix)],
        )
        if path and path != variable.get():
            if variable is workbook:
                reset_input_decisions()
            variable.set(path)

    def select_reports():
        paths = filedialog.askopenfilenames(parent=root, title="CMM reports", filetypes=[("PDF files", "*.pdf")])
        if paths and paths != state["reports"]:
            reset_input_decisions()
            state["reports"] = paths
            report_display.set(", ".join(Path(path).name for path in paths))

    for row, label, variable, choose in (
        (1, "Form 3 workbook", workbook, lambda: select_file(workbook, "xlsx", "Form 3 workbook")),
        (2, "CMM reports", report_display, select_reports),
        (3, "Transfer options (optional)", profile, lambda: select_file(profile, "json", "Transfer options")),
    ):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(frame, textvariable=variable, state="readonly").grid(row=row, column=1, sticky="ew", pady=5)
        button = ttk.Button(frame, text="Choose…", command=choose)
        button.grid(row=row, column=2, padx=(10, 0), pady=5)
        controls.append(button)
    clear = ttk.Button(frame, text="Clear", command=lambda: profile.set(""))
    clear.grid(row=3, column=3, padx=(8, 0), pady=5)
    controls.append(clear)

    for row, label, variable in ((4, "Article", article), (6, "Decision reference (optional)", reference)):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
        entry = ttk.Entry(frame, textvariable=variable)
        entry.grid(row=row, column=1, sticky="ew", pady=5)
        controls.append(entry)
    ttk.Label(frame, text="For multiple articles, enter one labelled report serial or an article name from the options file.").grid(
        row=5, column=0, columnspan=4, sticky="w", pady=(0, 5),
    )
    decisions = ttk.Frame(frame)
    decisions.grid(row=7, column=0, columnspan=4, sticky="w", pady=(8, 0))
    for index, (label, variable) in enumerate((
        ("Confirm the workbook and reports belong together", pairing),
        ("Use mm where units are absent", units),
        ("Confirm repeated readings use reporting slots", slots),
        ("Use positive size for signed scalar lengths", magnitude),
        ("Label the draft TEST ONLY", test_only),
    )):
        checkbox = ttk.Checkbutton(decisions, text=label, variable=variable)
        checkbox.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 18), pady=3)
        controls.append(checkbox)

    status_frame = ttk.Frame(frame)
    status_frame.grid(row=8, column=0, columnspan=4, sticky="nsew", pady=12)
    status_frame.columnconfigure(0, weight=1)
    status_frame.rowconfigure(0, weight=1)
    scroll = ttk.Scrollbar(status_frame, orient="vertical")
    status = tk.Text(status_frame, height=10, wrap="word", state="disabled", width=85, yscrollcommand=scroll.set)
    status.grid(row=0, column=0, sticky="nsew")
    scroll.configure(command=status.yview)
    scroll.grid(row=0, column=1, sticky="ns")

    def show(text):
        status.configure(state="normal")
        status.delete("1.0", "end")
        status.insert("end", text)
        status.configure(state="disabled")

    def update(*_):
        transfer_button.configure(
            state="normal" if workbook.get() and state["reports"] and not state["busy"] else "disabled",
        )

    def input_changed(*_):
        if state["output"] is not None:
            show("File selection changed. Transfer results to prepare a new draft.")
        state["output"] = None
        open_button.configure(state="disabled")
        update()

    def work(form_path, report_paths, profile_path, overrides):
        try:
            options = _options_with_overrides(profile_path, fallback_reference="Desktop selections", **overrides)
            events.put((transfer_with_options(form_path, report_paths, options=options), None))
        except Exception as error:
            events.put((None, str(error)))

    def start():
        state.update(busy=True, output=None)
        open_button.configure(state="disabled")
        for control in controls:
            control.state(["disabled"])
        update()
        show("Checking the files and preparing a new draft…")
        overrides = {
            "selected_article": article.get().strip() or None,
            "reference": reference.get().strip() or None,
            "pairing_confirmed": pairing.get() or None,
            "dimensional_units": "mm" if units.get() else None,
            "reporting_slots": slots.get() or None,
            "scalar_magnitude": magnitude.get() or None,
            "test_only": test_only.get() or None,
        }
        args = (Path(workbook.get()), state["reports"], profile.get() or None, overrides)
        Thread(target=work, args=args, daemon=True).start()
        root.after(100, poll)

    def poll():
        try:
            outcome, error = events.get_nowait()
        except Empty:
            root.after(100, poll)
            return
        state["busy"] = False
        for control in controls:
            control.state(["!disabled"])
        update()
        if error:
            show("No draft published. " + error)
            return
        state["output"] = outcome.output_path
        if outcome.output_path is not None:
            open_button.configure(state="normal")
        show(_format_outcome(outcome))

    def open_draft():
        if state["output"] is None:
            return
        try:
            open_file(state["output"])
        except OSError as error:
            messagebox.showerror("Could not open draft", str(error), parent=root)

    transfer_button = ttk.Button(frame, text="Transfer results", command=start, state="disabled")
    transfer_button.grid(row=9, column=1, sticky="w")
    open_button = ttk.Button(frame, text="Open draft", command=open_draft, state="disabled")
    open_button.grid(row=9, column=2)
    for selection in (workbook, report_display, profile):
        selection.trace_add("write", input_changed)
    show("Select a partially populated Form 3 XLSX and one or more GEOPAK PDFs.")
    root.mainloop()

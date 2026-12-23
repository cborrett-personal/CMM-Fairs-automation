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
from .guided import transfer_guided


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
        f"{counts['existing_targets']} existing retained for review, {counts['unresolved_targets']} held, "
        f"{counts['source_absent_targets']} source absent.",
        f"{counts['source_items']} source items. {counts['selected_readings']} selected readings "
        f"from {counts['unique_selected_sources']} unique sources.",
        f"{counts['grouped_unassigned_sources']} associated but unassigned sources, "
        f"{counts['orphan_sources']} orphans, {counts['marker_sources']} report markers.",
        f"{validation} written targets need review. {outcome.out_of_tolerance} out of tolerance.",
    ]
    if counts.get("replaced_targets"):
        lines.append(f"{counts['replaced_targets']} Results replaced previous entries; before/after values are in CMM Review.")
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


def _ask_question(parent, question):
    """Show a choice on the Tk thread; no option is accepted by default."""
    import tkinter as tk
    from tkinter import ttk

    dialog = tk.Toplevel(parent)
    dialog.title(question.title)
    dialog.transient(parent)
    dialog.geometry("800x580")
    dialog.minsize(640, 440)
    dialog.columnconfigure(0, weight=1)
    dialog.rowconfigure(1, weight=1)
    ttk.Label(dialog, text=question.title, font=("TkDefaultFont", 13, "bold")).grid(
        row=0, column=0, sticky="w", padx=18, pady=(16, 10))
    detail = ttk.Frame(dialog)
    detail.grid(row=1, column=0, sticky="nsew", padx=18)
    detail.columnconfigure(0, weight=1)
    detail.rowconfigure(0, weight=1)
    scroll = ttk.Scrollbar(detail, orient="vertical")
    text = tk.Text(detail, wrap="word", height=9, width=75, yscrollcommand=scroll.set)
    text.insert("1.0", question.detail)
    text.configure(state="disabled")
    text.grid(row=0, column=0, sticky="nsew")
    scroll.configure(command=text.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    choice = tk.StringVar(value="__no_choice__")
    result = [None]

    def finish(value=None):
        result[0] = value
        dialog.destroy()

    def accept():
        if choice.get() in dict(question.choices):
            finish(choice.get())

    choices = ttk.Frame(dialog)
    choices.grid(row=2, column=0, sticky="ew", padx=18, pady=10)
    for row, (value, label) in enumerate(question.choices):
        tk.Radiobutton(
            choices, text=label, value=value, variable=choice, anchor="w",
            justify="left", wraplength=710,
            command=lambda: proceed.configure(state="normal"),
        ).grid(row=row, column=0, sticky="w", pady=4)
    actions = ttk.Frame(dialog)
    actions.grid(row=3, column=0, sticky="e", padx=18, pady=(0, 16))
    ttk.Button(actions, text="Cancel transfer", command=finish).grid(row=0, column=0, padx=8)
    proceed = ttk.Button(actions, text="Continue", command=accept, state="disabled")
    proceed.grid(row=0, column=1)
    dialog.protocol("WM_DELETE_WINDOW", finish)
    dialog.bind("<Escape>", lambda _event: finish())
    dialog.bind("<Return>", lambda _event: accept())
    dialog.wait_visibility()
    dialog.grab_set()
    dialog.focus_set()
    parent.wait_window(dialog)
    return result[0]


def run():
    # Deferred import keeps the CLI usable on headless Python installations.
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("CMM to FAIR — draft transfer")
    root.minsize(840, 480)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    frame = ttk.Frame(root, padding=18)
    frame.grid(sticky="nsew")
    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(4, weight=1)
    ttk.Label(frame, text="Transfer CMM results to a draft Form 3", font=("TkDefaultFont", 14, "bold")).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 14))
    workbook, report_display = tk.StringVar(), tk.StringVar()
    events = Queue()
    state = {"busy": False, "output": None, "reports": (), "dialog_error": None}
    controls = []

    def select_workbook():
        path = filedialog.askopenfilename(parent=root, title="Form 3 workbook", filetypes=[("XLSX files", "*.xlsx")])
        if path:
            workbook.set(path)

    def select_reports():
        paths = filedialog.askopenfilenames(parent=root, title="CMM reports", filetypes=[("PDF files", "*.pdf")])
        if paths:
            state["reports"] = tuple(paths)
            report_display.set(", ".join(Path(path).name for path in paths))

    for row, label, variable, choose in (
        (1, "Form 3 workbook", workbook, select_workbook),
        (2, "CMM reports", report_display, select_reports),
    ):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(frame, textvariable=variable, state="readonly").grid(row=row, column=1, sticky="ew", pady=5)
        button = ttk.Button(frame, text="Choose…", command=choose)
        button.grid(row=row, column=2, padx=(10, 0), pady=5)
        controls.append(button)
    ttk.Label(frame, text="Click Transfer results. The app will ask about missing information before saving.").grid(
        row=3, column=0, columnspan=3, sticky="w", pady=(8, 4))
    status_frame = ttk.Frame(frame)
    status_frame.grid(row=4, column=0, columnspan=3, sticky="nsew", pady=12)
    status_frame.columnconfigure(0, weight=1)
    status_frame.rowconfigure(0, weight=1)
    scroll = ttk.Scrollbar(status_frame, orient="vertical")
    status = tk.Text(status_frame, height=11, wrap="word", state="disabled", width=85, yscrollcommand=scroll.set)
    status.grid(row=0, column=0, sticky="nsew")
    scroll.configure(command=status.yview)
    scroll.grid(row=0, column=1, sticky="ns")

    def show(text):
        status.configure(state="normal")
        status.delete("1.0", "end")
        status.insert("end", text)
        status.configure(state="disabled")

    def update():
        transfer_button.configure(state="normal" if workbook.get() and state["reports"] and not state["busy"] else "disabled")

    def input_changed(*_):
        if state["output"] is not None:
            show("File selection changed. Transfer results to check these inputs and prepare a new draft.")
        state["output"] = None
        open_button.configure(state="disabled")
        update()

    def ask_worker(question):
        replies = Queue()
        events.put(("question", question, replies))
        return replies.get()

    def work(form_path, report_paths):
        try:
            result = transfer_guided(form_path, report_paths, ask_worker)
            events.put(("done", result, None))
        except Exception as error:
            events.put(("done", None, str(error)))

    def start():
        if state["busy"]:
            return
        state.update(busy=True, output=None, dialog_error=None)
        open_button.configure(state="disabled")
        for control in controls:
            control.state(["disabled"])
        update()
        show("Checking the selected files. Any missing facts or saved rules will appear in a confirmation window…")
        Thread(target=work, args=(Path(workbook.get()), state["reports"]), daemon=True).start()
        root.after(100, poll)

    def poll():
        try:
            kind, result, extra = events.get_nowait()
        except Empty:
            root.after(100, poll)
            return
        if kind == "question":
            try:
                answer = _ask_question(root, result)
            except Exception as error:
                answer = None
                state["dialog_error"] = str(error)
            extra.put(answer)
            root.after(100, poll)
            return
        state["busy"] = False
        for control in controls:
            control.state(["!disabled"])
        update()
        if extra:
            show("No draft published. " + extra)
        elif result is None:
            if state["dialog_error"]:
                show("No draft saved. The confirmation window could not be displayed: " + state["dialog_error"])
            else:
                show("Transfer cancelled. No draft was saved. Select the files and try again when ready.")
        else:
            state["output"] = result.output_path
            if result.output_path is not None:
                open_button.configure(state="normal")
            show(_format_outcome(result))

    def open_draft():
        if state["output"] is None:
            return
        try:
            open_file(state["output"])
        except OSError as error:
            messagebox.showerror("Could not open draft", str(error), parent=root)

    transfer_button = ttk.Button(frame, text="Transfer results", command=start, state="disabled")
    transfer_button.grid(row=5, column=1, sticky="w")
    open_button = ttk.Button(frame, text="Open draft", command=open_draft, state="disabled")
    open_button.grid(row=5, column=2)
    for selection in (workbook, report_display):
        selection.trace_add("write", input_changed)
    show("Select the populated Form 3 and its CMM reports, then click Transfer results. Your originals stay unchanged.")
    root.mainloop()

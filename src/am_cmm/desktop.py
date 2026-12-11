"""Small native window over the same transfer service used by the CLI/tests."""

from pathlib import Path
from queue import Empty, Queue
import os
import subprocess
import sys
from threading import Thread

from .service import transfer


def _new_output(source, *, test_only=False):
    source = Path(source)
    suffix = "-TEST_ONLY-CMM-draft" if test_only else "-CMM-draft"
    candidate = source.with_name(source.stem + suffix + ".xlsx")
    count = 2
    while candidate.exists():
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


def open_file(path):
    """Use the OS file association without passing paths through a shell."""
    path = str(Path(path).resolve())
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def _format_outcome(outcome):
    lead = "Review-only draft: zero measurement writes." if outcome.blocked else "Draft ready."
    coverage = getattr(outcome, 'coverage', {})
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
    root.minsize(840, 450)
    root.columnconfigure(0, weight=1)
    frame = ttk.Frame(root, padding=18)
    frame.grid(sticky="nsew")
    frame.columnconfigure(1, weight=1)
    ttk.Label(frame, text="Transfer CMM results to a draft Form 3", font=("TkDefaultFont", 14, "bold")).grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 14))
    workbook, report, decision = tk.StringVar(), tk.StringVar(), tk.StringVar()
    events = Queue()
    state = {"busy": False, "output": None}
    selectors = []

    def select(variable, suffix, title):
        path = filedialog.askopenfilename(parent=root, title=title, filetypes=[(suffix.upper() + " files", "*." + suffix)])
        if path:
            variable.set(path)

    for row, label, variable, suffix in (
        (1, "Form 3 workbook", workbook, "xlsx"), (2, "CMM report", report, "pdf"),
        (3, "Decision / TEST ONLY record (optional)", decision, "json"),
    ):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(frame, textvariable=variable, state="readonly").grid(row=row, column=1, sticky="ew", pady=5)
        button = ttk.Button(frame, text="Choose…", command=lambda v=variable, s=suffix, t=label: select(v, s, t))
        button.grid(row=row, column=2, padx=(10, 0), pady=5)
        selectors.append(button)
    clear = ttk.Button(frame, text="Clear", command=lambda: decision.set(""))
    clear.grid(row=3, column=3, padx=(8, 0), pady=5)
    selectors.append(clear)

    status_frame = ttk.Frame(frame)
    status_frame.grid(row=6, column=0, columnspan=4, sticky="ew", pady=12)
    status_frame.columnconfigure(0, weight=1)
    scroll = ttk.Scrollbar(status_frame, orient="vertical")
    status = tk.Text(status_frame, height=10, wrap="word", state="disabled", width=85, yscrollcommand=scroll.set)
    status.grid(row=0, column=0, sticky="ew")
    scroll.configure(command=status.yview)
    scroll.grid(row=0, column=1, sticky="ns")

    def show(text):
        status.configure(state="normal")
        status.delete("1.0", "end")
        status.insert("end", text)
        status.configure(state="disabled")

    def update(*_):
        transfer_button.configure(state="normal" if workbook.get() and report.get() and not state["busy"] else "disabled")

    def work(form_path, pdf_path, decision_path):
        try:
            events.put((transfer_with_record(form_path, pdf_path, decision_path=decision_path), None))
        except Exception as error:
            events.put((None, str(error)))

    def start():
        state.update(busy=True, output=None)
        open_button.configure(state="disabled")
        for button in selectors:
            button.configure(state="disabled")
        update()
        show("Checking the files and preparing a new draft…")
        form_path, pdf_path = Path(workbook.get()), Path(report.get())
        Thread(target=work, args=(form_path, pdf_path, decision.get()), daemon=True).start()
        root.after(100, poll)

    def poll():
        try:
            outcome, error = events.get_nowait()
        except Empty:
            root.after(100, poll)
            return
        state["busy"] = False
        for button in selectors:
            button.configure(state="normal")
        update()
        if error:
            show("No draft published. " + error)
            return
        state["output"] = outcome.output_path
        open_button.configure(state="normal")
        show(_format_outcome(outcome))

    def open_draft():
        try:
            open_file(state["output"])
        except OSError as error:
            messagebox.showerror("Could not open draft", str(error), parent=root)

    transfer_button = ttk.Button(frame, text="Transfer results", command=start, state="disabled")
    transfer_button.grid(row=4, column=1, sticky="w", pady=(14, 0))
    open_button = ttk.Button(frame, text="Open draft", command=open_draft, state="disabled")
    open_button.grid(row=4, column=2, pady=(14, 0))
    ttk.Label(frame, text="Supported GEOPAK measurements. A&M retains review and sign-off.").grid(
        row=5, column=0, columnspan=4, sticky="w", pady=(12, 0))
    workbook.trace_add("write", update)
    report.trace_add("write", update)
    show("Select a partially populated Form 3 XLSX and a supported text-based GEOPAK PDF.")
    root.mainloop()

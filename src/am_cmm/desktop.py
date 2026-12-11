"""Small native window over the same transfer service used by the CLI/tests."""

from pathlib import Path
from queue import Empty, Queue
import os
import subprocess
import sys
from threading import Thread

from .service import transfer


def _new_output(source):
    source = Path(source)
    candidate = source.with_name(source.stem + "-CMM-draft.xlsx")
    count = 2
    while candidate.exists():
        candidate = source.with_name(f"{source.stem}-CMM-draft-{count}.xlsx")
        count += 1
    return candidate


def open_file(path):
    """Use the OS file association without passing paths through a shell."""
    path = str(Path(path).resolve())
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def _format_outcome(outcome):
    lead = "Review-only draft: zero measurement writes." if outcome.blocked else "Draft ready."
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
    root.minsize(660, 340)
    root.columnconfigure(0, weight=1)
    frame = ttk.Frame(root, padding=18)
    frame.grid(sticky="nsew")
    frame.columnconfigure(1, weight=1)
    ttk.Label(frame, text="Transfer CMM results to a draft Form 3", font=("TkDefaultFont", 14, "bold")).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 14))
    workbook, report = tk.StringVar(), tk.StringVar()
    events = Queue()
    state = {"busy": False, "output": None}
    selectors = []

    def select(variable, suffix, title):
        path = filedialog.askopenfilename(parent=root, title=title, filetypes=[(suffix.upper() + " files", "*." + suffix)])
        if path:
            variable.set(path)

    for row, label, variable, suffix in ((1, "Form 3 workbook", workbook, "xlsx"), (2, "CMM report", report, "pdf")):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(frame, textvariable=variable, state="readonly").grid(row=row, column=1, sticky="ew", pady=5)
        button = ttk.Button(frame, text="Choose…", command=lambda v=variable, s=suffix, t=label: select(v, s, t))
        button.grid(row=row, column=2, padx=(10, 0), pady=5)
        selectors.append(button)

    status = tk.Text(frame, height=8, wrap="word", state="disabled", width=75)
    status.grid(row=5, column=0, columnspan=3, sticky="ew", pady=12)

    def show(text):
        status.configure(state="normal")
        status.delete("1.0", "end")
        status.insert("end", text)
        status.configure(state="disabled")

    def update(*_):
        transfer_button.configure(state="normal" if workbook.get() and report.get() and not state["busy"] else "disabled")

    def work(form_path, pdf_path, output):
        try:
            events.put((transfer(form_path, pdf_path, output), None))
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
        Thread(target=work, args=(form_path, pdf_path, _new_output(form_path)), daemon=True).start()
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
    transfer_button.grid(row=3, column=1, sticky="w", pady=(14, 0))
    open_button = ttk.Button(frame, text="Open draft", command=open_draft, state="disabled")
    open_button.grid(row=3, column=2, pady=(14, 0))
    ttk.Label(frame, text="Verified GEOPAK diameters and single distances. A&M retains review and sign-off.").grid(
        row=4, column=0, columnspan=3, sticky="w", pady=(12, 0))
    workbook.trace_add("write", update)
    report.trace_add("write", update)
    show("Select a partially populated Form 3 XLSX and a supported text-based GEOPAK PDF.")
    root.mainloop()

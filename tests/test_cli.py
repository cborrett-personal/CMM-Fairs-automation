"""Exercise the installed module boundary, not a mocked transfer."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_help_runs_without_starting_desktop():
    result = subprocess.run([sys.executable, "-m", "am_cmm", "--help"], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0
    assert "transfer" in result.stdout.lower()


def test_cli_normal_transfer_uses_two_real_synthetic_inputs(tmp_path):
    output = tmp_path / "draft.xlsx"
    result = subprocess.run(
        [sys.executable, "-m", "am_cmm", "transfer", "--legacy-strict", "--form3", "tests/fixtures/form3-candidate.xlsx",
         "--report", "tests/fixtures/geopak.pdf", "--output", str(output)],
        capture_output=True, text=True, cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert output.is_file()
    assert "1 transferred" in result.stdout


def test_cli_missing_input_is_clear_and_does_not_publish(tmp_path):
    output = tmp_path / "draft.xlsx"
    result = subprocess.run(
        [sys.executable, "-m", "am_cmm", "transfer", "--form3", str(tmp_path / "missing.xlsx"),
         "--report", "tests/fixtures/geopak.pdf", "--output", str(output)],
        capture_output=True, text=True, cwd=ROOT,
    )
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert not output.exists()

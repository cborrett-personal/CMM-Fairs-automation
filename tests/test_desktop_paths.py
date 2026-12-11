from pathlib import Path


def test_default_draft_path_does_not_replace_an_existing_draft(tmp_path):
    from am_cmm.desktop import _new_output

    source = tmp_path / "Form 3.xlsx"
    first = tmp_path / "Form 3-CMM-draft.xlsx"
    first.write_bytes(b"existing draft")
    assert _new_output(source) == tmp_path / "Form 3-CMM-draft-2.xlsx"
    assert first.read_bytes() == b"existing draft"

"""The desktop helper and CLI use the same explicit decision-file workflow."""
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import subprocess,sys
from openpyxl import load_workbook
import pytest
from am_cmm.quality import QualityDecision
from am_cmm import desktop
ROOT=Path(__file__).resolve().parents[1]


def inputs(tmp_path):
    source=tmp_path/'job.xlsx';pdf=tmp_path/'report.pdf'
    copyfile(ROOT/'tests/fixtures/form3-candidate.xlsx',source);copyfile(ROOT/'tests/fixtures/geopak.pdf',pdf)
    record=tmp_path/'decision.json'
    d=QualityDecision(sha256(source.read_bytes()).hexdigest(),sha256(pdf.read_bytes()).hexdigest(),'SYN-TEST-UI',dimensional_units='mm',purpose='test-only')
    record.write_text(json.dumps(asdict(d)))
    return source,pdf,record


def test_desktop_helper_loads_record_and_produces_prominent_saved_test_scope(tmp_path):
    source,pdf,record=inputs(tmp_path)
    out=desktop.transfer_with_record(source,pdf,decision_path=record)
    assert out.test_only and not out.blocked and out.transferred==1
    assert 'TEST_ONLY' in out.output_path.name
    assert 'TEST ONLY' in desktop._format_outcome(out) and 'pending' in desktop._format_outcome(out).lower()
    b=load_workbook(out.output_path)
    assert b['CMM Review']['A1'].value.startswith('TEST ONLY')
    assert 'TEST_ONLY' in b['CMM Review']['A6'].value
    assert b['AS9102 Form 3']['G17'].value=='10.0042'
    assert b['AS9102 Form 3']['J17'].value=='CMM'
    assert any('Quality confirmation PENDING' in str(row)for row in b['CMM Review'].values)
    assert not any('serial pair confirmed' in str(row) or 'dimensional units confirmed' in str(row)for row in b['CMM Review'].values)
    b.close()
    renamed=tmp_path/'renamed.xlsx';copyfile(out.output_path,renamed)
    inherited=desktop.transfer_with_record(renamed,pdf)
    assert inherited.test_only and inherited.output_path.name=='renamed-TEST_ONLY-CMM-draft.xlsx'


def test_ordinary_two_file_desktop_helper_and_collision_names_are_preserved(tmp_path):
    source,pdf,_=inputs(tmp_path)
    out=desktop.transfer_with_record(source,pdf)
    assert out.transferred==1 and not out.test_only
    assert out.output_path.name=='job-CMM-draft.xlsx'
    next_out=desktop.transfer_with_record(source,pdf)
    assert next_out.output_path.name=='job-CMM-draft-2.xlsx'


@pytest.mark.parametrize('bad',['stale','malformed'])
def test_invalid_desktop_record_publishes_no_draft(tmp_path,bad):
    source,pdf,record=inputs(tmp_path)
    if bad=='stale':
        data=json.loads(record.read_text());data['workbook_sha256']='0'*64;record.write_text(json.dumps(data))
    else:record.write_text('{broken json')
    with pytest.raises(ValueError):desktop.transfer_with_record(source,pdf,decision_path=record)
    assert sorted(p.name for p in tmp_path.glob('*.xlsx'))==['job.xlsx']


def test_cli_test_scope_is_prominent_and_saved_output_agrees(tmp_path):
    source,pdf,record=inputs(tmp_path);out=tmp_path/'TEST_ONLY-draft.xlsx'
    result=subprocess.run([sys.executable,'-m','am_cmm','transfer','--form3',str(source),'--report',str(pdf),'--output',str(out),'--quality-decision',str(record)],capture_output=True,text=True,cwd=ROOT)
    assert result.returncode==0,result.stderr
    assert 'TEST ONLY' in result.stdout.splitlines()[0]
    assert 'pending' in result.stdout.lower()
    b=load_workbook(out);assert b['CMM Review']['A1'].value.startswith('TEST ONLY');b.close()

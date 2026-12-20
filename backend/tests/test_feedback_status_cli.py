"""Операторский write-path на синтетике, без Docker, SSH и реальных обращений."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

SCRIPT=Path(__file__).resolve().parents[2]/'scripts/feedback_reports.py'
spec=importlib.util.spec_from_file_location('feedback_status_cli',SCRIPT)
cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)


def args():
    return cli.parse_args(['--id','3','--set-status','in_progress','--if-status','new'])


def response(**changes):
    result=dict(ok=True,id=3,processing_status='in_progress',processing_updated_at='2026-12-20T17:00:00+00:00',changed=True)
    result.update(changes);return result


@pytest.mark.parametrize('arguments',[
    ['--set-status','closed'],['--id','3','--set-status','closed'],['--id','3','--if-status','new'],
    ['--id','3','--set-status','closed','--if-status','unknown'],
    ['--id','3','--set-status','unknown','--if-status','new'],
    ['--id','3','--set-status','closed','--if-status','new','--kind','problem'],
    ['--id','3','--set-status','closed','--if-status','new','--status','new'],
    ['--id','3','--set-status','closed','--if-status','new','--offset','1'],
])
def test_invalid_or_ambiguous_write_stops_before_docker(arguments,monkeypatch):
    monkeypatch.setattr(cli.subprocess,'run',lambda *a,**k:pytest.fail('Docker не нужен'))
    with pytest.raises(SystemExit) as stopped:cli.main(arguments)
    assert stopped.value.code==2


def test_default_and_status_filtered_reads_remain_readonly():
    for arguments in [[],['--status','new'],['--kind','problem','--status','in_progress']]:
        source=cli.remote_source(cli.parse_args(arguments));ast.parse(source)
        assert 'SET TRANSACTION READ ONLY' in source and 'SET TRANSACTION READ WRITE' not in source
        assert 'commit(' not in source and 'prune_' not in source and 'timeout=30' in source
    assert 'processing_status' in cli.remote_source(cli.parse_args(['--status','closed']))


def test_explicit_write_has_bounded_worker_and_only_id_and_expected_state():
    source=cli.remote_source(args());ast.parse(source)
    assert 'SET TRANSACTION READ WRITE' in source and 'SET TRANSACTION READ ONLY' not in source
    assert 'statement_timeout' in source and 'lock_timeout' in source and 'timeout=30' in source
    assert 'change_feedback_status' in source and 'prune_' not in source
    assert 'comment' not in source and 'input_json' not in source and 'getenv' not in source
    assert 'expected_status' in source and 'report_id' in source


@pytest.mark.parametrize('payload',[
    response(id=4),response(id=True),response(processing_status='closed'),response(changed=1),
    response(processing_updated_at=None),response(processing_updated_at='2026-12-20T17:00:00'),
    response(processing_updated_at='2026-12-20\n17:00:00+00:00'),
    response(comment='synthetic-private'),{'ok':False,'code':'synthetic-private'},
    {'ok':False,'code':'FEEDBACK_NOT_FOUND','id':99},
    {'ok':False,'code':'FEEDBACK_STATUS_CONFLICT'},
])
def test_malformed_write_acknowledgement_is_closed(payload,monkeypatch,capsys):
    calls=[]
    def run(*a,**k):
        calls.append(k);return SimpleNamespace(returncode=0,stdout=json.dumps(payload),stderr='synthetic-private')
    monkeypatch.setattr(cli.subprocess,'run',run)
    assert cli.main(['--id','3','--set-status','in_progress','--if-status','new','--json'])==1
    out=capsys.readouterr();assert 'synthetic-private' not in out.out+out.err
    assert json.loads(out.out)=={'ok':False,'code':'FEEDBACK_STATUS_UNAVAILABLE'}
    assert len(calls)==1 and calls[0]['timeout']==45


@pytest.mark.parametrize('changed',[True,False])
def test_write_and_idempotent_acknowledgements_are_compact(changed,monkeypatch,capsys):
    payload=response(changed=changed)
    monkeypatch.setattr(cli.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout=json.dumps(payload)))
    assert cli.main(['--id','3','--set-status','in_progress','--if-status','new','--json'])==0
    assert json.loads(capsys.readouterr().out)==payload


@pytest.mark.parametrize('payload',[
    {'ok':False,'code':'FEEDBACK_NOT_FOUND'},
    {'ok':False,'code':'FEEDBACK_STATUS_CONFLICT','processing_status':'closed'},
])
def test_business_failures_preserve_closed_code_without_claiming_unavailable(payload,monkeypatch,capsys):
    monkeypatch.setattr(cli.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout=json.dumps(payload)))
    assert cli.main(['--id','3','--set-status','in_progress','--if-status','new','--json'])==1
    assert json.loads(capsys.readouterr().out)==payload


def test_host_timeout_does_not_retry_or_claim_that_write_did_not_happen(monkeypatch,capsys):
    calls=[]
    def blocked(*a,**k):
        calls.append(k['timeout']);raise subprocess.TimeoutExpired('synthetic-private',45)
    monkeypatch.setattr(cli.subprocess,'run',blocked)
    assert cli.main(['--id','3','--set-status','in_progress','--if-status','new'])==1
    captured=capsys.readouterr();assert 'synthetic-private' not in captured.out+captured.err
    assert 'Не удалось подтвердить' in captured.err and calls==[45]


def test_internal_deadline_kills_and_reaps_only_its_worker(tmp_path):
    pidfile=tmp_path/'worker.pid'
    worker='import os,time;from pathlib import Path;Path('+repr(str(pidfile))+').write_text(str(os.getpid()));time.sleep(60)'
    source=cli.STATUS_SUPERVISOR.replace('__WORKER__',repr(worker)).replace('timeout=30','timeout=0.3')
    result=subprocess.run([sys.executable,'-c',source],capture_output=True,text=True,timeout=3)
    assert result.returncode==124 and json.loads(result.stdout)=={'ok':False,'code':'FEEDBACK_STATUS_UNAVAILABLE'}
    pid=int(pidfile.read_text())
    with pytest.raises(ProcessLookupError):os.kill(pid,0)


def test_import_failure_is_closed_before_database_connection():
    worker=cli.STATUS_WORKER.replace('__OPTIONS__',repr(json.dumps({'report_id':3,'status':'closed','expected_status':'new'})))
    prefix='import sys\nclass Reject:\n def find_spec(self,name,*args):\n  if name=="sqlalchemy":raise RuntimeError("synthetic-private-import")\nsys.meta_path.insert(0,Reject())\n'
    result=subprocess.run([sys.executable,'-c',prefix+worker],capture_output=True,text=True,timeout=3)
    assert result.returncode==0 and json.loads(result.stdout)=={'ok':False,'code':'FEEDBACK_STATUS_UNAVAILABLE'}
    assert 'synthetic-private' not in result.stdout+result.stderr

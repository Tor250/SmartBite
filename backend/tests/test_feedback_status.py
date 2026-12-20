"""Изолированная обработка синтетических обращений: права, сроки и атомарная смена."""
from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import Base
from app import feedback_api as api
from app import feedback_status as workflow
from app.models import FeedbackReport, User

NOW=datetime(2026,12,20,17,0,tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine=create_engine('sqlite://')
    event.listen(engine,'connect',lambda connection,_:connection.execute('PRAGMA foreign_keys=ON'))
    Base.metadata.create_all(engine)
    try:
        with Session(engine,autoflush=False,expire_on_commit=False) as session:
            yield session
    finally:
        engine.dispose()


def add(db,**values):
    fields=dict(kind='problem',comment='Синтетическое обращение',created_at=NOW,
                input_json=json.dumps({'products_text':'синтетический скрытый ввод'}))
    fields.update(values)
    record=FeedbackReport(**fields);db.add(record);db.flush();return record


def change(db,record,**values):
    options=dict(report_id=record.id,status='in_progress',expected_status='new',now=NOW)
    options.update(values);return workflow.change_feedback_status(db,**options)


def utc(moment):
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def test_default_and_full_new_in_progress_closed_reopen_path_preserve_original_content(db):
    row=add(db);db.commit()
    assert row.processing_status=='new' and row.processing_updated_at is None
    before=(utc(row.created_at),row.comment,row.input_json,row.kind)
    for previous,target in [('new','in_progress'),('in_progress','closed'),('closed','in_progress')]:
        result=change(db,row,status=target,expected_status=previous)
        assert result.id==row.id and result.processing_status==target and result.changed is True
        db.commit();db.expire_all()
        assert row.processing_status==target
        assert (utc(row.created_at),row.comment,row.input_json,row.kind)==before
    summary=api.list_feedback(db,processing_status='in_progress',now=NOW)
    assert len(summary)==1 and summary[0]['processing_updated_at']==NOW.isoformat()


def test_lost_response_retry_is_idempotent_even_with_original_expected_status(db):
    row=add(db);db.commit();first=change(db,row);db.commit()
    statements=[]
    def capture(_conn,_cursor,statement,_params,_context,_many):statements.append(statement)
    event.listen(db.bind,'before_cursor_execute',capture)
    try:
        repeated=change(db,row,now=NOW+timedelta(minutes=10))
        assert repeated.changed is False and repeated.processing_status=='in_progress'
        assert repeated.processing_updated_at.replace(tzinfo=timezone.utc)==first.processing_updated_at
        assert statements and all(s.lstrip().upper().startswith('SELECT') for s in statements)
    finally:event.remove(db.bind,'before_cursor_execute',capture)


def test_stale_operator_cannot_overwrite_another_status_or_timestamp(db):
    row=add(db);db.commit();change(db,row,status='closed');db.commit()
    with pytest.raises(workflow.FeedbackStatusConflict) as error:
        change(db,row,now=NOW+timedelta(minutes=1))
    assert error.value.current_status=='closed'
    db.expire_all();assert row.processing_status=='closed'
    assert row.processing_updated_at.replace(tzinfo=timezone.utc)==NOW


def test_command_has_no_commit_prune_or_autoflush_of_unrelated_pending_data(db):
    row=add(db);old=add(db,created_at=NOW-timedelta(days=31));db.commit()
    pending=User(email='pending-status@example.test',password_salt='synthetic',password_hash='synthetic')
    db.add(pending);db.autoflush=True;commits=[]
    def committed(_conn):commits.append(True)
    event.listen(db.bind,'commit',committed)
    try:
        assert change(db,row).changed
        assert pending.id is None and pending in db.new and not commits
        with db.no_autoflush:
            assert db.scalar(select(func.count()).select_from(FeedbackReport))==2
        db.rollback();db.expire_all()
        assert row.processing_status=='new' and row.processing_updated_at is None
        assert db.get(FeedbackReport,old.id) is not None
    finally:event.remove(db.bind,'commit',committed)


def test_status_update_reads_only_metadata_and_preserves_other_owner_and_guest(db):
    user=User(email='owner-status@example.test',password_salt='synthetic',password_hash='synthetic')
    db.add(user);db.flush();selected=add(db,user_id=user.id);other=add(db);db.commit();selected_id=selected.id
    statements=[]
    def capture(_conn,_cursor,statement,_params,_context,_many):statements.append(statement)
    event.listen(db.bind,'before_cursor_execute',capture)
    try:
        assert change(db,selected).changed
        assert statements and all('input_json' not in s and 'comment' not in s for s in statements)
    finally:event.remove(db.bind,'before_cursor_execute',capture)
    db.commit();db.expire_all()
    assert other.processing_status=='new' and other.processing_updated_at is None
    db.delete(user);db.commit()
    with pytest.raises(workflow.FeedbackNotFound):
        workflow.change_feedback_status(db,report_id=selected_id,status='closed',expected_status='in_progress',now=NOW)
    assert db.scalar(select(func.count()).select_from(FeedbackReport).where(FeedbackReport.id==selected_id))==0
    assert db.get(FeedbackReport,other.id) is not None


def test_global_retention_and_cap_precede_status_filter_and_explicit_change(db,monkeypatch):
    expired=add(db,created_at=NOW-timedelta(days=31))
    capped=add(db,created_at=NOW-timedelta(minutes=2))
    selected=add(db,created_at=NOW-timedelta(minutes=1))
    add(db,processing_status='closed');db.commit()
    monkeypatch.setattr(workflow,'MAX_ROWS',2);monkeypatch.setattr(api,'MAX_ROWS',2)
    rows=api.list_feedback(db,processing_status='new',now=NOW)
    assert [r['id'] for r in rows]==[selected.id]
    for record in [expired,capped]:
        with pytest.raises(workflow.FeedbackNotFound):change(db,record)
    assert change(db,selected).changed
    assert db.scalar(select(func.count()).select_from(FeedbackReport))==4
    stored=dict(db.execute(select(FeedbackReport.id,FeedbackReport.processing_status).where(
        FeedbackReport.id.in_([expired.id,capped.id]))).all())
    assert stored=={expired.id:'new',capped.id:'new'}


def test_exact_retention_boundary_is_included_and_status_filter_runs_before_pagination(db):
    first=add(db,created_at=NOW-timedelta(days=30));second=add(db)
    add(db,processing_status='closed');add(db,created_at=NOW-timedelta(days=30,microseconds=1));db.commit()
    assert [r['id'] for r in api.list_feedback(db,processing_status='new',limit=1,offset=1,now=NOW)]==[first.id]
    assert change(db,first).changed and change(db,second).changed


def test_filtered_list_is_select_only_and_does_not_fetch_payload(db):
    add(db);db.commit();db.execute(text('PRAGMA query_only=ON'));statements=[]
    def capture(_conn,_cursor,statement,_params,_context,_many):statements.append(statement)
    event.listen(db.bind,'before_cursor_execute',capture)
    try:
        rows=api.list_feedback(db,processing_status='new',now=NOW)
        assert len(rows)==1 and rows[0]['processing_status']=='new'
        assert rows[0]['processing_updated_at'] is None
        assert not {'comment','input','input_json','user_id'}.intersection(rows[0])
        # IS NOT NULL не читает содержимое; полная колонка в SELECT не нужна.
        projection=statements[0].split('FROM',1)[0]
        assert 'feedback_reports.input_json IS NOT NULL' in projection
        assert ', feedback_reports.input_json,' not in projection and 'feedback_reports.comment' not in projection
        assert all(s.lstrip().upper().startswith('SELECT') for s in statements)
    finally:
        event.remove(db.bind,'before_cursor_execute',capture);db.rollback();db.execute(text('PRAGMA query_only=OFF'));db.rollback()


@pytest.mark.parametrize('values',[
    {'report_id':True},{'report_id':0},{'status':'unknown-free-text'},{'status':[]},
    {'expected_status':'unknown-free-text'},{'expected_status':None},{'now':'not-a-date'},
])
def test_invalid_change_stops_before_sql(db,values):
    arguments=dict(report_id=1,status='closed',expected_status='new',now=NOW);arguments.update(values)
    def forbidden(*_args):pytest.fail('SQL не нужен для некорректной команды')
    event.listen(db.bind,'before_cursor_execute',forbidden)
    try:
        with pytest.raises(ValueError):workflow.change_feedback_status(db,**arguments)
    finally:event.remove(db.bind,'before_cursor_execute',forbidden)


def test_database_rejects_unknown_status_and_list_rejects_invalid_filter(db):
    row=add(db);db.commit()
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE feedback_reports SET processing_status='unrecognized' WHERE id=:id"),{'id':row.id})
    db.rollback()
    with pytest.raises(ValueError):api.list_feedback(db,processing_status='unrecognized',now=NOW)
    assert api.FeedbackReceipt(id=row.id).model_dump()=={'id':row.id,'status':'received'}

"""Миграция проверяется только на отдельной синтетической SQLite."""
import json

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text


def test_processing_backfill_keeps_content_and_downgrade_keeps_original_schema(tmp_path,monkeypatch):
    url=f"sqlite:///{tmp_path/'feedback-status.db'}"
    monkeypatch.setenv('DATABASE_URL',url)
    config=Config('alembic.ini');config.attributes['configure_logger']=False;config.set_main_option('sqlalchemy.url',url)
    command.upgrade(config,'e37a95f0b241')
    engine=create_engine(url)
    event.listen(engine,'connect',lambda connection,_:connection.execute('PRAGMA foreign_keys=ON'))
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'status-migration@example.test','s','h','2026-12-20 12:00:00')"))
            connection.execute(text("INSERT INTO feedback_reports (id,user_id,created_at,kind,comment,input_json) VALUES (1,1,'2026-12-20 12:00:00','problem',:comment,:input)"),
                               {'comment':'Синтетический комментарий','input':json.dumps({'products':['рис']})})
        command.upgrade(config,'f64a08c2d913');command.check(config)
        with engine.begin() as connection:
            assert connection.execute(text('SELECT processing_status,processing_updated_at,comment FROM feedback_reports')).one()==('new',None,'Синтетический комментарий')
            names={value['name'] for value in inspect(connection).get_check_constraints('feedback_reports')}
            assert 'ck_feedback_processing_status' in names
            connection.execute(text("UPDATE feedback_reports SET processing_status='closed',processing_updated_at='2026-12-20 13:00:00' WHERE id=1"))
        command.downgrade(config,'e37a95f0b241')
        with engine.begin() as connection:
            columns={c['name'] for c in inspect(connection).get_columns('feedback_reports')}
            assert 'processing_status' not in columns and 'processing_updated_at' not in columns
            row=connection.execute(text('SELECT comment,input_json,created_at FROM feedback_reports')).one()
            assert row.comment=='Синтетический комментарий' and json.loads(row.input_json)=={'products':['рис']}
            assert str(row.created_at).startswith('2026-12-20 12:00:00')
            connection.execute(text('DELETE FROM users WHERE id=1'))
            assert connection.execute(text('SELECT count(*) FROM feedback_reports')).scalar_one()==0
    finally:engine.dispose()

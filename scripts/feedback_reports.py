#!/usr/bin/env python3
"""Обращения на VPS: чтение по умолчанию, изменение статуса только явной командой."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path("/opt/smartbite")
PROCESSING_STATUSES = ("new", "in_progress", "closed")
WORKER = r"""
import json
import logging
logging.disable(logging.CRITICAL)
options = json.loads(__OPTIONS__)
try:
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.feedback_api import list_feedback
    with SessionLocal() as db:
        if db.get_bind().dialect.name != "postgresql":
            raise ValueError
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
        records = list_feedback(db, **options)
    response = {"ok": True, "records": records}
except Exception:
    response = {"ok": False}
print(json.dumps(response, ensure_ascii=False))
"""
SUPERVISOR = r"""
import json
import subprocess
import sys
try:
    result = subprocess.run([sys.executable, "-c", __WORKER__], capture_output=True, timeout=30)
    if result.returncode or len(result.stdout) > 2000000:
        raise ValueError
    response = json.loads(result.stdout)
    if response.get("ok") is not True or not isinstance(response.get("records"), list):
        raise ValueError
    print(json.dumps({"ok": True, "records": response["records"]}, ensure_ascii=False))
except subprocess.TimeoutExpired:
    print('{"ok":false}')
    raise SystemExit(124)
except Exception:
    print('{"ok":false}')
    raise SystemExit(1)
"""


STATUS_WORKER = r"""
import json
import logging
from datetime import timezone
logging.disable(logging.CRITICAL)
options = json.loads(__OPTIONS__)
try:
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.feedback_status import change_feedback_status, FeedbackNotFound, FeedbackStatusConflict
    try:
        with SessionLocal() as db:
            if db.get_bind().dialect.name != "postgresql":
                raise ValueError
            db.execute(text("SET TRANSACTION READ WRITE"))
            db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
            db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
            change = change_feedback_status(db, **options)
            moment = change.processing_updated_at
            if moment is not None:
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                moment = moment.astimezone(timezone.utc).isoformat()
            response = {"ok": True, "id": change.id, "processing_status": change.processing_status,
                        "processing_updated_at": moment, "changed": change.changed}
            if change.changed:
                db.commit()
    except FeedbackNotFound:
        response = {"ok": False, "code": "FEEDBACK_NOT_FOUND"}
    except FeedbackStatusConflict as error:
        response = {"ok": False, "code": "FEEDBACK_STATUS_CONFLICT", "processing_status": error.current_status}
except Exception:
    response = {"ok": False, "code": "FEEDBACK_STATUS_UNAVAILABLE"}
print(json.dumps(response, ensure_ascii=False))
"""

STATUS_SUPERVISOR = r"""
import json
import subprocess
import sys
try:
    result = subprocess.run([sys.executable, "-c", __WORKER__], capture_output=True, timeout=30)
    if result.returncode or len(result.stdout) > 16000:
        raise ValueError
    response = json.loads(result.stdout)
    allowed = {"ok", "code", "id", "processing_status", "processing_updated_at", "changed"}
    if not isinstance(response, dict) or set(response) - allowed or type(response.get("ok")) is not bool:
        raise ValueError
    if response["ok"]:
        if set(response) != {"ok", "id", "processing_status", "processing_updated_at", "changed"}:
            raise ValueError
        if type(response.get("id")) is not int or response["id"] < 1 or type(response.get("changed")) is not bool:
            raise ValueError
        if response.get("processing_status") not in {"new", "in_progress", "closed"}:
            raise ValueError
    else:
        if response.get("code") not in {"FEEDBACK_NOT_FOUND", "FEEDBACK_STATUS_CONFLICT", "FEEDBACK_STATUS_UNAVAILABLE"}:
            raise ValueError
        keys = {"ok", "code", "processing_status"} if response["code"] == "FEEDBACK_STATUS_CONFLICT" else {"ok", "code"}
        if set(response) != keys:
            raise ValueError
    if "processing_status" in response and response["processing_status"] not in {"new", "in_progress", "closed"}:
        raise ValueError
    moment = response.get("processing_updated_at")
    if response.get("changed") is True and moment is None:
        raise ValueError
    if moment is not None:
        from datetime import datetime
        if not isinstance(moment, str) or len(moment) > 40:
            raise ValueError
        parsed = datetime.fromisoformat(moment)
        if parsed.tzinfo is None or parsed.isoformat() != moment:
            raise ValueError
    print(json.dumps(response, ensure_ascii=False))
except subprocess.TimeoutExpired:
    print('{"ok":false,"code":"FEEDBACK_STATUS_UNAVAILABLE"}')
    raise SystemExit(124)
except Exception:
    print('{"ok":false,"code":"FEEDBACK_STATUS_UNAVAILABLE"}')
    raise SystemExit(1)
"""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Обращения на VPS; --kind problem для проблем, --id для содержимого.")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--kind", choices=("feedback", "problem"))
    parser.add_argument("--id", dest="report_id", type=int)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--status", dest="processing_status", choices=PROCESSING_STATUSES)
    parser.add_argument("--set-status", choices=PROCESSING_STATUSES)
    parser.add_argument("--if-status", choices=PROCESSING_STATUSES)
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100 or args.offset < 0 or args.offset > 5000:
        parser.error("Лимит 1–100, смещение 0–5000.")
    if args.report_id is not None and args.report_id < 1:
        parser.error("ID обращения должен быть положительным.")
    if args.set_status is not None:
        if args.report_id is None or args.if_status is None:
            parser.error("Для смены статуса нужны --id и --if-status.")
        if args.kind is not None or args.processing_status is not None or args.offset or args.limit != 20:
            parser.error("Смена статуса не совмещается с фильтрами и пагинацией списка.")
    elif args.if_status is not None:
        parser.error("--if-status используется вместе с --set-status.")
    return args


def compose_command():
    return ["docker", "compose", "--project-directory", str(ROOT),
            "--env-file", str(ROOT / ".env.production"), "-p", "smartbite",
            "-f", str(ROOT / "compose.production.yaml"),
            "-f", str(ROOT / "deploy/compose.egress.yaml"),
            "-f", str(ROOT / "deploy/compose.release.yaml"),
            "exec", "-T", "backend", "python", "-"]


def remote_source(args):
    if args.set_status is not None:
        options = {"report_id": args.report_id, "status": args.set_status, "expected_status": args.if_status}
        worker = STATUS_WORKER.replace("__OPTIONS__", repr(json.dumps(options)))
        return STATUS_SUPERVISOR.replace("__WORKER__", repr(worker))
    options = {name: getattr(args, name) for name in
               ("limit", "offset", "kind", "report_id", "processing_status")}
    worker = WORKER.replace("__OPTIONS__", repr(json.dumps(options)))
    return SUPERVISOR.replace("__WORKER__", repr(worker))


def fetch_records(args):
    result = subprocess.run(compose_command(), input=remote_source(args), text=True,
                            capture_output=True, timeout=45, cwd=ROOT, check=False)
    if result.returncode or len(result.stdout) > 2000000:
        raise ValueError
    response = json.loads(result.stdout)
    if response.get("ok") is not True or not isinstance(response.get("records"), list):
        raise ValueError
    return response["records"]


def main(argv=None):
    args = parse_args(argv)
    if args.set_status is not None:
        return change_status_main(args)
    try:
        records = fetch_records(args)
        if args.json:
            print(json.dumps({"records": records, "retention_days": 30}, ensure_ascii=False, indent=2))
        elif not records:
            print("Записей в сохранённом периоде не найдено.")
        else:
            for row in records:
                # JSON экранирует управляющие символы даже в свободно набранном тексте.
                values = row if args.report_id is not None else {key: value for key, value in row.items()
                    if key not in {"input", "input_snapshot", "user_id", "comment"}}
                print(json.dumps(values, ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        print("Обратная связь недоступна. Проверьте версию backend и доступ оператора к Docker; повтор не выполнялся.", file=sys.stderr)
        return 1
    return 0


def fetch_status_change(args):
    result = subprocess.run(compose_command(), input=remote_source(args), text=True,
                            capture_output=True, timeout=45, cwd=ROOT, check=False)
    if result.returncode or len(result.stdout) > 16000:
        raise ValueError
    response = json.loads(result.stdout)
    allowed = {"ok", "code", "id", "processing_status", "processing_updated_at", "changed"}
    if not isinstance(response, dict) or set(response) - allowed or type(response.get("ok")) is not bool:
        raise ValueError
    if response["ok"]:
        if set(response) != {"ok", "id", "processing_status", "processing_updated_at", "changed"}:
            raise ValueError
        if type(response.get("id")) is not int or response["id"] != args.report_id:
            raise ValueError
        if response.get("processing_status") != args.set_status or type(response.get("changed")) is not bool:
            raise ValueError
    else:
        if response.get("code") not in {"FEEDBACK_NOT_FOUND", "FEEDBACK_STATUS_CONFLICT", "FEEDBACK_STATUS_UNAVAILABLE"}:
            raise ValueError
        keys = {"ok", "code", "processing_status"} if response["code"] == "FEEDBACK_STATUS_CONFLICT" else {"ok", "code"}
        if set(response) != keys:
            raise ValueError
    if "processing_status" in response and response["processing_status"] not in PROCESSING_STATUSES:
        raise ValueError
    moment = response.get("processing_updated_at")
    if response.get("changed") is True and moment is None:
        raise ValueError
    if moment is not None:
        if not isinstance(moment, str) or len(moment) > 40:
            raise ValueError
        parsed = datetime.fromisoformat(moment)
        if parsed.tzinfo is None or parsed.isoformat() != moment:
            raise ValueError
    return response


def change_status_main(args):
    try:
        response = fetch_status_change(args)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        response = {"ok": False, "code": "FEEDBACK_STATUS_UNAVAILABLE"}
    if args.json:
        print(json.dumps(response, ensure_ascii=False, indent=2))
    elif response["ok"]:
        print("Статус обращения изменён." if response["changed"] else "Статус уже установлен; повтор ничего не изменил.")
    else:
        messages = {
            "FEEDBACK_NOT_FOUND": "Обращение не найдено в сохранённом периоде.",
            "FEEDBACK_STATUS_CONFLICT": "Статус уже изменился. Проверьте обращение и повторите с актуальным --if-status.",
            "FEEDBACK_STATUS_UNAVAILABLE": "Не удалось подтвердить смену статуса. Повтор не выполнялся; проверьте состояние по ID.",
        }
        print(messages[response["code"]], file=sys.stderr)
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

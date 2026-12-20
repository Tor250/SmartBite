#!/usr/bin/env python3
"""Закрытая диагностика подбора рецептов на VPS; только чтение."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path("/opt/smartbite")

# CLI запускается без backend-зависимостей; соответствие справочникам проверяет тест.
OUTCOME_FILTERS = ('busy', 'cancelled', 'check_unavailable', 'internal_error', 'invalid_json', 'invalid_response', 'network', 'provider_http', 'provider_response', 'refused', 'success', 'timeout', 'unknown', 'validation_rejected')
REASON_FILTERS = ('busy', 'cancelled', 'check_unavailable', 'excluded_ingredient', 'ingredient_consistency', 'internal_error', 'invalid_input', 'invalid_json', 'invalid_quantity', 'invalid_response', 'inventory_mismatch', 'model_refusal', 'network', 'none', 'output_truncated', 'provider_blocked', 'provider_empty_text', 'provider_http', 'provider_invalid_envelope', 'provider_no_candidate', 'provider_response', 'provider_status_unknown', 'response_structure', 'review_rejected', 'source_parse_mismatch', 'timeout', 'unknown', 'unsupported_exclusion')
WORKER = r"""
import json
import logging
logging.disable(logging.CRITICAL)
options = json.loads(__OPTIONS__)
try:
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.generation_diagnostics import list_diagnostics
    with SessionLocal() as db:
        if db.get_bind().dialect.name != "postgresql":
            raise ValueError
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
        records = list_diagnostics(db, **options)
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


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Закрытая диагностика на VPS; ввод доступен только по ID.")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--request-id")
    parser.add_argument("--id", dest="diagnostic_id", type=int)
    parser.add_argument("--include-input", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--errors-only", action="store_true", help="Только записи с исходом, отличным от success.")
    parser.add_argument("--outcome", choices=OUTCOME_FILTERS, help="Точный исход операции.")
    parser.add_argument("--reason", dest="reason_code", choices=REASON_FILTERS, help="Точная закрытая причина.")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100 or args.offset < 0 or args.offset > 5000:
        parser.error("Лимит 1–100, смещение 0–5000.")
    if args.request_id is not None and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", args.request_id):
        parser.error("Некорректный ID запроса.")
    if args.diagnostic_id is not None and args.diagnostic_id < 1:
        parser.error("ID диагностики должен быть положительным.")
    if args.include_input and args.diagnostic_id is None:
        parser.error("Для текста ввода требуется конкретный --id.")
    if args.errors_only and args.outcome == "success":
        parser.error("--errors-only нельзя совместить с --outcome success.")
    return args


def compose_command():
    return ["docker", "compose", "--project-directory", str(ROOT),
            "--env-file", str(ROOT / ".env.production"), "-p", "smartbite",
            "-f", str(ROOT / "compose.production.yaml"),
            "-f", str(ROOT / "deploy/compose.egress.yaml"),
            "-f", str(ROOT / "deploy/compose.release.yaml"),
            "exec", "-T", "backend", "python", "-"]


def remote_source(args):
    options = {name: getattr(args, name) for name in
               ("limit", "offset", "request_id", "diagnostic_id", "include_input")}
    options.update(errors_only=args.errors_only, outcome=args.outcome, reason_code=args.reason_code)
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
    try:
        records = fetch_records(args)
        if args.json:
            print(json.dumps({"records": records, "retention_days": 7}, ensure_ascii=False, indent=2))
        elif not records:
            print("Записей в сохранённом периоде не найдено.")
        else:
            for row in records:
                # JSON экранирует управляющие символы даже в свободно набранном тексте.
                values = row if args.include_input else {key: value for key, value in row.items()
                    if key not in {"input", "input_snapshot", "user_id"}}
                print(json.dumps(values, ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        print("Диагностика недоступна. Проверьте версию backend и доступ оператора к Docker; повтор не выполнялся.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

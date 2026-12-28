#!/usr/bin/env python3
"""Закрытая диагностика подбора рецептов на VPS; только чтение."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path("/opt/smartbite")

# CLI запускается без backend-зависимостей; соответствие справочникам проверяет тест.
OUTCOME_FILTERS = ('busy', 'cancelled', 'check_unavailable', 'internal_error', 'invalid_json', 'invalid_response', 'network', 'provider_http', 'provider_response', 'refused', 'success', 'timeout', 'unknown', 'validation_rejected')
REASON_FILTERS = ('busy', 'cancelled', 'check_unavailable', 'excluded_ingredient', 'ingredient_consistency', 'internal_error', 'invalid_input', 'invalid_json', 'invalid_quantity', 'invalid_response', 'inventory_mismatch', 'model_refusal', 'network', 'none', 'output_truncated', 'provider_blocked', 'provider_empty_text', 'provider_http', 'provider_invalid_envelope', 'provider_no_candidate', 'provider_response', 'provider_status_unknown', 'response_structure', 'review_rejected', 'source_parse_mismatch', 'timeout', 'unknown', 'unsupported_exclusion', 'unverified_ingredient')
SUMMARY_DIMENSIONS = {
    "operation": ("generate", "clarify", "adjust", "replace", "ai_review", "unknown"),
    "mode": ("from_products", "preferences", "unknown"),
    "provider": ("gemini", "qwen", "demo", "custom", "default", "unknown"),
    "outcome": OUTCOME_FILTERS,
    "stage": ("input", "provider", "validation", "review", "execution", "success", "unknown"),
    "reason_code": REASON_FILTERS,
}
WORKER = r"""
import json
import logging
logging.disable(logging.CRITICAL)
options = json.loads(__OPTIONS__)
summary = options.pop("summary", False)
try:
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.generation_diagnostics import list_diagnostics
    with SessionLocal() as db:
        if db.get_bind().dialect.name != "postgresql":
            raise ValueError
        db.execute(text("SET TRANSACTION READ ONLY"))
        if summary:
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
        if summary:
            from datetime import datetime
            from app.generation_diagnostics import summarize_diagnostics
            options["since"] = datetime.fromisoformat(options["since"]) if options["since"] else None
            response = {"ok": True, "summary": summarize_diagnostics(db, **options)}
        else:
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
key = __RESULT_KEY__
try:
    result = subprocess.run([sys.executable, "-c", __WORKER__], capture_output=True, timeout=30)
    if result.returncode or len(result.stdout) > 2000000:
        raise ValueError
    response = json.loads(result.stdout)
    if response.get("ok") is not True or not isinstance(response.get(key), dict if key == "summary" else list):
        raise ValueError
    print(json.dumps({"ok": True, key: response[key]}, ensure_ascii=False))
except subprocess.TimeoutExpired:
    print('{"ok":false}')
    raise SystemExit(124)
except Exception:
    print('{"ok":false}')
    raise SystemExit(1)
"""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Закрытая диагностика на VPS; ввод доступен только по ID.")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--offset", type=int)
    parser.add_argument("--request-id")
    parser.add_argument("--id", dest="diagnostic_id", type=int)
    parser.add_argument("--include-input", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--errors-only", action="store_true", help="Только записи с исходом, отличным от success.")
    parser.add_argument("--outcome", choices=OUTCOME_FILTERS, help="Точный исход операции.")
    parser.add_argument("--reason", dest="reason_code", choices=REASON_FILTERS, help="Точная закрытая причина.")
    parser.add_argument("--summary", action="store_true", help="Сводка причин и этапов без записей, ID и ввода.")
    parser.add_argument("--since", help="Только со --summary: начало ISO 8601 с часовым поясом, например 2026-12-21T14:41:18Z.")
    args = parser.parse_args(argv)
    if args.summary and (args.limit is not None or args.offset is not None or args.request_id is not None
                         or args.diagnostic_id is not None or args.include_input):
        parser.error("--summary несовместим с ID, вводом и пагинацией списка.")
    if args.since is not None:
        if not args.summary:
            parser.error("--since используется только вместе со --summary.")
        try:
            args.since = utc_timestamp(args.since)
        except ValueError:
            parser.error("--since требует дату ISO 8601 с T и часовым поясом Z или ±ЧЧ:ММ.")
    args.limit = 20 if args.limit is None else args.limit
    args.offset = 0 if args.offset is None else args.offset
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
    if args.summary:
        options = {"summary": True, "since": args.since, "errors_only": args.errors_only,
                   "outcome": args.outcome, "reason_code": args.reason_code}
    worker = WORKER.replace("__OPTIONS__", repr(json.dumps(options)))
    return SUPERVISOR.replace("__WORKER__", repr(worker)).replace(
        "__RESULT_KEY__", repr("summary" if args.summary else "records"))


def fetch_records(args):
    result = subprocess.run(compose_command(), input=remote_source(args), text=True,
                            capture_output=True, timeout=45, cwd=ROOT, check=False)
    if result.returncode or len(result.stdout) > 2000000:
        raise ValueError
    response = json.loads(result.stdout)
    if response.get("ok") is not True or not isinstance(response.get("records"), list):
        raise ValueError
    return response["records"]


def utc_timestamp(value):
    """Строгая дата с поясом; свободный текст и локальное время не принимаются."""
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value):
        raise ValueError
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise ValueError from None


def fetch_summary(args):
    result = subprocess.run(compose_command(), input=remote_source(args), text=True,
                            capture_output=True, timeout=45, cwd=ROOT, check=False)
    if result.returncode or len(result.stdout) > 2000000:
        raise ValueError
    response = json.loads(result.stdout)
    if not isinstance(response, dict) or response.get("ok") is not True or not isinstance(response.get("summary"), dict):
        raise ValueError
    return response["summary"]


def validate_summary(value):
    """На вывод допускаются только агрегаты закрытой схемы, даже при неверном ответе backend."""
    keys = {"since_utc", "until_utc_exclusive", "retention_days", "row_cap", "max_groups",
            "retained_records", "matched_records", "shown_records", "other_records",
            "groups_complete", "groups", "filters"}
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError
    for key in ("retention_days", "row_cap", "max_groups", "retained_records", "matched_records",
                "shown_records", "other_records"):
        if type(value[key]) is not int or not 0 <= value[key] <= 5000:
            raise ValueError
    if (value["retention_days"], value["row_cap"], value["max_groups"]) != (7, 5000, 100):
        raise ValueError
    start = datetime.fromisoformat(utc_timestamp(value["since_utc"]))
    end = datetime.fromisoformat(utc_timestamp(value["until_utc_exclusive"]))
    if start >= end or (end - start).total_seconds() > 7 * 86400:
        raise ValueError
    filters = value["filters"]
    if not isinstance(filters, dict) or set(filters) != {"errors_only", "outcome", "reason_code"}:
        raise ValueError
    if type(filters["errors_only"]) is not bool:
        raise ValueError
    for name in ("outcome", "reason_code"):
        if filters[name] is not None and (not isinstance(filters[name], str)
                                         or filters[name] not in SUMMARY_DIMENSIONS[name]):
            raise ValueError
    if filters["errors_only"] and filters["outcome"] == "success":
        raise ValueError
    groups = value["groups"]
    if not isinstance(groups, list) or len(groups) > value["max_groups"]:
        raise ValueError
    seen = set()
    for group in groups:
        if not isinstance(group, dict) or set(group) != {*SUMMARY_DIMENSIONS, "provider_http_status", "count"}:
            raise ValueError
        for key, allowed in SUMMARY_DIMENSIONS.items():
            if not isinstance(group[key], str) or group[key] not in allowed:
                raise ValueError
        status = group["provider_http_status"]
        if status is not None and (type(status) is not int or not 100 <= status <= 599):
            raise ValueError
        if type(group["count"]) is not int or not 1 <= group["count"] <= value["row_cap"]:
            raise ValueError
        if filters["errors_only"] and group["outcome"] == "success":
            raise ValueError
        for name in ("outcome", "reason_code"):
            if filters[name] is not None and group[name] != filters[name]:
                raise ValueError
        identity = tuple(group[key] for key in SUMMARY_DIMENSIONS) + (status,)
        if identity in seen:
            raise ValueError
        seen.add(identity)
    if (sum(group["count"] for group in groups) != value["shown_records"]
            or value["matched_records"] != value["shown_records"] + value["other_records"]
            or value["matched_records"] > value["retained_records"]
            or value["retained_records"] > value["row_cap"]
            or type(value["groups_complete"]) is not bool
            or value["groups_complete"] != (value["other_records"] == 0)):
        raise ValueError
    return value


def human_summary(value):
    lines = [
        f"Диагностика: [{value['since_utc']}, {value['until_utc_exclusive']}) UTC.",
        f"Сохранённых записей: {value['retained_records']}; совпало с периодом и фильтрами: {value['matched_records']}.",
        "Это диагностические операции, включая отдельные ИИ-проверки; не число пользователей или уникальных запросов.",
        "Только сохранившиеся данные: до 7 суток и 5000 записей. Удалённая история не восстанавливается.",
        "Фильтры: " + json.dumps(value["filters"], ensure_ascii=False, sort_keys=True),
    ]
    if not value["matched_records"]:
        lines.append("Совпадений нет. Пустая сводка не доказывает отсутствие прежних сбоев.")
    for group in value["groups"]:
        status = "не указан" if group["provider_http_status"] is None else str(group["provider_http_status"])
        categories = " / ".join(group[key] for key in SUMMARY_DIMENSIONS)
        lines.append(f"{group['count']}: {categories}; HTTP {status}")
    if not value["groups_complete"]:
        lines.append(f"Показаны первые {len(value['groups'])} групп; в остальных {value['other_records']} записей.")
    return "\n".join(lines)


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.summary:
            summary = validate_summary(fetch_summary(args))
            print(json.dumps({"summary": summary}, ensure_ascii=False, indent=2) if args.json else human_summary(summary))
            return 0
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

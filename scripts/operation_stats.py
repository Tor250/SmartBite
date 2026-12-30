#!/usr/bin/env python3
"""Статистика SmartBite через Docker на VPS, без веб-аккаунта и записи в БД.

Примеры на VPS:
  python3 scripts/operation_stats.py --period 7d
  python3 scripts/operation_stats.py --period custom --start 2026-12-01 --end 2026-12-19 --json

Скрипт не читает env-файлы сам: Compose использует штатный .env.production.
Адреса, секреты и профили не запрашиваются. Внешняя модель не вызывается.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path("/opt/smartbite")
TIMEOUT_SECONDS = 45
REMOTE_TIMEOUT_SECONDS = 30
REMOTE_WORKER_SCRIPT = r"""
import json
import logging
from datetime import date
logging.disable(logging.CRITICAL)
options = json.loads(__OPTIONS_JSON__)
try:
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.operation_report import operation_report
    with SessionLocal() as db:
        if db.get_bind().dialect.name != "postgresql":
            raise RuntimeError("unsupported_database")
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
        result = operation_report(
            db, period=options["period"], timezone_name=options["timezone"],
            start=date.fromisoformat(options["start"]) if options["start"] else None,
            end=date.fromisoformat(options["end"]) if options["end"] else None,
            cleanup=False)
        response = {"ok": True, "report": result.model_dump(mode="json")}
    # Session.close откатывает транзакцию; commit и очистка не вызываются.
except ValueError:
    response = {"ok": False, "error": "invalid_period"}
except Exception:
    response = {"ok": False, "error": "read_failed"}
print(json.dumps(response, ensure_ascii=False))
"""

# Отдельный Python-наблюдатель не импортирует приложение и не подключается к БД.
# subprocess.run по внутреннему deadline делает SIGKILL и wait своего worker,
# поэтому зависший import/connect не переживает завершение exec. Общие группы не трогаем.
REMOTE_SCRIPT = r"""
import json
import subprocess
import sys

def fail(kind, status):
    print(json.dumps({"ok": False, "error": kind}))
    raise SystemExit(status)

try:
    result = subprocess.run(
        [sys.executable, "-c", __WORKER_SCRIPT__],
        text=True, capture_output=True, check=False, timeout=__INNER_TIMEOUT__)
except subprocess.TimeoutExpired:
    fail("deadline", 124)
except Exception:
    fail("read_failed", 1)
if result.returncode:
    fail("read_failed", 1)
try:
    response = json.loads(result.stdout)
    if not isinstance(response, dict):
        raise ValueError
    if response.get("ok") is True and isinstance(response.get("report"), dict):
        response = {"ok": True, "report": response["report"]}
    elif response.get("ok") is False and response.get("error") in {"invalid_period", "read_failed"}:
        response = {"ok": False, "error": response["error"]}
    else:
        raise ValueError
except (ValueError, TypeError):
    fail("read_failed", 1)
print(json.dumps(response, ensure_ascii=False))
"""


class StatsError(Exception):
    """Только заранее заданное сообщение, без сырых исключений и stderr."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Агрегированная статистика SmartBite, только чтение на VPS.")
    parser.add_argument("--period", default="7d", help="today, 7d, 30d или custom (по умолчанию 7d)")
    parser.add_argument("--timezone", "--tz", default="Europe/Moscow", help="Часовой пояс IANA")
    parser.add_argument("--start", help="Начало YYYY-MM-DD, включительно; только custom")
    parser.add_argument("--end", help="Конец YYYY-MM-DD, включительно; только custom")
    parser.add_argument("--format", default="human", help="human или json")
    parser.add_argument("--json", dest="format", action="store_const", const="json", help="Вывести JSON вместо краткого отчёта")
    args = parser.parse_args(argv)
    if args.period not in {"today", "7d", "30d", "custom"}:
        parser.error("Допустимые периоды: today, 7d, 30d, custom.")
    if args.format not in {"human", "json"}:
        parser.error("Допустимые форматы: human, json.")
    if len(args.timezone) > 80:
        parser.error("Укажите допустимый часовой пояс IANA.")
    try:
        ZoneInfo(args.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        parser.error("Укажите допустимый часовой пояс IANA.")
    if args.period == "custom":
        if not args.start or not args.end:
            parser.error("Для custom укажите обе даты --start и --end.")
        try:
            if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (args.start, args.end)):
                raise ValueError
            if date.fromisoformat(args.start) > date.fromisoformat(args.end):
                raise ValueError
        except ValueError:
            parser.error("Даты должны иметь формат YYYY-MM-DD и идти по порядку.")
    elif args.start is not None or args.end is not None:
        parser.error("Даты задаются только вместе с --period custom.")
    return args


def compose_command():
    return [
        "docker", "compose", "--project-directory", str(ROOT),
        "--env-file", str(ROOT / ".env.production"), "-p", "smartbite",
        "-f", str(ROOT / "compose.production.yaml"),
        "-f", str(ROOT / "deploy/compose.egress.yaml"),
        "-f", str(ROOT / "deploy/compose.release.yaml"),
        "exec", "-T", "backend", "python", "-",
    ]


def remote_source(args):
    options = {name: getattr(args, name) for name in ("period", "timezone", "start", "end")}
    worker = REMOTE_WORKER_SCRIPT.replace("__OPTIONS_JSON__", repr(json.dumps(options)))
    return REMOTE_SCRIPT.replace("__WORKER_SCRIPT__", repr(worker)).replace(
        "__INNER_TIMEOUT__", repr(REMOTE_TIMEOUT_SECONDS))


def fetch_report(args):
    try:
        result = subprocess.run(compose_command(), input=remote_source(args),
            text=True, capture_output=True, check=False, timeout=TIMEOUT_SECONDS, cwd=ROOT)
    except subprocess.TimeoutExpired:
        raise StatsError("Истекло время ожидания. Автоматический повтор не выполнялся.") from None
    except OSError:
        raise StatsError("Не удалось запустить Docker Compose. Выполните команду на VPS с правами оператора.") from None
    if result.returncode == 124:
        raise StatsError("Внутренний срок ожидания истёк; процесс отчёта остановлен. Повтор не запускался.") from None
    if result.returncode:
        raise StatsError("Не удалось прочитать отчёт в backend. Проверьте доступ к Docker и состояние сервисов.") from None
    try:
        response = json.loads(result.stdout)
        if not isinstance(response, dict) or response.get("ok") is not True:
            if isinstance(response, dict) and response.get("error") == "invalid_period":
                raise StatsError("Проверьте период: последние 90 календарных дней, без будущих дат.")
            raise StatsError("Отчёт не получен. Проверьте установленную версию backend и доступность БД.")
        report = response["report"]
        if not isinstance(report, dict) or not isinstance(report.get("totals"), dict):
            raise ValueError
        if not all(name in report for name in ("start_date", "end_date", "timezone", "by_operation", "product_activity")):
            raise ValueError
        return report
    except (ValueError, KeyError, TypeError):
        raise StatsError("Backend вернул неподдерживаемый ответ. Содержимое ответа не выведено.") from None


def number(value):
    return "нет данных" if value is None else str(value)


def human_report(report):
    total = report["totals"]
    lines = [
        f"SmartBite: {report['start_date']} — {report['end_date']} включительно; {report['timezone']}",
        f"UTC: [{report.get('start_utc')}, {report.get('end_utc_exclusive')})",
        f"Запросы: {total['requests']}; успешные: {total['successful_requests']}; доля 0–1: {number(total['success_rate'])}",
        f"Операции с ИИ-проверками: {total['operations']}; вызовы: {total['provider_calls']}; HTTP-попытки: {total['provider_attempts']}",
        f"Повторы: {total['retries']}; восстановленные запросы: {total['recovered_requests']}",
        f"HTTP 429: {total['http_429']}; HTTP 503: {total['http_503']}; неизвестный исход попытки: {total['pending_attempts']}",
        f"p50 / p95, мс: {number(total['latency_p50_ms'])} / {number(total['latency_p95_ms'])}",
        f"Токены вход/выход/рассуждения/всего: {number(total['input_tokens'])} / {number(total['output_tokens'])} / {number(total['thought_tokens'])} / {number(total['total_tokens'])}",
        f"Вызовы без расхода входа/выхода: {total['unknown_input_calls']} / {total['unknown_output_calls']}",
        "Исходы: " + (", ".join(f"{key}={value}" for key, value in sorted(total["outcomes"].items())) or "нет записей"),
    ]
    for row in report["by_operation"]:
        lines.append(f"  {row['operation']} / {row['mode']} / {row['provider']}: операций={row['operations']}, успешных={row['successes']}, HTTP-попыток={row['provider_attempts']}")
    repeat = report.get("repeat_presentations")
    if repeat is not None:
        lines.append(
            f"Аккаунты с показами новых подборов за период: 1+ — {repeat['one_or_more']}, "
            f"2+ — {repeat['two_or_more']}, 3+ — {repeat['three_or_more']}; "
            f"в разные дни — {repeat['multiple_days']}. Только подтверждённые показы, без гостей и доработок; это не D7."
        )
    activity = report["product_activity"]
    lines.append("Действия: " + ", ".join(f"{key}={activity[key]}" for key in ("presented", "saved", "rated", "share_created", "liked", "suitable")))
    for name in ("taste", "clarity"):
        score = activity[name]
        lines.append(f"  {name}: значений={score['count']}, среднее={number(score['mean'])}, распределение={json.dumps(score['distribution'], ensure_ascii=False, sort_keys=True)}")
    lines += [
        f"Хранение: {report.get('retention_days')} дней; первая сохранённая метрика: {number(report.get('first_record_at'))}",
        "Это объёмы действий по их времени, не конверсия одной группы. Стоимость не рассчитывается.",
        "Неизвестный расход не равен нулю. Полный состав агрегатов: --json.",
    ]
    return "\n".join(lines)


def main(argv=None):
    args = parse_args(argv)
    try:
        report = fetch_report(args)
        output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) if args.format == "json" else human_report(report)
    except (StatsError, ValueError, TypeError, KeyError) as error:
        print(str(error) if isinstance(error, StatsError) else "Не удалось представить отчёт: неподдерживаемая структура.", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

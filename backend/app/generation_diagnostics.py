"""Закрытые диагностические снимки запроса, отдельно от общих численных метрик."""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import json
from math import isfinite
import re

from sqlalchemy import case, delete, func, select

from .models import GenerationDiagnostic, utc_now
from .provider_response import PROVIDER_RESPONSE_REASONS

RETENTION_DAYS = 7
MAX_ROWS = 5000
SUMMARY_MAX_GROUPS = 100
MAX_INPUT_BYTES = 16384
TEXT_FIELDS = {"products_text": 4000, "description": 1000, "request_context": 1000, "instruction": 1000}
LIST_FIELDS = {"products": (40, 100), "preferences": (30, 100),
               "exclusions": (30, 100), "equipment": (12, 80)}
INPUT_FIELDS = frozenset((*TEXT_FIELDS, *LIST_FIELDS, "difficulty_min", "difficulty_max", "ai_review_enabled"))
OPERATIONS = frozenset({"generate", "clarify", "adjust", "replace", "ai_review", "unknown"})
MODES = frozenset({"from_products", "preferences", "unknown"})
PROVIDERS = frozenset({"gemini", "qwen", "demo", "custom", "default", "unknown"})
OUTCOMES = frozenset({"success", "validation_rejected", "refused", "provider_http", "network",
                     "timeout", "invalid_json", "invalid_response", "provider_response",
                     "busy", "cancelled", "internal_error", "check_unavailable", "unknown"})
STAGES = frozenset({"input", "provider", "validation", "review", "execution", "success", "unknown"})
REASONS = frozenset({
    "unknown", "none", "invalid_input", "unsupported_exclusion", "source_parse_mismatch", "response_structure",
    "invalid_quantity", "excluded_ingredient", "unverified_ingredient", "ingredient_consistency", "inventory_mismatch",
    "review_rejected", "model_refusal", "provider_http", "network", "timeout",
    "invalid_json", "invalid_response", "provider_response", "busy", "cancelled",
    "internal_error", "check_unavailable",
}) | PROVIDER_RESPONSE_REASONS
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_VERSION = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _text(value, maximum):
    if not isinstance(value, str):
        return None, True
    safe = value.encode("utf-8", errors="replace").decode("utf-8")
    return safe[:maximum], safe != value or len(safe) > maximum


def snapshot_input(source):
    """Только явный исходный DTO; enriched command, профиль и ответ модели сюда не передают.

    Свободный текст сохраняется как пользовательский ввод, а не объявляется обезличенным.
    Секретные/медицинские структурированные поля не входят в разрешённую схему.
    """
    if not isinstance(source, Mapping):
        raise ValueError("Для снимка нужен объект исходного запроса.")
    data, truncated = {}, set()
    previous = source.get("truncated_fields", [])
    if isinstance(previous, list):
        truncated.update(name for name in previous if isinstance(name, str) and name in INPUT_FIELDS)
    for name, maximum in TEXT_FIELDS.items():
        if name not in source:
            continue
        if source[name] is None:
            data[name] = None
            continue
        value, clipped = _text(source[name], maximum)
        if value is not None:
            data[name] = value
        if clipped:
            truncated.add(name)
    for name, (maximum, item_length) in LIST_FIELDS.items():
        if name not in source:
            continue
        values = source[name]
        if not isinstance(values, list):
            truncated.add(name)
            continue
        selected = []
        if len(values) > maximum:
            truncated.add(name)
        for item in values[:maximum]:
            value, clipped = _text(item, item_length)
            if value is not None:
                selected.append(value)
            if clipped:
                truncated.add(name)
        data[name] = selected
    for name in ("difficulty_min", "difficulty_max"):
        if name in source:
            value = source[name]
            if value is None or type(value) is int and 1 <= value <= 5:
                data[name] = value
            else:
                truncated.add(name)
    if "ai_review_enabled" in source:
        value = source["ai_review_enabled"]
        if value is None or type(value) is bool:
            data["ai_review_enabled"] = value
        else:
            truncated.add("ai_review_enabled")

    while True:
        result = {**data, "truncated_fields": sorted(truncated)}
        if len(_json(result).encode("utf-8")) <= MAX_INPUT_BYTES:
            return result
        # Сокращаем самую большую строку, сохраняя Unicode и явный признак потери.
        strings = []
        for name, value in data.items():
            if isinstance(value, str) and value:
                strings.append((len(_json(value).encode("utf-8")), name, None, value))
            elif isinstance(value, list):
                strings.extend((len(_json(item).encode("utf-8")), name, index, item)
                               for index, item in enumerate(value) if item)
        if not strings:
            raise ValueError("Не удалось ограничить размер диагностического снимка.")
        _, name, index, value = max(strings, key=lambda item: (item[0], item[1], item[2] or 0))
        shortened = value[:len(value) // 2]
        if index is None:
            data[name] = shortened
        else:
            data[name][index] = shortened
        truncated.add(name)


def _closed(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def _safe(value, pattern):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def add_diagnostic(db, *, user_id, request_id, operation, mode, provider, outcome,
                   duration_ms, input_snapshot, stage="unknown", reason_code="unknown",
                   provider_http_status=None, app_version=None, now=None):
    """Добавляет строку без commit/очистки; caller держит штатные owner locks и existence guard."""
    if user_id is not None and (type(user_id) is not int or user_id < 1):
        raise ValueError("Недопустимый владелец диагностической записи.")
    try:
        duration = float(duration_ms) if type(duration_ms) in {int, float} else None
        if duration is not None and (not isfinite(duration) or duration < 0):
            duration = None
    except (ValueError, OverflowError):
        duration = None
    status = provider_http_status if type(provider_http_status) is int and 100 <= provider_http_status <= 599 else None
    record = GenerationDiagnostic(
        user_id=user_id, request_id=_safe(request_id, _SAFE_REQUEST_ID),
        operation=_closed(operation, OPERATIONS), mode=_closed(mode, MODES),
        provider=_closed(provider, PROVIDERS), outcome=_closed(outcome, OUTCOMES),
        stage=_closed(stage, STAGES), reason_code=_closed(reason_code, REASONS),
        duration_ms=duration, provider_http_status=status, app_version=_safe(app_version, _SAFE_VERSION),
        input_json=_json(snapshot_input(input_snapshot)), occurred_at=now or utc_now(),
    )
    db.add(record)
    db.flush()
    return record


def prune_diagnostics(db, now=None):
    """Общая транзакция caller: удаляет старше семи суток и оставляет последние MAX_ROWS."""
    now = now or utc_now()
    db.execute(delete(GenerationDiagnostic).where(
        GenerationDiagnostic.occurred_at < now - timedelta(days=RETENTION_DAYS)),
        execution_options={"synchronize_session": "fetch"})
    oldest = select(GenerationDiagnostic.id).order_by(
        GenerationDiagnostic.occurred_at.desc(), GenerationDiagnostic.id.desc()).offset(MAX_ROWS)
    db.execute(delete(GenerationDiagnostic).where(GenerationDiagnostic.id.in_(oldest)),
               execution_options={"synchronize_session": False})


def forget_diagnostics(db, user_id):
    """Явное удаление владельца в общей транзакции, дополняющее FK CASCADE."""
    db.execute(delete(GenerationDiagnostic).where(GenerationDiagnostic.user_id == user_id),
               execution_options={"synchronize_session": "fetch"})


def _iso(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def list_diagnostics(db, *, limit=20, offset=0, request_id=None, diagnostic_id=None,
                     include_input=False, errors_only=False, outcome=None, reason_code=None, now=None):
    """Только SELECT; содержимое и внутренний user_id доступны оператору по конкретному id."""
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= MAX_ROWS:
        raise ValueError("Недопустимые границы списка диагностики.")
    if diagnostic_id is not None and (type(diagnostic_id) is not int or diagnostic_id < 1):
        raise ValueError("Укажите положительный идентификатор записи.")
    if include_input and diagnostic_id is None:
        raise ValueError("Для содержимого запроса нужен конкретный идентификатор записи.")
    if request_id is not None and _safe(request_id, _SAFE_REQUEST_ID) is None:
        raise ValueError("Недопустимый идентификатор запроса.")
    if type(errors_only) is not bool:
        raise ValueError("Фильтр ошибок должен быть логическим значением.")
    if outcome is not None and (not isinstance(outcome, str) or outcome not in OUTCOMES):
        raise ValueError("Недопустимый исход операции.")
    if reason_code is not None and (not isinstance(reason_code, str) or reason_code not in REASONS):
        raise ValueError("Недопустимая причина отказа.")
    if errors_only and outcome == "success":
        raise ValueError("Нельзя совместить только ошибки с успешным исходом.")
    now = now or utc_now()
    retained = select(GenerationDiagnostic.id).where(
        GenerationDiagnostic.occurred_at >= now - timedelta(days=RETENTION_DAYS)).order_by(
        GenerationDiagnostic.occurred_at.desc(), GenerationDiagnostic.id.desc()).limit(MAX_ROWS).correlate(None)
    columns = [
        GenerationDiagnostic.id, GenerationDiagnostic.occurred_at, GenerationDiagnostic.request_id,
        GenerationDiagnostic.operation, GenerationDiagnostic.mode, GenerationDiagnostic.provider,
        GenerationDiagnostic.outcome, GenerationDiagnostic.stage, GenerationDiagnostic.reason_code,
        GenerationDiagnostic.duration_ms, GenerationDiagnostic.provider_http_status, GenerationDiagnostic.app_version,
        GenerationDiagnostic.user_id.is_not(None).label("registered_user"),
    ]
    if diagnostic_id is not None:
        columns.append(GenerationDiagnostic.user_id)
    if include_input:
        columns.append(GenerationDiagnostic.input_json)
    statement = select(*columns).where(GenerationDiagnostic.id.in_(retained))
    if diagnostic_id is not None:
        statement = statement.where(GenerationDiagnostic.id == diagnostic_id)
    if request_id is not None:
        statement = statement.where(GenerationDiagnostic.request_id == request_id)
    if errors_only:
        statement = statement.where(GenerationDiagnostic.outcome != "success")
    if outcome is not None:
        statement = statement.where(GenerationDiagnostic.outcome == outcome)
    if reason_code is not None:
        statement = statement.where(GenerationDiagnostic.reason_code == reason_code)
    statement = statement.order_by(GenerationDiagnostic.occurred_at.desc(), GenerationDiagnostic.id.desc()).limit(limit).offset(offset)
    with db.no_autoflush:
        rows = db.execute(statement).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        item["occurred_at"] = _iso(item["occurred_at"])
        if include_input:
            raw = item.pop("input_json")
            try:
                item["input"] = snapshot_input(json.loads(raw))
            except (ValueError, TypeError):
                item["input"] = None
                item["input_unavailable"] = True
        result.append(item)
    return result


def summarize_diagnostics(db, *, errors_only=False, outcome=None, reason_code=None, since=None, now=None):
    """Сводка сохранённых операций без ввода и идентификаторов, только SELECT.

    Глобальные TTL и лимит применяются раньше периода и фильтров. Срез [since, now)
    может начинаться не раньше TTL. Для согласованных SQL-итогов caller использует
    одну транзакцию REPEATABLE READ; функция не меняет режим и не коммитит её.
    """
    if type(errors_only) is not bool:
        raise ValueError("Фильтр ошибок должен быть логическим значением.")
    if outcome is not None and (not isinstance(outcome, str) or outcome not in OUTCOMES):
        raise ValueError("Недопустимый исход операции.")
    if reason_code is not None and (not isinstance(reason_code, str) or reason_code not in REASONS):
        raise ValueError("Недопустимая причина отказа.")
    if errors_only and outcome == "success":
        raise ValueError("Нельзя совместить только ошибки с успешным исходом.")
    now = utc_now() if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Время среза должно содержать часовой пояс.")
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(days=RETENTION_DAYS)
    if since is None:
        since = cutoff
    if not isinstance(since, datetime) or since.tzinfo is None or since.utcoffset() is None:
        raise ValueError("Начало периода должно содержать часовой пояс.")
    since = since.astimezone(timezone.utc)
    if since >= now:
        raise ValueError("Начало периода должно предшествовать срезу.")
    since = max(since, cutoff)

    model = GenerationDiagnostic
    retained = select(model.id).where(model.occurred_at >= cutoff).order_by(
        model.occurred_at.desc(), model.id.desc()).limit(MAX_ROWS).correlate(None)
    filters = [model.id.in_(retained), model.occurred_at >= since, model.occurred_at < now]
    if errors_only:
        filters.append(model.outcome != "success")
    if outcome is not None:
        filters.append(model.outcome == outcome)
    if reason_code is not None:
        filters.append(model.reason_code == reason_code)

    # Закрываем категории в SQL до группировки, включая старые повреждённые значения.
    categories = (("operation", OPERATIONS), ("mode", MODES), ("provider", PROVIDERS),
                  ("outcome", OUTCOMES), ("stage", STAGES), ("reason_code", REASONS))
    dimensions = [case((getattr(model, name).in_(sorted(allowed)), getattr(model, name)),
                       else_="unknown").label(name) for name, allowed in categories]
    dimensions.append(case((model.provider_http_status.between(100, 599), model.provider_http_status),
                           else_=None).label("provider_http_status"))
    count = func.count().label("count")
    statement = select(*dimensions, count).where(*filters).group_by(*dimensions).order_by(
        count.desc(), *(column.asc().nulls_first() for column in dimensions)).limit(SUMMARY_MAX_GROUPS)
    with db.no_autoflush:
        retained_records = db.scalar(select(func.count()).select_from(retained.subquery()))
        matched_records = db.scalar(select(func.count()).select_from(model).where(*filters))
        groups = [dict(row) for row in db.execute(statement).mappings().all()]
    shown_records = sum(row["count"] for row in groups)
    other_records = matched_records - shown_records
    return {
        "since_utc": _iso(since), "until_utc_exclusive": _iso(now),
        "retention_days": RETENTION_DAYS, "row_cap": MAX_ROWS, "max_groups": SUMMARY_MAX_GROUPS,
        "retained_records": retained_records, "matched_records": matched_records,
        "shown_records": shown_records, "other_records": other_records,
        "groups_complete": other_records == 0, "groups": groups,
        "filters": {"errors_only": errors_only, "outcome": outcome, "reason_code": reason_code},
    }

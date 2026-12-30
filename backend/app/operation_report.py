"""Период и агрегированный отчёт по ограниченному набору технических полей."""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from math import ceil
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Literal
from pydantic import BaseModel
from sqlalchemy import select, true
from .models import OperationMetric, ProductActivity, utc_now
from . import operation_metrics
from .operation_metrics import RETENTION_DAYS, TOKEN_FIELDS, prune_metrics
from .product_activity import activity_summary


class Totals(BaseModel):
    operations: int
    requests: int
    successful_requests: int
    successes: int
    success_rate: float | None
    outcomes: dict[str, int]
    provider_calls: int
    provider_attempts: int
    retries: int
    recovered_requests: int
    http_429: int
    http_503: int
    pending_attempts: int
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    thought_tokens: int | None
    total_tokens: int | None
    input_token_calls: int
    output_token_calls: int
    unknown_input_calls: int
    unknown_output_calls: int
    estimated_cost: None = None


class OperationBucket(Totals):
    operation: str
    mode: str
    provider: str


class ScoreSummary(BaseModel):
    count: int
    mean: float | None
    distribution: dict[str, int]


class ProductActivitySummary(BaseModel):
    presented: int
    saved: int
    rated: int
    share_created: int
    liked: int
    suitable: int
    taste: ScoreSummary
    clarity: ScoreSummary
    coverage: str


class DifficultyRangeCount(BaseModel):
    minimum: int | None
    maximum: int | None
    requests: int


class ModeSettings(BaseModel):
    mode: str
    requests: int
    difficulty_ranges: list[DifficultyRangeCount]
    equipment: dict[str, int]
    equipment_not_specified: int


def settings_summary(rows):
    groups = defaultdict(list)
    for row in rows:
        if row.operation != "ai_review":
            groups[row.mode].append(row)
    result = []
    for mode, items in sorted(groups.items()):
        ranges, equipment = Counter(), Counter()
        absent = 0
        for row in items:
            minimum, maximum = row.difficulty_min, row.difficulty_max
            if minimum is None and maximum is None and row.difficulty is not None:
                # Только уже сохранённое численное пожелание; текст не разбирается.
                minimum = maximum = row.difficulty
            ranges[(minimum, maximum)] += 1
            codes = set(filter(None, row.equipment.split(",")))
            equipment.update(codes)
            absent += int(not codes)
        result.append(ModeSettings(mode=mode, requests=len(items),
            difficulty_ranges=[DifficultyRangeCount(minimum=key[0], maximum=key[1], requests=count)
                for key, count in sorted(ranges.items(), key=lambda item: (item[0][0] or 0, item[0][1] or 0))],
            equipment=dict(sorted(equipment.items())), equipment_not_specified=absent))
    return result


class RepeatPresentations(BaseModel):
    one_or_more: int
    two_or_more: int
    three_or_more: int
    multiple_days: int


def repeat_presentations(db, visible, lower, upper, zone):
    """Подтверждённые показы новых подборов по местным дням за доступный период."""
    statement = select(OperationMetric.user_id, OperationMetric.presented_at).where(
        visible, OperationMetric.user_id.is_not(None), OperationMetric.operation == "generate",
        OperationMetric.outcome == "success", OperationMetric.presented_at >= lower,
        OperationMetric.presented_at < upper,
    ).execution_options(yield_per=1000)
    counts, first_day, multiple_days = Counter(), {}, set()
    for owner, shown in db.execute(statement):
        if shown.tzinfo is None:  # В SQLite значения UTC хранятся без смещения.
            shown = shown.replace(tzinfo=timezone.utc)
        day = shown.astimezone(zone).date()
        counts[owner] += 1
        if first_day.setdefault(owner, day) != day:
            multiple_days.add(owner)
    return RepeatPresentations(
        one_or_more=len(counts),
        two_or_more=sum(n >= 2 for n in counts.values()),
        three_or_more=sum(n >= 3 for n in counts.values()),
        multiple_days=len(multiple_days),
    )


class OperationReport(BaseModel):
    period: str
    timezone: str
    start_date: date
    end_date: date
    start_utc: datetime
    end_utc_exclusive: datetime
    retention_days: int
    first_record_at: datetime | None
    coverage: str
    totals: Totals
    by_operation: list[OperationBucket]
    requested_difficulty: dict[str, int]
    equipment: dict[str, int]
    product_activity: ProductActivitySummary
    repeat_presentations: RepeatPresentations
    settings_by_mode: list[ModeSettings]


def report_period(period, timezone_name, start=None, end=None, now=None):
    if len(timezone_name) > 80:
        raise ValueError("Укажите часовой пояс IANA.")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Укажите часовой пояс IANA, например Europe/Moscow.") from None
    today = (now or utc_now()).astimezone(zone).date()
    if period == "custom":
        if start is None or end is None:
            raise ValueError("Для своего периода укажите обе даты.")
    else:
        if start is not None or end is not None:
            raise ValueError("Даты задаются только для своего периода.")
        days = {"today": 1, "7d": 7, "30d": 30}.get(period)
        if days is None:
            raise ValueError("Выберите период: today, 7d, 30d или custom.")
        end = today
        start = today - timedelta(days=days - 1)
    if start > end or end > today or start < today - timedelta(days=RETENTION_DAYS - 1):
        raise ValueError("Период должен находиться в последних 90 календарных днях и не включать будущие даты.")
    lower = datetime.combine(start, time.min, zone).astimezone(timezone.utc)
    upper = datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    return start, end, lower, upper


def percentile(values, proportion):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, ceil(len(ordered) * proportion) - 1)]


def summarize(rows, *, request_latency=False):
    requests = [row for row in rows if row.operation != "ai_review"]
    outcomes = requests if request_latency else rows
    successes = sum(row.outcome == "success" for row in requests)
    calls = sum(row.calls for row in rows)
    inputs = sum(row.input_token_calls for row in rows)
    outputs = sum(row.output_token_calls for row in rows)
    values = dict(operations=len(rows), requests=len(requests), successful_requests=successes,
        successes=sum(row.outcome == "success" for row in rows),
        success_rate=successes / len(requests) if requests else None,
        outcomes=dict(sorted(Counter(row.outcome for row in outcomes).items())),
        provider_calls=calls, provider_attempts=sum(row.attempts for row in rows),
        retries=sum(max(0, row.attempts - row.calls) for row in rows),
        recovered_requests=sum(row.recovered_request for row in rows),
        http_429=sum(row.http_429 for row in rows), http_503=sum(row.http_503 for row in rows),
        pending_attempts=sum(max(0, row.attempts - row.finished_attempts) for row in rows),
        input_token_calls=inputs, output_token_calls=outputs,
        unknown_input_calls=max(0, calls - inputs), unknown_output_calls=max(0, calls - outputs))
    for name in TOKEN_FIELDS:
        known = [getattr(row, name) for row in rows if getattr(row, name) is not None]
        values[name] = sum(known) if known else None
    latencies = [row.duration_ms for row in (requests if request_latency else rows)]
    values.update(latency_p50_ms=percentile(latencies, .5), latency_p95_ms=percentile(latencies, .95))
    return values


def _retained_ids(model, now):
    """Тот же глобальный срез, который остался бы после штатной очистки."""
    return select(model.id).where(
        model.occurred_at >= now - timedelta(days=operation_metrics.RETENTION_DAYS)
    ).order_by(model.occurred_at.desc(), model.id.desc()).limit(operation_metrics.MAX_ROWS).correlate(None)


def operation_report(db, period="7d", timezone_name="Europe/Moscow", start=None, end=None, now=None, *, cleanup=True):
    """По умолчанию очищает метрики; cleanup=False делает только SELECT."""
    now = now or utc_now()
    start, end, lower, upper = report_period(period, timezone_name, start, end, now)
    if cleanup:
        prune_metrics(db, now)
        db.commit()
    metric_ids = None if cleanup else _retained_ids(OperationMetric, now)
    activity_ids = None if cleanup else _retained_ids(ProductActivity, now)
    visible = true()
    if metric_ids is not None:
        visible &= OperationMetric.id.in_(metric_ids)
    rows = db.scalars(select(OperationMetric).where(visible, OperationMetric.occurred_at >= lower,
                                                   OperationMetric.occurred_at < upper)).all()
    first = db.scalar(select(OperationMetric.occurred_at).where(visible).order_by(OperationMetric.occurred_at).limit(1))
    if first is not None and first.tzinfo is None:
        first = first.replace(tzinfo=timezone.utc)
    groups = defaultdict(list)
    difficulty, equipment = Counter(), Counter()
    for row in rows:
        groups[(row.operation, row.mode, row.provider)].append(row)
        if row.operation != "ai_review":
            if row.difficulty is not None:
                difficulty[str(row.difficulty)] += 1
            equipment.update(filter(None, row.equipment.split(",")))
    activity = activity_summary(db, lower, upper) if cleanup else activity_summary(
        db, lower, upper, metric_ids=metric_ids, activity_ids=activity_ids)
    return OperationReport(period=period, timezone=timezone_name, start_date=start, end_date=end,
        start_utc=lower, end_utc_exclusive=upper, retention_days=RETENTION_DAYS, first_record_at=first,
        coverage="Учёт начинается с установки метрик, без восстановления прошлых запросов. Запрос — принятая в выполнение генерация или доработка; период определяется временем начала. ИИ-проверки считаются отдельно. Успех означает прохождение генерации и проверок; сохранение истории и показ в браузере сюда не входят. Длительность — выполнение на сервере. Ошибки HTTP-структуры и входа до запуска не учитываются. Расход — только полученные значения, стоимость не задана.",
        totals=Totals(**summarize(rows, request_latency=True)),
        by_operation=[OperationBucket(operation=key[0], mode=key[1], provider=key[2], **summarize(value))
                      for key, value in sorted(groups.items())],
        requested_difficulty=dict(sorted(difficulty.items())), equipment=dict(sorted(equipment.items())),
        product_activity=activity, settings_by_mode=settings_summary(rows),
        repeat_presentations=repeat_presentations(db, visible, lower, upper, ZoneInfo(timezone_name)))

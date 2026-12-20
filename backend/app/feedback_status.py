"""Статусы обработки обращений: закрытые значения и атомарная смена ожидаемого состояния."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from .models import FeedbackReport, utc_now

RETENTION_DAYS = 30
MAX_ROWS = 5000
PROCESSING_STATUSES = frozenset({"new", "in_progress", "closed"})


class FeedbackNotFound(LookupError):
    """Обращения нет в доступном сохранённом периоде."""


class FeedbackStatusConflict(RuntimeError):
    """Другой оператор уже изменил состояние; случайная перезапись запрещена."""
    def __init__(self, current_status):
        self.current_status = checked_status(current_status)
        super().__init__("Состояние обращения изменилось. Проверьте текущий статус.")


@dataclass(frozen=True)
class FeedbackStatusChange:
    id: int
    processing_status: str
    processing_updated_at: datetime | None
    changed: bool


def checked_status(value):
    if not isinstance(value, str) or value not in PROCESSING_STATUSES:
        raise ValueError("Недопустимый статус обработки обращения.")
    return value


def retained_feedback_ids(now, *, max_rows=None, retention_days=None):
    """Общий срок и cap применяются до фильтрации, чтения детали и изменения статуса."""
    maximum = MAX_ROWS if max_rows is None else max_rows
    days = RETENTION_DAYS if retention_days is None else retention_days
    if type(maximum) is not int or maximum < 1:
        raise ValueError("Недопустимый лимит хранения обращений.")
    if type(days) is not int or days < 1:
        raise ValueError("Недопустимый срок хранения обращений.")
    return select(FeedbackReport.id).where(
        FeedbackReport.created_at >= now - timedelta(days=days)
    ).order_by(FeedbackReport.created_at.desc(), FeedbackReport.id.desc()).limit(maximum).correlate(None)


def change_feedback_status(db, *, report_id, status, expected_status, now=None):
    """Без commit/очистки; повтор того же изменения не меняет время и не читает содержимое."""
    if type(report_id) is not int or report_id < 1:
        raise ValueError("Укажите положительный идентификатор обращения.")
    target, expected = checked_status(status), checked_status(expected_status)
    moment = now if now is not None else utc_now()
    if not isinstance(moment, datetime):
        raise ValueError("Недопустимое время изменения статуса.")
    moment = moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
    columns = (FeedbackReport.id, FeedbackReport.processing_status, FeedbackReport.processing_updated_at)
    statement = select(*columns).where(
        FeedbackReport.id == report_id, FeedbackReport.id.in_(retained_feedback_ids(moment)))
    with db.no_autoflush:
        row = db.execute(statement.with_for_update()).mappings().one_or_none()
        if row is None:
            raise FeedbackNotFound("Обращение не найдено в сохранённом периоде.")
        current = checked_status(row["processing_status"])
        if current == target:
            return FeedbackStatusChange(report_id, current, row["processing_updated_at"], False)
        if current != expected:
            raise FeedbackStatusConflict(current)
        updated_id = db.execute(update(FeedbackReport).where(
            FeedbackReport.id == report_id,
            FeedbackReport.processing_status == expected,
            FeedbackReport.id.in_(retained_feedback_ids(moment)),
        ).values(processing_status=target, processing_updated_at=moment).returning(FeedbackReport.id),
            execution_options={"synchronize_session": "fetch"}).scalar_one_or_none()
        if updated_id is None:
            # SQLite не поддерживает FOR UPDATE; CAS защищает от смены после первого SELECT.
            latest = db.execute(statement).mappings().one_or_none()
            if latest is None:
                raise FeedbackNotFound("Обращение не найдено в сохранённом периоде.")
            current = checked_status(latest["processing_status"])
            if current == target:
                return FeedbackStatusChange(report_id, current, latest["processing_updated_at"], False)
            raise FeedbackStatusConflict(current)
        return FeedbackStatusChange(report_id, target, moment, True)

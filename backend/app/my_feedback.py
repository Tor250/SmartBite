"""Чтение собственных обращений в прежнем сохранённом периоде, без записи."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select

from . import feedback_status
from .models import FeedbackReport, utc_now


@dataclass(frozen=True)
class PersonalFeedbackItem:
    id: int
    kind: str
    comment: str
    created_at: datetime
    processing_status: str
    processing_updated_at: datetime | None
    input_attached: bool


@dataclass(frozen=True)
class PersonalFeedbackPage:
    items: tuple[PersonalFeedbackItem, ...]
    total: int
    page: int
    page_size: int
    retention_days: int


def _utc(value):
    if not isinstance(value, datetime):
        raise ValueError("Некорректное время обращения.")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def personal_feedback_page(db, *, user_id, page=1, page_size=20, kind=None, processing_status=None, now=None):
    """Владелец и фильтры применяются до count/page; cap общий, не отдельный на человека."""
    if type(user_id) is not int or user_id < 1:
        raise ValueError("Нужен владелец обращения.")
    if type(page) is not int or not 1 <= page <= feedback_status.MAX_ROWS:
        raise ValueError("Недопустимый номер страницы.")
    if type(page_size) is not int or not 1 <= page_size <= 50:
        raise ValueError("Недопустимый размер страницы.")
    if kind is not None and (not isinstance(kind, str) or kind not in {"feedback", "problem"}):
        raise ValueError("Недопустимый тип обращения.")
    if processing_status is not None:
        feedback_status.checked_status(processing_status)
    moment = _utc(now if now is not None else utc_now())
    conditions = [FeedbackReport.user_id == user_id,
                  FeedbackReport.id.in_(feedback_status.retained_feedback_ids(moment))]
    if kind is not None:
        conditions.append(FeedbackReport.kind == kind)
    if processing_status is not None:
        conditions.append(FeedbackReport.processing_status == processing_status)
    statement = select(
        FeedbackReport.id, FeedbackReport.kind, FeedbackReport.comment, FeedbackReport.created_at,
        FeedbackReport.processing_status, FeedbackReport.processing_updated_at,
        FeedbackReport.input_json.is_not(None).label("input_attached"),
        func.count().over().label("total"),
    ).where(*conditions).order_by(FeedbackReport.created_at.desc(), FeedbackReport.id.desc())
    with db.no_autoflush:
        rows = db.execute(statement.limit(page_size).offset((page - 1) * page_size)).mappings().all()
        # Непустая страница и total относятся к одному SELECT. За границей списка
        # нужен отдельный count, чтобы предложить возврат к первой странице.
        total = rows[0]["total"] if rows else db.scalar(
            select(func.count()).select_from(FeedbackReport).where(*conditions))
    if type(total) is not int or not 0 <= total <= feedback_status.MAX_ROWS:
        raise ValueError("Некорректный размер списка обращений.")
    items = tuple(PersonalFeedbackItem(
        id=row["id"], kind=row["kind"], comment=row["comment"], created_at=_utc(row["created_at"]),
        processing_status=feedback_status.checked_status(row["processing_status"]),
        processing_updated_at=_utc(row["processing_updated_at"]) if row["processing_updated_at"] else None,
        input_attached=bool(row["input_attached"]),
    ) for row in rows)
    return PersonalFeedbackPage(items, total, page, page_size, feedback_status.RETENTION_DAYS)

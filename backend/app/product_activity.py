"""События продукта без текстов, личной идентификации в отчёте и backfill."""
from collections import Counter
from datetime import timedelta
import hashlib
import logging
from sqlalchemy import func, select, update
from .models import OperationMetric, ProductActivity, Profile, User, utc_now

logger = logging.getLogger("smartbite.metrics")
RATING_FIELDS = ("liked", "suitable", "taste_score", "clarity_score")


def lock_activity_owner(db, user):
    """Сериализует короткое действие и удаление данных одного владельца."""
    db.execute(select(Profile.id).where(Profile.user_id == user.id).with_for_update())


def add_activity(db, user, recipe, event_type, values=None, *, cleanup=True):
    """Событие пишется в транзакции действия; его сбой не отменяет действие."""
    # Ошибка самого изменения рецепта должна остаться ошибкой основного сценария.
    db.flush()
    try:
        with db.begin_nested():
            lock_activity_owner(db, user)
            if db.scalar(select(User.id).where(User.id == user.id).with_for_update(read=True, key_share=True)) is None:
                return
            values = values or {}
            db.add(ProductActivity(user_id=user.id, recipe_id=recipe.id, event_type=event_type,
                **{name: values.get(name) for name in RATING_FIELDS}))
            db.flush()
            if cleanup:
                from .operation_metrics import prune_metrics
                prune_metrics(db)
    except Exception:
        logger.warning("product_activity_write_failed")


def acknowledge_presentation(db, user, receipt, now=None):
    """Один ответ можно подтвердить один раз в течение часа; неизвестный тихо пропускается."""
    now = now or utc_now()
    digest = hashlib.sha256(receipt.encode()).hexdigest()
    try:
        metric = db.scalar(select(OperationMetric).where(OperationMetric.presentation_hash == digest))
        if metric is None or metric.operation == "ai_review" or metric.outcome != "success":
            return
        if metric.user_id is not None:
            if user is None or user.id != metric.user_id:
                return
            lock_activity_owner(db, user)
            if db.scalar(select(User.id).where(User.id == user.id).with_for_update(read=True, key_share=True)) is None:
                return
        db.execute(update(OperationMetric).where(
            OperationMetric.id == metric.id, OperationMetric.presented_at.is_(None),
            OperationMetric.occurred_at >= now - timedelta(hours=1),
            OperationMetric.occurred_at <= now).values(presented_at=now),
            execution_options={"synchronize_session": "fetch"})
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("product_presentation_write_failed")


def _scores(rows, field):
    counts = Counter(getattr(row, field) for row in rows if getattr(row, field) is not None)
    count = sum(counts.values())
    return {"count": count, "mean": sum(score * amount for score, amount in counts.items()) / count if count else None,
            "distribution": {str(score): counts.get(score, 0) for score in range(1, 6)}}


def activity_summary(db, lower, upper, *, metric_ids=None, activity_ids=None):
    """Необязательные срезы повторяют retention для отчёта без записи."""
    metric_scope = [] if metric_ids is None else [OperationMetric.id.in_(metric_ids)]
    activity_scope = [] if activity_ids is None else [ProductActivity.id.in_(activity_ids)]
    presented = db.scalar(select(func.count(OperationMetric.id)).where(
        *metric_scope, OperationMetric.operation != "ai_review", OperationMetric.presented_at >= lower,
        OperationMetric.presented_at < upper)) or 0
    rows = db.scalars(select(ProductActivity).where(*activity_scope,
        ProductActivity.occurred_at >= lower, ProductActivity.occurred_at < upper)).all()
    counts = Counter(row.event_type for row in rows)
    ratings = [row for row in rows if row.event_type == "rated"]
    return {"presented": presented, "saved": counts["saved"], "rated": counts["rated"],
            "share_created": counts["share_created"], "liked": sum(row.liked is True for row in ratings),
            "suitable": sum(row.suitable is True for row in ratings),
            "taste": _scores(ratings, "taste_score"), "clarity": _scores(ratings, "clarity_score"),
            "coverage": "Новые события с момента установки. Показ — однократное подтверждение интерфейса после видимого кадра; потерянное подтверждение не восстанавливается. Сохранение — переход в избранное или явный импорт, оценка — изменение численных оценок/признаков, ссылка — создание новой ссылки. Повтор без изменения состояния не считается. У каждого этапа своё время события; действия могут относиться к старым рецептам, поэтому это объёмы за период, а не конверсия одной группы. Среднее и распределение — по переданным значениям в событиях, не по всем текущим отзывам. Тексты и названия не собираются; отключённые данные не восстанавливаются."}

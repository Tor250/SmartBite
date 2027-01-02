"""Личные недели: ссылки на рецепты и атомарная замена ожидаемой версии."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .models import Recipe, User, WeekPlan, WeekPlanEntry

MAX_PLANS = 1040


class PlanConflict(Exception):
    pass


class InvalidPlan(ValueError):
    pass


def week_date(value: str) -> date:
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise InvalidPlan("Укажите дату понедельника в формате ГГГГ-ММ-ДД.") from None
    if result.isoformat() != value or result.weekday() != 0:
        raise InvalidPlan("Укажите дату понедельника в формате ГГГГ-ММ-ДД.")
    return result


@dataclass(frozen=True)
class Entry:
    slot: int
    id: int | None
    batches: int
    done: bool


@dataclass(frozen=True)
class Plan:
    week: str
    version: int
    entries: tuple[Entry, ...]


def read_plan(db: Session, owner: int, week: date) -> Plan:
    # Версия и позиции читаются одним SQL-снимком, в том числе при конкурентной замене.
    rows = db.execute(select(WeekPlan.version, WeekPlanEntry.slot, WeekPlanEntry.recipe_id,
        WeekPlanEntry.batches, WeekPlanEntry.done).select_from(WeekPlan).outerjoin(
        WeekPlanEntry, WeekPlanEntry.plan_id == WeekPlan.id).where(
        WeekPlan.user_id == owner, WeekPlan.week == week).order_by(WeekPlanEntry.slot)).all()
    if not rows:
        return Plan(week.isoformat(), 0, ())
    return Plan(week.isoformat(), rows[0].version, tuple(Entry(*row[1:]) for row in rows if row.slot is not None))


def plan_page(db: Session, owner: int, before: date | None, limit: int):
    query = select(WeekPlan.week, WeekPlan.version, func.count(WeekPlanEntry.slot).label("dishes")).join(
        WeekPlanEntry, WeekPlanEntry.plan_id == WeekPlan.id).where(WeekPlan.user_id == owner)
    if before is not None:
        query = query.where(WeekPlan.week < before)
    rows = db.execute(query.group_by(WeekPlan.id, WeekPlan.week, WeekPlan.version)
        .order_by(WeekPlan.week.desc()).limit(limit + 1)).all()
    more = len(rows) > limit
    items = [dict(week=row.week.isoformat(), version=row.version, dishes=row.dishes) for row in rows[:limit]]
    return dict(items=items, next_before=items[-1]["week"] if more else None)


def replace_plan(db: Session, owner: int, week: date, expected: int, entries: tuple[Entry, ...]) -> Plan:
    if week.weekday() != 0 or type(expected) is not int or not 0 <= expected < 2147483647:
        raise InvalidPlan("Неверная неделя или версия.")
    if len(entries) > 21 or len({entry.slot for entry in entries}) != len(entries):
        raise InvalidPlan("В каждом приёме пищи допускается одно блюдо.")
    for entry in entries:
        if (type(entry.slot) is not int or not 0 <= entry.slot <= 20
            or type(entry.batches) is not int or not 1 <= entry.batches <= 10
            or type(entry.done) is not bool
            or (entry.id is not None and (type(entry.id) is not int or not 1 <= entry.id <= 2147483647))):
            raise InvalidPlan("Неверная запись меню.")
    # Блокировка владельца сериализует создание двух ещё не существующих недель.
    if db.scalar(select(User.id).where(User.id == owner).with_for_update()) is None:
        raise PlanConflict()
    current = read_plan(db, owner, week)
    if current.version != expected:
        raise PlanConflict()
    ids = {entry.id for entry in entries if entry.id is not None}
    owned = dict(db.execute(select(Recipe.id, Recipe.is_saved).where(Recipe.user_id == owner,
        Recipe.id.in_(ids))).all()) if ids else {}
    deleted_slots = {entry.slot for entry in current.entries if entry.id is None}
    # Убранное из книги блюдо можно сохранить только в прежнем неизменённом виде.
    # Иначе две такие записи не позволят удалить одну, не очищая всю неделю.
    retained = set(current.entries)
    if (ids != set(owned) or any(entry.id is not None and not owned[entry.id] and entry not in retained
        for entry in entries) or any(entry.id is None and entry.slot not in deleted_slots for entry in entries)):
        raise InvalidPlan("Выберите доступные рецепты из своей книги; удалённое блюдо можно убрать из плана.")
    if current.version == 0:
        count = db.scalar(select(func.count()).select_from(WeekPlan).where(WeekPlan.user_id == owner))
        if count >= MAX_PLANS:
            raise InvalidPlan("Достигнут предел сохранённых недель. Измените один из существующих планов.")
        record = WeekPlan(user_id=owner, week=week, version=1)
        db.add(record)
        db.flush()
        identity = record.id
    else:
        identity = db.scalar(select(WeekPlan.id).where(WeekPlan.user_id == owner, WeekPlan.week == week))
        result = db.execute(update(WeekPlan).where(WeekPlan.id == identity, WeekPlan.version == expected)
            .values(version=expected + 1).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise PlanConflict()
        db.execute(delete(WeekPlanEntry).where(WeekPlanEntry.plan_id == identity))
    db.add_all(WeekPlanEntry(plan_id=identity, slot=entry.slot, recipe_id=entry.id,
        batches=entry.batches, done=entry.done) for entry in entries)
    db.flush()
    return read_plan(db, owner, week)

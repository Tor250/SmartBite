"""SQL-хранилище кодов; транзакцией управляет вызывающий прикладной сценарий."""

from dataclasses import asdict
from datetime import timedelta, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .email_codes import CodePurpose, DeliveryStatus, EmailCode
from .models import EmailCodeRow


class SQLCodeStore:
    def __init__(self, db: Session) -> None:
        self._db = db

    def get(self, email: str, purpose: CodePurpose) -> EmailCode | None:
        row = self._db.execute(select(EmailCodeRow.__table__).where(
            EmailCodeRow.email == email, EmailCodeRow.purpose == purpose.value
        )).mappings().one_or_none()
        if row is None:
            return None
        values = dict(row)
        for key in ("created_at", "expires_at", "consumed_at"):
            value = values[key]
            if value is not None and value.tzinfo is None:
                values[key] = value.replace(tzinfo=timezone.utc)
        values["purpose"] = CodePurpose(values["purpose"])
        values["delivery_status"] = DeliveryStatus(values["delivery_status"])
        return EmailCode(**values)

    def reserve(self, code: EmailCode, interval: timedelta) -> bool:
        dialect = self._db.get_bind().dialect.name
        insert = postgres_insert if dialect == "postgresql" else sqlite_insert
        values = self._values(code)
        statement = insert(EmailCodeRow).values(**values).on_conflict_do_update(
            index_elements=["email", "purpose"],
            set_=values,
            where=EmailCodeRow.created_at <= code.created_at - interval,
        ).returning(EmailCodeRow.email)
        return self._db.execute(statement).scalar_one_or_none() is not None

    def replace(self, previous: EmailCode, updated: EmailCode) -> bool:
        statement = update(EmailCodeRow).where(
            EmailCodeRow.email == previous.email,
            EmailCodeRow.purpose == previous.purpose.value,
            EmailCodeRow.issue_id == previous.issue_id,
            EmailCodeRow.revision == previous.revision,
        ).values(**self._values(updated)).returning(EmailCodeRow.email).execution_options(synchronize_session=False)
        return self._db.execute(statement).scalar_one_or_none() is not None

    def delete(self, email: str, purpose: CodePurpose) -> None:
        self._db.execute(delete(EmailCodeRow).where(
            EmailCodeRow.email == email, EmailCodeRow.purpose == purpose.value
        ))

    @staticmethod
    def _values(code: EmailCode) -> dict:
        values = asdict(code)
        values["purpose"] = code.purpose.value
        values["delivery_status"] = code.delivery_status.value
        return values

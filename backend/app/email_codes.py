"""Независимое от базы данных управление одноразовыми кодами по электронной почте."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
import hashlib
import hmac
import re
import secrets
from typing import Callable, Protocol


CODE_TTL = timedelta(minutes=10)
MAX_CODE_ATTEMPTS = 5
CODE_RESEND_INTERVAL = timedelta(seconds=60)
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class CodePurpose(str, Enum):
    EMAIL_VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"
    LOGIN = "login"


class DeliveryStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    FAILED = "failed"


class CodeCheck(str, Enum):
    VERIFIED = "verified"
    INVALID = "invalid"
    EXPIRED = "expired"
    LOCKED = "locked"
    NOT_SENT = "not_sent"
    MISSING = "missing"
    ALREADY_USED = "already_used"
    CHANGED = "changed"


class CodeRateLimited(ValueError):
    """Повторный выпуск запрошен раньше разрешённого интервала."""

    retry_after = int(CODE_RESEND_INTERVAL.total_seconds())


class MailUnavailable(ValueError):
    """Выпуск нового кода требует настроенного отправителя."""


@dataclass(frozen=True)
class EmailCode:
    email: str
    purpose: CodePurpose
    digest: str
    created_at: datetime
    expires_at: datetime
    delivery_status: DeliveryStatus = DeliveryStatus.PENDING
    failed_attempts: int = 0
    consumed_at: datetime | None = None
    issue_id: str = field(default_factory=lambda: secrets.token_hex(16))
    revision: int = 0


@dataclass(frozen=True)
class CodeIssue:
    delivery_status: DeliveryStatus
    expires_at: datetime


class EmailCodeStore(Protocol):
    """Хранилище одного актуального кода для адреса и цели операции."""

    def get(self, email: str, purpose: CodePurpose) -> EmailCode | None: ...

    def reserve(self, code: EmailCode, interval: timedelta) -> bool: ...

    def replace(self, previous: EmailCode, updated: EmailCode) -> bool: ...

    def delete(self, email: str, purpose: CodePurpose) -> None: ...


class CodeSender(Protocol):
    """Граница отправки: адаптер сообщает, принял ли письмо почтовый сервер."""

    def send_code(self, email: str, purpose: CodePurpose, code: str) -> DeliveryStatus: ...


class EmailCodeService:
    """Координирует выпуск, отправку и проверку кодов через заменяемые порты."""

    def __init__(
        self,
        store: EmailCodeStore,
        sender: CodeSender | None,
        pepper: bytes,
        *,
        clock: Callable[[], datetime] | None = None,
        code_factory: Callable[[], str] | None = None,
        ttl: timedelta = CODE_TTL,
        max_attempts: int = MAX_CODE_ATTEMPTS,
        resend_interval: timedelta = CODE_RESEND_INTERVAL,
    ) -> None:
        if len(pepper) < 32:
            raise ValueError("Секрет для хеширования кодов должен содержать не менее 32 байт.")
        if ttl <= timedelta(0):
            raise ValueError("Срок действия кода должен быть положительным.")
        if max_attempts < 1:
            raise ValueError("Число попыток должно быть положительным.")
        if resend_interval < timedelta(0):
            raise ValueError("Интервал повторной отправки не может быть отрицательным.")
        self._store = store
        self._sender = sender
        self._pepper = pepper
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._code_factory = code_factory or (lambda: f"{secrets.randbelow(1_000_000):06d}")
        self._ttl = ttl
        self._max_attempts = max_attempts
        self._resend_interval = resend_interval

    def issue(self, email: str, purpose: CodePurpose) -> CodeIssue:
        """Сохраняет хеш нового кода, затем отправляет письмо и фиксирует статус."""
        if self._sender is None:
            raise MailUnavailable("Отправка почты пока недоступна.")
        normalized_email = self._normalize_email(email)
        now = self._clock()
        code = self._code_factory()
        if not re.fullmatch(r"[0-9]{6}", code):
            raise ValueError("Генератор должен вернуть шестизначный код.")

        record = EmailCode(
            email=normalized_email,
            purpose=purpose,
            digest="",
            created_at=now,
            expires_at=now + self._ttl,
        )
        record = replace(record, digest=self._digest(record, code))
        # Атомарное резервирование ограничивает отправку при одновременных запросах.
        if not self._store.reserve(record, self._resend_interval):
            raise CodeRateLimited("Повторный код можно запросить через минуту.")
        try:
            delivery_status = self._sender.send_code(normalized_email, purpose, code)
            if delivery_status not in (DeliveryStatus.ACCEPTED, DeliveryStatus.FAILED):
                delivery_status = DeliveryStatus.FAILED
        except Exception:
            delivery_status = DeliveryStatus.FAILED

        updated = replace(record, delivery_status=delivery_status, revision=record.revision + 1)
        if not self._store.replace(record, updated):
            delivery_status = DeliveryStatus.FAILED
        return CodeIssue(delivery_status=delivery_status, expires_at=record.expires_at)

    def verify(self, email: str, purpose: CodePurpose, candidate: str) -> CodeCheck:
        normalized_email = self._normalize_email(email)
        record = self._store.get(normalized_email, purpose)
        if record is None:
            return CodeCheck.MISSING
        if record.consumed_at is not None:
            return CodeCheck.ALREADY_USED
        if record.delivery_status is not DeliveryStatus.ACCEPTED:
            return CodeCheck.NOT_SENT

        now = self._clock()
        if now >= record.expires_at:
            return CodeCheck.EXPIRED
        if record.failed_attempts >= self._max_attempts:
            return CodeCheck.LOCKED
        if not re.fullmatch(r"[0-9]{6}", candidate) or not hmac.compare_digest(
            record.digest, self._digest(record, candidate)
        ):
            attempts = record.failed_attempts + 1
            if not self._store.replace(record, replace(
                record, failed_attempts=attempts, revision=record.revision + 1
            )):
                return CodeCheck.CHANGED
            return CodeCheck.INVALID

        if not self._store.replace(record, replace(
            record, consumed_at=now, revision=record.revision + 1
        )):
            return CodeCheck.CHANGED
        return CodeCheck.VERIFIED

    def delete(self, email: str, purpose: CodePurpose) -> None:
        """Удаляет код для заданного адреса и цели; можно вызывать повторно."""
        self._store.delete(self._normalize_email(email), purpose)

    def _digest(self, record: EmailCode, code: str) -> str:
        value = f"{record.email}\0{record.purpose.value}\0{record.issue_id}\0{code}"
        return hmac.new(self._pepper, value.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _normalize_email(email: str) -> str:
        normalized = email.strip().casefold()
        if len(normalized) > 320 or not _EMAIL_RE.fullmatch(normalized):
            raise ValueError("Укажите корректный адрес электронной почты.")
        return normalized

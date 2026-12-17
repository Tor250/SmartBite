from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from app.email_codes import (
    CodeCheck,
    CodePurpose,
    CodeRateLimited,
    DeliveryStatus,
    EmailCode,
    EmailCodeService,
)


@dataclass
class MemoryCodeStore:
    records: dict[tuple[str, CodePurpose], EmailCode]

    def __init__(self):
        self.records = {}

    def get(self, email: str, purpose: CodePurpose) -> EmailCode | None:
        return self.records.get((email, purpose))

    def reserve(self, code: EmailCode, interval: timedelta) -> bool:
        previous = self.get(code.email, code.purpose)
        if previous is not None and code.created_at - previous.created_at < interval:
            return False
        self.records[(code.email, code.purpose)] = code
        return True

    def replace(self, previous: EmailCode, updated: EmailCode) -> bool:
        if self.get(previous.email, previous.purpose) != previous:
            return False
        self.records[(updated.email, updated.purpose)] = updated
        return True

    def delete(self, email: str, purpose: CodePurpose) -> None:
        self.records.pop((email, purpose), None)


class FakeCodeSender:
    def __init__(self, status=DeliveryStatus.ACCEPTED, error=None):
        self.status = status
        self.error = error
        self.messages = []

    def send_code(self, email: str, purpose: CodePurpose, code: str) -> DeliveryStatus:
        self.messages.append((email, purpose, code))
        if self.error:
            raise self.error
        return self.status


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


@pytest.fixture
def workflow():
    store = MemoryCodeStore()
    sender = FakeCodeSender()
    clock = FakeClock()
    service = EmailCodeService(
        store,
        sender,
        pepper=b"test-only-secret-pepper-value-32-bytes",
        clock=clock,
        code_factory=lambda: "123456",
        max_attempts=3,
    )
    return service, store, sender, clock


@pytest.mark.parametrize("purpose", list(CodePurpose))
def test_issue_normalizes_email_persists_only_digest_and_records_accepted_status(workflow, purpose):
    service, store, sender, _ = workflow

    result = service.issue("  Cook@Example.org ", purpose)
    saved = store.get("cook@example.org", purpose)

    assert result.delivery_status is DeliveryStatus.ACCEPTED
    assert result.expires_at == saved.expires_at
    assert sender.messages == [("cook@example.org", purpose, "123456")]
    assert saved.delivery_status is DeliveryStatus.ACCEPTED
    assert saved.digest != "123456"
    assert "123456" not in saved.digest


def test_successful_code_can_only_be_used_once(workflow):
    service, _, _, _ = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.VERIFIED
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.ALREADY_USED


def test_invalid_codes_increment_attempts_then_lock_challenge(workflow):
    service, store, _, _ = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "000000") is CodeCheck.INVALID
    assert store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION).failed_attempts == 1
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "000000") is CodeCheck.INVALID
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "000000") is CodeCheck.INVALID
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.LOCKED


def test_expired_code_is_rejected(workflow):
    service, _, _, clock = workflow
    service.issue("cook@example.org", CodePurpose.PASSWORD_RESET)
    clock.now += timedelta(minutes=10)

    assert service.verify("cook@example.org", CodePurpose.PASSWORD_RESET, "123456") is CodeCheck.EXPIRED


@pytest.mark.parametrize("status", [DeliveryStatus.FAILED, DeliveryStatus.PENDING])
def test_code_cannot_be_used_until_sender_accepts_message(workflow, status):
    service, _, sender, _ = workflow
    sender.status = status

    result = service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert result.delivery_status is DeliveryStatus.FAILED
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.NOT_SENT


def test_sender_exception_is_recorded_as_failed_without_leaking_error(workflow):
    service, store, sender, _ = workflow
    sender.error = RuntimeError("smtp credentials must not be exposed")

    result = service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert result.delivery_status is DeliveryStatus.FAILED
    assert store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION).delivery_status is DeliveryStatus.FAILED


def test_new_code_replaces_previous_code(workflow):
    _, store, sender, clock = workflow
    codes = iter(["123456", "654321"])
    service = EmailCodeService(
        store,
        sender,
        pepper=b"test-only-secret-pepper-value-32-bytes",
        clock=clock,
        code_factory=lambda: next(codes),
    )

    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    sender.messages.clear()
    clock.now += timedelta(seconds=60)
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.INVALID
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "654321") is CodeCheck.VERIFIED


def test_code_purposes_are_isolated_and_records_can_be_deleted(workflow):
    service, store, _, _ = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    service.issue("cook@example.org", CodePurpose.PASSWORD_RESET)

    service.delete("COOK@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION) is None
    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.MISSING
    assert service.verify("cook@example.org", CodePurpose.PASSWORD_RESET, "123456") is CodeCheck.VERIFIED


def test_invalid_email_and_weak_pepper_are_rejected(workflow):
    service, store, sender, clock = workflow
    with pytest.raises(ValueError, match="корректный адрес"):
        service.issue("not-an-email", CodePurpose.EMAIL_VERIFICATION)
    with pytest.raises(ValueError, match="32 байт"):
        EmailCodeService(store, sender, pepper=b"short", clock=clock)


@pytest.mark.parametrize("candidate", ["12345", "１２３４５６", "abc123"])
def test_malformed_code_is_rejected_without_crashing(workflow, candidate):
    service, _, _, _ = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, candidate) is CodeCheck.INVALID


def test_resend_interval_prevents_new_messages_and_keeps_original_code(workflow):
    service, store, sender, clock = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    original = store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    clock.now += timedelta(seconds=59)

    with pytest.raises(CodeRateLimited):
        service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert len(sender.messages) == 1
    assert store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION) == original


def test_hashes_are_bound_to_operation_and_issue(workflow):
    service, store, _, clock = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    first = store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION).digest
    service.issue("cook@example.org", CodePurpose.PASSWORD_RESET)
    assert store.get("cook@example.org", CodePurpose.PASSWORD_RESET).digest != first
    clock.now += timedelta(seconds=60)
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    assert store.get("cook@example.org", CodePurpose.EMAIL_VERIFICATION).digest != first


def test_competing_change_prevents_successful_verification(workflow, monkeypatch):
    service, store, _, _ = workflow
    service.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)
    monkeypatch.setattr(store, "replace", lambda _previous, _updated: False)

    assert service.verify("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is CodeCheck.CHANGED

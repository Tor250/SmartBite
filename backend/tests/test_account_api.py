from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import main
from app.account_api import get_code_sender
from app.email_codes import CodePurpose, DeliveryStatus
from app.email_code_store import SQLCodeStore
from app.models import EmailCodeRow, LoginSession, User, utc_now
from test_api import auth, register


EMAIL = "cook@example.org"
PASSWORD = "strong-pass-123"


def begin_registration(client):
    return client.post("/api/auth/register", json={"email": EMAIL, "password": PASSWORD})


def wrong_code(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


def test_registration_issues_no_session_before_email_verification(api_client, db_session):
    registered = begin_registration(api_client)
    code = api_client.mailbox.messages[-1][2]

    assert registered.status_code == 201
    assert "access_token" not in registered.json()
    assert code not in registered.text
    assert db_session.scalar(select(func.count(LoginSession.id))) == 0
    denied = api_client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "EMAIL_NOT_VERIFIED"
    assert db_session.scalar(select(func.count(LoginSession.id))) == 0

    verified = api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD})
    assert verified.status_code == 200
    assert api_client.get("/api/profile", headers=auth(verified.json()["access_token"])).status_code == 200
    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD}).status_code == 400


def test_resend_is_limited_and_does_not_replace_first_message(api_client, db_session):
    begin_registration(api_client)
    row = db_session.scalar(select(EmailCodeRow))
    issue_id = row.issue_id

    repeated = api_client.post("/api/auth/email/request", json={"email": EMAIL})

    assert repeated.status_code == 429
    assert repeated.headers["Retry-After"] == "60"
    assert len(api_client.mailbox.messages) == 1
    db_session.expire_all()
    assert db_session.scalar(select(EmailCodeRow)).issue_id == issue_id


def test_five_wrong_attempts_prevent_using_correct_code(api_client, db_session):
    begin_registration(api_client)
    code = api_client.mailbox.messages[-1][2]
    for _ in range(5):
        assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": wrong_code(code), "password": PASSWORD}).status_code == 400

    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD}).status_code == 400
    db_session.expire_all()
    assert db_session.scalar(select(EmailCodeRow)).failed_attempts == 5
    assert db_session.scalar(select(User)).email_verified_at is None


def test_expired_code_can_be_replaced_after_interval(api_client, db_session):
    begin_registration(api_client)
    row = db_session.scalar(select(EmailCodeRow))
    row.created_at = utc_now() - timedelta(minutes=11)
    row.expires_at = utc_now() - timedelta(minutes=1)
    db_session.commit()
    old_code = api_client.mailbox.messages[-1][2]
    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": old_code, "password": PASSWORD}).status_code == 400

    assert api_client.post("/api/auth/email/request", json={"email": EMAIL}).status_code == 202
    new_code = api_client.mailbox.messages[-1][2]
    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": new_code, "password": PASSWORD}).status_code == 200


def test_failed_mail_delivery_does_not_allow_verification(api_client, db_session):
    api_client.mailbox.status = DeliveryStatus.FAILED
    result = begin_registration(api_client)
    assert result.status_code == 201
    code = api_client.mailbox.messages[-1][2]

    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD}).status_code == 400
    db_session.expire_all()
    assert db_session.scalar(select(User)).email_verified_at is None
    assert db_session.scalar(select(func.count(LoginSession.id))) == 0


def test_password_reset_revokes_all_sessions_and_changes_password(api_client):
    account = register(api_client, EMAIL, PASSWORD)
    second = api_client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    assert api_client.post("/api/auth/password/request", json={"email": EMAIL}).status_code == 202
    code = api_client.mailbox.messages[-1][2]

    reset = api_client.post("/api/auth/password/reset", json={"email": EMAIL, "code": code, "password": "new-strong-pass-456"})

    assert reset.status_code == 200
    assert api_client.get("/api/profile", headers=auth(account["access_token"])).status_code == 401
    assert api_client.get("/api/profile", headers=auth(second["access_token"])).status_code == 401
    assert api_client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 401
    assert api_client.post("/api/auth/login", json={"email": EMAIL, "password": "new-strong-pass-456"}).status_code == 200
    assert api_client.post("/api/auth/password/reset", json={"email": EMAIL, "code": code, "password": "another-password"}).status_code == 400


def test_reset_request_does_not_disclose_unknown_address(api_client):
    register(api_client, EMAIL, PASSWORD)
    unknown = api_client.post("/api/auth/password/request", json={"email": "unknown@example.org"})
    known = api_client.post("/api/auth/password/request", json={"email": EMAIL})

    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len(api_client.mailbox.messages) == 2


def test_failed_password_reset_mail_reports_service_error(api_client, db_session):
    register(api_client, EMAIL, PASSWORD)
    api_client.mailbox.status = DeliveryStatus.FAILED

    response = api_client.post("/api/auth/password/request", json={"email": EMAIL})

    assert response.status_code == 503
    assert "Не удалось отправить" in response.json()["detail"]
    db_session.expire_all()
    record = db_session.scalar(select(EmailCodeRow).where(EmailCodeRow.purpose == "password_reset"))
    assert record.delivery_status == "failed"
    code = api_client.mailbox.messages[-1][2]
    assert api_client.post("/api/auth/password/reset", json={
        "email": EMAIL, "code": code, "password": "new-strong-pass-456",
    }).status_code == 400


def test_consumption_is_rolled_back_when_password_update_fails(api_client, db_session, monkeypatch):
    register(api_client, EMAIL, PASSWORD)
    api_client.post("/api/auth/password/request", json={"email": EMAIL})
    code = api_client.mailbox.messages[-1][2]

    def fail(_password):
        raise RuntimeError("synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr("app.account_api.hash_password", fail)
        with pytest.raises(RuntimeError, match="synthetic failure"):
            api_client.post("/api/auth/password/reset", json={"email": EMAIL, "code": code, "password": "new-strong-pass-456"})
    db_session.rollback()

    assert api_client.post("/api/auth/password/reset", json={"email": EMAIL, "code": code, "password": "new-strong-pass-456"}).status_code == 200


def test_sql_store_rejects_stale_code_replacement(api_client, db_session):
    begin_registration(api_client)
    store = SQLCodeStore(db_session)
    first_reader = store.get(EMAIL, CodePurpose.EMAIL_VERIFICATION)
    second_reader = store.get(EMAIL, CodePurpose.EMAIL_VERIFICATION)

    assert store.replace(first_reader, replace(first_reader, consumed_at=utc_now(), revision=first_reader.revision + 1))
    db_session.commit()
    assert not store.replace(second_reader, replace(second_reader, consumed_at=utc_now(), revision=second_reader.revision + 1))


def test_account_deletion_removes_email_code_records(api_client, db_session):
    account = register(api_client, EMAIL, PASSWORD)
    assert db_session.scalar(select(func.count(EmailCodeRow.email))) == 1

    assert api_client.delete("/api/account", headers=auth(account["access_token"])).status_code == 204
    assert db_session.scalar(select(func.count(EmailCodeRow.email))) == 0


def test_received_code_can_be_verified_when_smtp_is_disabled(api_client):
    begin_registration(api_client)
    code = api_client.mailbox.messages[-1][2]
    main.app.dependency_overrides[get_code_sender] = lambda: None

    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD}).status_code == 200


def test_disabled_mail_does_not_create_account(api_client, db_session):
    main.app.dependency_overrides[get_code_sender] = lambda: None

    assert begin_registration(api_client).status_code == 503
    assert db_session.scalar(select(func.count(User.id))) == 0


def test_missing_hmac_secret_returns_service_error(api_client, monkeypatch):
    monkeypatch.delenv("SMARTBITE_EMAIL_CODE_SECRET")

    assert begin_registration(api_client).status_code == 503
    assert not api_client.mailbox.messages


def test_invalid_email_verification_returns_validation_error(api_client):
    assert api_client.post("/api/auth/email/verify", json={"email": "not-an-email", "code": "123456"}).status_code == 422


def test_failed_resend_is_recorded_and_reports_service_error(api_client, db_session):
    begin_registration(api_client)
    row = db_session.scalar(select(EmailCodeRow))
    row.created_at = utc_now() - timedelta(minutes=2)
    db_session.commit()
    api_client.mailbox.status = DeliveryStatus.FAILED

    assert api_client.post("/api/auth/email/request", json={"email": EMAIL}).status_code == 503
    db_session.expire_all()
    assert db_session.scalar(select(EmailCodeRow)).delivery_status == "failed"


def test_email_confirmation_requires_both_password_and_code(api_client, db_session):
    begin_registration(api_client)
    code = api_client.mailbox.messages[-1][2]

    denied = api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": "wrong-password"})

    assert denied.status_code == 401
    assert db_session.scalar(select(func.count(LoginSession.id))) == 0
    assert api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD}).status_code == 200


def test_verification_revokes_legacy_unverified_sessions(api_client, db_session):
    from app.auth_service import register_user

    legacy = register_user(db_session, EMAIL, PASSWORD)
    assert api_client.get("/api/profile", headers=auth(legacy.access_token)).status_code == 403
    assert api_client.post("/api/auth/email/request", json={"email": EMAIL}).status_code == 202
    code = api_client.mailbox.messages[-1][2]
    verified = api_client.post("/api/auth/email/verify", json={"email": EMAIL, "code": code, "password": PASSWORD})

    assert verified.status_code == 200
    assert api_client.get("/api/profile", headers=auth(legacy.access_token)).status_code == 401
    assert api_client.get("/api/profile", headers=auth(verified.json()["access_token"])).status_code == 200

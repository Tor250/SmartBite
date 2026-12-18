from email.message import EmailMessage

import pytest

from app.email_codes import CodePurpose, DeliveryStatus, EmailCodeService
from app.smtp_sender import SMTPCodeSender, SMTPSettings, configured_code_sender


class FakeSMTP:
    def __init__(self, refused=None):
        self.refused = refused or {}
        self.message = None
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.calls.append("closed")

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context):
        self.calls.append(("starttls", context.check_hostname))

    def login(self, username, password):
        self.calls.append(("login", username, password))

    def send_message(self, message):
        self.message = message
        self.calls.append("send_message")
        return self.refused


def settings(**changes):
    values = {
        "host": "smtp.example.test",
        "port": 587,
        "username": "mailer@example.test",
        "password": "test-password",
        "from_address": "noreply@example.test",
    }
    values.update(changes)
    return SMTPSettings(**values)


def test_smtp_sender_uses_starttls_and_reports_server_acceptance(monkeypatch):
    smtp = FakeSMTP()
    calls = []

    def create_smtp(host, port, timeout):
        calls.append((host, port, timeout))
        return smtp

    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP", create_smtp)
    sender = SMTPCodeSender(settings())

    status = sender.send_code("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456")

    assert status is DeliveryStatus.ACCEPTED
    assert calls == [("smtp.example.test", 587, 10)]
    assert ("login", "mailer@example.test", "test-password") in smtp.calls
    assert smtp.calls.count("ehlo") == 2
    assert ("starttls", True) in smtp.calls
    assert smtp.message["To"] == "cook@example.org"
    assert "123456" in smtp.message.get_content()


def test_smtp_sender_reports_recipient_rejection(monkeypatch):
    smtp = FakeSMTP(refused={"cook@example.org": (550, b"rejected")})
    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP", lambda *_args, **_kwargs: smtp)

    status = SMTPCodeSender(settings()).send_code(
        "cook@example.org", CodePurpose.PASSWORD_RESET, "123456"
    )

    assert status is DeliveryStatus.FAILED
    assert smtp.message["Subject"] == "Восстановление пароля SmartBite"


def test_smtp_login_code_has_separate_subject(monkeypatch):
    smtp = FakeSMTP()
    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP", lambda *_args, **_kwargs: smtp)
    assert SMTPCodeSender(settings()).send_code("cook@example.test", CodePurpose.LOGIN, "123456") is DeliveryStatus.ACCEPTED
    assert smtp.message["Subject"] == "Код входа в SmartBite"


def test_smtp_ssl_connection_skips_starttls(monkeypatch):
    smtp = FakeSMTP()
    calls = []

    def create_smtp_ssl(host, port, timeout, context):
        calls.append((host, port, timeout, context.check_hostname))
        return smtp

    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP_SSL", create_smtp_ssl)

    status = SMTPCodeSender(settings(port=465, implicit_tls=True)).send_code(
        "cook@example.org", CodePurpose.PASSWORD_RESET, "123456"
    )

    assert status is DeliveryStatus.ACCEPTED
    assert calls == [("smtp.example.test", 465, 10, True)]
    assert not any(isinstance(call, tuple) and call[0] == "starttls" for call in smtp.calls)


def test_smtp_network_error_is_reported_to_workflow(monkeypatch):
    def fail_to_connect(*_args, **_kwargs):
        raise OSError("connection failed")

    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP", fail_to_connect)
    sender = SMTPCodeSender(settings())

    with pytest.raises(OSError, match="connection failed"):
        sender.send_code("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456")


def test_message_has_smartbite_sender_and_valid_code_content(monkeypatch):
    smtp = FakeSMTP()
    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP", lambda *_args, **_kwargs: smtp)

    SMTPCodeSender(settings(from_name="SmartBite", from_address="mail@example.test")).send_code(
        "cook@example.org", CodePurpose.EMAIL_VERIFICATION, "004201"
    )

    assert smtp.message["From"] == "SmartBite <mail@example.test>"
    assert isinstance(smtp.message, EmailMessage)
    assert "004201" in smtp.message.get_content()


@pytest.mark.parametrize(
    ("refused", "expected_status"),
    [
        ({}, DeliveryStatus.ACCEPTED),
        ({"cook@example.org": (550, b"rejected")}, DeliveryStatus.FAILED),
    ],
)
def test_smtp_response_status_is_saved_by_code_workflow(monkeypatch, refused, expected_status):
    class MemoryStore:
        def __init__(self):
            self.record = None

        def get(self, _email, _purpose):
            return self.record

        def reserve(self, record, _interval):
            self.record = record
            return True

        def replace(self, previous, updated):
            if self.record != previous:
                return False
            self.record = updated
            return True

        def delete(self, _email, _purpose):
            self.record = None

    smtp = FakeSMTP(refused=refused)
    monkeypatch.setattr("app.smtp_sender.smtplib.SMTP", lambda *_args, **_kwargs: smtp)
    store = MemoryStore()
    workflow = EmailCodeService(
        store,
        SMTPCodeSender(settings()),
        pepper=b"test-only-secret-pepper-value-32-bytes",
        code_factory=lambda: "123456",
    )

    issue = workflow.issue("cook@example.org", CodePurpose.EMAIL_VERIFICATION)

    assert issue.delivery_status is expected_status
    assert store.record.delivery_status is expected_status


@pytest.fixture
def smtp_environment(monkeypatch):
    for key in ("HOST", "PORT", "TLS", "USERNAME", "PASSWORD"):
        monkeypatch.delenv(f"SMARTBITE_SMTP_{key}", raising=False)
    monkeypatch.setenv("SMARTBITE_SMTP_USERNAME", "smartbite@example.test")
    monkeypatch.setenv("SMARTBITE_SMTP_PASSWORD", "test-app-password")
    return monkeypatch


def test_missing_credentials_leave_smtp_disabled(smtp_environment):
    smtp_environment.delenv("SMARTBITE_SMTP_USERNAME")
    smtp_environment.delenv("SMARTBITE_SMTP_PASSWORD")

    assert configured_code_sender() is None


@pytest.mark.parametrize("missing", ["USERNAME", "PASSWORD"])
def test_partial_credentials_are_rejected(smtp_environment, missing):
    smtp_environment.delenv(f"SMARTBITE_SMTP_{missing}")

    with pytest.raises(ValueError, match="Укажите SMARTBITE_SMTP_USERNAME"):
        configured_code_sender()


@pytest.mark.parametrize("tls,port", [("ssl", 465), ("starttls", 587)])
def test_environment_configures_encrypted_sender_without_network(smtp_environment, tls, port):
    smtp_environment.setenv("SMARTBITE_SMTP_TLS", tls)
    smtp_environment.setenv("SMARTBITE_SMTP_PORT", str(port))
    smtp = FakeSMTP()
    connections = []

    def connect(host, port, timeout, **_kwargs):
        connections.append((host, port, timeout))
        return smtp

    smtp_environment.setattr("app.smtp_sender.smtplib.SMTP", connect)
    smtp_environment.setattr("app.smtp_sender.smtplib.SMTP_SSL", connect)

    sender = configured_code_sender()
    assert sender.send_code("cook@example.org", CodePurpose.EMAIL_VERIFICATION, "123456") is DeliveryStatus.ACCEPTED
    assert connections == [("smtp.gmail.com", port, 10)]
    assert ("login", "smartbite@example.test", "test-app-password") in smtp.calls
    assert smtp.message["From"] == "SmartBite <smartbite@example.test>"
    assert (("starttls", True) in smtp.calls) == (tls == "starttls")


@pytest.mark.parametrize(
    "key,value",
    [("HOST", ""), ("PORT", "invalid"), ("PORT", "0"), ("PORT", "65536"), ("TLS", "none")],
)
def test_invalid_configuration_is_rejected_without_exposing_password(smtp_environment, key, value):
    smtp_environment.setenv(f"SMARTBITE_SMTP_{key}", value)

    with pytest.raises(ValueError) as error:
        configured_code_sender()

    assert "test-app-password" not in str(error.value)


def test_smtp_settings_representation_omits_password():
    assert "test-password" not in repr(settings())

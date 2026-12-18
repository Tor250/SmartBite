"""SMTP-адаптер для отправки одноразовых кодов без привязки к провайдеру."""

from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from os import getenv
import smtplib
import ssl

from .email_codes import CodePurpose, DeliveryStatus


@dataclass(frozen=True)
class SMTPSettings:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    from_address: str
    from_name: str = "SmartBite"
    timeout_seconds: float = 10
    implicit_tls: bool = False


def configured_code_sender() -> "SMTPCodeSender | None":
    """Создаёт отправителя из окружения; без реквизитов почта остаётся отключённой."""
    username = getenv("SMARTBITE_SMTP_USERNAME", "").strip()
    password = getenv("SMARTBITE_SMTP_PASSWORD", "").strip()
    if not username and not password:
        return None
    if not username or not password:
        raise ValueError("Укажите SMARTBITE_SMTP_USERNAME и SMARTBITE_SMTP_PASSWORD.")

    host = getenv("SMARTBITE_SMTP_HOST", "smtp.gmail.com").strip()
    if not host:
        raise ValueError("Укажите SMARTBITE_SMTP_HOST.")
    if host.casefold() == "smtp.gmail.com":
        # Google показывает пароль приложения группами; пробелы между ними не входят в пароль.
        password = "".join(password.split())
    try:
        port = int(getenv("SMARTBITE_SMTP_PORT", "465"))
    except ValueError:
        raise ValueError("SMARTBITE_SMTP_PORT должен быть числом от 1 до 65535.") from None
    if not 1 <= port <= 65535:
        raise ValueError("SMARTBITE_SMTP_PORT должен быть числом от 1 до 65535.")
    tls = getenv("SMARTBITE_SMTP_TLS", "ssl").strip().casefold()
    if tls not in {"ssl", "starttls"}:
        raise ValueError("SMARTBITE_SMTP_TLS должен быть ssl или starttls.")

    return SMTPCodeSender(SMTPSettings(
        host=host,
        port=port,
        username=username,
        password=password,
        from_address=username,
        implicit_tls=tls == "ssl",
    ))


class SMTPCodeSender:
    """Передаёт письмо SMTP-серверу и возвращает его ответ о приёме письма."""

    def __init__(self, settings: SMTPSettings) -> None:
        self._settings = settings

    def send_code(self, email: str, purpose: CodePurpose, code: str) -> DeliveryStatus:
        message = self._build_message(email, purpose, code)
        if self._settings.implicit_tls:
            connection = smtplib.SMTP_SSL(
                self._settings.host,
                self._settings.port,
                timeout=self._settings.timeout_seconds,
                context=ssl.create_default_context(),
            )
        else:
            connection = smtplib.SMTP(
                self._settings.host,
                self._settings.port,
                timeout=self._settings.timeout_seconds,
            )

        with connection as smtp:
            if not self._settings.implicit_tls:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            smtp.login(self._settings.username, self._settings.password)
            refused = smtp.send_message(message)
        return DeliveryStatus.FAILED if email in refused else DeliveryStatus.ACCEPTED

    def _build_message(self, email: str, purpose: CodePurpose, code: str) -> EmailMessage:
        message = EmailMessage()
        message["From"] = formataddr((self._settings.from_name, self._settings.from_address))
        message["To"] = email
        message["Subject"] = self._subject(purpose)
        message.set_content(
            f"{self._subject(purpose)}\n\n"
            f"Ваш код: {code}\n"
            "Срок действия кода — 10 минут. Если вы не запрашивали код, проигнорируйте это письмо."
        )
        return message

    @staticmethod
    def _subject(purpose: CodePurpose) -> str:
        if purpose is CodePurpose.EMAIL_VERIFICATION:
            return "Подтверждение адреса SmartBite"
        if purpose is CodePurpose.LOGIN:
            return "Код входа в SmartBite"
        return "Восстановление пароля SmartBite"

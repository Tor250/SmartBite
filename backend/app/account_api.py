"""HTTP-маршруты регистрации, подтверждения почты и восстановления доступа."""

from os import getenv

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth_service import (
    EmailNotVerified, create_user, hash_password, login_user, new_session,
    revoke_session, validate_password, verify_password,
)
from .database import get_db
from .email_codes import CodeCheck, CodePurpose, CodeRateLimited, CodeSender, DeliveryStatus, EmailCodeService, MailUnavailable
from .email_code_store import SQLCodeStore
from .models import LoginSession, User, utc_now
from .smtp_sender import configured_code_sender


router = APIRouter(prefix="/api/auth", tags=["Аккаунт"])
bearer = HTTPBearer(auto_error=False)
GENERIC_CODE_MESSAGE = "Если адрес зарегистрирован и требует проверки, письмо с кодом отправлено."
ERROR_RESPONSES = {400: {"description": "Код неверен, истёк или уже использован"},
                   429: {"description": "Слишком частый запрос кода; срок повтора указан в Retry-After"},
                   503: {"description": "Отправка почты не настроена или недоступна"}}


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^\s*[^\s@]+@[^\s@]+\.[^\s@]+\s*$")


class Credentials(EmailRequest):
    password: str = Field(min_length=1, max_length=128)


class CodeRequest(EmailRequest):
    code: str = Field(pattern=r"^[0-9]{6}$")


class EmailVerificationRequest(CodeRequest):
    password: str = Field(min_length=1, max_length=128)


class PasswordResetRequest(CodeRequest):
    password: str = Field(min_length=10, max_length=128)


class MessageResponse(BaseModel):
    message: str


class RegistrationResponse(MessageResponse):
    email: str
    verification_required: bool = True


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    email: str


def get_code_sender() -> CodeSender | None:
    try:
        sender = configured_code_sender()
    except ValueError:
        sender = None
    return sender


def code_service(db: Session = Depends(get_db), sender: CodeSender | None = Depends(get_code_sender)) -> EmailCodeService:
    secret = getenv("SMARTBITE_EMAIL_CODE_SECRET", "").encode("utf-8")
    if len(secret) < 32:
        raise HTTPException(503, detail={"code": "MAIL_UNAVAILABLE", "message": "Отправка почты пока недоступна. Попробуйте позже."})
    return EmailCodeService(SQLCodeStore(db), sender, secret)


def _session_response(user: User, token: str) -> AuthResponse:
    return AuthResponse(access_token=token, user_id=user.id, email=user.email)


def _issue(service: EmailCodeService, db: Session, email: str, purpose: CodePurpose):
    try:
        result = service.issue(email, purpose)
    except MailUnavailable as error:
        db.rollback()
        raise HTTPException(503, detail={"code": "MAIL_UNAVAILABLE", "message": str(error)}) from error
    except CodeRateLimited as error:
        db.rollback()
        raise HTTPException(429, detail={"code": "CODE_RATE_LIMITED", "message": str(error)},
                            headers={"Retry-After": str(error.retry_after)}) from error
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error
    return result


def _verify(service: EmailCodeService, db: Session, email: str, purpose: CodePurpose, code: str) -> None:
    try:
        result = service.verify(email, purpose, code)
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error
    if result is not CodeCheck.VERIFIED:
        # Неверная попытка фиксируется даже тогда, когда API возвращает ошибку.
        db.commit()
        raise HTTPException(400, detail={"code": "CODE_INVALID", "message": "Код неверен, истёк или уже использован. Запросите новый код."})


@router.post("/register", response_model=RegistrationResponse, status_code=201,
             responses={**ERROR_RESPONSES, 409: {"description": "Адрес уже зарегистрирован"}})
def register(credentials: Credentials, db: Session = Depends(get_db),
             service: EmailCodeService = Depends(code_service)) -> RegistrationResponse:
    try:
        user = create_user(db, credentials.email, credentials.password)
        result = _issue(service, db, user.email, CodePurpose.EMAIL_VERIFICATION)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail="Аккаунт с таким адресом уже существует.") from None
    except ValueError as error:
        db.rollback()
        raise HTTPException(409 if "уже существует" in str(error) else 422, detail=str(error)) from error
    message = "Введите код из письма, чтобы завершить регистрацию."
    if result.delivery_status is DeliveryStatus.FAILED:
        message = "Аккаунт создан, но письмо не отправилось. Запросите код ещё раз через минуту."
    return RegistrationResponse(email=user.email, message=message)


@router.post("/email/request", response_model=MessageResponse, status_code=202, responses=ERROR_RESPONSES)
def request_verification(request: EmailRequest, db: Session = Depends(get_db),
                         service: EmailCodeService = Depends(code_service)) -> MessageResponse:
    user = db.scalar(select(User).where(User.email == request.email.strip().casefold()))
    if user is not None and user.email_verified_at is None:
        result = _issue(service, db, user.email, CodePurpose.EMAIL_VERIFICATION)
        db.commit()
        if result.delivery_status is DeliveryStatus.FAILED:
            raise HTTPException(503, detail="Не удалось отправить письмо. Повторите попытку через минуту.")
    return MessageResponse(message=GENERIC_CODE_MESSAGE)


@router.post("/email/verify", response_model=AuthResponse, responses={**ERROR_RESPONSES, 401: {"description": "Неверный адрес или пароль"}})
def verify_email(request: EmailVerificationRequest, db: Session = Depends(get_db),
                 service: EmailCodeService = Depends(code_service)) -> AuthResponse:
    email = request.email.strip().casefold()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(request.password, user.password_salt, user.password_hash):
        raise HTTPException(401, detail="Неверный адрес или пароль. Для смены пароля используйте восстановление.")
    _verify(service, db, email, CodePurpose.EMAIL_VERIFICATION, request.code)
    user.email_verified_at = utc_now()
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    token = new_session(db, user)
    db.commit()
    return _session_response(user, token)


@router.post("/login", response_model=AuthResponse, responses={
    401: {"description": "Неверный адрес или пароль"},
    403: {"description": "Требуется подтверждение адреса"},
})
def login(credentials: Credentials, db: Session = Depends(get_db)) -> AuthResponse:
    try:
        result = login_user(db, credentials.email, credentials.password, require_verified=True)
    except EmailNotVerified as error:
        raise HTTPException(403, detail={"code": "EMAIL_NOT_VERIFIED", "message": str(error)}) from error
    except ValueError as error:
        raise HTTPException(401, detail=str(error)) from error
    return _session_response(result.user, result.access_token)


@router.post("/password/request", response_model=MessageResponse, status_code=202, responses=ERROR_RESPONSES)
def request_password_reset(request: EmailRequest, db: Session = Depends(get_db),
                           service: EmailCodeService = Depends(code_service)) -> MessageResponse:
    user = db.scalar(select(User).where(User.email == request.email.strip().casefold()))
    if user is not None:
        result = _issue(service, db, user.email, CodePurpose.PASSWORD_RESET)
        db.commit()
        if result.delivery_status is DeliveryStatus.FAILED:
            raise HTTPException(503, detail="Не удалось отправить письмо. Повторите попытку через минуту.")
    return MessageResponse(message="Если адрес зарегистрирован, письмо с кодом восстановления отправлено.")


@router.post("/password/reset", response_model=MessageResponse, responses=ERROR_RESPONSES)
def reset_password(request: PasswordResetRequest, db: Session = Depends(get_db),
                   service: EmailCodeService = Depends(code_service)) -> MessageResponse:
    validate_password(request.password)
    email = request.email.strip().casefold()
    _verify(service, db, email, CodePurpose.PASSWORD_RESET, request.code)
    user = db.scalar(select(User).where(User.email == email))
    user.password_salt, user.password_hash = hash_password(request.password)
    user.email_verified_at = utc_now()
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    SQLCodeStore(db).delete(email, CodePurpose.EMAIL_VERIFICATION)
    SQLCodeStore(db).delete(email, CodePurpose.LOGIN)
    db.commit()
    return MessageResponse(message="Пароль изменён. Войдите с новым паролем.")


@router.post("/logout", status_code=204)
def logout(credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
           db: Session = Depends(get_db)) -> None:
    if credentials is not None:
        revoke_session(db, credentials.credentials)


@router.post("/login/code/request", response_model=MessageResponse, status_code=202, responses=ERROR_RESPONSES)
def request_login_code(request: EmailRequest, db: Session = Depends(get_db), service: EmailCodeService = Depends(code_service)) -> MessageResponse:
    user = db.scalar(select(User).where(User.email == request.email.strip().casefold()))
    if user is not None:
        result = _issue(service, db, user.email, CodePurpose.LOGIN)
        db.commit()
        if result.delivery_status is DeliveryStatus.FAILED:
            raise HTTPException(503, detail="Не удалось отправить письмо. Повторите попытку через минуту.")
    return MessageResponse(message="Если адрес зарегистрирован, письмо с кодом входа отправлено.")


@router.post("/login/code/verify", response_model=AuthResponse, responses=ERROR_RESPONSES)
def verify_login_code(request: CodeRequest, db: Session = Depends(get_db), service: EmailCodeService = Depends(code_service)) -> AuthResponse:
    email = request.email.strip().casefold()
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise HTTPException(400, detail={"code": "CODE_INVALID", "message": "Код неверен, истёк или уже использован. Запросите новый код."})
    _verify(service, db, email, CodePurpose.LOGIN, request.code)
    if user.email_verified_at is None:
        user.email_verified_at = utc_now()
    token = new_session(db, user)
    db.commit()
    return _session_response(user, token)

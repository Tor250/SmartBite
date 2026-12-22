from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import LoginSession, Profile, User

PBKDF2_ROUNDS = 600_000
SESSION_DAYS = 14
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


@dataclass(frozen=True)
class AuthResult:
    user: User
    access_token: str


class EmailNotVerified(ValueError):
    """Пароль верен, но владение адресом ещё не подтверждено."""


def validate_password(password: str) -> None:
    if len(password.strip()) < 10 or len(password) > 128:
        raise ValueError("Пароль должен содержать от 10 до 128 символов.")
    compact = "".join(character for character in password.casefold() if character.isalnum())
    weak = {"password", "password123", "password1234", "password12345", "qwerty12345", "qwertyuiop",
            "admin12345", "letmein12345", "welcome123", "пароль12345", "йцукенгшщз"}
    letters = "".join(character for character in compact if character.isalpha())
    weak_word = letters in {"password", "qwerty", "admin", "letmein", "welcome", "пароль", "йцукен", "test"}
    sequential = len(letters) >= 4 and any(letters in alphabet or letters in alphabet[::-1] for alphabet in (
        "abcdefghijklmnopqrstuvwxyz", "qwertyuiopasdfghjklzxcvbnm", "абвгдеёжзийклмнопрстуфхцчшщъыьэюя", "йцукенгшщзхъфывапролджэячсмитьбю"))
    if not compact or compact.isdigit() or compact in weak or weak_word or sequential or max((compact.count(c) for c in set(compact)), default=0) >= len(compact) * 0.8 or any(
        compact == (compact[:width] * (len(compact) // width + 1))[:len(compact)]
        for width in range(1, min(9, len(compact) // 2 + 1))
    ):
        raise ValueError("Выберите менее предсказуемый пароль: без простых повторов и последовательностей.")
    kinds = sum((any(c.isalpha() for c in password), any(c.isdigit() for c in password),
                 any(not c.isalnum() and not c.isspace() for c in password)))
    phrase = len(password) >= 20 and len(password.split()) >= 4
    if kinds < 2 and not phrase:
        raise ValueError("Используйте несколько слов или сочетание букв с цифрами или символами.")


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return salt.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, expected_hash: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    _, actual_hash = hash_password(password, salt)
    return hmac.compare_digest(actual_hash, expected_hash)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(
        LoginSession(
            user_id=user.id,
            token_hash=token_digest(token),
            expires_at=datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS),
        )
    )
    return token


def create_user(db: Session, email: str, password: str) -> User:
    normalized_email = email.strip().casefold()
    if len(normalized_email) > 320 or not _EMAIL_RE.fullmatch(normalized_email):
        raise ValueError("Укажите корректный адрес электронной почты.")
    validate_password(password)
    if db.scalar(select(User).where(User.email == normalized_email)):
        raise ValueError("Аккаунт с таким адресом уже существует.")

    salt, password_hash = hash_password(password)
    user = User(email=normalized_email, password_salt=salt, password_hash=password_hash)
    user.profile = Profile(preferences=[], exclusions=[])
    db.add(user)
    db.flush()
    return user


def register_user(db: Session, email: str, password: str) -> AuthResult:
    user = create_user(db, email, password)
    token = new_session(db, user)
    db.commit()
    db.refresh(user)
    return AuthResult(user=user, access_token=token)


def login_user(db: Session, email: str, password: str, *, require_verified: bool = False) -> AuthResult:
    normalized_email = email.strip().casefold()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(password, user.password_salt, user.password_hash):
        raise ValueError("Неверный адрес или пароль.")
    if require_verified and user.email_verified_at is None:
        raise EmailNotVerified("Подтвердите адрес электронной почты.")
    token = new_session(db, user)
    db.commit()
    return AuthResult(user=user, access_token=token)


def resolve_session(db: Session, token: str, *, cleanup_expired: bool = True) -> User | None:
    session = db.scalar(select(LoginSession).where(LoginSession.token_hash == token_digest(token)))
    if session is None:
        return None
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        if cleanup_expired:
            db.delete(session)
            db.commit()
        return None
    return session.user


def revoke_session(db: Session, token: str) -> None:
    session = db.scalar(select(LoginSession).where(LoginSession.token_hash == token_digest(token)))
    if session is not None:
        db.delete(session)
        db.commit()

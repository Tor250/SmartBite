"""Изолированное API для браузерных проверок: БД и письма только в памяти."""

import os

if os.getenv("SMARTBITE_BROWSER_TESTS") != "1":
    raise RuntimeError("Тестовое API запускается только с SMARTBITE_BROWSER_TESTS=1.")

os.environ["SMARTBITE_EMAIL_CODE_SECRET"] = "synthetic-browser-test-secret-at-least-32-bytes"
for name in ("GEMINI_API_KEY", "DASHSCOPE_API_KEY", "SMARTBITE_GENERATOR_ADAPTER"):
    os.environ.pop(name, None)

from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.account_api import get_code_sender
from app.database import Base, get_db
from app.email_codes import DeliveryStatus
from app.generator import DemoRecipeGenerator
from app.recipe_review import JsonRecipeReviewer


engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def enable_foreign_keys(connection, _record):
    connection.execute("PRAGMA foreign_keys=ON")


Base.metadata.create_all(engine)
sessions = sessionmaker(bind=engine, expire_on_commit=False)


class TestMailbox:
    def __init__(self):
        self.messages = {}

    def send_code(self, email, purpose, code):
        self.messages[(email, purpose.value)] = code
        return DeliveryStatus.ACCEPTED


mailbox = TestMailbox()


async def test_db():
    with sessions() as db:
        yield db


app = main.app
main.generator = DemoRecipeGenerator()


class TestReviewClient:
    def __init__(self):
        self.payloads = []

    def request_json(self, _instruction, payload):
        import json
        self.payloads.append(json.loads(payload))
        return '{"verdict":"approved","message":"Синтетическая проверка."}'


review_client = TestReviewClient()
main.reviewer = JsonRecipeReviewer(review_client)
app.dependency_overrides[get_db] = test_db
app.dependency_overrides[get_code_sender] = lambda: mailbox


@app.get("/__tests/mail/{email}/{purpose}", include_in_schema=False)
def test_code(email: str, purpose: str):
    code = mailbox.messages.get((email, purpose))
    if code is None:
        raise HTTPException(404)
    return {"code": code}


@app.get("/__tests/reviews", include_in_schema=False)
def test_reviews():
    return review_client.payloads

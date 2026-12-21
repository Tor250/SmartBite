"""Два пользователя проходят настоящий API и PostgreSQL с поддельным общим Gemini."""

import asyncio
from collections import Counter
from io import BytesIO
import json
from threading import Barrier, Event, Lock, current_thread
from types import SimpleNamespace
from urllib.error import HTTPError
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import main
from app.auth_service import new_session
from app.database import engine, get_db
from app.gemini_adapter import GeminiRecipeJsonClient, MAX_PROVIDER_RESPONSE_BYTES
from app.generation_runner import GenerationRunner
from app.generator import StructuredRecipeGenerator
from app.models import OperationMetric, Profile, ProfileSetting, Recipe, User, utc_now
from app.observability import request_id_context
from app.operation_metrics import current_trace
from test_generator import valid_recipe_payload


pytestmark = pytest.mark.skipif(
    engine.dialect.name != 'postgresql', reason='Нужна отдельная синтетическая PostgreSQL',
)
PRODUCTS = {'A': ['рис', 'томат'], 'B': ['гречка', 'морковь']}
TITLES = {'A': 'Рис с томатами', 'B': 'Гречка с морковью'}
TOKENS = {
    'A': [(11, 7, 3, 21), (17, 13, 5, 35)],
    'B': [(29, 19, 7, 55), (31, 23, 11, 65)],
}
TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'thought_tokens', 'total_tokens')


class SharedProvider:
    """Детерминированное перекрытие двух вызовов без сети и внешней модели."""

    def __init__(self):
        self.lock = Lock()
        self.barrier = Barrier(2, timeout=3)
        self.release = Event()
        self.entered = {role: Event() for role in PRODUCTS}
        self.retry = set()
        self.hold = set()
        self.failure = None
        self.calls = []
        self.threads = set()

    def __call__(self, request, timeout):
        body = json.loads(request.data)
        payload = json.loads(body['contents'][0]['parts'][0]['text'])
        description = payload['description']
        role = next(role for role in PRODUCTS if 'PRIVATE_REQUEST_' + role in description)
        with self.lock:
            attempt = sum(call['role'] == role for call in self.calls) + 1
            self.threads.add(current_thread())
            self.calls.append({'role': role, 'attempt': attempt, 'input': payload,
                               'request_id': request_id_context.get(), 'trace': current_trace.get()})
        assert 0 < timeout <= 25
        assert body['generationConfig']['maxOutputTokens'] == 2048
        self.entered[role].set()
        if attempt == 1:
            self.barrier.wait()
            if role in self.hold:
                assert self.release.wait(3), 'Синтетический запрос не был освобождён'
        if role == 'A' and self.failure == 'http429':
            raise HTTPError('https://example.test/generate', 429, 'synthetic limit', {}, BytesIO())
        result = valid_recipe_payload()
        if role == 'B':
            result.update(title=TITLES[role], ingredients=[
                {'name': 'гречка', 'quantity': '100 г'}, {'name': 'морковь', 'quantity': '100 г'},
            ], steps=[{'instruction': 'Сварите гречку с морковью в кастрюле.', 'duration_minutes': 20}])
        usage = dict(zip(('promptTokenCount', 'candidatesTokenCount', 'thoughtsTokenCount', 'totalTokenCount'),
                         TOKENS[role][attempt - 1]))
        finish = 'SAFETY' if role == 'A' and self.failure == 'blocked' else (
            'MAX_TOKENS' if role in self.retry and attempt == 1 else 'STOP'
        )
        text = '{"status":"recipe"' if finish == 'MAX_TOKENS' else json.dumps(result, ensure_ascii=False)
        envelope = {'candidates': [{'finishReason': finish, 'content': {'parts': [{'text': text}]}}],
                    'usageMetadata': usage}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def read(self, limit):
                assert limit == MAX_PROVIDER_RESPONSE_BYTES + 1
                return json.dumps(envelope).encode()

        return Response()


@pytest.fixture
def environment(monkeypatch):
    assert engine.url.database == 'smartbite_test', 'Нужна штатная отдельная тестовая БД'
    nonce = uuid4().hex
    users, headers = {}, {}
    with Session(engine) as db:
        for role in PRODUCTS:
            user = User(email=f'concurrent-{nonce}-{role.lower()}@example.test',
                        password_salt='synthetic-salt', password_hash='synthetic-hash',
                        email_verified_at=utc_now(), profile=Profile(
                            provider='default', save_history=True, use_preferences=True,
                            learn_from_feedback=True, ai_review_enabled=False, share_health_context=False,
                            settings=[
                                ProfileSetting(kind='preference', position=0, value='PRIVATE_PROFILE_' + role),
                                ProfileSetting(kind='exclusion', position=0, value='арахис' if role == 'A' else 'молоко'),
                            ],
                        ))
            db.add(user)
            db.flush()
            token = new_session(db, user)
            users[role] = user.id
            headers[role] = {'Authorization': 'Bearer ' + token, 'X-Request-ID': f'parallel-{role}-{nonce}'}
        db.commit()
    provider = SharedProvider()
    runner = GenerationRunner(max_concurrent=2, timeout_seconds=5)
    previous_overrides = dict(main.app.dependency_overrides)

    async def override_db():
        with Session(engine) as db:
            yield db

    main.app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(main, 'generator', StructuredRecipeGenerator(
        GeminiRecipeJsonClient('SYNTHETIC_ONLY_KEY', 'synthetic-model', provider)))
    monkeypatch.setattr(main, 'reviewer', None)
    monkeypatch.setattr(main, 'generation_runner', runner)
    closed = False

    def shutdown():
        nonlocal closed
        provider.release.set()
        if not closed:
            runner.shutdown()
            closed = True
        assert all(not thread.is_alive() for thread in provider.threads)

    result = SimpleNamespace(provider=provider, runner=runner, users=users, headers=headers,
                             shutdown=shutdown)
    try:
        yield result
    finally:
        shutdown()
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous_overrides)
        with Session(engine) as db:
            for user_id in users.values():
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            db.commit()


def request(role):
    return {'mode': 'from_products', 'products': PRODUCTS[role],
            'description': 'PRIVATE_REQUEST_' + role, 'provider': 'default', 'ai_review_enabled': False}


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test')


def metrics(environment, role):
    with Session(engine) as db:
        return [{name: getattr(row, name) for name in (
            'outcome', 'calls', 'attempts', 'finished_attempts', 'http_429', 'http_503',
            'recovered_request', *TOKEN_FIELDS,
        )} for row in db.scalars(select(OperationMetric).where(OperationMetric.user_id == environment.users[role]))]


def recipes(environment, role):
    with Session(engine) as db:
        return [{'id': row.id, 'title': row.title, 'ingredients': row.ingredients}
                for row in db.scalars(select(Recipe).where(Recipe.user_id == environment.users[role]))]


async def wait_for_workers(provider):
    async def ready():
        while not all(event.is_set() for event in provider.entered.values()):
            await asyncio.sleep(0.005)

    await asyncio.wait_for(ready(), timeout=2)


def assert_isolated_inputs(environment):
    for role in PRODUCTS:
        calls = [call for call in environment.provider.calls if call['role'] == role]
        assert calls
        assert {call['request_id'] for call in calls} == {environment.headers[role]['X-Request-ID']}
        assert len({id(call['trace']) for call in calls}) == 1
        for call in calls:
            other = 'B' if role == 'A' else 'A'
            payload = json.dumps(call['input'], ensure_ascii=False)
            assert call['input']['products'] == PRODUCTS[role]
            assert 'PRIVATE_PROFILE_' + role in payload and 'PRIVATE_PROFILE_' + other not in payload
            assert 'PRIVATE_REQUEST_' + role in payload and 'PRIVATE_REQUEST_' + other not in payload
    traces = {id(call['trace']) for call in environment.provider.calls}
    assert len(traces) == 2
    assert current_trace.get() is None and request_id_context.get() is None


@pytest.mark.parametrize('both_retry', [False, True])
def test_two_users_recover_and_persist_their_own_recipes_and_token_usage(environment, both_retry, caplog):
    environment.provider.retry = {'A', 'B'} if both_retry else {'A'}

    async def scenario():
        async with client() as api:
            responses = await asyncio.wait_for(asyncio.gather(*(
                api.post('/api/recipes/generate', json=request(role), headers=environment.headers[role])
                for role in PRODUCTS
            )), timeout=6)
            for role, response in zip(PRODUCTS, responses):
                assert response.status_code == 200
                value = response.json()
                assert value['title'] == TITLES[role]
                assert [item['name'] for item in value['ingredients']] == PRODUCTS[role]
                assert response.headers['x-request-id'] == environment.headers[role]['X-Request-ID']
                other = 'B' if role == 'A' else 'A'
                assert (await api.get(f"/api/recipes/{value['id']}", headers=environment.headers[other])).status_code == 404
            assert responses[0].json()['id'] != responses[1].json()['id']
            assert responses[0].json()['presentation_receipt'] != responses[1].json()['presentation_receipt']

    with caplog.at_level('INFO', logger='smartbite.operation'):
        asyncio.run(scenario())
    assert_isolated_inputs(environment)
    expected = {'A': (28, 20, 8, 56), 'B': (60, 42, 18, 120) if both_retry else (29, 19, 7, 55)}
    for role in PRODUCTS:
        row, = metrics(environment, role)
        attempts = 2 if role == 'A' or both_retry else 1
        assert row['outcome'] == 'success' and row['calls'] == 1
        assert row['attempts'] == row['finished_attempts'] == attempts
        assert row['recovered_request'] is (attempts == 2)
        assert tuple(row[key] for key in TOKEN_FIELDS) == expected[role]
        assert [row['title'] for row in recipes(environment, role)] == [TITLES[role]]
    events = [json.loads(row.message) for row in caplog.records if row.name == 'smartbite.operation']
    assert Counter(row['request_id'] for row in events) == Counter(
        header['X-Request-ID'] for header in environment.headers.values())
    assert 'PRIVATE_REQUEST_' not in caplog.text and 'PRIVATE_PROFILE_' not in caplog.text
    assert 'SYNTHETIC_ONLY_KEY' not in caplog.text


@pytest.mark.parametrize('failure', ['blocked', 'http429'])
def test_one_provider_failure_does_not_change_the_other_users_result(environment, failure):
    environment.provider.failure = failure

    async def scenario():
        async with client() as api:
            first, second = await asyncio.wait_for(asyncio.gather(
                api.post('/api/recipes/generate', json=request('A'), headers=environment.headers['A']),
                api.post('/api/recipes/generate', json=request('B'), headers=environment.headers['B']),
            ), timeout=6)
            assert first.status_code == 503
            assert second.status_code == 200 and second.json()['title'] == TITLES['B']
            assert first.headers['x-request-id'] == environment.headers['A']['X-Request-ID']
            assert second.headers['x-request-id'] == environment.headers['B']['X-Request-ID']

    asyncio.run(scenario())
    assert_isolated_inputs(environment)
    assert Counter(call['role'] for call in environment.provider.calls) == Counter(A=1, B=1)
    row_a, = metrics(environment, 'A')
    row_b, = metrics(environment, 'B')
    assert row_a['outcome'] == ('provider_http' if failure == 'http429' else 'invalid_response')
    trace_a = next(call['trace'] for call in environment.provider.calls if call['role'] == 'A')
    assert trace_a.reason_code == ('provider_http' if failure == 'http429' else 'provider_blocked')
    assert row_a['http_429'] == int(failure == 'http429')
    assert row_a['calls'] == row_a['attempts'] == row_a['finished_attempts'] == 1
    assert row_b['outcome'] == 'success' and tuple(row_b[k] for k in TOKEN_FIELDS) == TOKENS['B'][0]
    assert not recipes(environment, 'A')
    assert [row['title'] for row in recipes(environment, 'B')] == [TITLES['B']]


def test_busy_request_is_rejected_without_queueing_or_mixing_active_users(environment):
    environment.provider.hold = {'A', 'B'}

    async def scenario():
        async with client() as api:
            tasks = [asyncio.create_task(api.post('/api/recipes/generate', json=request(role),
                                                headers=environment.headers[role])) for role in PRODUCTS]
            try:
                await wait_for_workers(environment.provider)
                extra_headers = {**environment.headers['A'], 'X-Request-ID': 'parallel-extra-' + uuid4().hex}
                extra = await asyncio.wait_for(api.post('/api/recipes/generate', json=request('A'),
                                                        headers=extra_headers), timeout=1)
                assert extra.status_code == 503 and 'занят' in extra.json()['detail']
                assert len(environment.provider.calls) == 2
                environment.provider.release.set()
                responses = await asyncio.wait_for(asyncio.gather(*tasks), timeout=4)
                assert [response.json()['title'] for response in responses] == list(TITLES.values())
                assert all(response.status_code == 200 for response in responses)
            finally:
                environment.provider.release.set()
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(scenario())
    assert_isolated_inputs(environment)
    rows = metrics(environment, 'A')
    assert sorted(row['outcome'] for row in rows) == ['busy', 'success']
    busy, = (row for row in rows if row['outcome'] == 'busy')
    assert busy['calls'] == busy['attempts'] == 0 and not busy['recovered_request']
    assert len(recipes(environment, 'A')) == len(recipes(environment, 'B')) == 1


def test_cancelled_users_late_worker_cannot_add_usage_or_save_the_other_users_recipe(environment):
    environment.provider.hold = {'A'}

    async def scenario():
        async with client() as api:
            first = asyncio.create_task(api.post('/api/recipes/generate', json=request('A'),
                                                 headers=environment.headers['A']))
            second = asyncio.create_task(api.post('/api/recipes/generate', json=request('B'),
                                                  headers=environment.headers['B']))
            try:
                await wait_for_workers(environment.provider)
                response = await asyncio.wait_for(second, timeout=2)
                assert response.status_code == 200 and response.json()['title'] == TITLES['B']
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                row_a, = metrics(environment, 'A')
                row_b, = metrics(environment, 'B')
                assert row_a['outcome'] == 'cancelled'
                assert row_a['calls'] == row_a['attempts'] == 1 and row_a['finished_attempts'] == 0
                assert all(row_a[key] is None for key in TOKEN_FIELDS)
                assert row_b['outcome'] == 'success' and tuple(row_b[key] for key in TOKEN_FIELDS) == TOKENS['B'][0]
                environment.shutdown()
                assert metrics(environment, 'A') == [row_a] and metrics(environment, 'B') == [row_b]
                assert not recipes(environment, 'A')
                assert [row['title'] for row in recipes(environment, 'B')] == [TITLES['B']]
            finally:
                environment.provider.release.set()
                for task in (first, second):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(first, second, return_exceptions=True)

    asyncio.run(scenario())
    assert_isolated_inputs(environment)

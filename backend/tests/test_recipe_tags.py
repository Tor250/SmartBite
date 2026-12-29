"""Личная книга: автоматические подсказки, решения владельца и фильтр до пагинации."""
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Recipe, RecipeTag, User
from app.recipe_tags import matches, replace_tags, tags_for
from test_api import auth, register


def dish(owner, title="Омлет с рисом", minutes=20, saved=True):
    return Recipe(user_id=owner, mode="from_products", title=title, is_saved=saved,
                  ingredients=[{"name":"рис", "quantity":"100 г"}], input_products=["рис"],
                  steps=[{"instruction":"Сварите рис", "duration_minutes":10}],
                  preparation_time_minutes=minutes)


@pytest.fixture
def book(api_client, db_session):
    user = register(api_client, "tags-owner@example.test")
    other = register(api_client, "tags-other@example.test")
    items = [
        dish(user["user_id"]), dish(user["user_id"], "СУП с рисом", 25),
        dish(user["user_id"], "Торт", None), dish(user["user_id"], "Каша", 19, False),
        dish(user["user_id"], "Суперрис", 21), dish(other["user_id"]),
    ]
    db_session.add_all(items)
    db_session.commit()
    return auth(user["access_token"]), auth(other["access_token"]), [item.id for item in items]


def test_auto_and_count_then_page(api_client, book):
    headers, _, ids = book
    page = "/api/recipes/page"
    tags = api_client.get(page, headers=headers).json()["tags"]
    assert tags == dict(zip(map(str, ids[:-1]), [["breakfast","quick"], ["lunch"], ["dessert","baking"],
                                                     ["breakfast","quick"], []]))
    for tag in ("breakfast", "quick"):
        for i, rid in enumerate((ids[3],ids[0]), 1):
            data = api_client.get(f"{page}?tag={tag}&page_size=1&page={i}", headers=headers).json()
            assert data["total"] == data["pages"] == 2
            assert data["items"][0]["id"] == rid and list(data["tags"]) == [str(rid)]
        data = api_client.get(f"{page}?tag={tag}&kind=saved&q=рис", headers=headers).json()
        assert data["total"] == 1
        assert data["items"][0]["id"] == ids[0]
    assert api_client.get(page+"?tag=other", headers=headers).status_code == 422


def test_override_reset_conflict_and_private_sharing(api_client, book, db_session):
    headers, other, ids = book
    base = f"/api/recipes/{ids[0]}"
    url = base + "/tags"
    update = dict(previous=["breakfast","quick"],tags=["again","dinner"])
    assert api_client.put(url, json=update).status_code == 401
    assert api_client.put(url, headers=other, json=update).status_code == 404
    assert api_client.put(url, headers=headers, json=update).status_code == 204
    assert api_client.put(url, headers=headers, json=update).status_code == 409
    db_session.expire_all()
    for tag, count in (("quick",0),("breakfast",0),("again",1),("dinner",1)):
        result = api_client.get("/api/recipes/page?kind=saved&tag="+tag, headers=headers).json()
        assert result["total"] == count
    shared = api_client.post(base+"/share",headers=headers)
    assert shared.status_code == 200
    token = shared.json()["share_url"].rsplit("/",1)[1]
    result = api_client.get("/api/shared/recipes/"+token)
    assert result.status_code == 200 and "tags" not in result.json() and "again" not in result.text
    for before, after in [(["dinner","again"], []), ([],None)]:
        assert api_client.put(url, headers=headers, json=dict(previous=before,tags=after)).status_code == 204
    assert api_client.get("/api/recipes/page?tag=quick",headers=headers).json()["total"] == 2
    assert not db_session.scalars(select(RecipeTag)).all()


def test_invalid_or_unavailable_and_cascade(api_client, book, db_session):
    headers, _, ids = book
    base = f"/api/recipes/{ids[0]}"
    previous = ["breakfast","quick"]
    for tags in (["invalid"], ["again","again"], [None], "again"):
        assert api_client.put(base+"/tags",headers=headers,json=dict(previous=previous,tags=tags)).status_code == 422
    body = dict(previous=previous,tags=["again"])
    assert api_client.put(base+"/tags",headers=headers,json=body).status_code == 204
    assert api_client.put("/api/profile",headers=headers,json={"exclusions":["рис"]}).status_code == 200
    data = api_client.get("/api/recipes/page",headers=headers).json()
    assert data["tags"] == {} and data["items"][0]["availability"] != "available"
    assert api_client.put(base+"/tags",headers=headers,json=body).status_code == 422
    assert api_client.delete(base,headers=headers).status_code == 204
    assert db_session.scalar(select(RecipeTag)) is None


@pytest.mark.skipif(engine.dialect.name!="postgresql",reason="Требуется PostgreSQL")
def test_postgres_reopening_and_account_cascade():
    with Session(engine, expire_on_commit=False) as db:
        user = User(email=f"tags-{uuid4().hex}@example.test",password_salt="synthetic",password_hash="synthetic")
        db.add(user)
        db.flush()
        owner = user.id
        obj = dish(owner,"Сырники",None)
        db.add(obj)
        db.flush()
        rid = obj.id
        try:
            assert replace_tags(db,obj,["breakfast"],["again"])
            db.commit()
            with Session(engine) as view:
                assert tags_for(view,owner,[rid]) == {rid:["again"]}
                assert view.scalar(select(Recipe.id).where(Recipe.id==rid,matches("again"))) == rid
                assert view.scalar(select(Recipe.id).where(Recipe.id==rid,matches("breakfast"))) is None
        finally:
            db.rollback()
            db.execute(delete(User).where(User.id==owner))
            db.commit()
        assert db.scalar(select(RecipeTag).where(RecipeTag.recipe_id==rid)) is None

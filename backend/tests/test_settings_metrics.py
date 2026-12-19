"""Явные диапазоны, сохранение вводных и закрытые настройки в статистике."""
from dataclasses import replace
import pytest
from sqlalchemy import select
from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe, requested_difficulty_range
from app.generator import DemoRecipeGenerator
from app.models import OperationMetric
from app.operation_metrics import _equipment
from app.operation_report import operation_report
from test_api import register, auth
from test_operation_metrics import vendor, generate


@pytest.mark.parametrize("values",[
    {"difficulty_min":1}, {"difficulty_max":3}, {"difficulty_min":0,"difficulty_max":3},
    {"difficulty_min":4,"difficulty_max":3}, {"difficulty_min":1,"difficulty_max":6},
    {"difficulty_min":True,"difficulty_max":3}, {"difficulty_min":"1","difficulty_max":3},
    {"difficulty_min":1,"difficulty_max":3,"difficulty":4},
    {"difficulty_min":2,"difficulty_max":2,"difficulty":3},
])
def test_api_rejects_partial_out_of_range_or_contradictory_settings(api_client, values):
    response=api_client.post("/api/v1/recipes/generate",json={"products":["рис","томат"],**values})
    assert response.status_code==422


def test_domain_and_http_use_the_same_range_contract(api_client, vendor):
    assert requested_difficulty_range(4)==(2,2)
    assert requested_difficulty_range(None,1,3)==(1,3)
    assert requested_difficulty_range(4,2,2)==(2,2)
    with pytest.raises(RecipeRequestError):
        requested_difficulty_range(None,False,3)
    class Capture(DemoRecipeGenerator):
        def generate(self,mode,products,preferences,description):
            self.description=description
            return super().generate(mode,products,preferences,description)
    generator=Capture()
    command=GenerateRecipeCommand("from_products",["рис","томат"],None,[],[],difficulty_min=1,difficulty_max=3)
    result=generate_recipe(command,generator)
    assert (result.difficulty_min,result.difficulty_max)==(1,3)
    assert "1–3 из 5" in generator.description
    assert generator.description.count("Желаемая сложность")==1
    assert generate(api_client,difficulty=4,difficulty_min=2,difficulty_max=2).status_code==200


def test_saved_range_survives_reopen_refine_and_legacy_override(api_client, vendor):
    account=register(api_client)
    headers=auth(account["access_token"])
    recipe=generate(api_client,headers,difficulty_min=1,difficulty_max=3,request_context="На двоих").json()
    assert recipe["difficulty"] is None
    opened=api_client.get(f"/api/recipes/{recipe['id']}",headers=headers).json()
    assert (opened["difficulty_min"],opened["difficulty_max"],opened["request_context"])==(1,3,"На двоих")
    refined=api_client.post(f"/api/recipes/{recipe['id']}/refine",headers=headers,
                           json={"scope":"replace","instruction":"Другой вариант"}).json()
    assert (refined["difficulty_min"],refined["difficulty_max"])==(1,3)
    legacy=api_client.post(f"/api/recipes/{recipe['id']}/refine",headers=headers,
                           json={"scope":"replace","instruction":"Другой вариант","difficulty":4}).json()
    assert (legacy["difficulty"],legacy["difficulty_min"],legacy["difficulty_max"])==(4,None,None)
    selected=api_client.post(f"/api/recipes/{recipe['id']}/refine",headers=headers,
                           json={"scope":"replace","instruction":"Другой вариант","difficulty_min":3,"difficulty_max":5}).json()
    assert (selected["difficulty"],selected["difficulty_min"],selected["difficulty_max"])==(None,3,5)
    shared=api_client.post(f"/api/recipes/{recipe['id']}/share",headers=headers).json()
    public=api_client.get(shared["share_url"].replace("http://test","")).json()
    assert "difficulty_min" not in public and "difficulty_max" not in public


def test_transient_import_keeps_structured_range(api_client, vendor):
    account=register(api_client)
    headers=auth(account["access_token"])
    api_client.put("/api/profile",headers=headers,json={"save_history":False})
    source={"products":["рис","томат"],"difficulty_min":1,"difficulty_max":4}
    recipe=api_client.post("/api/recipes/generate",headers=headers,json={"mode":"from_products",**source}).json()
    assert recipe["id"] is None and (recipe["difficulty_min"],recipe["difficulty_max"])==(1,4)
    draft={key:recipe[key] for key in ("title","ingredients","steps","preparation_time_minutes","missing_products","estimated_difficulty")}
    imported=api_client.post("/api/recipes/import",headers=headers,json={"source":source,"recipe":draft})
    assert imported.status_code==201
    assert (imported.json()["difficulty_min"],imported.json()["difficulty_max"])==(1,4)
    refined=api_client.post("/api/recipes/refine-transient",headers=headers,
                           json={"source":source,"recipe":draft,"scope":"replace","instruction":"Другой вариант"})
    assert refined.status_code==200
    assert (refined.json()["difficulty_min"],refined.json()["difficulty_max"])==(1,4)


def test_metrics_split_modes_and_do_not_parse_comments_or_count_review_twice(api_client, db_session, vendor):
    assert generate(api_client,difficulty_min=1,difficulty_max=3,equipment=["Кастрюля","Кастрюля","Мой секретный прибор"],ai_review_enabled=True).status_code==200
    assert generate(api_client,mode="preferences",description="Ужин",difficulty_min=2,difficulty_max=5,equipment=["Керамическая форма","Венчик"]).status_code==200
    assert generate(api_client,request_context="Сложность приготовления: от легко до сложно.").status_code==200
    report=operation_report(db_session,"today","UTC")
    groups={item.mode:item for item in report.settings_by_mode}
    products=groups["from_products"]
    assert products.requests==2
    assert [(item.minimum,item.maximum,item.requests) for item in products.difficulty_ranges]==[(None,None,1),(1,3,1)]
    assert products.equipment=={"other":1,"pot":1} and products.equipment_not_specified==1
    assert groups["preferences"].equipment=={"baking":1,"utensil":1}
    assert groups["preferences"].requests==1
    assert "Мой секретный прибор" not in report.model_dump_json()
    assert report.totals.requests==3 and report.totals.operations==4


def test_legacy_number_is_known_but_unknown_historical_range_stays_unknown(api_client, db_session, vendor):
    assert generate(api_client,difficulty=4).status_code==200
    row=db_session.scalar(select(OperationMetric))
    assert (row.difficulty,row.difficulty_min,row.difficulty_max)==(2,2,2)
    # Старые метрики имели только уже записанное численное пожелание.
    row.difficulty_min=row.difficulty_max=None
    db_session.commit()
    item=operation_report(db_session,"today","UTC").settings_by_mode[0].difficulty_ranges[0]
    assert (item.minimum,item.maximum)==(2,2)


def test_equipment_is_closed_deduplicated_and_fits_the_column():
    assert _equipment([" кастрюля ","Кастрюля","Имя пользователя","Чужой прибор"])=="other,pot"
    assert _equipment(["Керамическая форма","Стеклянная форма","Погружной блендер","Венчик"])=="appliance,baking,utensil"
    from app.operation_metrics import _standard_equipment
    all_codes=",".join(sorted(set(_standard_equipment().values())|{"other"}))
    assert len(all_codes)<=100

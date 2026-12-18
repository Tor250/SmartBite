"""Собирает небольшой каталог КБЖУ из официального архива USDA SR Legacy."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import urllib.request
import zipfile

SOURCE = "https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip"
# Идентификаторы относятся к конкретным записям: сухие и готовые продукты различаются.
SELECTED = [
    (168877, "Рис белый сухой", ["рис", "белый рис", "риса"]),
    (168878, "Рис белый варёный", ["рис варёный", "вареный рис"]),
    (170685, "Гречневая крупа сухая", ["гречка", "гречневая крупа"]),
    (170686, "Гречка варёная", ["гречка варёная"]),
    (172686, "Хлеб пшеничный", ["хлеб", "пшеничный хлеб", "хлеб пшеничный"]),
    (172684, "Хлеб ржаной", ["ржаной хлеб", "хлеб ржаной"]),
    (170026, "Картофель сырой", ["картофель", "картошка", "картофеля"]),
    (170457, "Помидор сырой", ["томат", "помидор", "помидоры", "томаты"]),
    (170000, "Лук репчатый сырой", ["лук", "репчатый лук"]),
    (170393, "Морковь сырая", ["морковь", "моркови"]),
    (168409, "Огурец с кожурой", ["огурец", "огурцы"]),
    (171077, "Куриная грудка без кожи, сырая", ["куриная грудка", "куриное филе"]),
    (175167, "Лосось сырой (выращенный)", ["лосось", "сёмга"]),
    (174030, "Говяжий фарш 10% жира, сырой", ["говяжий фарш"]),
    (171287, "Яйцо куриное сырое", ["яйцо", "яйца", "куриное яйцо"]),
    (171265, "Молоко 3,25%", ["молоко"]),
    (171284, "Йогурт натуральный цельномолочный", ["йогурт", "натуральный йогурт"]),
    (173410, "Масло сливочное солёное", ["сливочное масло"]),
    (171025, "Масло подсолнечное", ["подсолнечное масло", "растительное масло"]),
    (171413, "Масло оливковое", ["оливковое масло"]),
    (169655, "Сахар-песок", ["сахар"]),
    (168894, "Мука пшеничная общего назначения", ["мука", "пшеничная мука"]),
    (169705, "Овёс сухой", ["овёс", "овсяная крупа"]),
    (172420, "Чечевица сухая", ["чечевица"]),
    (169736, "Макароны сухие", ["макароны", "паста"]),
    (173944, "Банан без кожуры", ["банан", "бананы"]),
    (171688, "Яблоко с кожурой", ["яблоко", "яблоки"]),
    (173468, "Соль поваренная", ["соль"]),
    (173647, "Вода питьевая", ["вода"]),
]


def build(data: bytes) -> dict:
    archive = zipfile.ZipFile(io.BytesIO(data))
    def rows(suffix):
        name = next(name for name in archive.namelist() if name.endswith(suffix))
        return csv.DictReader(io.TextIOWrapper(archive.open(name), encoding="utf-8-sig"))
    descriptions = {int(row["fdc_id"]): row["description"] for row in rows("/food.csv")}
    selected = {row[0] for row in SELECTED}
    nutrients = {value: {} for value in selected}
    keys = {1008: "kcal", 1003: "protein", 1004: "fat", 1005: "carbs"}
    for row in rows("/food_nutrient.csv"):
        food_id, nutrient_id = int(row["fdc_id"]), int(row["nutrient_id"])
        if food_id in selected and nutrient_id in keys:
            nutrients[food_id][keys[nutrient_id]] = float(row["amount"])
    products = []
    for food_id, name, aliases in SELECTED:
        assert set(nutrients[food_id]) == set(keys.values()), food_id
        products.append(dict(id=f"usda:{food_id}", name=name, aliases=aliases, per_100g=nutrients[food_id],
            source="USDA FoodData Central · SR Legacy 2018", source_url=f"https://fdc.nal.usda.gov/food-details/{food_id}/nutrients",
            source_description=descriptions[food_id], kind="generic"))
    return dict(dataset=SOURCE, sha256=hashlib.sha256(data).hexdigest(), products=products)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if args.archive:
        data = args.archive.read_bytes()
    else:
        with urllib.request.urlopen(SOURCE, timeout=45) as response:
            data = response.read(15_000_000)
    target = Path(__file__).resolve().parents[1] / "backend/app/data/nutrition.json"
    target.write_text(json.dumps(build(data), ensure_ascii=False, indent=2) + "\n")
    print("Сохранено продуктов:", len(SELECTED))

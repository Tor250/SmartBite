from types import SimpleNamespace

import pytest

from app.application.purchase_budget import Budget, BudgetError, Offer, purchase_cost


def item(name, quantity):
    return SimpleNamespace(name=name, quantity=quantity)


def test_combines_before_rounding_and_charges_full_pack():
    b = Budget(15898, (Offer("Рис", 400, "г", 7999), Offer("молоко", 900, "мл", 7899)))
    rows = [item("рис", "0,15 кг"), item("Рис", "250 г"), item("молоко", "0.9 л"),
            item("яблоко", "по вкусу"), item("вода", None)]
    assert purchase_cost(b, rows, ["Яблоко"]) == (15898, {"рис", "Рис", "молоко"})
    rows[1].quantity = "250,001 г"
    with pytest.raises(BudgetError, match="превышает"):
        purchase_cost(b, rows, ["яблоко"])


def test_home_only_zero_and_priced_name_wins():
    b = Budget(7900, (Offer("Яйца", 10, "шт", 7900),))
    assert purchase_cost(b, [item("рис", "200 г")], ["рис"]) == (0, set())
    assert purchase_cost(b, [item("яйца", "2 шт.")], ["яйца"]) == (7900, {"яйца"})


@pytest.mark.parametrize("quantity", [None, "0 г", "1 кг муки", "500 мл", "1,1–1,3 кг", "100-200 г", "3 ложки", "-1 г"])
def test_unknown_measurement(quantity):
    with pytest.raises(BudgetError, match="упаковкой"):
        purchase_cost(Budget(200, (Offer("рис", 400, "г", 50),)), [item("рис", quantity)], [])


def test_similar_products_have_distinct_prices():
    with pytest.raises(BudgetError, match="без цены"):
        purchase_cost(Budget(200, (Offer("творог 5%", 400, "г", 50),)), [item("творог 9%", "100 г")], [])

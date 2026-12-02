from src.app.schemas.product import ProductCreate, ProductUpdate


def test_garmin_case_color_is_preserved_on_create_and_update():
    color = "Carbon Gray DLC Titanium (титан с покрытием DLC цвета серый карбон)"

    created = ProductCreate(name="Garmin FENIX 9 Pro", price=100000, color=color)
    updated = ProductUpdate(color=color)

    assert created.model_dump()["color"] == color
    assert updated.model_dump(exclude_unset=True)["color"] == color

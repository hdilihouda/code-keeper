from sqlalchemy import Integer, Numeric, String

from app.models import Order


def test_table_name():
    assert Order.__tablename__ == "orders"


def test_columns_and_types():
    cols = Order.__table__.columns
    assert set(cols.keys()) == {"id", "user_id", "number_of_items", "total_amount"}
    assert isinstance(cols["id"].type, Integer)
    assert isinstance(cols["user_id"].type, String) and cols["user_id"].type.length == 50
    assert isinstance(cols["number_of_items"].type, Integer)
    assert isinstance(cols["total_amount"].type, Numeric)
    assert (cols["total_amount"].type.precision, cols["total_amount"].type.scale) == (10, 2)


def test_primary_key_and_not_null():
    cols = Order.__table__.columns
    assert cols["id"].primary_key
    for name in ("user_id", "number_of_items", "total_amount"):
        assert cols[name].nullable is False

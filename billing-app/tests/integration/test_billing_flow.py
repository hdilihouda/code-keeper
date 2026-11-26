import json
import time
from decimal import Decimal

import pytest
import requests

pytestmark = pytest.mark.integration


def test_health_is_ok(base_url):
    r = requests.get(f"{base_url}/health", timeout=5)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "billing-app"}


def test_order_published_to_rabbitmq_is_stored_in_database(clean_orders, publish, wait_for_orders):
    publish(json.dumps({"user_id": "u-1", "number_of_items": 2, "total_amount": 19.99}).encode())

    rows = wait_for_orders(1)

    assert len(rows) == 1
    user_id, items, total = rows[0]
    assert user_id == "u-1"
    assert items == 2
    assert total == Decimal("19.99")


def test_several_orders_are_all_stored_in_order(clean_orders, publish, wait_for_orders):
    for i in range(1, 4):
        publish(json.dumps({"user_id": f"u-{i}", "number_of_items": i, "total_amount": i * 10}).encode())

    rows = wait_for_orders(3)

    assert [r[0] for r in rows] == ["u-1", "u-2", "u-3"]
    assert [r[1] for r in rows] == [1, 2, 3]


def test_numeric_user_id_is_stored_as_string(clean_orders, publish, wait_for_orders):
    publish(json.dumps({"user_id": 123, "number_of_items": 1, "total_amount": 5}).encode())

    rows = wait_for_orders(1)

    assert rows[0][0] == "123"


def test_invalid_message_is_dropped_and_consumer_keeps_working(
    clean_orders, publish, wait_for_orders, queue_depth
):
    publish(b"this is not json")
    publish(json.dumps({"user_id": "x"}).encode())                       # missing fields
    publish(json.dumps({"user_id": "ok", "number_of_items": 1, "total_amount": 1}).encode())

    rows = wait_for_orders(1)

    assert [r[0] for r in rows] == ["ok"]            # bad ones were not inserted
    time.sleep(1)
    assert queue_depth() == 0                        # ...and not requeued forever

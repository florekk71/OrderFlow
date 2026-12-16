"""Granice czasowe i wpływ decyzji pracownika na zapis zamówień."""

from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

import orders


NOW = datetime(2026, 12, 16, 12, 0, 0)


@pytest.mark.parametrize(
    "status, seconds, expected",
    [
        ("PROCESSING", 899, True),
        ("PROCESSING", 900, True),
        ("PROCESSING", 901, False),
        ("PAID", 1799, True),
        ("PAID", 1800, True),
        ("PAID", 1801, False),
    ],
)
def test_cancellation_time_limit(status, seconds, expected):
    created_at = NOW - timedelta(seconds=seconds)
    order = {"status": status, "created_at": created_at.isoformat()}

    assert orders.check_cancellation(order, NOW) is expected


def test_declined_confirmation_leaves_order_unchanged(monkeypatch):
    order = {"id": "ORD-0001", "status": "NEW"}
    records = [order]
    before = deepcopy(records)
    confirm = Mock(return_value=False)
    save = Mock()
    monkeypatch.setattr(orders, "save_orders", save)

    assert orders.check_cancellation(order, NOW) is True
    assert orders.cancel_order(records, order, confirm) is False

    confirm.assert_called_once_with()
    save.assert_not_called()
    assert records == before

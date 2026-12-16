"""Granice czasowe i wpływ decyzji pracownika na zapis zamówień."""

from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

import main
import orders
import storage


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


@pytest.mark.parametrize(
    "order, expected, message",
    [
        ({"status": "PAID"}, None, "Nie można ustalić"),
        ({"status": "PROCESSING", "created_at": "błąd"}, None, "Nie można ustalić"),
        ({"status": "INNY"}, None, "Nie można ustalić"),
        ({"status": "SHIPPED"}, False, "nie można anulować"),
        ({"status": "DELIVERED"}, False, "nie można anulować"),
        ({"status": "CANCELLED"}, False, "nie można anulować"),
    ],
)
def test_no_confirmation_or_write_when_ineligible(monkeypatch, order, expected, message):
    records = [order]
    before = deepcopy(records)
    confirm = Mock(return_value=True)
    save = Mock()
    monkeypatch.setattr(orders, "save_orders", save)

    assert orders.check_cancellation(order, NOW) is expected
    with pytest.raises(ValueError, match=message):
        orders.cancel_order(records, order, confirm)

    confirm.assert_not_called()
    save.assert_not_called()
    assert records == before


def test_confirmed_cancellation_checks_time_once_and_saves_once(monkeypatch):
    order = {"id": "ORD-0001", "status": "PROCESSING", "created_at": NOW.isoformat()}
    records = [order, {"id": "ORD-0002", "status": "NEW"}]
    expected = deepcopy(records)
    expected[0]["status"] = "CANCELLED"
    # Sprawdzenie po 14 min 50 s. W chwili potwierdzenia mija 15 min 10 s.
    clock = Mock(return_value=NOW + timedelta(seconds=890))
    save = Mock()
    monkeypatch.setattr(orders, "get_current_datetime", clock)
    monkeypatch.setattr(orders, "save_orders", save)

    def confirm():
        assert order["status"] == "PROCESSING"
        save.assert_not_called()
        clock.return_value = NOW + timedelta(seconds=910)
        return True

    assert orders.cancel_order(records, order, confirm) is True
    clock.assert_called_once_with()
    save.assert_called_once_with(expected)
    assert records == expected
    assert order["status"] == "CANCELLED"


@pytest.mark.parametrize("status, minutes", [("PAID", 5), ("PROCESSING", 20)])
def test_future_creation_time_from_refinement(status, minutes):
    created_at = NOW + timedelta(minutes=minutes)
    order = {"status": status, "created_at": created_at.isoformat()}
    assert orders.check_cancellation(order, NOW) is True


@pytest.mark.parametrize(
    "method, show_refund",
    [("CARD", True), ("TRANSFER", True), ("CASH_ON_DELIVERY", False)],
)
def test_console_cancellation_persists_only_status(
    tmp_path, monkeypatch, capsys, method, show_refund
):
    monkeypatch.setattr(storage, "DATA_DIRECTORY", tmp_path)
    order = {
        "id": "ORD-0001",
        "status": "NEW",
        "payment_method": method,
        "total": 29.90,
        "items": [{"product_id": "PRD-001", "quantity": 1, "unit_price": 29.90}],
    }
    orders.save_orders([order])
    answers = iter(["ORD-0001", "1"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    assert "Anulowano zamówienie ORD-0001" in output
    assert ("ręczny zwrot" in output) is show_refund
    reloaded = orders.load_orders()
    assert reloaded == [{**order, "status": "CANCELLED"}]
    report = orders.build_order_report(reloaded)
    assert report["order_count"] == 1
    assert report["status_counts"]["NEW"] == 0
    assert report["status_counts"]["CANCELLED"] == 1


def test_failed_write_does_not_change_data_or_report_success(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(storage, "DATA_DIRECTORY", tmp_path)
    records = [{"id": "ORD-0001", "status": "NEW", "payment_method": "CARD"}]
    orders.save_orders(records)
    # Katalog o nazwie pliku tymczasowego wymusza błąd zapisu w tej kopii.
    (tmp_path / "orders.json.tmp").mkdir()
    monkeypatch.setattr(main, "load_orders", lambda: records)
    answers = iter(["6", "ORD-0001", "1", "0"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.main()

    output = capsys.readouterr().out
    assert "Nie można zapisać" in output
    assert "Anulowano" not in output
    assert "zwrot" not in output
    assert records[0]["status"] == "NEW"
    assert orders.load_orders() == records


@pytest.mark.parametrize("invalid", [{}, {"created_at": None}, {"created_at": "błąd"}])
def test_new_without_readable_date_is_still_accessible(invalid):
    order = {
        "id": "ORD-0001",
        "status": "NEW",
        "customer_id": "CUS-001",
        "items": [],
        "total": 0,
        "payment_method": "CARD",
        "delivery_method": "COURIER",
        **invalid,
    }
    other = {"created_at": NOW.isoformat()}
    before = deepcopy(order)

    assert orders.check_cancellation(order, NOW) is True
    for descending in (True, False):
        assert orders.sort_orders_by_date([order, other], descending)[-1] is order
    assert "brak danych" in orders.format_order_summary(order)
    customer = {"id": "CUS-001", "first_name": "A", "last_name": "B", "email": ""}
    assert "Data: brak danych" in orders.format_order_details(order, customer, [])
    assert order == before


@pytest.mark.parametrize("answer", ["0", "", "?", "01"])
def test_console_requires_explicit_confirmation(monkeypatch, capsys, answer):
    order = {"id": "ORD-0001", "status": "NEW", "payment_method": "CARD"}
    monkeypatch.setattr(main, "load_orders", lambda: [order])
    save = Mock()
    monkeypatch.setattr(orders, "save_orders", save)
    answers = iter(["ORD-0001", answer])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.handle_order_cancellation()

    assert "Brak potwierdzenia" in capsys.readouterr().out
    save.assert_not_called()
    assert order["status"] == "NEW"


def test_standard_status_change_keeps_its_original_rules():
    order = {"status": "DELIVERED"}
    orders.change_order_status(order, "NEW")
    assert order["status"] == "NEW"
    with pytest.raises(ValueError):
        orders.change_order_status(order, "CANCELLED")
    assert order["status"] == "NEW"

    cancelled = {"status": "CANCELLED"}
    with pytest.raises(ValueError):
        orders.change_order_status(cancelled, "NEW")
    assert cancelled["status"] == "CANCELLED"


@pytest.mark.parametrize(
    "identifier, message",
    [("ABC", "format ORD-0001"), ("ORD-9999", "Nie znaleziono zamówienia")],
)
def test_invalid_or_missing_id_stops_before_confirmation(
    monkeypatch, capsys, identifier, message
):
    read = Mock(return_value=identifier)
    save = Mock()
    monkeypatch.setattr("builtins.input", read)
    monkeypatch.setattr(main, "load_orders", lambda: [])
    monkeypatch.setattr(orders, "save_orders", save)

    main.handle_order_cancellation()

    assert message in capsys.readouterr().out
    read.assert_called_once()
    save.assert_not_called()


@pytest.mark.parametrize("status, limit", [("PAID", 1800), ("PROCESSING", 900)])
@pytest.mark.parametrize("excess", [timedelta(days=1), timedelta(microseconds=1)])
def test_elapsed_time_preserves_days_and_precision(status, limit, excess):
    created_at = NOW - timedelta(seconds=limit) - excess
    order = {"status": status, "created_at": created_at.isoformat()}
    assert orders.check_cancellation(order, NOW) is False


@pytest.mark.parametrize("status", ["PAID", "PROCESSING"])
def test_mixed_timezone_information_prevents_a_decision(status):
    order = {"status": status, "created_at": NOW.isoformat() + "+01:00"}
    assert orders.check_cancellation(order, NOW) is None


@pytest.mark.parametrize("days", [-365, 1])
def test_new_has_no_time_limit(days):
    created_at = NOW + timedelta(days=days)
    order = {"status": "NEW", "created_at": created_at.isoformat()}
    assert orders.check_cancellation(order, NOW) is True


def test_second_attempt_after_reload_preserves_file(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIRECTORY", tmp_path)
    records = [
        {"id": "ORD-0001", "status": "NEW", "total": 123.45},
        {"id": "ORD-0002", "status": "NEW", "total": 31.00},
    ]
    before = deepcopy(records)
    orders.save_orders(records)
    assert orders.cancel_order(records, records[1], lambda: True)
    saved = (tmp_path / "orders.json").read_bytes()
    reloaded = orders.load_orders()
    assert reloaded == [before[0], {**before[1], "status": "CANCELLED"}]
    confirm = Mock(return_value=True)
    save = Mock()
    monkeypatch.setattr(orders, "save_orders", save)

    with pytest.raises(ValueError, match="nie można anulować"):
        orders.cancel_order(reloaded, reloaded[1], confirm)

    confirm.assert_not_called()
    save.assert_not_called()
    assert (tmp_path / "orders.json").read_bytes() == saved

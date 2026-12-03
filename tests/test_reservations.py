from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from queue import Queue
from threading import Event
from time import monotonic, sleep

import pytest
from django.db import close_old_connections, connection
from rest_framework.test import APIClient


def _is_stock_select(sql):
    statement = sql.lower()
    return statement.startswith("select ") and 'from "workshop_part"' in statement


def _assert_blocked_on_stock_read(first_pid, second_pid, second_request):
    # A broken read-then-write path can also block, but only later at its write.
    deadline = monotonic() + 5
    with connection.cursor() as cursor:
        while monotonic() < deadline:
            cursor.execute(
                "SELECT query FROM pg_stat_activity "
                "WHERE pid = %s AND state = 'active' AND %s = ANY(pg_blocking_pids(pid))",
                [second_pid, first_pid],
            )
            activity = cursor.fetchone()
            if activity is not None:
                (statement,) = activity
                assert _is_stock_select(statement), f"Unexpected blocked statement {statement}"
                return
            if second_request.done():
                status, body = second_request.result()
                pytest.fail(f"Second request returned HTTP {status} without waiting. Body {body}")
            sleep(0.02)

    pytest.fail("The first request never blocked the second stock read")


@pytest.mark.django_db(transaction=True)
def test_only_one_order_can_reserve_the_last_kit():
    from workshop.models import Part, Reservation

    from .factories import make_coordinator, make_order

    assert connection.vendor == "postgresql"
    actor = make_coordinator()
    first, second = make_order(), make_order()
    part = Part.objects.create(sku="BRAKE-KIT", name="Brake-pad kit", on_hand=1)
    backend_pids = Queue()
    first_has_read_stock = Event()
    release_first_request = Event()

    def pause_first_stock_read(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if _is_stock_select(sql):
            first_has_read_stock.set()
            assert release_first_request.wait(timeout=20), "The first request was never released"
        return result

    def reserve(order_id, *, pause_after_read=False):
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(user=actor)
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend_pids.put(cursor.fetchone()[0])
            stock_read = (
                connection.execute_wrapper(pause_first_stock_read)
                if pause_after_read
                else nullcontext()
            )
            with stock_read:
                response = client.post(
                    f"/api/work-orders/{order_id}/reservations/",
                    {"part_id": part.pk, "quantity": 1},
                    format="json",
                )
            return response.status_code, response.json()
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_request = pool.submit(reserve, first.pk, pause_after_read=True)
        try:
            first_pid = backend_pids.get(timeout=10)
            assert first_has_read_stock.wait(timeout=10), "The first request never read stock"
            second_request = pool.submit(reserve, second.pk)
            second_pid = backend_pids.get(timeout=5)
            assert first_pid != second_pid
            _assert_blocked_on_stock_read(first_pid, second_pid, second_request)
        finally:
            release_first_request.set()

        first_status, _ = first_request.result(timeout=15)
        second_status, second_body = second_request.result(timeout=15)

    assert first_status == 201
    assert second_status == 409
    assert second_body["code"] == "insufficient_stock"
    part.refresh_from_db()
    assert (part.on_hand, part.reserved, part.available) == (1, 1, 0)
    assert Reservation.objects.filter(part=part, status=Reservation.Status.ACTIVE).count() == 1

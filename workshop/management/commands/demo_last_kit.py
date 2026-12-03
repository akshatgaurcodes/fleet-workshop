import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

from workshop.demo_data import COORDINATOR, DEMO_VANS
from workshop.models import Part, Vehicle, WorkOrder
from workshop.services import open_order


class Command(BaseCommand):
    help = "Run the last-kit scenario over authenticated HTTP against a running Compose app."

    def add_arguments(self, parser):
        parser.add_argument("--base-url", default="http://localhost:8000")

    def handle(self, *args, **options):
        try:
            token = Token.objects.select_related("user").get(user__username=COORDINATOR)
            vehicle = Vehicle.objects.get(vin=DEMO_VANS[0][0])
        except (Token.DoesNotExist, Vehicle.DoesNotExist) as exc:
            raise CommandError("Run seed_demo first.") from exc

        base = options["base_url"].rstrip("/")
        run_id = uuid4().hex[:8].upper()
        with transaction.atomic():
            part = Part.objects.create(
                sku=f"DEMO-{run_id}", name="Brake-pad kit · race demo", on_hand=1
            )
            orders = [
                open_order(
                    token.user,
                    vehicle=vehicle,
                    summary=f"Last brake-pad kit {run_id} · Job {letter}",
                    priority=WorkOrder.Priority.URGENT,
                    due_date=timezone.localdate(),
                ).pk
                for letter in ("A", "B")
            ]

        start = Barrier(2)

        def reserve(order_id, *, concurrent=False):
            if concurrent:
                start.wait(timeout=10)
            return request_json(
                base,
                token.key,
                f"/api/work-orders/{order_id}/reservations/",
                {"part_id": part.pk, "quantity": 1},
            )

        def stock(expected):
            status, body = request_json(base, token.key, f"/api/parts/{part.pk}/")
            values = tuple(body.get(field) for field in ("on_hand", "reserved", "available"))
            if status != 200 or values != expected:
                raise CommandError(f"Expected stock {expected}, got HTTP {status} {body}.")
            self.stdout.write(
                f"Stock {part.sku}: on hand={values[0]}, reserved={values[1]}, available={values[2]}"
            )

        def change_status(order_id, target):
            status, body = request_json(
                base, token.key, f"/api/work-orders/{order_id}/status/", {"status": target}
            )
            if status != 200 or body.get("status") != target:
                raise CommandError(
                    f"Could not set order {order_id} to {target}: HTTP {status} {body}."
                )
            self.stdout.write(f"Order {order_id} → {target}: HTTP {status}")

        stock((1, 0, 1))
        self.stdout.write("Submitting two concurrent, authenticated reservations...")
        with ThreadPoolExecutor(max_workers=2) as pool:
            future_by_id = {
                order_id: pool.submit(reserve, order_id, concurrent=True) for order_id in orders
            }
            outcomes = {
                order_id: future.result(timeout=20) for order_id, future in future_by_id.items()
            }
        for order_id, (status, body) in outcomes.items():
            self.stdout.write(
                f"Order {order_id}: HTTP {status} {json.dumps(body, ensure_ascii=False)}"
            )

        if sorted(status for status, _ in outcomes.values()) != [201, 409]:
            raise CommandError("Expected one HTTP 201 and one HTTP 409.")
        winner = next(order_id for order_id, result in outcomes.items() if result[0] == 201)
        waiting = next(order_id for order_id, result in outcomes.items() if result[0] == 409)
        if outcomes[waiting][1].get("code") != "insufficient_stock":
            raise CommandError("The conflicting request did not report insufficient stock.")

        stock((1, 1, 0))
        change_status(winner, "cancelled")
        stock((1, 0, 1))
        status, body = reserve(waiting)
        if status != 201:
            raise CommandError(
                f"The waiting order could not reserve the kit: HTTP {status} {body}."
            )
        self.stdout.write(f"Order {waiting} retry: HTTP {status} {json.dumps(body)}")
        stock((1, 1, 0))
        change_status(waiting, "in_progress")
        change_status(waiting, "completed")
        stock((0, 0, 0))

        for order_id, expected in ((winner, "released"), (waiting, "consumed")):
            status, history = request_json(base, token.key, f"/api/work-orders/{order_id}/history/")
            if status != 200 or expected not in {event["kind"] for event in history}:
                raise CommandError(f"The history for order {order_id} is missing {expected}.")
            self.stdout.write(
                f"Order {order_id} audit: " + " → ".join(event["kind"] for event in history)
            )
            self.stdout.write(f"Workshop detail: /work-orders/{order_id}/")
        self.stdout.write(self.style.SUCCESS("Last-kit demo passed."))


def request_json(base, token, path, payload=None):
    headers = {"Accept": "application/json", "Authorization": f"Token {token}"}
    if payload is None:
        data = None
    else:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(f"{base}{path}", data=data, headers=headers)
    try:
        with urlopen(request, timeout=15) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        with exc:
            try:
                return exc.code, json.load(exc)
            except ValueError as parse_error:
                raise CommandError(
                    f"{path} returned HTTP {exc.code} without JSON."
                ) from parse_error
    except (URLError, OSError) as exc:
        raise CommandError(
            f"Could not reach the workshop API at {base}: {exc.reason if isinstance(exc, URLError) else exc}"
        ) from exc

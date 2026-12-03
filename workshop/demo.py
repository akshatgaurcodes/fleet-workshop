from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction

from .demo_data import COORDINATOR, REVIEWER
from .models import AuditEvent, Part, PendingPart, Reservation, StockReceipt, Vehicle, WorkOrder

DEMO_ACCOUNTS = (REVIEWER, COORDINATOR)
WORKSHOP_RECORDS = (AuditEvent, Reservation, PendingPart, StockReceipt, WorkOrder, Part, Vehicle)


def is_shared_demo_account(user):
    return (
        settings.DEMO_SIGN_IN
        and user is not None
        and user.is_authenticated
        and user.get_username() in DEMO_ACCOUNTS
    )


def shared_demo_account(request):
    return {"shared_demo_account": is_shared_demo_account(getattr(request, "user", None))}


@transaction.atomic
def reset_demo_data():
    tables = ", ".join(
        connection.ops.quote_name(model._meta.db_table) for model in WORKSHOP_RECORDS
    )
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute(f"TRUNCATE {tables} RESTART IDENTITY")
    call_command("seed_demo", stdout=StringIO())

from django.conf import settings

from .demo_data import COORDINATOR, REVIEWER

DEMO_ACCOUNTS = (REVIEWER, COORDINATOR)


def is_shared_demo_account(user):
    return (
        settings.DEMO_SIGN_IN
        and user is not None
        and user.is_authenticated
        and user.get_username() in DEMO_ACCOUNTS
    )


def shared_demo_account(request):
    return {"shared_demo_account": is_shared_demo_account(getattr(request, "user", None))}

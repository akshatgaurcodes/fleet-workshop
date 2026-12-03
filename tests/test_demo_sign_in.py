import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from .factories import make_coordinator, make_reviewer

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_accounts(settings):
    settings.DEMO_SIGN_IN = True
    return make_reviewer(), make_coordinator()


def signed_in_username(client):
    return client.get(reverse("dashboard")).wsgi_request.user.get_username()


def test_demo_sign_in_is_off_unless_enabled(client):
    make_reviewer()

    assert b"Try the demo" not in client.get(reverse("login")).content
    assert client.post(reverse("demo-sign-in", args=["reviewer"])).status_code == 404


def test_login_page_offers_both_demo_accounts(client, demo_accounts):
    page = client.get(reverse("login"), {"next": "/inventory/"}).content.decode()

    assert 'action="/login/demo/reviewer/"' in page
    assert 'action="/login/demo/coordinator/"' in page
    assert page.count('name="next" value="/inventory/"') == 3


@pytest.mark.parametrize("username", ["reviewer", "coordinator"])
def test_demo_button_signs_in_as_that_account(client, demo_accounts, username):
    response = client.post(reverse("demo-sign-in", args=[username]))

    assert response.status_code == 302
    assert response["Location"] == reverse("dashboard")
    assert signed_in_username(client) == username


def test_demo_sign_in_returns_to_a_local_page_only(client, demo_accounts):
    url = reverse("demo-sign-in", args=["reviewer"])

    assert client.post(url, {"next": "/inventory/"})["Location"] == "/inventory/"
    assert client.post(url, {"next": "https://example.com/"})["Location"] == reverse("dashboard")


def test_other_accounts_cannot_be_used(client, demo_accounts):
    get_user_model().objects.create_superuser(username="admin")
    response = client.post(reverse("demo-sign-in", args=["admin"]))

    assert response.status_code == 404
    assert not response.wsgi_request.user.is_authenticated


def test_demo_sign_in_needs_a_post_with_a_csrf_token(demo_accounts):
    url = reverse("demo-sign-in", args=["reviewer"])
    client = Client(enforce_csrf_checks=True)

    assert client.get(url).status_code == 405
    assert client.post(url).status_code == 403
    assert not client.get(reverse("dashboard")).wsgi_request.user.is_authenticated


def test_shared_demo_accounts_cannot_change_their_password(client, demo_accounts):
    client.force_login(demo_accounts[1])

    assert b"Change password" not in client.get("/admin/").content
    assert client.get("/admin/password_change/").status_code == 403
    response = client.post(
        "/admin/password_change/",
        {
            "old_password": "x",
            "new_password1": "a-new-pass-1234",
            "new_password2": "a-new-pass-1234",
        },
    )
    assert response.status_code == 403


def test_password_change_stays_available_without_demo_sign_in(admin_client):
    assert b'href="/admin/password_change/"' in admin_client.get("/admin/").content
    assert admin_client.get("/admin/password_change/").status_code == 200

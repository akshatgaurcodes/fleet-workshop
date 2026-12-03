import pytest

from .factories import make_coordinator

pytestmark = pytest.mark.django_db


def test_admin_uses_the_workshop_theme_in_light_mode(admin_client):
    page = admin_client.get("/admin/").content.decode()

    assert "/static/workshop/admin." in page
    assert 'class="brand-mark"' in page
    assert "Back to workshop" in page
    assert "dark_mode" not in page
    assert "theme-toggle" not in page


def test_admin_login_page_is_branded(client):
    page = client.get("/admin/login/").content.decode()

    assert "/static/workshop/admin." in page
    assert 'class="brand-mark"' in page


def test_api_docs_invite_visitors_to_sign_in(client):
    page = client.get("/api/docs/").content.decode()

    assert "/static/workshop/swagger." in page
    assert 'href="/login/?next=/api/docs/"' in page
    assert "Back to workshop" in page


def test_api_docs_tell_signed_in_users_requests_use_their_session(client):
    client.force_login(make_coordinator())
    page = client.get("/api/docs/").content.decode()

    assert "Signed in as <strong>coordinator</strong>" in page
    assert "Sign in to try requests" not in page

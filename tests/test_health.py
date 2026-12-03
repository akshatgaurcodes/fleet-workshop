from unittest.mock import patch

import pytest

ALB_USER_AGENT = "ELB-HealthChecker/2.0"


@pytest.fixture(autouse=True)
def workshop_hosts(settings):
    settings.ALLOWED_HOSTS = ["localhost", "workshop.example.com"]


@pytest.mark.parametrize("host", ["10.0.0.10:8000", "172.16.1.1", "192.168.1.1:8000"])
def test_aws_health_probe_checks_database(client, settings, host):
    settings.AWS_ALB_HEALTH_CHECK = True

    with patch("workshop.views.connection") as database:
        response = client.get("/health/", HTTP_HOST=host, HTTP_USER_AGENT=ALB_USER_AGENT)

    assert response.status_code == 200
    assert response.content == b"ok"
    database.cursor.return_value.__enter__.return_value.execute.assert_called_once_with("SELECT 1")


def test_local_health_rejects_private_probe_host(client, settings):
    settings.AWS_ALB_HEALTH_CHECK = False

    response = client.get("/health/", HTTP_HOST="10.0.0.10:8000", HTTP_USER_AGENT=ALB_USER_AGENT)

    assert response.status_code == 400


@pytest.mark.parametrize("aws_mode", [False, True])
def test_health_accepts_configured_host(client, settings, aws_mode):
    settings.AWS_ALB_HEALTH_CHECK = aws_mode

    with patch("workshop.views.connection"):
        response = client.get("/health/", HTTP_HOST="localhost:8000")

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "host", "user_agent"),
    [
        ("GET", "/login/", "10.0.0.10:8000", ALB_USER_AGENT),
        ("GET", "/api/parts/", "unexpected.example.com", ALB_USER_AGENT),
        ("GET", "/health", "10.0.0.10:8000", ALB_USER_AGENT),
        ("POST", "/health/", "10.0.0.10:8000", ALB_USER_AGENT),
        ("GET", "/health/", "10.0.0.10:8000", "other-checker"),
        ("GET", "/health/", "8.8.8.8:8000", ALB_USER_AGENT),
        ("GET", "/health/", "10.0.0.256:8000", ALB_USER_AGENT),
        ("GET", "/health/", "10.0.0.10:99999", ALB_USER_AGENT),
    ],
)
def test_aws_health_exception_is_limited_to_probe_requests(
    client, settings, method, path, host, user_agent
):
    settings.AWS_ALB_HEALTH_CHECK = True

    response = client.generic(method, path, HTTP_HOST=host, HTTP_USER_AGENT=user_agent)

    assert response.status_code == 400

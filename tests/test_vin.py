import io
import json
import logging
from http.client import HTTPResponse

import pytest
from rest_framework.test import APIClient

from .factories import make_coordinator

pytestmark = pytest.mark.django_db

SAMPLE_VIN = "1M8GDM9AXKP042788"


@pytest.fixture
def coordinator_api():
    client = APIClient()
    client.force_authenticate(user=make_coordinator())
    return client


def test_vin_lookup_extracts_make_model_and_year(coordinator_api, monkeypatch):
    from workshop import vin

    def response(request, timeout):
        assert f"/DecodeVinValues/{SAMPLE_VIN}?" in request.full_url
        assert timeout == 3
        return io.BytesIO(
            json.dumps(
                {
                    "Count": 1,
                    "Results": [{"Make": "MCI", "Model": "MC-9", "ModelYear": "1989"}],
                }
            ).encode()
        )

    monkeypatch.setattr(vin, "urlopen", response)
    result = coordinator_api.get("/api/vin-lookup/", {"vin": SAMPLE_VIN, "model_year": 1989})
    assert result.status_code == 200
    assert result.json() == {"vin": SAMPLE_VIN, "make": "MCI", "model": "MC-9", "model_year": 1989}


@pytest.mark.parametrize(
    ("payload", "status", "code"),
    [
        (b'{"Results":[{"Make":"MCI","ModelYear":"1989"}]}', 422, "vin_incomplete"),
        (b'{"Results":[]}', 422, "vin_incomplete"),
        (b'{"Results":[null]}', 502, "vin_provider_unavailable"),
    ],
)
def test_unusable_vin_provider_data_has_a_clear_error(
    coordinator_api, monkeypatch, payload, status, code
):
    from workshop import vin

    monkeypatch.setattr(vin, "urlopen", lambda request, timeout: io.BytesIO(payload))
    result = coordinator_api.get("/api/vin-lookup/", {"vin": SAMPLE_VIN})
    assert result.status_code == status
    assert result.json()["code"] == code


def test_truncated_vin_lookup_response_leaves_manual_registration_available(
    coordinator_api, monkeypatch
):
    from workshop import vin

    class ProviderConnection:
        def makefile(self, *_args):
            return io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n{"Results":')

    response = HTTPResponse(ProviderConnection())
    response.begin()
    monkeypatch.setattr(vin, "urlopen", lambda request, timeout: response)

    result = coordinator_api.get("/api/vin-lookup/", {"vin": SAMPLE_VIN})

    assert result.status_code == 502
    assert result.json()["code"] == "vin_provider_unavailable"
    assert "Enter vehicle details manually." in result.json()["message"]


def test_timeout_leaves_manual_registration_available(coordinator_api, monkeypatch):
    from workshop import vin

    def timeout(request, timeout):
        raise TimeoutError("provider timed out")

    monkeypatch.setattr(vin, "urlopen", timeout)
    result = coordinator_api.get("/api/vin-lookup/", {"vin": SAMPLE_VIN})
    assert result.status_code == 503
    assert result.json()["code"] == "vin_provider_timeout"
    created = coordinator_api.post(
        "/api/vehicles/",
        {"vin": SAMPLE_VIN, "make": "MCI", "model": "MC-9", "model_year": 1989},
        format="json",
    )
    assert created.status_code == 201


def test_invalid_vin_is_rejected_before_external_lookup(coordinator_api):
    result = coordinator_api.get("/api/vin-lookup/", {"vin": "../invalid"})
    assert result.status_code == 400
    assert "vin" in result.json()["fields"]


def test_check_digit_error_is_rejected_even_if_details_are_returned(coordinator_api, monkeypatch):
    from workshop import vin

    payload = b'{"Results":[{"Make":"MCI","Model":"MC-9","ModelYear":"1989","ErrorCode":"1,14"}]}'
    monkeypatch.setattr(vin, "urlopen", lambda request, timeout: io.BytesIO(payload))
    result = coordinator_api.get("/api/vin-lookup/", {"vin": SAMPLE_VIN})
    assert result.status_code == 422
    assert result.json()["code"] == "vin_not_confirmed"


def test_vin_provider_failures_are_logged_with_their_cause(coordinator_api, monkeypatch, caplog):
    from workshop import vin

    def refused(request, timeout):
        raise ConnectionRefusedError("provider refused the connection")

    monkeypatch.setattr(vin, "urlopen", refused)
    with caplog.at_level(logging.WARNING, logger="workshop"):
        coordinator_api.get("/api/vin-lookup/", {"vin": SAMPLE_VIN})

    (record,) = (r for r in caplog.records if r.name == "workshop.vin")
    assert record.getMessage() == f"VIN lookup for {SAMPLE_VIN} failed: vin_provider_unavailable"
    assert isinstance(record.exc_info[1].__cause__, ConnectionRefusedError)

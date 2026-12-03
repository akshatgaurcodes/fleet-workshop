import json
import logging
from http.client import HTTPException
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .services import WorkshopError

VIN_API = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues"
TIMEOUT = 3
logger = logging.getLogger(__name__)


def provider_unavailable():
    return WorkshopError(
        "vin_provider_unavailable",
        "VIN lookup is unavailable. Enter vehicle details manually.",
        502,
    )


def decode_vin(vin, model_year=None):
    try:
        return _decode(vin, model_year)
    except WorkshopError as exc:
        logger.warning(
            "VIN lookup for %s failed: %s", vin, exc.code, exc_info=exc.__cause__ is not None
        )
        raise


def _decode(vin, model_year):
    query = {"format": "json"}
    if model_year is not None:
        query["modelyear"] = model_year
    request = Request(f"{VIN_API}/{vin}?{urlencode(query)}", headers={"Accept": "application/json"})

    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            payload = json.load(response)
    except TimeoutError as exc:
        raise WorkshopError(
            "vin_provider_timeout", "VIN lookup timed out. Enter vehicle details manually.", 503
        ) from exc
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise WorkshopError(
                "vin_provider_timeout", "VIN lookup timed out. Enter vehicle details manually.", 503
            ) from exc
        raise provider_unavailable() from exc
    except (HTTPException, OSError, ValueError) as exc:
        raise provider_unavailable() from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("Results"), list):
        raise provider_unavailable()
    rows = payload["Results"]
    row = rows[0] if rows else {}
    if not isinstance(row, dict):
        raise provider_unavailable()

    codes = {code.strip() for code in str(row.get("ErrorCode") or "").split(",")}
    if codes - {"", "0", "10", "14"}:
        raise WorkshopError(
            "vin_not_confirmed",
            "The VIN provider could not confirm this VIN. Check it or enter the details manually.",
            422,
        )

    make = row.get("Make")
    model = row.get("Model")
    year = str(row.get("ModelYear", ""))
    if not (
        isinstance(make, str)
        and make.strip()
        and isinstance(model, str)
        and model.strip()
        and len(year) == 4
        and year.isdecimal()
        and 1981 <= int(year) <= 2100
    ):
        raise WorkshopError(
            "vin_incomplete", "VIN lookup returned incomplete details. Enter them manually.", 422
        )
    return {"vin": vin, "make": make.strip(), "model": model.strip(), "model_year": int(year)}

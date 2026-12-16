"""Fetch data from the GB Carbon Intensity API (no API key needed)."""

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

BASE_URL = "https://api.carbonintensity.org.uk"
MAX_HISTORY_DAYS = 14  # the API rejects longer ranges


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%MZ")


def get_json(path: str, attempts: int = 4, pause: float = 1.0) -> dict:
    """GET a path, retrying network errors, rate limits and server errors."""
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"Accept": "application/json", "User-Agent": "greener-hours"},
    )
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            retryable = error.code == 429 or error.code >= 500
            if not retryable or attempt == attempts:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == attempts:
                raise
        time.sleep(pause * 2 ** (attempt - 1))
    raise ValueError("attempts must be at least 1")


def regional_forecast(now: datetime) -> dict:
    """Forecast for every region, for the next 48 hours."""
    return get_json(f"/regional/intensity/{_stamp(now)}/fw48h")


def national_history(now: datetime, days: int) -> dict:
    """National forecast and actual intensity for the last `days` days."""
    if not 1 <= days <= MAX_HISTORY_DAYS:
        raise ValueError(f"days must be between 1 and {MAX_HISTORY_DAYS}")
    start = now - timedelta(days=days)
    return get_json(f"/intensity/{_stamp(start)}/{_stamp(now)}")

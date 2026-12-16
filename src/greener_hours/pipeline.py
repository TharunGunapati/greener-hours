"""Bronze -> silver -> gold pipeline, stored in one DuckDB file.

Bronze: raw API responses, saved untouched as gzipped JSON files.
Silver: typed, de-duplicated tables. Loading the same data twice is harmless.
Gold:   views that answer questions.

All timestamps are stored in UTC, without a time zone attached.
"""

import gzip
import json
from datetime import datetime
from pathlib import Path

import duckdb

# The API also returns 15-18 (England, Scotland, Wales, GB), which are totals.
LOCAL_REGIONS = range(1, 15)

SCHEMA = """
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;

CREATE TABLE IF NOT EXISTS silver.regional_forecast (
    region_id   INTEGER,
    region      VARCHAR NOT NULL,
    from_utc    TIMESTAMP,
    intensity   INTEGER NOT NULL,   -- gCO2 per kWh
    fetched_utc TIMESTAMP NOT NULL,
    PRIMARY KEY (region_id, from_utc)
);

CREATE TABLE IF NOT EXISTS silver.regional_mix (
    region_id   INTEGER,
    from_utc    TIMESTAMP,
    fuel        VARCHAR,
    percent     DOUBLE NOT NULL,
    PRIMARY KEY (region_id, from_utc, fuel)
);

CREATE TABLE IF NOT EXISTS silver.national_history (
    from_utc    TIMESTAMP PRIMARY KEY,
    forecast    INTEGER,
    actual      INTEGER             -- NULL until the API publishes it
);

CREATE OR REPLACE VIEW gold.forecast_accuracy AS
SELECT CAST(from_utc AS DATE)              AS day_utc,
       count(*)                            AS slots,
       round(avg(abs(forecast - actual)), 1) AS mean_abs_error,
       round(avg(forecast - actual), 1)    AS bias
FROM silver.national_history
WHERE forecast IS NOT NULL AND actual IS NOT NULL
GROUP BY day_utc;

CREATE OR REPLACE VIEW gold.hourly_profile AS
SELECT hour(from_utc)                      AS hour_utc,
       count(*)                            AS slots,
       round(avg(actual), 1)               AS avg_actual
FROM silver.national_history
WHERE actual IS NOT NULL
GROUP BY hour_utc;
"""


class DataQualityError(Exception):
    """The loaded data broke a rule that would make the answers wrong."""


def connect(database: Path | str) -> duckdb.DuckDBPyConnection:
    if str(database) != ":memory:":
        Path(database).parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database))
    connection.execute(SCHEMA)
    return connection


def save_bronze(folder: Path, dataset: str, payload: dict, fetched: datetime) -> Path:
    target = folder / dataset / f"{fetched:%Y%m%dT%H%M%S}.json.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(target, "wt", encoding="utf-8") as file:
        json.dump(payload, file)
    return target


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%MZ")


def load_regional(connection, payload: dict, fetched: datetime) -> int:
    """Upsert a regional forecast. A newer forecast replaces an older one."""
    forecasts, mixes = [], []
    for slot in payload["data"]:
        start = _parse(slot["from"])
        for region in slot["regions"]:
            region_id = region["regionid"]
            if region_id not in LOCAL_REGIONS:
                continue
            forecasts.append(
                (region_id, region["shortname"], start, region["intensity"]["forecast"], fetched)
            )
            mixes.extend(
                (region_id, start, part["fuel"], part["perc"]) for part in region["generationmix"]
            )
    if not forecasts:
        raise DataQualityError("the API returned no regional forecasts")

    _upsert(connection, "silver.regional_forecast", forecasts)
    _upsert(connection, "silver.regional_mix", mixes)
    return len(forecasts)


def load_national(connection, payload: dict) -> int:
    rows = [
        (_parse(slot["from"]), slot["intensity"]["forecast"], slot["intensity"]["actual"])
        for slot in payload["data"]
    ]
    if not rows:
        raise DataQualityError("the API returned no national history")
    _upsert(connection, "silver.national_history", rows)
    return len(rows)


def _upsert(connection, table: str, rows: list[tuple]) -> None:
    if rows:
        marks = ", ".join("?" * len(rows[0]))
        connection.executemany(f"INSERT OR REPLACE INTO {table} VALUES ({marks})", rows)


CHECKS = {
    "every time slot covers all 14 regions": """
        SELECT count(*) FROM (
            SELECT from_utc FROM silver.regional_forecast
            GROUP BY from_utc HAVING count(*) <> 14)""",
    "intensity is between 0 and 1000 gCO2/kWh": """
        SELECT count(*) FROM silver.regional_forecast
        WHERE intensity NOT BETWEEN 0 AND 1000""",
    "each fuel mix adds up to about 100%": """
        SELECT count(*) FROM (
            SELECT region_id, from_utc FROM silver.regional_mix
            GROUP BY region_id, from_utc HAVING abs(sum(percent) - 100) > 2)""",
    "time slots start on the hour or half hour": """
        SELECT count(*) FROM silver.regional_forecast
        WHERE minute(from_utc) NOT IN (0, 30)""",
}


def run_checks(connection) -> list[str]:
    """Return the names of the checks that passed, or raise if any failed."""
    failures = []
    for name, sql in CHECKS.items():
        broken = connection.execute(sql).fetchone()[0]
        if broken:
            failures.append(f"{name} ({broken} broken)")
    if failures:
        raise DataQualityError("; ".join(failures))
    return list(CHECKS)


def load_all(connection, regional: dict, national: dict, fetched: datetime) -> dict:
    """Load and check everything in one transaction: all of it lands, or none."""
    connection.execute("BEGIN")
    try:
        counts = {
            "regional_forecast": load_regional(connection, regional, fetched),
            "national_history": load_national(connection, national),
        }
        counts["checks_passed"] = len(run_checks(connection))
    except Exception:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
    return counts

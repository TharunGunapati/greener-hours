"""Find the cleanest time to use electricity."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

SLOT = timedelta(minutes=30)


@dataclass(frozen=True)
class Window:
    region: str
    start_utc: datetime
    end_utc: datetime
    intensity: float          # average gCO2/kWh in this window
    average_intensity: float  # average over every window that was possible

    @property
    def saving_percent(self) -> float:
        if self.average_intensity == 0:
            return 0.0
        return 100 * (1 - self.intensity / self.average_intensity)

    @property
    def any_time(self) -> bool:
        """True when waiting for this window would make no real difference."""
        return self.saving_percent < 0.5


def uk_offset(moment_utc: datetime) -> timedelta:
    """UK clock offset from UTC.

    Summer time runs from 01:00 UTC on the last Sunday of March to 01:00 UTC on
    the last Sunday of October. Written out here because Windows has no built-in
    time zone database for Python to use.
    """

    def last_sunday(month: int) -> datetime:
        day = datetime(moment_utc.year, month, 31, 1)
        return day - timedelta(days=(day.weekday() + 1) % 7)

    summer = last_sunday(3) <= moment_utc < last_sunday(10)
    return timedelta(hours=1) if summer else timedelta(0)


def to_uk(moment_utc: datetime) -> datetime:
    return moment_utc + uk_offset(moment_utc)


def next_uk_time(clock: time, now_utc: datetime) -> datetime:
    """The next moment, in UTC, when UK clocks show `clock`."""
    local = datetime.combine(to_uk(now_utc).date(), clock)
    while True:
        moment = local - uk_offset(local)
        if moment > now_utc:
            return moment
        local += timedelta(days=1)


def regions(connection) -> list[str]:
    rows = connection.execute(
        "SELECT DISTINCT region FROM silver.regional_forecast ORDER BY region"
    ).fetchall()
    return [row[0] for row in rows]


def match_region(connection, text: str) -> str:
    """Match a region by name, or by any part of the name that is unique."""
    names = regions(connection)
    wanted = text.strip().lower()
    exact = [name for name in names if name.lower() == wanted]
    matches = exact or [name for name in names if wanted and wanted in name.lower()]
    if len(matches) == 1:
        return matches[0]
    problem = "matches more than one region" if matches else "is not a region"
    raise ValueError(f"'{text}' {problem}. Choose from: {', '.join(matches or names)}")


def best_window(
    connection,
    region: str,
    hours: float,
    now_utc: datetime,
    finish_by_utc: datetime | None = None,
    under: float | None = None,
) -> Window:
    """Cleanest unbroken window that starts from now on.

    If two windows are equally clean, the earlier one wins. With `under`, the
    earliest window at or below that intensity is chosen instead.
    """
    slots = round(hours * 2)
    if slots < 1 or slots != hours * 2:
        raise ValueError("hours must be a multiple of 0.5, such as 0.5, 2 or 3.5")

    rows = connection.execute(
        f"""
        WITH candidates AS (
            SELECT from_utc AS start_utc,
                   avg(intensity) OVER w AS intensity,
                   count(*) OVER w       AS slots,
                   last(from_utc) OVER w AS last_slot
            FROM silver.regional_forecast
            WHERE region = ? AND from_utc >= ?
            WINDOW w AS (ORDER BY from_utc ROWS BETWEEN CURRENT ROW AND {slots - 1} FOLLOWING)
        )
        SELECT start_utc, intensity
        FROM candidates
        WHERE slots = {slots}
          AND last_slot = start_utc + INTERVAL {30 * (slots - 1)} MINUTE  -- no gaps
        ORDER BY intensity, start_utc
        """,
        [region, now_utc],
    ).fetchall()

    length = SLOT * slots
    if finish_by_utc is not None:
        rows = [row for row in rows if row[0] + length <= finish_by_utc]
    if not rows:
        raise ValueError("no window that long fits in the forecast; try fewer hours")

    if under is None:
        start, intensity = rows[0]
    else:
        clean = [row for row in rows if row[1] <= under]
        if not clean:
            raise ValueError(f"no window is at or under {under:g} gCO2/kWh; try a higher limit")
        start, intensity = min(clean)
    average = sum(row[1] for row in rows) / len(rows)
    return Window(region, start, start + length, intensity, average)

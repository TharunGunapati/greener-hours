"""Command line: greener-hours run | best | regions | accuracy | report"""

import argparse
import sys
import urllib.error
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from . import client, pipeline, planner
from .report import build_report

FRESH_FOR = timedelta(minutes=30)


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def refresh(connection, data_dir: Path, now: datetime, days: int = 7) -> dict:
    regional = client.regional_forecast(now)
    national = client.national_history(now, days)
    bronze = data_dir / "bronze"
    pipeline.save_bronze(bronze, "regional_forecast", regional, now)
    pipeline.save_bronze(bronze, "national_history", national, now)
    return pipeline.load_all(connection, regional, national, now)


def refresh_if_stale(connection, data_dir: Path, now: datetime) -> None:
    latest = connection.execute(
        "SELECT max(fetched_utc) FROM silver.regional_forecast"
    ).fetchone()[0]
    if latest is None or now - latest > FRESH_FOR:
        refresh(connection, data_dir, now)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="greener-hours",
        description="Find the cleanest hours to use electricity in Great Britain.",
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="default: ./data")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="fetch, load and check the latest data")
    run.add_argument("--days", type=int, default=7, help="days of national history, 1 to 14")

    best = commands.add_parser("best", help="cleanest window for one region")
    best.add_argument("region", help="for example 'South Wales' or 'london'")
    best.add_argument("--hours", type=float, default=3, help="how long you need (default 3)")
    best.add_argument(
        "--finish-by", type=time.fromisoformat, metavar="HH:MM", help="UK time, such as 07:00"
    )
    best.add_argument(
        "--under", type=float, help="earliest window at or under this many gCO2/kWh"
    )

    commands.add_parser("regions", help="list the 14 regions")
    commands.add_parser("accuracy", help="how close past national forecasts were")

    report = commands.add_parser("report", help="write an HTML report for every region")
    report.add_argument("--hours", type=float, default=3)
    report.add_argument("--output", type=Path, default=Path("greener-hours.html"))
    return parser


def execute(args: argparse.Namespace, connection, now: datetime) -> None:
    if args.command == "run":
        counts = refresh(connection, args.data_dir, now, args.days)
        print(
            f"Loaded {counts['regional_forecast']} regional forecasts and "
            f"{counts['national_history']} national readings. "
            f"{counts['checks_passed']} quality checks passed."
        )
        return

    refresh_if_stale(connection, args.data_dir, now)

    if args.command == "regions":
        print("\n".join(planner.regions(connection)))
    elif args.command == "best":
        region = planner.match_region(connection, args.region)
        deadline = planner.next_uk_time(args.finish_by, now) if args.finish_by else None
        window = planner.best_window(connection, region, args.hours, now, deadline, args.under)
        if args.under is None and window.any_time:
            print(f"{region}: any time is as good ({window.intensity:.0f} gCO2/kWh)")
            return
        start, end = planner.to_uk(window.start_utc), planner.to_uk(window.end_utc)
        print(f"{region}: {start:%a %d %b %H:%M} to {end:%a %d %b %H:%M} (UK time)")
        if args.under is not None:
            print(f"{window.intensity:.0f} gCO2/kWh, the earliest window within your limit")
            return
        print(
            f"{window.intensity:.0f} gCO2/kWh, {window.saving_percent:.0f}% below the "
            f"average window ({window.average_intensity:.0f})"
        )
    elif args.command == "accuracy":
        print("Day (UTC)    Slots  Mean error  Bias   (gCO2/kWh)")
        for day, slots, error, bias in connection.execute(
            "SELECT * FROM gold.forecast_accuracy ORDER BY day_utc"
        ).fetchall():
            print(f"{day}   {slots:>5}  {error:>10}  {bias:>+5}")
    elif args.command == "report":
        args.output.write_text(build_report(connection, args.hours, now), encoding="utf-8")
        print(f"Wrote {args.output}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    connection = pipeline.connect(args.data_dir / "greener_hours.duckdb")
    try:
        execute(args, connection, utc_now())
    except (ValueError, pipeline.DataQualityError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"Error: could not reach the Carbon Intensity API ({error})", file=sys.stderr)
        return 1
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import urllib.error
from datetime import datetime, time, timedelta

import pytest

from greener_hours import cli, client, pipeline, planner
from greener_hours.report import build_report

NOW = datetime(2026, 1, 10, 12, 0)


def regional_payload(intensities, start=NOW, region_ids=range(1, 19)):
    """One slot per intensity. Region 1 gets the value, the others get 500."""
    return {
        "data": [
            {
                "from": f"{start + i * planner.SLOT:%Y-%m-%dT%H:%MZ}",
                "regions": [
                    {
                        "regionid": region_id,
                        "shortname": f"Region {region_id:02}",
                        "intensity": {"forecast": value if region_id == 1 else 500},
                        "generationmix": [
                            {"fuel": "wind", "perc": 60.0},
                            {"fuel": "gas", "perc": 40.0},
                        ],
                    }
                    for region_id in region_ids
                ],
            }
            for i, value in enumerate(intensities)
        ]
    }


NATIONAL = {
    "data": [
        {"from": "2026-01-10T10:00Z", "intensity": {"forecast": 100, "actual": 90}},
        {"from": "2026-01-10T10:30Z", "intensity": {"forecast": 100, "actual": 120}},
        {"from": "2026-01-10T11:00Z", "intensity": {"forecast": 100, "actual": None}},
    ]
}


@pytest.fixture
def db():
    connection = pipeline.connect(":memory:")
    yield connection
    connection.close()


def test_finds_cleanest_unbroken_window(db):
    pipeline.load_all(db, regional_payload([200, 50, 60, 200, 10, 300]), NATIONAL, NOW)
    window = planner.best_window(db, "Region 01", 1, NOW)
    assert window.start_utc == NOW + timedelta(minutes=30)
    assert window.end_utc == NOW + timedelta(minutes=90)
    assert window.intensity == 55


def test_equal_windows_prefer_the_earlier_one(db):
    pipeline.load_all(db, regional_payload([90, 40, 90, 40]), NATIONAL, NOW)
    assert planner.best_window(db, "Region 01", 0.5, NOW).start_utc == NOW + planner.SLOT


def test_window_never_spans_a_gap(db):
    payload = regional_payload([100, 10, 10, 100, 100])
    del payload["data"][2]  # the two clean slots are no longer next to each other
    payload["data"][2]["regions"][0]["intensity"]["forecast"] = 10
    pipeline.load_all(db, payload, NATIONAL, NOW)
    window = planner.best_window(db, "Region 01", 1, NOW)
    assert window.start_utc != NOW + planner.SLOT


def test_window_respects_now_and_finish_by(db):
    pipeline.load_all(db, regional_payload([1, 80, 70, 60, 5]), NATIONAL, NOW)
    window = planner.best_window(
        db, "Region 01", 0.5, NOW + timedelta(minutes=10), NOW + timedelta(hours=2)
    )
    assert window.intensity == 60


def test_under_picks_the_earliest_clean_enough_window(db):
    pipeline.load_all(db, regional_payload([200, 90, 40, 300]), NATIONAL, NOW)
    window = planner.best_window(db, "Region 01", 0.5, NOW, under=100)
    assert window.intensity == 90


def test_under_explains_when_nothing_is_clean_enough(db):
    pipeline.load_all(db, regional_payload([200, 90, 40, 300]), NATIONAL, NOW)
    with pytest.raises(ValueError, match="try a higher limit"):
        planner.best_window(db, "Region 01", 0.5, NOW, under=10)


@pytest.mark.parametrize("hours", [0, -1, 0.75, 100])
def test_impossible_lengths_are_rejected(db, hours):
    pipeline.load_all(db, regional_payload([100] * 4), NATIONAL, NOW)
    with pytest.raises(ValueError):
        planner.best_window(db, "Region 01", hours, NOW)


def test_zero_carbon_forecast_does_not_divide_by_zero(db):
    pipeline.load_all(db, regional_payload([0, 0]), NATIONAL, NOW)
    assert planner.best_window(db, "Region 01", 0.5, NOW).saving_percent == 0


def test_loading_twice_keeps_one_row_and_the_newest_value(db):
    pipeline.load_all(db, regional_payload([100]), NATIONAL, NOW)
    pipeline.load_all(db, regional_payload([70]), NATIONAL, NOW + timedelta(hours=1))
    rows = db.execute(
        "SELECT intensity FROM silver.regional_forecast WHERE region_id = 1"
    ).fetchall()
    assert rows == [(70,)]


def test_national_totals_are_left_out(db):
    pipeline.load_all(db, regional_payload([100]), NATIONAL, NOW)
    assert len(planner.regions(db)) == 14


def test_failed_check_rolls_back_the_whole_load(db):
    pipeline.load_all(db, regional_payload([100]), NATIONAL, NOW)
    bad = regional_payload([5000], start=NOW + timedelta(hours=1))
    with pytest.raises(pipeline.DataQualityError, match="between 0 and 1000"):
        pipeline.load_all(db, bad, NATIONAL, NOW)
    assert db.execute("SELECT max(intensity) FROM silver.regional_forecast").fetchone() == (500,)


def test_missing_region_is_caught(db):
    with pytest.raises(pipeline.DataQualityError, match="14 regions"):
        pipeline.load_all(db, regional_payload([100], region_ids=range(1, 14)), NATIONAL, NOW)


def test_accuracy_ignores_slots_without_an_actual(db):
    pipeline.load_all(db, regional_payload([100]), NATIONAL, NOW)
    row = db.execute("SELECT slots, mean_abs_error, bias FROM gold.forecast_accuracy").fetchone()
    assert row == (2, 15.0, -5.0)


@pytest.mark.parametrize(
    ("utc", "hours"),
    [
        (datetime(2026, 3, 29, 0, 59), 0),
        (datetime(2026, 3, 29, 1, 0), 1),
        (datetime(2026, 10, 25, 0, 59), 1),
        (datetime(2026, 10, 25, 1, 0), 0),
    ],
)
def test_uk_clock_changes(utc, hours):
    assert planner.uk_offset(utc) == timedelta(hours=hours)


def test_next_uk_time_rolls_over_and_uses_summer_time():
    assert planner.next_uk_time(time(7), datetime(2026, 1, 10, 12)) == datetime(2026, 1, 11, 7)
    assert planner.next_uk_time(time(7), datetime(2026, 7, 1, 5)) == datetime(2026, 7, 1, 6)


def test_region_matching(db):
    pipeline.load_all(db, regional_payload([100]), NATIONAL, NOW)
    assert planner.match_region(db, "region 07") == "Region 07"
    assert planner.match_region(db, "14") == "Region 14"
    with pytest.raises(ValueError, match="more than one"):
        planner.match_region(db, "region")
    with pytest.raises(ValueError, match="not a region"):
        planner.match_region(db, "Atlantis")


def test_report_lists_every_region(db):
    pipeline.load_all(db, regional_payload([100, 50]), NATIONAL, NOW)
    html = build_report(db, 0.5, NOW)
    assert html.count("<tr><td>Region") == 14
    assert html.count("Any time") == 13  # only region 1 changes over time
    assert "CC BY 4.0" in html


def test_client_retries_server_errors_but_not_bad_requests(monkeypatch):
    codes = []

    def failing(code):
        def urlopen(request, timeout):
            codes.append(code)
            raise urllib.error.HTTPError(request.full_url, code, "error", {}, None)

        return urlopen

    for code, calls in ((503, 3), (400, 1)):
        codes.clear()
        monkeypatch.setattr(client.urllib.request, "urlopen", failing(code))
        with pytest.raises(urllib.error.HTTPError):
            client.get_json("/x", attempts=3, pause=0)
        assert len(codes) == calls


def test_command_line_end_to_end(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    monkeypatch.setattr(client, "regional_forecast", lambda now: regional_payload([90, 30, 90]))
    monkeypatch.setattr(client, "national_history", lambda now, days: NATIONAL)
    base = ["--data-dir", str(tmp_path)]
    assert cli.main([*base, "run"]) == 0
    assert cli.main([*base, "best", "region 01", "--hours", "0.5"]) == 0
    assert "12:30 to Sat 10 Jan 13:00" in capsys.readouterr().out
    assert len(list(tmp_path.glob("bronze/*/*.json.gz"))) == 2
    assert cli.main([*base, "best", "Atlantis"]) == 1

# Greener Hours

Find the cleanest hours to use electricity in your part of Great Britain.

**[See the live page](https://tharungunapati.github.io/greener-hours/)**, updated about every hour.

Electricity is much cleaner at some hours than others, depending on how much wind, solar and nuclear power is running. If you can choose when to charge a car, run the washing or heat water, this tool tells you when to do it.

```console
$ greener-hours best "South Wales" --hours 3
South Wales: Thu 17 Dec 23:00 to Fri 18 Dec 02:00 (UK time)
287 gCO2/kWh, 16% below the average window (342)
```

That is real output from 16 December 2026. The saving changes with the weather, and on some days it is close to zero.

## Install

You need Python 3.10 or newer. No account or API key is needed.

```console
pip install https://github.com/TharunGunapati/greener-hours/archive/refs/heads/main.zip
```

## Use

| Command | What it does |
|---|---|
| `greener-hours best "South Wales"` | Cleanest 3-hour window in the next 48 hours |
| `greener-hours best london --hours 2 --finish-by 07:00` | Cleanest 2 hours that finish by 7am |
| `greener-hours best london --hours 2 --under 100` | Earliest 2 hours at or under 100 gCO2/kWh |
| `greener-hours report` | Web page covering all 14 regions, saved as `greener-hours.html` |
| `greener-hours regions` | List the region names |
| `greener-hours accuracy` | How close recent national forecasts were |
| `greener-hours run` | Fetch and load the latest data now |

`best`, `report`, `regions` and `accuracy` fetch new data by themselves when the stored forecast is more than 30 minutes old.

## How it works

```
Carbon Intensity API
   |
   v
bronze   raw API responses, saved untouched as gzipped JSON
   |
   v
silver   typed tables in DuckDB, one row per region and half hour
   |     quality checks run here; if one fails, the whole load is undone
   |
   +--> best window, report
   |
   v
gold     forecast accuracy and hourly profile views
```

- **Safe to re-run.** Loading the same period again updates rows instead of duplicating them, and the newest forecast wins.
- **Checked before use.** Each load must cover all 14 regions, have plausible intensity values, have fuel mixes that add up to about 100%, and use half-hour slots.
- **No false windows.** A window is only offered if every half hour in it is present in the forecast.
- **UK clock times.** Data is stored in UTC and shown in UK time, including summer time.

| File | Purpose |
|---|---|
| `client.py` | Calls the API, with retries |
| `pipeline.py` | Tables, loading and quality checks |
| `planner.py` | Finds the cleanest window |
| `report.py` | Builds the HTML report |
| `cli.py` | The command line |

## Limits

- It covers Great Britain only. Northern Ireland is not in the data.
- Regional figures are forecasts, not measurements. `accuracy` compares national forecasts with national actuals, because the API has no regional actuals.
- It shows the average carbon intensity of the grid, not the exact effect of one household's choice.
- It does not look at price. Cleaner hours are not always cheaper.

## Develop

```console
pip install -e ".[dev]"
pytest
```

The tests use made-up data and never call the API.

## Credits

Data comes from the [Carbon Intensity API](https://carbonintensity.org.uk/) by the National Energy System Operator (NESO), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This project is not affiliated with NESO.

Built with [Claude Code](https://claude.com/claude-code). The code is released under the [MIT licence](LICENSE).

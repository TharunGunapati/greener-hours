"""Write a one-page HTML report that works offline."""

from datetime import datetime
from html import escape

from .planner import best_window, regions, to_uk

# Light to dark: cleaner to dirtier. Limits are gCO2 per kWh.
BANDS = [
    (50, "#e8f3ec", "under 50"),
    (100, "#b9dcc8", "50-99"),
    (150, "#7fb89a", "100-149"),
    (200, "#4a8c72", "150-199"),
    (300, "#26604f", "200-299"),
    (float("inf"), "#0e352d", "300 or more"),
]

STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; margin: 2rem auto; max-width: 70rem;
       padding: 0 1rem; color: #17241f; background: #fff; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: .45rem .6rem; border-bottom: 1px solid #d8e0dc; }
.scroll { overflow-x: auto; }
.when { white-space: nowrap; }
.strip { display: flex; min-width: 22rem; height: 1.4rem; }
.strip span { flex: 1; }
.key { display: flex; flex-wrap: wrap; gap: 1rem; margin: 1rem 0; }
.key i { display: inline-block; width: 1rem; height: 1rem; margin-right: .4rem;
         vertical-align: -.15rem; border: 1px solid #b5c2bc; }
"""


def colour(intensity: float) -> str:
    return next(shade for limit, shade, _ in BANDS if intensity < limit)


def build_report(connection, hours: float, now_utc: datetime) -> str:
    rows = []
    for region in regions(connection):
        window = best_window(connection, region, hours, now_utc)
        slots = connection.execute(
            """SELECT from_utc, intensity FROM silver.regional_forecast
               WHERE region = ? AND from_utc >= ? ORDER BY from_utc""",
            [region, now_utc],
        ).fetchall()
        strip = "".join(
            f'<span style="background:{colour(value)}" '
            f'title="{to_uk(start):%a %H:%M}: {value} g"></span>'
            for start, value in slots
        )
        when = (
            "Any time"
            if window.any_time
            else f"{to_uk(window.start_utc):%a %H:%M} to {to_uk(window.end_utc):%a %H:%M}"
        )
        rows.append(
            (
                window.intensity,
                f"<tr><td>{escape(region)}</td>"
                f'<td class="when">{when}</td>'
                f"<td>{window.intensity:.0f}</td><td>{window.average_intensity:.0f}</td>"
                f'<td><div class="strip">{strip}</div></td></tr>',
            )
        )
    body = "\n".join(html for _, html in sorted(rows))
    key = "".join(
        f'<span><i style="background:{shade}"></i>{label}</span>' for _, shade, label in BANDS
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Greener Hours</title>
<style>{STYLE}</style>
</head>
<body>
<h1>Greener Hours</h1>
<p>The cleanest {hours:g}-hour window to use electricity in each region of Great Britain.
Forecast made {to_uk(now_utc):%A %d %B %Y, %H:%M} UK time. Cleanest regions first.</p>
<div class="key"><strong>gCO2 per kWh:</strong>{key}</div>
<div class="scroll"><table>
<thead><tr><th>Region</th><th>Best window (UK time)</th><th>gCO2/kWh</th>
<th>Average window</th><th>Forecast, next 48 hours</th></tr></thead>
<tbody>
{body}
</tbody>
</table></div>
<p>Data: <a href="https://carbonintensity.org.uk/">Carbon Intensity API</a>, NESO,
licensed under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p>
</body>
</html>
"""

# Effect of Urbanization on Yanshui River

Open data, analysis and an interactive dashboard for the Yanshui River basin (鹽水溪) in Tainan, Taiwan.

**Dashboard:** https://vickydatasciencejourney.github.io/effect-of-urbanization-on-yanshui-river/

The study asks how the growth of the city may be linked to the behaviour of the river. It brings together official records of rainfall, river flow, groundwater, population, land use and flooding, all cleaned and checked in the same way.

## What the data shows so far

| Topic | Result |
|---|---|
| Built-up area in the basin | 28.6 km² in 1975, 59.0 km² in 2020 |
| People in the basin (modelled) | 708 thousand in 1975, 989 thousand in 2020 |
| Average yearly rainfall, 1960 to 2024 | 1,517 mm |
| Average discharge at 新市, 2001 to 2023 | 8.0 m³/s |

**These figures do not prove that urbanization changed the river.** They describe two things side by side. The only long discharge record is at 新市, upstream of most of the city.

## Use the data

Everything is in [`data/yanshui`](data/yanshui), with a [guide to every table](data/yanshui/README.md).

### With pandas

No download is needed. Paste this into Python, Jupyter or Google Colab:

```python
import pandas as pd

BASE = ("https://raw.githubusercontent.com/Vickydatasciencejourney/"
        "effect-of-urbanization-on-yanshui-river/main/data/yanshui/tables/")

flow = pd.read_csv(BASE + "monthly_discharge.csv")
rain = pd.read_csv(BASE + "basin_monthly_rainfall.csv")
both = rain.merge(flow, on=["year", "month"])
print(both[["year", "month", "rain_mm", "mean_m3s"]].head())
```

### With SQL

Download [`yanshui.sqlite`](data/yanshui/processed/yanshui.sqlite) (6 MB). Open it in [DB Browser for SQLite](https://sqlitebrowser.org/), or use Python, which can already read it:

```python
import sqlite3
import pandas as pd

db = sqlite3.connect("yanshui.sqlite")
query = """
    SELECT district, district_en, year,
           ROUND(built_up_km2, 2)        AS built_up_km2,
           ROUND(residents / area_km2)   AS people_per_km2
    FROM township_urbanisation
    WHERE year = 2020
    ORDER BY people_per_km2 DESC
"""
print(pd.read_sql(query, db))
```

### With Excel or R

Every CSV in `data/yanshui/tables` opens in Excel with the Chinese names intact. In R, use `readr::read_csv()`.

### Three rules to remember

1. **An empty cell means "not measured".** It never means zero.
2. **Check `qc_flag`.** `ok` is usable. `suspect` and `impossible` values are kept so you can see them, but leave them out of averages.
3. **Read the limits** in the [data guide](data/yanshui/README.md) before you draw a conclusion.

## Run the dashboard on your computer

The quick way needs only Python. It shows the same copy as the website:

```bash
git clone https://github.com/Vickydatasciencejourney/effect-of-urbanization-on-yanshui-river.git
cd effect-of-urbanization-on-yanshui-river
python3 -m http.server 8000 --directory docs
```

Then open http://localhost:8000 in your browser.

The full way reads the database each time, so your own changes appear. It needs Python 3.14:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
PYTHONPATH=src python -m analyst_agent.dashboard_server
```

Then open http://localhost:8765. On Windows, activate with `.venv\Scripts\activate` and run `set PYTHONPATH=src` before the last command.

The map photos, map library and charts load from the internet.

## What is in this project

| Folder | What it holds |
|---|---|
| `data/yanshui` | Cleaned data, database, source lists and cleaning report |
| `docs` | The website copy of the dashboard |
| `dashboard` | The dashboard page: HTML, CSS, JavaScript and settings |
| `src/analyst_agent` | Python code for cleaning, analysis, maps and the dashboard program |
| `sql` | The design of the database |
| `tests` | Automatic checks of the code |
| `data/practice` | Made-up shop data, used only to test the SQL code. It is not research data |

## Repeat the whole study

The large original files (about 510 MB) stay at their official sources. The smaller ones that change over time are already in `data/yanshui/raw`. This downloads the rest and checks each one against the copy used here:

```bash
PYTHONPATH=src python -m analyst_agent.download_raw
```

If a server refuses a file or the source has changed, the program tells you its address and saves nothing for that file.

To rebuild the database, first rename `data/yanshui/processed/yanshui.sqlite`, then run these in order, each as `PYTHONPATH=src python -m analyst_agent.<name>`:

`research_db`, `river_analysis`, `clean_datasets`, `townships`, `terrain`, `overlays`

Run the tests with `python -m pytest`.

## Suggest a change

Anyone can read and copy this project. To suggest a correction, open an **Issue**, or fork the project and send a **Pull request**. Only the owner decides what is added.

## Licences and how to cite

- **Code:** MIT licence, see [`LICENSE`](LICENSE).
- **Data:** each source keeps its own open licence. Please name the original source when you use it. See [credits](data/yanshui/README.md#credits-and-licences).

Please cite this project as: *Vickydatasciencejourney (2026). Effect of Urbanization on Yanshui River. GitHub.* Add the link and the date you used it.

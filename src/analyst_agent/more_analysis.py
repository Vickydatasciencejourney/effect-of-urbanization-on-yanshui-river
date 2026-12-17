"""Analyse the datasets prepared by clean_datasets.py and store the results.

Doubtful values (qc_flag other than 'ok') are left out of every calculation.
"""

import sqlite3

import pandas as pd

from analyst_agent.clean_datasets import URBAN_CLASSES
from analyst_agent.db import DatabaseError, connect
from analyst_agent.research_db import load_config, save_result
from analyst_agent.river_analysis import describe_trend, sen_slope, spearman

CREATED_BY = "more_analysis.py"
LOW_FLOW = (1, 3)        # m3/s: ordinary dry-weather flow, common in every year
MIN_LOW_FLOW_DAYS = 30   # a year needs this many such days to be compared
MIN_WELL_SAMPLES = 5     # a site needs this many samples to be compared


def _series(table, digits=1):
    """Turn a pandas Series into the {"labels", "values"} form used for charts."""
    labels = [int(i) if not isinstance(i, str) else i for i in table.index]
    return {"labels": labels, "values": [round(float(v), digits) for v in table]}


def calculate_more_results(conn):
    """Calculate and store every result. Returns how many were saved."""
    saved = []

    def table(sql):
        return pd.read_sql_query(sql, conn)

    def sources(*patterns):
        ids = []
        for pattern in patterns:
            ids += [r[0] for r in conn.execute(
                "SELECT source_id FROM sources WHERE file_name LIKE ? ORDER BY source_id", (pattern,))]
        return ids

    def save(**details):
        saved.append(save_result(conn, created_by=CREATED_BY, **details))

    books = sources("raw/river_discharge/%")

    # --- Air temperature
    monthly = table("SELECT year, mean_c FROM basin_monthly_temperature WHERE mean_c IS NOT NULL")
    yearly = monthly.groupby("year")["mean_c"].agg(["mean", "count"]).query("count == 12")["mean"]
    save(key="temperature_trend", title="Change in yearly air temperature", unit="°C per decade",
         value=sen_slope(yearly.index, yearly) * 10,
         finding=describe_trend(yearly) + f" The average is {yearly.mean():.1f} °C.",
         formula="Sen's slope x 10, with a Mann-Kendall trend test",
         why="Warming affects evaporation and water quality, whatever happens to land use.",
         inputs=f"basin_monthly_temperature, {yearly.index.min()}-{yearly.index.max()}",
         limitations="A 5 km grid interpolated from weather stations. It may include some city warming.",
         source_ids=sources("raw/other_environmental/NCDR_TCCIP%"))

    # --- Water level compared at the same flow
    days = table(
        "SELECT CAST(substr(l.obs_datetime,1,4) AS INTEGER) AS year, l.value AS level"
        " FROM observations l JOIN observations q ON q.station_id = l.station_id"
        " AND q.obs_datetime = l.obs_datetime AND q.param_code = 'Q'"
        " WHERE l.param_code = 'WL' AND l.qc_flag = 'ok' AND q.qc_flag = 'ok'"
        f" AND q.value BETWEEN {LOW_FLOW[0]} AND {LOW_FLOW[1]}")
    grouped = days.groupby("year")["level"].agg(["median", "count"])
    same_flow = grouped.loc[grouped["count"] >= MIN_LOW_FLOW_DAYS, "median"]
    first, last = same_flow.index[0], same_flow.index[-1]
    drop = same_flow.iloc[0] - same_flow.iloc[-1]
    steps = same_flow.diff()
    step_year = steps.abs().idxmax()
    save(key="level_at_same_flow", title="Water level at 新市 when the flow is the same", unit="m",
         series=_series(same_flow, 2),
         finding=f"On days with ordinary low flow ({LOW_FLOW[0]}-{LOW_FLOW[1]} m3/s), the water stood "
                 f"{abs(drop):.2f} m {'lower' if drop > 0 else 'higher'} in {last} than in {first}. "
                 f"The biggest step was {steps[step_year]:+.2f} m in {step_year}. "
                 "Such a sudden step points to a change in the channel or the gauge, not slow urban growth.",
         formula="for each year, the median level of all days with that flow",
         why="If the river bed is cut deeper, floods and groundwater behave differently. It can also "
             "upset the discharge figures, which are calculated from the level.",
         inputs=f"observations WL and Q, {len(days)} days",
         limitations="We cannot yet tell whether the bed went down, the channel was rebuilt or the "
                     "gauge's zero point was moved. The station history from WRA would settle this.",
         source_ids=books)

    # --- Suspended solids
    solids = table("SELECT CAST(substr(sample_date,1,4) AS INTEGER) AS year, discharge_m3s AS q,"
                   " suspended_mg_l AS ss FROM sediment_samples WHERE qc_flag = 'ok'")
    typical = solids.groupby("year")["ss"].agg(["median", "count"]).query("count >= 10")["median"]
    link = spearman(solids["q"], solids["ss"])
    save(key="suspended_solids", title="Suspended solids in the river at 新市", unit="mg/L",
         series=_series(typical, 0),
         finding=f"{describe_trend(typical)} The middle value of all samples is "
                 f"{solids['ss'].median():.0f} mg/L. Muddier water goes with higher flow "
                 f"(Spearman {link:.2f}).",
         formula="median of the samples in each year",
         why="Muddy water carries soil and pollution. Building sites and bare land can add to it.",
         inputs=f"sediment_samples with qc_flag ok ({len(solids)} samples)",
         limitations="About 30 samples a year, so short floods are easily missed. Zero readings "
                     "from 2001-2003 are left out.", source_ids=books)

    # --- Groundwater, compared by place
    wells = table("SELECT site, well_id, substance, value FROM groundwater_quality WHERE qc_flag = 'ok'"
                  " AND value IS NOT NULL AND substance IN ('ammonia','conductivity')")
    for substance, title, unit, digits, why in (
        ("ammonia", "Ammonia in groundwater, by place", "mg/L", 2,
         "Ammonia can come from sewage, farming or old river mud."),
        ("conductivity", "Salt in groundwater, by place (conductivity)", "µS/cm", 0,
         "High conductivity means salty water, which is common near the coast."),
    ):
        part = wells[wells["substance"] == substance]
        enough = part.groupby("site")["value"].agg(["median", "count"]).query(f"count >= {MIN_WELL_SAMPLES}")
        by_site = enough["median"].sort_values(ascending=False)
        save(key=f"groundwater_{substance}", title=title, unit=unit, series=_series(by_site, digits),
             finding=f"Highest at {by_site.index[0]} ({by_site.iloc[0]:,.{digits}f} {unit}) and lowest at "
                     f"{by_site.index[-1]} ({by_site.iloc[-1]:,.{digits}f} {unit}).",
             formula="median of all samples from the wells at each place", why=why,
             inputs=f"groundwater_quality, {len(part)} samples from {part['well_id'].nunique()} wells, 1999-2025",
             limitations="Groundwater, not river water. Wells of different depths are combined, and "
                         "after 2013 mostly the same few wells were sampled, so do not read this as a "
                         "change over time.",
             source_ids=sources("raw/other_environmental/WRA_groundwater_quality%"))

    # --- People and land
    people = table("SELECT year, residents FROM basin_population ORDER BY year").set_index("year")["residents"]
    census = conn.execute("SELECT SUM(residents * percent_in_basin / 100)"
                          " FROM district_population_2020").fetchone()[0]
    save(key="population", title="People living in the basin", unit="thousand people",
         series=_series(people / 1000, 0),
         finding=f"About {people.iloc[-1] / 1000:,.0f} thousand people in {people.index[-1]}. Most of the "
                 f"growth came before 1985; since 2000 it has been only "
                 f"{100 * (people.iloc[-1] / people.loc[2000] - 1):.0f}%. As a rough check, the 2020 "
                 f"census scaled by district area gives {census / 1000:,.0f} thousand.",
         formula="sum of residents in all 100 m squares whose centre is inside the basin",
         why="Population is the second main measure of urbanisation.",
         inputs="basin_population, GHSL R2023A, every 5 years",
         limitations="Modelled from satellite images and census totals, not counted. The large step "
                     "from 1975 to 1980 may come from the model.",
         source_ids=sources("raw/urbanisation/GHS_POP%", "raw/urbanisation/DGBAS%", "raw/watershed_gis/%"))

    land = table("SELECT survey, class_name, percent_of_basin AS pct FROM land_use")
    urban = land[land["class_name"].isin(URBAN_CLASSES)].groupby("survey")["pct"].sum()
    farm = land[land["class_name"] == "agriculture"].set_index("survey")["pct"].sort_index()
    save(key="urban_land", title="Urban land in the basin, from land surveys", unit="% of basin",
         series=_series(urban, 1),
         finding=f"Urban land rose from {urban.iloc[0]:.1f}% to {urban.iloc[-1]:.1f}%, while farmland "
                 f"fell from {farm.iloc[0]:.1f}% to {farm.iloc[-1]:.1f}%.",
         formula="area of buildings, transport, public facilities and recreation / basin area x 100",
         why="Unlike the satellite maps, this includes roads, which also stop rain soaking in.",
         inputs="land_use, 5 NLSC surveys",
         limitations="Estimated from whole-district totals, assuming land use is spread evenly. "
                     "Class names changed between surveys, and the survey periods overlap.",
         source_ids=sources("raw/land_use/%"))

    floods = table("SELECT year, SUM(places) AS places FROM flood_reports GROUP BY year").set_index("year")["places"]
    save(key="flood_reports", title="Places reported as flooded in the basin", unit="places",
         series=_series(floods, 0),
         finding=f"Most reports came in {floods.idxmax()} ({floods.max()} places) and fewest in "
                 f"{floods.idxmin()} ({floods.min()}).",
         formula="count of different places per year and source",
         why="Shows where and when flooding affected people.",
         inputs="flood_reports, 2021-2025",
         limitations="Reports, not measurements. More reports can simply mean better reporting. "
                     "Five years are far too few for a trend.",
         source_ids=sources("raw/flooding_typhoon/%"))
    return len(saved)


def refresh_more_results(config=None):
    """Recalculate all results in this file. Older versions stay stored."""
    config = config or load_config()
    conn = connect(config["database"])
    try:
        with conn:
            return calculate_more_results(conn)
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not save the results: {error}") from error
    finally:
        conn.close()

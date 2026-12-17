"""Compare two measurements: correlation, a straight-line fit and a scatter plot.

The result says whether two things move together. It can never show that one
causes the other.
"""

import math

import numpy as np
import pandas as pd

from analyst_agent.river_analysis import spearman

MIN_PAIRS = 12   # fewer shared points than this is "insufficient data"
MONTHLY, YEARLY = "month", "year"

# code -> (name, unit, how months combine into a year, query giving year, month, value)
MEASURES = {
    "RAIN": ("Rainfall", "mm", "sum",
             "SELECT year, month, rain_mm AS value FROM basin_monthly_rainfall"),
    "FLOW": ("River discharge at 新市", "m³/s", "mean",
             "SELECT year, month, mean_m3s AS value FROM monthly_discharge"),
    "TEMP": ("Air temperature", "°C", "mean",
             "SELECT year, month, mean_c AS value FROM basin_monthly_temperature"),
    "SS": ("River suspended solids", "mg/L", "median",
           "SELECT CAST(substr(sample_date,1,4) AS INTEGER) AS year,"
           " CAST(substr(sample_date,6,2) AS INTEGER) AS month, suspended_mg_l AS value"
           " FROM sediment_samples WHERE qc_flag = 'ok'"),
}


def _series(conn, code, step):
    """One value per month or per year, indexed by time."""
    _, _, combine, sql = MEASURES[code]
    data = pd.read_sql_query(sql, conn).dropna()
    if combine == "median":  # occasional samples: use the middle one
        keys = ["year", "month"] if step == MONTHLY else ["year"]
        groups = data.groupby(keys)["value"].agg(["median", "count"])
        # A yearly figure from only a few samples would be misleading.
        return groups.loc[groups["count"] >= (1 if step == MONTHLY else 10), "median"]
    if step == MONTHLY:
        return data.set_index(["year", "month"])["value"]
    groups = data.groupby("year")["value"].agg([combine, "count"])
    return groups.loc[groups["count"] == 12, combine]


def p_value(x, y, r):
    """Chance of a link this strong if there were none (two-sided).

    Neighbouring months resemble each other, so they carry less information
    than independent ones. The number of points is reduced to allow for that.
    """
    def carry_over(v):
        v = np.asarray(v, dtype=float) - np.mean(v)
        return float((v[1:] * v[:-1]).sum() / (v * v).sum())

    both = max(0.0, carry_over(x) * carry_over(y))
    effective = len(x) * (1 - both) / (1 + both)
    if effective <= 4:
        return 1.0
    z = abs(math.atanh(max(-0.999999, min(0.999999, r)))) * math.sqrt(effective - 3)
    return math.erfc(z / math.sqrt(2))


def strength(r):
    size = abs(r)
    return ("very weak" if size < 0.2 else "weak" if size < 0.4 else
            "moderate" if size < 0.6 else "strong" if size < 0.8 else "very strong")


def check_settings(settings, blocked=()):
    """Return clean comparison settings, or raise ValueError."""
    if not isinstance(settings, dict):
        raise ValueError("Settings are missing.")
    x, y, step = settings.get("x"), settings.get("y"), settings.get("step")
    for code in (x, y):
        if not isinstance(code, str) or code not in MEASURES or code in blocked:
            raise ValueError("Choose two measurements from the list.")
    if x == y:
        raise ValueError("Choose two different measurements.")
    if step not in (MONTHLY, YEARLY):
        raise ValueError("Choose months or years.")
    return {"x": x, "y": y, "step": step,
            "remove_season": bool(settings.get("remove_season")) and step == MONTHLY}


def compare(conn, settings):
    """Compare two measurements. Returns numbers, points and a plain sentence."""
    x_code, y_code, step = settings["x"], settings["y"], settings["step"]
    (x_name, x_unit, *_), (y_name, y_unit, *_) = MEASURES[x_code], MEASURES[y_code]
    pairs = pd.concat({"x": _series(conn, x_code, step), "y": _series(conn, y_code, step)},
                      axis=1, join="inner").sort_index()
    answer = {
        "settings": settings, "n": len(pairs), "enough": False,
        "x_label": f"{x_name} ({x_unit})", "y_label": f"{y_name} ({y_unit})",
        "title": f"{y_name} compared with {x_name[0].lower() + x_name[1:]}, by {step}",
    }
    if settings["remove_season"] and len(pairs):
        pairs = pairs - pairs.groupby(level="month").transform("mean")
        answer["x_label"] += ", difference from usual"
        answer["y_label"] += ", difference from usual"
        answer["title"] += " (season removed)"
    if len(pairs) < MIN_PAIRS or pairs["x"].nunique() < 3 or pairs["y"].nunique() < 3:
        answer["finding"] = (f"Insufficient data available: only {len(pairs)} shared {step}s, "
                             f"and at least {MIN_PAIRS} are needed.")
        return answer

    x, y = pairs["x"].to_numpy(float), pairs["y"].to_numpy(float)
    pearson = float(np.corrcoef(x, y)[0, 1])
    rank = spearman(x, y)
    slope, intercept = np.polyfit(x, y, 1)
    if settings["remove_season"]:
        intercept = 0.0  # differences from usual average to zero, so the line crosses zero
    p = p_value(pd.Series(x).rank(), pd.Series(y).rank(), rank)
    first, last = pairs.index[0], pairs.index[-1]
    if step == MONTHLY:
        labels = [f"{y_}-{m:02d}" for y_, m in pairs.index]
        years = f"{first[0]}-{last[0]}"
    else:
        labels, years = [str(i) for i in pairs.index], f"{first}-{last}"
    if p < 0.05:
        finding = (f"The link is {strength(rank)} and {'positive' if rank > 0 else 'negative'}: "
                   f"higher {x_name[0].lower() + x_name[1:]} goes with "
                   f"{'higher' if rank > 0 else 'lower'} {y_name[0].lower() + y_name[1:]}.")
    else:
        finding = "No reliable link was found. A pattern this weak could easily be chance."
    if step == MONTHLY and not settings["remove_season"]:
        finding += " Both may simply follow the seasons, so also try it with the season removed."
    finding += " A link is not proof that one causes the other."
    answer.update(
        enough=True, years=years, pearson=pearson, spearman=rank, p=p, slope=float(slope),
        intercept=float(intercept), r_squared=pearson**2, finding=finding,
        points=[[round(float(a), 4), round(float(b), 4), label] for a, b, label in zip(x, y, labels)])
    return answer


def as_result(answer, saved_at, number):
    """Give a saved comparison the same shape as the other research results."""
    base = {"result_id": f"saved-{number}", "result_key": f"saved-{number}", "title": answer["title"],
            "unit": "Spearman correlation", "series": None, "finding": answer["finding"],
            "why": "A comparison you saved.", "created_by": "you, on the dashboard",
            "created_at": saved_at, "source_ids": [], "saved_number": number,
            "formula": "Spearman rank correlation, with a straight-line fit",
            "limitations": "Correlation is not proof of cause. The p-value allows for neighbouring "
                           "months being alike, but it is still an estimate. Discharge comes from one "
                           "gauge with unresolved questions."}
    if not answer["enough"]:
        return {**base, "value": None, "insufficient": answer["finding"], "inputs": answer["title"]}
    return {**base, "value": answer["spearman"],
            "inputs": f"{answer['x_label']} and {answer['y_label']}, {answer['years']}, {answer['n']} "
                      f"points. Pearson {answer['pearson']:.2f}, R² {answer['r_squared']:.2f}, "
                      f"p {'< 0.001' if answer['p'] < 0.001 else format(answer['p'], '.3f')}."}


"""Read river discharge, water level and sediment from the WRA yearbook PDFs.

Each yearbook has one page per station: 31 rows (days) by 12 columns (months).
Under the days, the book prints its own 10-day and monthly figures. We add up
the numbers we read and compare them with those printed figures, so a misread
number cannot slip through unnoticed.

"*" in the book means the value is missing. It stays missing, never 0.

Sediment pages list single measurements. There the book prints a sediment load
that equals discharge x concentration x 0.0864, so every row can be checked.
"""

import calendar
import re

import pdfplumber
import pypdfium2

from analyst_agent.db import DatabaseError

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun",
          "jul", "aug", "sep", "oct", "nov", "dec"]
MISSING = "*"
# How each kind of page is titled, with all spaces removed.
PAGE_TITLES = {
    "discharge": "DAILYMEANDISCHARGE",
    "level": "DAILYMEANLEVEL",
    "sediment": "RECORDOFSUSPENDEDSEDIMENTMEASUREMENT",
}
_NUMBER = re.compile(r"\d+(\.\d+)?")
_SEDIMENT_NUMBER = re.compile(r"\d*\.?\d+")  # the 2002 book prints 0.84 as ".84"
# The four printed check rows: first day and last day that each one covers.
_CHECK_ROWS = [(1, 10), (11, 20), (21, 31), (1, 31)]


def to_number(text):
    """Turn a printed cell into a number, or None if it is marked missing."""
    if text == MISSING:
        return None
    if not _NUMBER.fullmatch(text):
        raise DatabaseError(f"Unreadable value: {text!r}")
    return float(text)


def find_page(pdf_path, kind, station="新市", river="鹽水溪"):
    """Return the page index of a station's table of this kind, or None."""
    document = pypdfium2.PdfDocument(pdf_path)
    try:
        found = []
        for index in range(len(document)):
            text = re.sub(r"\s", "", document[index].get_textpage().get_text_range())
            if PAGE_TITLES[kind] in text and station in text and river in text:
                found.append(index)
    finally:
        document.close()
    if len(found) > 1:
        raise DatabaseError(f"{pdf_path.name}: more than one page matches: {found}")
    return found[0] if found else None


def _middle(word):
    return (word["top"] + word["bottom"]) / 2


def read_table(words, year):
    """Turn the words on a page into {(month, day): text} plus the check rows.

    Each word has a position. The month is the nearest column heading; the day
    is the row label at the same height.
    """
    headings = {}
    for word in words:
        name = word["text"].lower()[:3]
        if name in MONTHS and len(word["text"]) <= 6:
            headings.setdefault(name, word)
    if len(headings) != 12:
        raise DatabaseError(f"{year}: found {len(headings)} month headings, expected 12.")

    centres = [(headings[m]["x0"] + headings[m]["x1"]) / 2 for m in MONTHS]
    table_left = centres[0] - (centres[1] - centres[0]) * 0.6

    def cells_at(height):
        """All cells on one row, as {month: text}."""
        row = {}
        for word in words:
            if word["x0"] > table_left and abs(_middle(word) - height) < 4:
                centre = (word["x0"] + word["x1"]) / 2
                month = min(range(12), key=lambda i: abs(centres[i] - centre)) + 1
                if month in row:
                    raise DatabaseError(f"{year}: two values in one cell (month {month}).")
                row[month] = word["text"]
        return row

    labels = sorted(
        (w for w in words if w["x1"] < table_left and w["top"] > headings["jan"]["top"] + 3
         and re.fullmatch(r"\d{1,2}", w["text"])), key=_middle)[:31]
    if [int(w["text"]) for w in labels] != list(range(1, 32)):
        raise DatabaseError(f"{year}: the day labels 1 to 31 were not all found.")

    days = {}
    for label in labels:
        for month, text in cells_at(_middle(label)).items():
            days[month, int(label["text"])] = text
    expected = {(m, d) for m in range(1, 13)
                for d in range(1, calendar.monthrange(year, m)[1] + 1)}
    if set(days) != expected:
        raise DatabaseError(f"{year}: cells do not match the calendar: "
                            f"{sorted(set(days) ^ expected)[:5]}")

    checks, previous = [], labels[-1]["bottom"]
    for height in sorted({_middle(w) for w in words if w["top"] > previous}):
        if checks and height - previous < 4:
            continue
        try:
            row = cells_at(height)
            numbers = {m: to_number(t) for m, t in row.items()}
        except DatabaseError:
            continue  # a text row, not a row of figures
        if len(row) == 12:
            checks.append(numbers)
            previous = height
        if len(checks) == 4:
            break
    return days, checks


def check_table(days, checks, year):
    """Compare our numbers with the book's printed figures. Returns how many matched.

    The 10-day rows hold totals in older books and averages in newer ones, and
    together they cover every day. The monthly row is sometimes built from the
    three 10-day averages (added up in 2004-2007, averaged from 2012), which is
    not the true mean of the days. We accept these known forms only, and we
    always calculate our own monthly means from the daily values.
    """
    if len(checks) != 4:
        raise DatabaseError(f"{year}: found {len(checks)} printed check rows, expected 4.")
    matched = 0
    for (first, last), printed in zip(_CHECK_ROWS, checks):
        for month in range(1, 13):
            values = [to_number(t) for (m, d), t in days.items()
                      if m == month and first <= d <= last]
            if printed[month] is None or None in values:
                # The book prints "*" when any day is missing, and only then.
                if (printed[month] is None) != (None in values):
                    raise DatabaseError(f"{year}-{month:02d}: missing days do not "
                                        "match the book's '*' mark.")
                continue
            total = sum(values)
            accepted = [total, total / len(values)]
            if (first, last) == (1, 31):
                parts = [values[:10], values[10:20], values[20:]]
                averages = sum(sum(p) / len(p) for p in parts)
                accepted += [averages, averages / 3]
            # 0.0151 allows for the book rounding each 10-day figure first.
            if min(abs(form - printed[month]) for form in accepted) > 0.0151:
                raise DatabaseError(
                    f"{year}-{month:02d}, days {first}-{last}: we read a total of "
                    f"{total:.2f}, but the book prints {printed[month]}.")
            matched += 1
    return matched


def extract_daily_table(pdf_path, year, kind="discharge"):
    """Read and check one daily table ("discharge" or "level") from one yearbook.

    Returns (rows, figures_matched); rows are (month, day, value, printed text).
    Returns (None, 0) if the book has no such page for the station.
    """
    index = find_page(pdf_path, kind)
    if index is None:
        return None, 0
    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[index]
        title = re.sub(r"\s", "", page.extract_text())
        if f"{PAGE_TITLES[kind]}IN{year}" not in title.upper():
            raise DatabaseError(f"{pdf_path.name}: the page is not for {year}.")
        days, checks = read_table(page.extract_words(), year)
    matched = check_table(days, checks, year)
    return [(m, d, to_number(text), text) for (m, d), text in sorted(days.items())], matched


def parse_sediment(text, year):
    """Find the measurements on a sediment page.

    Returns rows of (month, day, discharge m3/s, concentration ppm, load t/day, load_ok).
    load_ok is False when the printed load does not fit the other two numbers.
    """
    rows = []
    for line in text.splitlines():
        parts = line.split()
        # A line holds one or two measurements of six numbers each.
        if len(parts) not in (6, 12) or not all(_SEDIMENT_NUMBER.fullmatch(p) for p in parts):
            continue
        for start in range(0, len(parts), 6):
            number, month, day = (int(p) for p in parts[start:start + 3])
            flow, ppm, load = (float(p) for p in parts[start + 3:start + 6])
            if not (1 <= month <= 12 and 1 <= day <= calendar.monthrange(year, month)[1]):
                raise DatabaseError(f"{year}: impossible sediment date {month}/{day}.")
            expected = flow * ppm * 0.0864
            # Both printed inputs are rounded (to 0.01 and to 1), so allow for that.
            allowed = 0.01 + (0.006 * ppm + 0.5 * flow) * 0.0864
            rows.append((number, month, day, flow, ppm, load, abs(expected - load) <= allowed))
    rows.sort()
    if [r[0] for r in rows] != list(range(1, len(rows) + 1)):
        raise DatabaseError(f"{year}: the sediment rows are not numbered 1 to {len(rows)}.")
    return [r[1:] for r in rows]


def extract_sediment(pdf_path, year):
    """Read the sediment measurements from one yearbook, or None if there are none."""
    index = find_page(pdf_path, "sediment")
    if index is None:
        return None
    with pdfplumber.open(pdf_path) as pdf:
        return parse_sediment(pdf.pages[index].extract_text(), year)

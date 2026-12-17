"""Build a printable report of everything on the dashboard (print it to PDF)."""

from datetime import date
from html import escape


def _table(headings, rows):
    head = "".join(f"<th>{escape(str(h))}</th>" for h in headings)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _number(value):
    digits = 2 if abs(value) < 1 else 1 if abs(value) < 1000 else 0
    return f"{value:,.{digits}f}"


def _result(result):
    title = f"<h3>{escape(result['title'])}</h3>"
    if result.get("insufficient"):
        return (f"<article>{title}<p class='wait'><strong>Insufficient data available.</strong> "
                f"{escape(result['insufficient'])}</p></article>")
    unit = escape(result["unit"] or "")
    if result["series"]:
        pairs = list(zip(result["series"]["labels"], result["series"]["values"]))
        # Show long lists in blocks of twelve so they fit on the page.
        main = "".join(
            _table([label for label, _ in pairs[i:i + 12]], [[_number(v) for _, v in pairs[i:i + 12]]])
            for i in range(0, len(pairs), 12)) + f"<p class='small'>Unit: {unit}</p>"
    else:
        main = f"<p class='value'>{_number(result['value'])} {unit}</p>"
    finding = f"<p>{escape(result['finding'])}</p>" if result["finding"] else ""
    sources = ", ".join(map(str, result["source_ids"])) or "see the results it compares"
    return (f"<article>{title}{main}{finding}<p class='small'><strong>Formula:</strong> "
            f"{escape(result['formula'])}<br><strong>Data used:</strong> {escape(result['inputs'])}<br>"
            f"<strong>Limitations:</strong> {escape(result['limitations'])}<br>"
            f"<strong>Sources:</strong> {escape(sources)}</p></article>")


def build_report(data):
    """Turn the dashboard data into one self-contained web page."""
    results = data["results"]
    ready = [r for r in results if not r.get("insufficient")]
    waiting = [r for r in results if r.get("insufficient")]
    cleaning = data["cleaning"]
    notes = "".join(f"<li><strong>{escape(n['kind'])}</strong> ({escape(n['created_at'][:10])}): "
                    f"{escape(n['text'])}</li>" for n in reversed(data["notes"]))
    parts = [
        "<h1>Yanshui River Basin: research report</h1>",
        f"<p class='small'>Made from the research database on {date.today().isoformat()}. "
        "Links between measurements are not proof of cause.</p>",
        "<h2>Results</h2>", *map(_result, ready),
        "<h2>Insufficient data available</h2>" if waiting else "", *map(_result, waiting),
        f"<h2>Research notes</h2><ul>{notes}</ul>" if notes else "",
        "<h2>Data cleaning</h2>",
        _table(["Dataset", "Raw files", "Rows in raw files", "Rows for the basin", "Usable", "Missing",
                "Flagged"],
               [[f"{v:,}" if isinstance(v, int) else v for v in row.values()] for row in cleaning["summary"]]),
        _table(["Dataset", "What was found", "Count", "What was done", "Why"],
               [row.values() for row in cleaning["log"]]),
        "<h2>Data sources</h2>",
        _table(["No.", "Dataset", "Provider", "Downloaded", "Licence", "File"],
               [[s["source_id"], s["dataset_name"] or "", s["provider"], s["accessed_date"] or "",
                 s["license"] or "", s["file_name"]] for s in data["sources"]]),
    ]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>Yanshui River research report</title>
<style>
  body {{ font-family: -apple-system, "PingFang TC", sans-serif; color: #0f172a; max-width: 900px; margin: 24px auto; padding: 0 16px; line-height: 1.45; }}
  h2 {{ margin-top: 28px; border-bottom: 2px solid #0d9488; padding-bottom: 4px; }}
  article {{ break-inside: avoid; border: 1px solid #cbd5e1; border-radius: 8px; padding: 10px 14px; margin: 10px 0; }}
  h3 {{ margin: 0 0 4px; }} .value {{ font-size: 1.5em; font-weight: 700; margin: 4px 0; }}
  .small {{ font-size: 0.8em; color: #475569; }} .wait {{ background: #fef3c7; padding: 8px; border-radius: 6px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.75em; margin: 8px 0; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 3px 6px; text-align: left; overflow-wrap: anywhere; }} th {{ background: #f1f5f9; }}
  button {{ padding: 8px 16px; font-size: 1em; }} @media print {{ button {{ display: none; }} body {{ margin: 0; }} }}
</style></head><body>
<button onclick="window.print()">Print or save as PDF</button>
{"".join(parts)}
</body></html>"""

"""Download the original files from the official sources (about 520 MB).

You only need this to repeat the cleaning from the start. Every file is checked
against the fingerprint (SHA-256) of the copy used in this study, and a file
you already have is never overwritten.

    PYTHONPATH=src python -m analyst_agent.download_raw
"""

import hashlib
import sys
import urllib.error
import urllib.request

from analyst_agent.db import DatabaseError
from analyst_agent.research_db import load_config, read_csv_dicts


def files_to_get(config):
    """(path, address, fingerprint) of every raw file in the study."""
    inventory = {r["file_path"]: r["sha256"] for r in read_csv_dicts(config["inventory"])}
    log = {r["file_path"]: r["source_url"] for r in read_csv_dicts(config["download_log"]) if r["result"] == "OK"}
    root = config["root"].resolve()
    for name, sha256 in inventory.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root / "raw") or not log[name].startswith(("https://", "http://")):
            raise DatabaseError(f"Unexpected entry in the download list: {name}")
        yield path, log[name], sha256


def download(address):
    request = urllib.request.Request(address, headers={"User-Agent": "Mozilla/5.0 (research data download)"})
    with urllib.request.urlopen(request, timeout=300) as reply:
        return reply.read()


def download_all(config=None, get=download):
    """Returns (number saved, number already there, [problems])."""
    saved, present, problems = 0, 0, []
    for path, address, sha256 in files_to_get(config or load_config()):
        if path.exists():
            present += 1
            continue
        try:
            data = get(address)
        except (urllib.error.URLError, OSError) as error:
            problems.append(f"{path.name}: could not download ({error}). Address: {address}")
            continue
        if hashlib.sha256(data).hexdigest() != sha256:
            problems.append(f"{path.name}: the source has changed since this study, so it was not saved. "
                            f"Address: {address}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        saved += 1
        print(f"saved {path.name}")
    return saved, present, problems


def main():
    try:
        saved, present, problems = download_all()
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    print(f"{saved} files saved, {present} already there, {len(problems)} problems.")
    for problem in problems:
        print("-", problem)


if __name__ == "__main__":
    main()

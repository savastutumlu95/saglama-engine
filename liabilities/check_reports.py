"""Are the sources still the ones we read?

    .venv/bin/python liabilities/check_reports.py              all companies, about a minute
    .venv/bin/python liabilities/check_reports.py BIMAS THYAO  only these

Fetches every report that stands on a company's own site, once, and compares its SHA-256 with the one in
reports.csv. Reports that stand on KAP are not fetched: open their links there. Nothing is stored. Run it by hand,
these are the companies' own servers. It needs ``curl``, because a few hosts send an incomplete certificate chain that
Python does not complete.
"""

from __future__ import annotations

import csv
import hashlib
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from saglama_engine.live import AGENT, unwrap

SAME, OTHER, UNREACHED = "the document that was read", "another file", "not reached from here"


def fetch(link: str) -> bytes:
    """The bytes at this address, empty when there is no answer.

    Some hosts send a web page to a client that names no language.
    """
    command = ["curl", "--silent", "--location", "--fail", "--max-time", "60", "--user-agent", AGENT,
               "--header", "Accept: */*", "--header", "Accept-Language: tr,en;q=0.8", link]
    return subprocess.run(command, capture_output=True, check=False).stdout


def compare(report: dict[str, str], get: Callable[[str], bytes] = fetch) -> str:
    for _ in range(2):                                   # a second try, before a slow server is called unreachable
        document = unwrap(get(report["link"]))
        if document.startswith(b"%PDF"):
            return SAME if hashlib.sha256(document).hexdigest() == report["sha256"] else OTHER
    return UNREACHED


def main(wanted: list[str], get: Callable[[str], bytes] = fetch) -> int:
    with (Path(__file__).parent / "reports.csv").open(encoding="utf-8") as table:
        reports = [r for r in csv.DictReader(table) if not wanted or r["company"] in wanted]
    own = [r for r in reports if r["stands_on"] != "KAP disclosure"]
    with ThreadPoolExecutor(8) as pool:
        answers = list(zip(own, pool.map(lambda r: compare(r, get), own), strict=True))
    for report, answer in answers:
        if answer != SAME:
            print(f"{report['company']:<7}{answer}: {report['link']}")
    same = sum(answer == SAME for _, answer in answers)
    print(f"{same} of {len(own)} reports on the companies' own sites are still the documents that were read.")
    if len(reports) > len(own):
        print(f"{len(reports) - len(own)} stand on KAP and were not fetched.")
    return 1 if any(answer == OTHER for _, answer in answers) else 0


if __name__ == "__main__":
    raise SystemExit(main([x.upper() for x in sys.argv[1:]]))

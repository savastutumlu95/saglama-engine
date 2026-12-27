"""liabilities/check_reports.py, without the network: the companies' answers are invented."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "liabilities" / "check_reports.py"
spec = importlib.util.spec_from_file_location("check_reports", SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
PDF = b"%PDF-1.7 invented"
REPORT = {"company": "X", "link": "https://example.com/x.pdf", "sha256": hashlib.sha256(PDF).hexdigest()}


def test_the_three_answers():
    wrapped = check.unwrap.__globals__["_JAVA_BYTES"] + len(PDF).to_bytes(4, "big") + PDF
    assert check.compare(REPORT, lambda link: PDF) == check.SAME == check.compare(REPORT, lambda link: wrapped)
    assert check.compare(REPORT, lambda link: PDF + b" ") == check.OTHER
    assert check.compare(REPORT, lambda link: b"") == check.UNREACHED == check.compare(REPORT, lambda link: b"<html>")


def test_a_slow_server_gets_a_second_try():
    answers = iter([b"", PDF])
    assert check.compare(REPORT, lambda link: next(answers)) == check.SAME


def test_no_report_on_kap_is_fetched_and_only_another_file_is_an_error(capsys):
    asked = []
    assert check.main([], lambda link: asked.append(link) or b"") == 0           # no answer is no accusation
    with (SCRIPT.parent / "reports.csv").open(encoding="utf-8") as table:
        own = {r["link"] for r in csv.DictReader(table) if r["stands_on"] != "KAP disclosure"}
    assert set(asked) == own and not any("kap.org.tr" in link for link in asked)
    assert f"0 of {len(own)} reports" in capsys.readouterr().out
    assert check.main(["AAGYO"], lambda link: PDF) == 1
    assert "another file" in capsys.readouterr().out

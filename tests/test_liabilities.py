"""liabilities/lines.csv: every section gives its printed total, and every line is placed by its printed name."""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from saglama_engine import companies, measure
from saglama_engine.ir import bolumler

FOLDER = Path(__file__).parents[1] / "liabilities"
ROWS = list(csv.DictReader((FOLDER / "lines.csv").open(encoding="utf-8")))
REPORTS = {r["company"]: r for r in csv.DictReader((FOLDER / "reports.csv").open(encoding="utf-8"))}
SECTIONS = defaultdict(list)
for row in ROWS:
    SECTIONS[row["company"], row["period_end"], row["section"]].append(row)
KINDS = {
    "ticari borçlar": "trade payables", "çalışanlara borçlar": "payables to employees",
    "ertelenmiş gelirler": "deferred income", "sözleşme yükümlülükleri": "contract liabilities",
    "karşılıklar": "provisions", "vergi": "taxes", "devlet teşvikleri": "government grants",
    "diğer yükümlülükler": "other liabilities",
    "satış amaçlı varlıklara ilişkin yükümlülükler": "liabilities of assets held for sale",
    "özkaynak yöntemiyle değerlenen yatırımlardan yükümlülükler": "liabilities from associates",
    "garanti ve teknik karşılıklar": "guarantees and insurance reserves",
}
# what is unusual in two companies' tables (liabilities/README.md)
SLIPS = {("SELVA", "line left out by the company"), ("KIMMR", "no amount printed: sum of the lines below")}


def test_every_company_has_one_statement_and_the_place_of_its_report():
    assert {(r["company"], r["period_end"]) for r in ROWS} == {(c, r["period_end"]) for c, r in REPORTS.items()}
    assert len({r["company"] for r in ROWS}) == len(REPORTS)               # one period each, no history
    for r in REPORTS.values():
        filed = f"https://www.kap.org.tr/tr/Bildirim/{r['kap_disclosure']}"
        assert re.fullmatch(r"[0-9a-f]{64}", r["sha256"]) and " " not in r["link"], r
        if r["stands_on"] == "KAP disclosure":
            assert re.fullmatch(r"\d{6,8}", r["kap_disclosure"]) and r["link"] == filed, r
        else:
            assert r["stands_on"] == "company's own site" and not r["kap_disclosure"], r
            assert re.match(r"https?://", r["link"]) and "kap.org.tr" not in r["link"], r


def test_every_section_gives_its_printed_total():
    for key, rows in SECTIONS.items():
        *lines, total = rows
        assert total["row"] == "total" and [int(r["line"]) for r in rows] == list(range(1, len(rows) + 1)), key
        difference = sum(int(r["amount"]) for r in lines if r["row"] == "line") - int(total["amount"])
        assert abs(difference) <= bolumler.BIRIM_FARKI, (key, difference)      # one unit of the report's own rounding


def test_every_breakdown_gives_the_line_above_it():
    for key, rows in SECTIONS.items():
        parts = defaultdict(list)
        for r in rows:
            if r["row"] == "breakdown":
                parts[r["part_of"]].append(int(r["amount"]))
        for line, amounts in parts.items():
            above = next(int(r["amount"]) for r in rows if r["line"] == line)
            assert bolumler.cozumle(amounts, above) is not None, (key, line)


def test_a_heading_without_an_amount_is_the_exact_sum_of_the_lines_below():
    headings = [r for r in ROWS if r["remark"] == "no amount printed: sum of the lines below"]
    assert len(headings) == 9
    for h in headings:
        below = [int(r["amount"]) for r in SECTIONS[h["company"], h["period_end"], h["section"]] if r["part_of"] == h["line"]]
        assert below and sum(below) == int(h["amount"]), h


def test_every_line_is_placed_by_its_printed_name():
    for r in ROWS:
        if r["row"] != "line" or r["placed"] == "undecided":
            continue
        name = r["remark"].removeprefix("placed by its last words: ") if r["remark"].startswith("placed by") else r["printed_label"]
        line = {"ad": name, "baslik": r["under"]}
        family = None if bolumler.borc_adi(line) else bolumler.borc_disi(line)
        if r["placed"] == "debt":
            assert bolumler.borc_adi(line), r
        else:
            assert family is not None and KINDS[family] == r["kind"], r


def test_the_only_exceptions_are_the_named_ones():
    assert {(r["company"], r["remark"]) for r in ROWS if r["remark"] and not r["remark"].startswith("placed by")} == SLIPS
    assert [(r["company"], r["printed_label"]) for r in ROWS if r["placed"] == "undecided"] == [("TTRAK", "Kısa vadeli yükümlülükler")]


def test_none_of_the_eight_names_is_printed_anywhere():
    """the names of tests/test_the_3_38_percent.py: the gap was real, and no published figure fell into it"""
    eight = {"kullanilan krediler", "faizli borclar", "mali borclar", "iliskili taraflara finansal borclar",
             "finansal kuruluslara borclar", "bankalara borclar", "repo borclari", "eurobond ihraci"}
    assert not eight & {bolumler.norm(r["printed_label"]) for r in ROWS}


def test_the_count_the_readme_states():
    placed = Counter(r["placed"] for r in ROWS if r["row"] != "total")
    text = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert f"**{sum(placed.values()):,} lines of {len({r['company'] for r in ROWS})} companies**" in text
    assert f"{placed['debt']:,} hold or may hold debt, {placed['other']:,} are something else, {placed['undecided']} is undecided" in text


@pytest.mark.parametrize("folder", companies(), ids=lambda p: p.name)
def test_the_debt_of_a_measured_company_is_the_debt_of_this_list(folder):
    m = measure(folder)
    listed = sum(int(r["amount"]) for key, rows in SECTIONS.items() if key[:2] == (m.ticker, m.period_end)
                 for r in rows if r["row"] == "line" and r["placed"] == "debt")
    assert listed == m.result.screens["borc"].components["I_toplam"]

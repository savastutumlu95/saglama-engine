"""The mistake of July to September 2026 and its brother of October, kept from coming back.

docs/the-3.38-percent.md tells the story. The first test carries the name of the one written in the
private reader at 03:06 on 5 September 2026, where it runs on whole pages.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from saglama_engine import measure
from saglama_engine.api import data_dir
from saglama_engine.debt_lines import PrintedLine, UnknownDebtLine, debt_total, place

PAGE = json.loads((data_dir("companies") / "rnpol-2025-09-30-page-4.json").read_text(encoding="utf-8"))


def printed_lines(section):
    return [PrintedLine(x["label"], section["section"], Decimal(x["amount"])) for x in section["lines"]]


def percent(amount, whole):
    return round(Decimal(amount) / Decimal(whole) * 100, 2)


@pytest.mark.parametrize("label", [
    "Faktoring borçları", "Finansman bonoları", "Leasing borçları", "Alınan krediler", "Krediler",
    "Diğer Borçlar 7 b", "İhraç edilen bonolar ve diğerleri",
])
@pytest.mark.parametrize("section", ["short-term", "long-term"])
def test_unmapped_financial_liability_cannot_disappear_into_zero(label, section):
    with pytest.raises(UnknownDebtLine, match="absence is not zero"):
        place(PrintedLine(label, section, Decimal(10_000)))


# Names a company could use for a loan that are not on the list yet (found by an AI reading of
# this repository on 24 December 2026). The next version refuses every liability line it does not know,
# and these tests then fail as "unexpectedly passing" until the mark is taken off.
@pytest.mark.xfail(strict=True, reason="not on the list of debt wordings yet")
@pytest.mark.parametrize("label", [
    "Kullanılan Krediler", "Faizli Borçlar", "Mali Borçlar", "İlişkili Taraflara Finansal Borçlar",
    "Finansal Kuruluşlara Borçlar", "Bankalara Borçlar", "Repo Borçları", "Eurobond İhracı",
])
@pytest.mark.parametrize("section", ["short-term", "long-term"])
def test_a_wording_outside_the_list_is_refused_too(label, section):
    with pytest.raises(UnknownDebtLine):
        place(PrintedLine(label, section, Decimal(10_000)))


def test_a_printed_nil_is_evidence_and_not_absence():
    assert place(PrintedLine("Faktoring borçları", "short-term", Decimal(0))).kind == "other"


@pytest.mark.parametrize("label", ["Ticari Borçlar", "Ertelenmiş Gelirler", "Kısa Vadeli Karşılıklar"])
def test_a_line_that_is_no_financial_debt_passes(label):
    assert place(PrintedLine(label, "short-term", Decimal(10_000))).kind == "other"


def test_rnpol_the_printed_lines_explain_the_printed_totals():
    for section in PAGE["sections"]:
        assert sum(x.amount for x in printed_lines(section)) == section["printed_total"]


def test_rnpol_3_38_was_the_dictionary_alone_and_34_24_is_the_page():
    placed = [place(line) for section in PAGE["sections"] for line in printed_lines(section)]
    assets = PAGE["total_assets"]["value"]
    assert debt_total(placed, dictionary_only=True) == 81_404_923
    assert percent(debt_total(placed, dictionary_only=True), assets) == Decimal("3.38")
    assert debt_total(placed) == 825_282_150
    assert percent(debt_total(placed), assets) == Decimal("34.24")


def test_eksun_7_18_without_the_bank_loans_and_41_85_with_them():
    folder = Path(__file__).parent / "data" / "EKSUN-2026-06-30"        # the statement of that day; companies/ holds the newest
    lines = json.loads((folder / "statement.json").read_text(encoding="utf-8"))["line_items"]
    found_in_october = [v["value"] for v in lines.values() if "borrowing_component" in v]
    assert sum(found_in_october) == 2_177_902_862
    m = measure(folder)
    debt = m.ratios["debt"]
    assert debt.upper == Decimal("41.85")
    assert m.verdict == "depends on the company's declaration"
    leases = m.result.screens["borc"].components["J_bilanco_kiralama"]     # deducted since the same day
    assert percent(debt.numerator + leases - sum(found_in_october), debt.denominator) == Decimal("7.18")

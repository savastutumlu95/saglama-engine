"""The 16 companies give the figures the site printed, and the comparison notices when they do not."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal

import pytest

from saglama_engine import companies, measure, published
from saglama_engine.engine import StatementError

FOLDERS = companies()


def folder(ticker):
    return next(p for p in FOLDERS if p.name == ticker)


@pytest.mark.parametrize("path", FOLDERS, ids=lambda p: p.name)
def test_the_published_ranges_are_computed_again(path):
    m, record = measure(path), published(path)
    assert m.period_end == record["period_end"]
    assert m.document["url"] == record["document_url"]
    assert {n: (str(r.lower), str(r.upper)) for n, r in m.ratios.items()} == {
        n: (v["lower"], v["upper"]) for n, v in record["ratios"].items()}


@pytest.mark.parametrize("path", FOLDERS, ids=lambda p: p.name)
def test_every_document_is_on_the_companys_own_site(path):
    assert measure(path).result.kaynak_turu == "ir"


def test_every_kind_of_answer_is_among_them():
    assert {measure(p).verdict for p in FOLDERS} == {
        "within the limits", "near a limit", "depends on the company's declaration", "above a limit"}


def changed(tmp_path, ticker, change):
    copy = tmp_path / ticker
    shutil.copytree(folder(ticker), copy)
    data = json.loads((copy / "statement.json").read_text(encoding="utf-8"))
    change(data["line_items"])
    (copy / "statement.json").write_text(json.dumps(data), encoding="utf-8")
    return copy


def test_one_changed_amount_changes_the_ratio(tmp_path):
    def more_debt(lines):
        lines["diger_borclar_kv"]["value"] += 1_000_000
    assert measure(changed(tmp_path, "BIMAS", more_debt)).ratios["debt"].upper == Decimal("1.79")


def test_a_note_that_is_one_lira_off_is_not_used(tmp_path):
    copy = tmp_path / "BIMAS"
    shutil.copytree(folder("BIMAS"), copy)
    notes = json.loads((copy / "notes.json").read_text(encoding="utf-8"))
    notes["notes"]["nakit_ve_nakit_benzerleri"]["rows"][0]["value"] -= 1
    (copy / "notes.json").write_text(json.dumps(notes), encoding="utf-8")
    assert measure(copy).ratios["assets"].upper > measure(folder("BIMAS")).ratios["assets"].upper


def test_a_proof_that_does_not_add_up_refuses_the_statement(tmp_path):
    def forge(lines):
        line = next(v for v in lines.values() if "borrowing_component" in v)
        line["value"] -= 1
    with pytest.raises(StatementError):
        measure(changed(tmp_path, "EKSUN", forge))

"""The 16 companies give the figures the site printed, and the comparison notices when they do not."""

from __future__ import annotations

import json
import shutil

import pytest

from saglama_engine import companies, measure, published
from saglama_engine.api import BORROWINGS, REASONS
from saglama_engine.cli import RATIOS, _steps
from saglama_engine.engine import StatementError
from saglama_engine.ir.talimat import ALT_DUSUMLER, EK_KURALLAR

FOLDERS = companies()


def folder(ticker):
    return next(p for p in FOLDERS if p.name == ticker)


# measured from the filed copy; the company's own site has the same report, letter for letter
OWN_COPY = {"ALKIM", "BIMAS", "THYAO", "YEOTK"}
FILED_COPY = {"MARBL", "RNPOL"}


@pytest.mark.parametrize("path", FOLDERS, ids=lambda p: p.name)
def test_the_published_ranges_are_computed_again(path):
    m, record = measure(path), published(path)
    assert m.period_end == record["period_end"]
    assert (m.document["url"] == record["document_url"]) == (path.name not in OWN_COPY)
    assert ("document_sha256" in record) == (path.name in OWN_COPY)
    assert {n: (str(r.lower), str(r.upper)) for n, r in m.ratios.items()} == {
        n: (v["lower"], v["upper"]) for n, v in record["ratios"].items()}


@pytest.mark.parametrize("path", FOLDERS, ids=lambda p: p.name)
def test_the_kind_of_source_is_said(path):
    m = measure(path)
    assert m.result.kaynak_turu == ("kap" if path.name in FILED_COPY else "ir")
    assert ("kap_bildirim" in m.document) == (path.name in FILED_COPY)


@pytest.mark.parametrize("path", FOLDERS, ids=lambda p: p.name)
def test_the_rows_add_up_to_both_bounds(path):
    m = measure(path)
    for name, ratio in m.ratios.items():
        assert sum(r.amount for r in ratio.rows if r.category != "uygun") == ratio.numerator
        assert sum(r.amount for r in ratio.rows if r.category == "faiz") == ratio.lower_numerator
        kind = RATIOS[name]
        assert sum(x for _, x in _steps(kind, m.result.screens[kind].components)) == ratio.numerator


def test_every_reason_for_an_open_row_has_an_english_sentence():
    assert set(EK_KURALLAR) | {f"alt_{x}" for x in ALT_DUSUMLER} <= set(REASONS)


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


@pytest.mark.parametrize("path", FOLDERS, ids=lambda p: p.name)
def test_no_borrowing_line_can_get_lost(path, tmp_path):
    lines = json.loads((path / "statement.json").read_text(encoding="utf-8"))["line_items"]
    borrowings = sorted(c for c in lines if c in BORROWINGS and lines[c]["value"])
    for code in borrowings:
        with pytest.raises(StatementError):
            measure(changed(tmp_path / code, path.name, lambda x, code=code: x.pop(code)))


def test_there_are_51_borrowing_lines_to_lose():
    lines = [json.loads((p / "statement.json").read_text(encoding="utf-8"))["line_items"] for p in FOLDERS]
    assert sum(1 for x in lines for c in x if c in BORROWINGS and x[c]["value"]) == 51


def test_what_a_company_declares_moves_only_the_lower_end(tmp_path):
    copy = tmp_path / "YEOTK"
    shutil.copytree(folder("YEOTK"), copy)
    (copy / "declaration.json").unlink()
    with_form, without = measure(folder("YEOTK")).ratios["debt"], measure(copy).ratios["debt"]
    assert (str(with_form.lower), str(without.lower)) == ("14.78", "19.04")
    assert with_form.upper == without.upper


def test_one_changed_amount_is_refused(tmp_path):
    def more_debt(lines):
        lines["diger_borclar_kv"]["value"] += 1_000_000
    with pytest.raises(StatementError, match="section check"):
        measure(changed(tmp_path, "BIMAS", more_debt))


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

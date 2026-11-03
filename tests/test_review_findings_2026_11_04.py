"""Red team, 4.11.2026: the engine classes U01 and U17.

* U01, face derivatives into the lower bound. AMB-18 builds the lower bound
  «tablodan ve toplamı kalemle birebir tutan dipnotlardan»: a balance-sheet
  caption whose own name the lexicon proves impure needs no note. «Türev
  Araçlar» is decided by the lexicon rule «turev» (Rehber 5.1 on the asset
  screen, the lexicon's 4.1 basis on the debt screen). Before, the caption was
  counted in the upper bound only (28 published records; proposals
  review list of 4.11.2026). A usable note of the same caption decides
  instead, so nothing is counted twice.
* U17, the engine-only rate rule («faiz_orani»: a loan row with an interest-rate
  cell is faiz). It is not written in rulesets/ (AMB-18: a bare «banka
  kredileri» row stays undecided) and waits for the owner's decision. One switch
  keeps both behaviours: SAGLAMA_FAIZ_ORANI=acik (default, as published since
  16.09.2026) or kapali (rulesets as written). It also governs the bank-loan half
  of a hand-transcribed borrowing breakdown (OTKAR 2024/6A).

Synthetic records are [VARSAYIM] transports, never issuer facts. The primary
tests pin the archived documents by name and sha256, read the printed lines on
the cited page, parse the document and its notes with the pipeline, and assert
the interval the red team derived from the page .
"""

from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import pytest
from saglama_engine.engine import compute_olcum, load_all
from saglama_engine.engine.dipnot import (
    RATE_RULE_ENV,
    build_evidence,
    load_lexicon,
    parse_notes,
    rate_rule_enabled,
)
from saglama_engine.engine.errors import RulesetError
from saglama_engine.engine.statements import load_statement, parse_statement

PIPELINE = Path(__file__).resolve().parents[1]
EXEMPLAR = PIPELINE / "tests" / "data" / "OTKAR_2024-06-30.json"


# --------------------------------------------------------------------------- #
# synthetic                                                                    #
# --------------------------------------------------------------------------- #
def _statement(**captions):
    base = {
        "hasilat": 1000, "esas_faaliyet_diger_gelirler": 0, "finansman_gelirleri": 0,
        "yatirim_faaliyet_gelirleri": 0, "finans_sektoru_hasilati": 0, "ozkaynak_yontemi_kar_zarar": 0,
        "nakit_ve_nakit_benzerleri": 100, "finansal_yatirimlar": 0, "turev_araclar_varlik": 0,
        "finans_sektoru_alacaklar": 0, "ozkaynak_yontemi_yatirimlar": 0, "istirak_yatirimlari": 0,
        "toplam_varliklar": 1000, "kisa_vadeli_borclanmalar": 200, "uv_borclanmalarin_kv_kisimlari": 0,
        "uzun_vadeli_borclanmalar": 0, "turev_araclar_yukumluluk": 0, "finans_sektoru_borclar": 0,
        "diger_borclar": 0,
    }
    base.update(captions)
    return parse_statement({
        "ticker": "SENTE", "name": "[VARSAYIM] sentetik", "period_end": "2026-06-30", "unit": "TL",
        "captions": base, "adjustments": {},
        "sources": [{"label": "[VARSAYIM]", "sha256": "0" * 64, "date": "2026-06-30"}],
    })


def test_face_derivatives_enter_the_lower_bound_of_both_balance_screens():
    olcum = compute_olcum(_statement(turev_araclar_varlik=50, turev_araclar_yukumluluk=30),
                          load_all()["tkbb_current"])
    varlik, borc = olcum.screens["varlik"], olcum.screens["borc"]
    # upper bounds unchanged: the captions were inside 5F and 6I already
    assert (varlik.numerator, varlik.lower_numerator) == (Decimal(150), Decimal(50))
    assert (borc.numerator, borc.lower_numerator) == (Decimal(230), Decimal(30))
    assert (varlik.lower_pct, varlik.value_pct) == (Decimal("5.00"), Decimal("15.00"))
    assert (borc.lower_pct, borc.value_pct) == (Decimal("3.00"), Decimal("23.00"))
    assert "Bilançodaki «Türev Araçlar» satırı (50 TL) adıyla ispatlı mahzurludur (Rehber 5.1); " \
           "alt sınıra eklendi." in varlik.numerator_note
    assert "Bilançodaki «Türev Araçlar» satırı (30 TL) adıyla ispatlı mahzurludur (Rehber 4.1); " \
           "alt sınıra eklendi." in borc.numerator_note
    # the lower bound is no longer 0, so the «alt sınır yüzde 0» sentence is gone
    assert "alt sınır yüzde 0" not in varlik.numerator_note + borc.numerator_note
    assert varlik.components["alt_sinir_bilanco_adi"] == Decimal(50)


def test_no_face_derivative_leaves_the_lower_bound_as_it_was():
    olcum = compute_olcum(_statement(), load_all()["tkbb_current"])
    assert olcum.screens["varlik"].lower_numerator == 0
    assert "Dipnot kanıtı yok; ispatlı mahzurlu tutar 0 alındı, alt sınır yüzde 0." \
        in olcum.screens["varlik"].numerator_note


def test_a_usable_note_of_the_derivative_caption_decides_and_nothing_counts_twice():
    stmt = _statement(turev_araclar_varlik=50)
    doc = parse_notes({
        "ticker": "SENTE", "period_end": "2026-06-30", "source": {"sha256": "0" * 64},
        "notes": {"turev_araclar_varlik_donen": {
            "dipnot_ref": "9", "pages": [20], "statement_value": 50, "reconciles": True,
            "rows": [{"label": "Vadeli döviz sözleşmeleri", "value": 40},
                     {"label": "Diğer", "value": 10}]}},
    })
    evidence = build_evidence(stmt, doc, load_lexicon())
    varlik = compute_olcum(stmt, load_all()["tkbb_current"], dipnot=evidence).screens["varlik"]
    # the note's faiz row (40) decides; the face caption (50) is not added again
    assert varlik.lower_numerator == Decimal(40)
    assert "Bilançodaki «Türev Araçlar»" not in varlik.numerator_note


def _rate_note_doc():
    return parse_notes({
        "ticker": "SENTE", "period_end": "2026-06-30", "source": {"sha256": "0" * 64},
        "notes": {"kv_borclanmalar": {
            "dipnot_ref": "6", "pages": [16], "statement_value": 200, "reconciles": True,
            "rows": [{"label": "Banka kredileri", "value": 200, "rate": "47,54%"}]}},
    })


def test_rate_rule_switch_default_is_the_published_behaviour(monkeypatch):
    monkeypatch.delenv(RATE_RULE_ENV, raising=False)
    assert rate_rule_enabled() is True
    stmt = _statement()
    evidence = build_evidence(stmt, _rate_note_doc(), load_lexicon())
    row = evidence.for_screen("borc").captions["kisa_vadeli_borclanmalar"].rows[0]
    assert (row.category, row.rule_id) == ("faiz", "faiz_orani")


def test_rate_rule_switched_off_leaves_a_bare_bank_loan_undecided(monkeypatch):
    monkeypatch.setenv(RATE_RULE_ENV, "kapali")
    assert rate_rule_enabled() is False
    stmt = _statement()
    evidence = build_evidence(stmt, _rate_note_doc(), load_lexicon())
    row = evidence.for_screen("borc").captions["kisa_vadeli_borclanmalar"].rows[0]
    assert row.category == "belirsiz" and row.rule_id != "faiz_orani"
    borc = compute_olcum(stmt, load_all()["tkbb_current"], dipnot=evidence).screens["borc"]
    assert borc.lower_numerator == 0


def test_rate_rule_switch_refuses_an_unknown_value(monkeypatch):
    monkeypatch.setenv(RATE_RULE_ENV, "evet")
    with pytest.raises(RulesetError):
        rate_rule_enabled()


def test_otkar_exemplar_both_behaviours_of_the_rate_rule(monkeypatch):
    """OTKAR 30.06.2024 (review list of 4.11.2026, HOLD): Not 6 p19–21 prints the bank loans
    without bank names beside «Yıllık ağırlıklı ortalama etkin faiz oranı»;
    bonds 1.082.261 + 500.000 bin TL; face «Türev araçlar» 9.376 bin TL p5."""
    if not EXEMPLAR.is_file():
        pytest.skip("hand-built exemplar not present in this offline checkout")
    rule = load_all()["tkbb_current"]
    monkeypatch.setenv(RATE_RULE_ENV, "acik")
    acik = compute_olcum(load_statement(EXEMPLAR), rule)
    monkeypatch.setenv(RATE_RULE_ENV, "kapali")
    kapali = compute_olcum(load_statement(EXEMPLAR), rule)
    # acik: Not 6 bank loans + bonds 19.662.611 + derivatives 9.376 = 19.671.987
    # / 37.725.795 = 52,14 % (published 52,12 % before the derivatives entered)
    assert (acik.screens["borc"].lower_pct, acik.screens["borc"].value_pct, acik.status) == (
        Decimal("52.14"), Decimal("52.75"), "degil")
    # kapali: bonds 1.582.261 + derivatives 9.376 = 1.591.637 / 37.725.795 = 4,22 %
    assert kapali.screens["borc"].lower_numerator == Decimal(1591637)
    assert (kapali.screens["borc"].lower_pct, kapali.screens["borc"].value_pct, kapali.status) == (
        Decimal("4.22"), Decimal("52.75"), "beyana_bagli")
    assert "Dipnot borçlanma dökümü: ihraç edilmiş tahviller toplamı 1.582.261 bin TL" \
        in kapali.screens["borc"].numerator_note

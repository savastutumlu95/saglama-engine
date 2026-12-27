"""review wave 3, part 5 (04.11.2026): the separate face line «Diğer Finansal Yükümlülükler».

Method version 3 adds the separate financial-liability lines that are not lease
captions to 6I whole, as a precaution, and deducts the balance-sheet leases
under 6J (AMB-14). Two ways a lease sits inside such a line were missed:

* its own note shows it as a lease row: GMTAS 30.09.2026 p3 «Diğer finansal
  yükümlülükler [5] 17.002.543 / 62.227.613», Not 5 p25 «Kira yükümlülükleri
  (Kısa vade) 17.002.543», «(Uzun vade) 62.227.613»; KONKA p4 «Diğer Finansal
  Yükümlülükler 47 572.955 / 1.052.198», Not 47 p59 «Kullanım hakkı
  yükümlülüğü (kiralama)». The notes reader (0.2.4.9) reads the line's note in
  a last pass of its own, and the engine reads that tying note like any
  caption's note (AMB-14, AMB-18, the readers' template; red team class U14,
  CONFIRMED by second blind readings): rows the lexicon proves uygun go to 6J,
  rows it proves faiz to the lower bound («Faktoring borçları», EKGYO and RALYH
  30.06.2026), the undecided rest stays in 6I; a note that decides nothing is
  not used, so nothing changes for the line;
* the balance sheet prints the lease as a sub-line under it: VBTYZ 30.06.2026
  p5 «Kullanım Hakkı Varlıklarına İlişkin Yükümlülükler 5.694.816» under
  «Diğer Finansal Yükümlülükler 7.314.282». The engine reads it like the lease
  sub-line of a borrowing caption (statements.LEASE_PARENT_CAPTIONS).

GOLDA 30.09.2026 Not 47 p54 and BTCIM 30.06.2026 Not 4 p32 print ONE table for
the KV and UV lines; the reader now links both lines to it, but their rows are
not leases by their own label under lexicon 2026-10.v3 (L1, an owner decision):
nothing moves for them.

Synthetic records are [VARSAYIM] transports, never issuer facts. The primary
tests pin the archived documents by file name + sha256, assert the lines
printed on the cited page (as the notes reader extracts them) and skip when
the git-ignored archive is absent.
"""

from __future__ import annotations
import json
from decimal import Decimal
from hashlib import sha256
import pytest
from saglama_engine.engine import bekletme, compute_olcum, load_all, parse_statement
from saglama_engine.engine.dipnot import load_evidence, load_lexicon
from saglama_engine.engine.screens import EXTENSION_ADDED_NOTE
from saglama_engine.engine.statements import adapt_ir_parser_output

KV, UV = "ek_diger_finansal_yukumlulukler_kv", "ek_diger_finansal_yukumlulukler_uv"


@pytest.fixture(scope="module")
def tkbb():
    return load_all()["tkbb_current"]


# --------------------------------------------------------------------------- #
# synthetic                                                                    #
# --------------------------------------------------------------------------- #
def _ir(tmp_path, *, other=180, sub_rows=(), kv_total=1000):
    """[VARSAYIM] bin TL, assets 10000; KV section = «Kısa vadeli borçlanmalar»
    300 + «Diğer finansal yükümlülükler» ``other`` (+ optional sub-lines under
    it) + trade payables; UV «Uzun vadeli borçlanmalar» 400. 6I = 700 + other."""
    document = tmp_path / "SYNTHETIC_statement.txt"
    document.write_text("[VARSAYIM] synthetic statement, no issuer facts.", encoding="utf-8")
    source = {"file": document.name, "sha256": sha256(document.read_bytes()).hexdigest(),
              "fetched_at": "2026-07-02T10:00:00Z"}
    siblings = [{"row_index": 10, "caption_text": "Kısa vadeli borçlanmalar", "value": 300,
                 "raw_values": ["300", "250"], "dipnot_ref": None, "x0": 40.0, "retained_code": "kv_borclanmalar"},
                {"row_index": 11, "caption_text": "Diğer finansal yükümlülükler", "value": other,
                 "raw_values": ["5", str(other), "1"], "dipnot_ref": "5", "x0": 40.0, "retained_code": KV},
                {"row_index": 30, "caption_text": "Ticari borçlar", "value": kv_total - 300 - other,
                 "raw_values": [str(kv_total - 300 - other), "1"], "dipnot_ref": None, "x0": 40.0,
                 "retained_code": None}]
    line = {"value": other, "page": 3, "caption_text": "Diğer finansal yükümlülükler",
            "raw_values": ["5", str(other), "1"], "dipnot_ref": "5", "section": "kv", "currency": None,
            "liability_component": {
                "schema_version": "1", "component_id": "p3:kv:r11", "category": "diger_finansal_yukumlulukler",
                "treatment": "standalone_addition", "classification_basis": "conservative_gross_unadjusted",
                "source_sha256": source["sha256"], "statement_date": "2026-06-30", "unit": "bin TL",
                "overlap_basis": "same_level_siblings_reconcile_section_total",
                "section_reconciliation": {"anchor_code": "toplam_kv_yukumlulukler", "anchor_value": kv_total,
                                           "sibling_rows": siblings, "sum": kv_total, "difference": 0,
                                           "current_amount_index": 0}}}
    if sub_rows:
        line["covered_financial_liabilities"] = [
            {"page": 3, "row_index": 12 + n, "caption_text": caption, "value": value, "raw_values": raw,
             "section": "kv", "parent_code": KV, "treatment": "included_in_retained_debt_parent"}
            for n, (caption, value, raw) in enumerate(sub_rows)]
    items = {
        "hasilat": {"value": 1000, "page": 4, "section": "gelir_tablosu"},
        "finansman_gelirleri": {"value": 30, "page": 4, "section": "gelir_tablosu"},
        "toplam_varliklar": {"value": 10000, "page": 2},
        "toplam_kaynaklar": {"value": 10000, "page": 3},
        "nakit_ve_nakit_benzerleri": {"value": 300, "page": 2, "section": "donen"},
        "toplam_kv_yukumlulukler": {"value": kv_total, "page": 3, "section": "kv"},
        "toplam_uv_yukumlulukler": {"value": 2000, "page": 3, "section": "uv"},
        "kv_borclanmalar": {"value": 300, "page": 3, "section": "kv", "caption_text": "Kısa vadeli borçlanmalar",
                            "raw_values": ["300", "250"], "dipnot_ref": None, "currency": None},
        "uv_borclanmalar": {"value": 400, "page": 3, "section": "uv"},
        KV: line,
    }
    return {"ticker": "SYNTHETIC", "statement_date": "2026-06-30", "unit": "bin TL", "parser_version": "0.4.21.6",
            "parse_confidence": "full", "source": source, "warnings": [], "line_items": items}


def _note(*rows, value=180):
    """[VARSAYIM] a reconciled note of the separate KV line (Dipnot 5)."""
    return {KV: {"dipnot_ref": "5", "pages": [9], "heading": "5. FİNANSAL BORÇLAR", "statement_value": value,
                 "rows": [{"label": label, "value": v} for label, v in rows], "total_row": None,
                 "reconciles": True, "warnings": []}}


def _borc(tmp_path, tkbb, statement, notes=None):
    stmt = parse_statement(statement)
    evidence = None
    if notes is not None:
        folder = tmp_path / "notes"
        folder.mkdir(exist_ok=True)
        doc = {"ticker": "SYNTHETIC", "period_end": "2026-06-30", "source": {"sha256": stmt.sources[0]["sha256"]},
               "notes": notes}
        (folder / "SYNTHETIC.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        evidence = load_evidence(stmt, folder, load_lexicon())
    return compute_olcum(stmt, tkbb, dipnot=evidence).screens["borc"]


def test_separate_line_note_is_read_like_any_tying_note(tmp_path, tkbb):
    plain = _borc(tmp_path, tkbb, _ir(tmp_path))
    assert (plain.numerator, plain.lower_numerator) == (Decimal(880), Decimal(0))
    borc = _borc(tmp_path, tkbb, _ir(tmp_path), _note(("Kira yükümlülükleri (Kısa vade)", 100),
                                                     ("Faktoring borçları", 50), ("Kredi kartı borçları", 30)))
    # the lease row goes to 6J (AMB-14), the faktoring row (faiz by the lexicon)
    # to the lower bound (AMB-18), the credit cards stay in 6I undecided
    assert (borc.numerator, borc.lower_numerator) == (Decimal(780), Decimal(50))
    assert borc.components["J_dipnot"] == borc.components["J_ayri_satir"] == Decimal(100)
    assert borc.components["alt_sinir_ayri_satir"] == Decimal(50)
    rows = borc.dipnot["captions"]["ek_diger_finansal_yukumlulukler"]["rows"]
    assert [(r["label"], r["value"], r["category"], r["rule_id"]) for r in rows] == [
        ("Kira yükümlülükleri (Kısa vade)", 100.0, "uygun", "kiralama_borcu"),
        ("Faktoring borçları", 50.0, "faiz", "faktoring"),
        ("Kredi kartı borçları", 30.0, "belirsiz", "kredi_karti_borc")]
    assert EXTENSION_ADDED_NOTE.format(tutar="30 bin TL") in borc.numerator_note        # 30 of the line still a precaution
    assert ("Dipnot 5: Kira yükümlülükleri (Kısa vade) 100 bin TL ispatlı uygun; Faktoring borçları 50 bin TL "
            "ispatlı mahzurlu; Kredi kartı borçları 30 bin TL etiketten karar verilemedi.") in borc.numerator_note


def test_separate_line_wholly_decided_leaves_no_precaution(tmp_path, tkbb):
    borc = _borc(tmp_path, tkbb, _ir(tmp_path), _note(("Kredi kartı borçları", 0),
                                                     ("Kira yükümlülükleri (Kısa vade)", 180)))
    assert (borc.numerator, borc.lower_numerator) == (Decimal(700), Decimal(0))
    assert borc.components["J_ayri_satir"] == Decimal(180)
    assert "ihtiyaten üst sınırda" not in borc.numerator_note
    assert "Düzeltme(ler) 6J dipnotlardan ispatlanabilen kadarıyla düşüldü" in borc.numerator_note
    faiz = _borc(tmp_path, tkbb, _ir(tmp_path), _note(("Faktoring borçları", 180)))
    assert (faiz.numerator, faiz.lower_numerator) == (Decimal(880), Decimal(180))
    assert "ihtiyaten üst sınırda" not in faiz.numerator_note


@pytest.mark.parametrize("rows", [
    # release 1f (decision 58, lexicon sürüm 5): «Kullanım hakkı yükümlülüğü» is now a kiralama_borcu
    # fragment, so that row decides (test_l1_* below); a label that names nothing still decides nothing
    (("Diğer mali borçlar (kısa vadeli) (*)", 180),),
    (("Kredi kartı borçları", 150), ("Hisse Senedi Alımında Kullanılan Finansman*", 30)),
])
def test_separate_line_note_that_decides_nothing_changes_nothing(tmp_path, tkbb, rows):
    plain = _borc(tmp_path, tkbb, _ir(tmp_path))
    borc = _borc(tmp_path, tkbb, _ir(tmp_path), _note(*rows))
    assert (borc.numerator, borc.lower_numerator, borc.numerator_note) == \
        (plain.numerator, plain.lower_numerator, plain.numerator_note)
    assert "ek_diger_finansal_yukumlulukler" not in (borc.dipnot.get("captions") or {})


def test_lease_sub_line_under_a_separate_line_is_a_balance_sheet_lease(tmp_path, tkbb):
    statement = _ir(tmp_path, sub_rows=[("Kullanım Hakkı Varlıklarına İlişkin Yükümlülükler", 120, ["120", "90"])])
    assert [(r["caption"], r["parent_code"], r["confirmed"]) for r in adapt_ir_parser_output(statement)["covered_leases"]] \
        == [("ek_diger_finansal_yukumlulukler", KV, True)]
    borc = _borc(tmp_path, tkbb, statement)
    assert borc.numerator == Decimal(760)                     # 880 - 120
    assert borc.components["J_bilanco_kiralama"] == borc.components["J_ayri_satir"] == Decimal(120)
    assert EXTENSION_ADDED_NOTE.format(tutar="60 bin TL") in borc.numerator_note        # 60 of the line stays
    assert "Bilançodaki kiralama satırlarından 120 bin TL Rehber 6.2 gereği uygun borçtur" in borc.numerator_note


def test_other_sub_lines_of_a_separate_line_are_not_leases(tmp_path, tkbb):
    statement = _ir(tmp_path, sub_rows=[("Kredi Kartı Borçları", 60, ["60", "1"])])
    assert adapt_ir_parser_output(statement)["covered_leases"] == []
    assert _borc(tmp_path, tkbb, statement).numerator == Decimal(880)


def test_note_lease_and_sub_line_lease_are_deducted_once(tmp_path, tkbb):
    statement = _ir(tmp_path, sub_rows=[("Kullanım Hakkı Varlıklarına İlişkin Yükümlülükler", 120, ["120", "90"])])
    borc = _borc(tmp_path, tkbb, statement, _note(("Kira yükümlülükleri", 120), ("Kredi kartı borçları", 60)))
    assert borc.numerator == Decimal(760)
    assert (borc.components["J_dipnot"], borc.components["J_bilanco_kiralama"]) == (Decimal(120), Decimal(0))
    assert [r["neden"] for r in borc.components["J_bilanco_kiralama_dusulmeyen"]] == ["dipnot"]


def test_a_held_borc_screen_keeps_the_published_sub_line_rule(tmp_path, tkbb, monkeypatch):
    statement = _ir(tmp_path, sub_rows=[("Kullanım Hakkı Varlıklarına İlişkin Yükümlülükler", 120, ["120", "90"])])
    hold = tmp_path / "yayin_bekletme.json"
    hold.write_text(json.dumps({"dataset": "yayin_bekletme", "entries": [{
        "ticker": "SYNTHETIC", "donem": "2026/6A", "kaynak_sha256": statement["source"]["sha256"], "ekran": "borc",
        "kural": "kiralama_alt_satir", "gerekce": "[VARSAYIM] sentetik bekletme"}]}), encoding="utf-8")
    monkeypatch.setenv(bekletme.PATH_ENV, str(hold))
    bekletme.clear_cache()
    try:
        assert adapt_ir_parser_output(statement)["covered_leases"] == []
        assert _borc(tmp_path, tkbb, statement).numerator == Decimal(880)
    finally:
        bekletme.clear_cache()
